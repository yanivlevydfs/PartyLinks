"""The safety nets, each driven through its actual failure:

1. shutdown stops a running source at the next event and still saves what it had;
2. a locked database is retried, other DB errors are not;
3. a batch the DB rejects falls back to row-by-row, saving every good row;
4. scheduled jobs swallow unexpected errors so the scheduler keeps running them.
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError

from partylinks import db as db_module
from partylinks import scheduler as scheduler_module
from partylinks import service as service_module
from partylinks.config import HttpSettings, Settings
from partylinks.db import Database, EventRow, GeoCacheRow, ScrapeRunRow, utcnow
from partylinks.db import with_db_retry as _with_db_retry
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.service import ScrapeService


def make_service(tmp_path: Path) -> tuple[ScrapeService, Database]:
    settings = Settings(
        scheduler={"enabled": False},
        media={"download": False},
        dedup={"enabled": False},
    )
    db = Database(settings.database.url)
    db.create_schema()
    return ScrapeService(settings, db), db


def event(eid: str) -> ScrapedEvent:
    return ScrapedEvent(
        source="goout", source_event_id=eid, url=f"https://e.example/{eid}", title=f"Party {eid}",
        start_at=datetime.now(UTC) + timedelta(days=2), tickets=[TicketTier(name="Entry", price=Decimal(50))],
    )  # fmt: skip


# ------------------------------------------------------------------ 1. shutdown flag
class _SlowSource(BaseScraper[SourceSettings]):
    """Yields one event, then waits until the service starts shutting down, then yields more."""

    name = "goout"
    settings_model = SourceSettings
    first_yielded = threading.Event()

    def __init__(self, stopping: threading.Event) -> None:
        super().__init__(SourceSettings(cron="0 * * * *"), HttpSettings(), "UTC")
        self._stopping = stopping

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        yield event("before-shutdown")
        self.first_yielded.set()
        while not self._stopping.is_set():
            await asyncio.sleep(0.01)
        for i in range(5):
            yield event(f"after-shutdown-{i}")


def test_shutdown_stops_a_running_source_and_keeps_what_it_collected(tmp_path: Path, monkeypatch: Any) -> None:
    service, db = make_service(tmp_path)
    monkeypatch.setattr(service_module, "build_scraper", lambda name, settings: _SlowSource(service._stopping))
    _SlowSource.first_yielded.clear()

    future = service.start_source("goout", trigger="test")
    assert _SlowSource.first_yielded.wait(timeout=10)
    service.shutdown()
    result = future.result(timeout=10)

    assert result.status == "interrupted"
    assert not service.is_running("goout")  # lock released
    with db.session() as session:
        assert [e.source_event_id for e in session.query(EventRow)] == ["before-shutdown"]
        assert session.query(ScrapeRunRow).one().status == "interrupted"


def test_shutdown_saves_even_when_the_thread_pool_is_closed(tmp_path: Path, monkeypatch: Any) -> None:
    """At interpreter exit asyncio.to_thread refuses work; the final save and run record still land."""
    service, db = make_service(tmp_path)
    monkeypatch.setattr(service_module, "build_scraper", lambda name, settings: _SlowSource(service._stopping))
    to_thread = asyncio.to_thread

    async def closed_after_shutdown(fn: Any, *args: Any) -> Any:
        if service._stopping.is_set():
            raise RuntimeError("cannot schedule new futures after shutdown")
        return await to_thread(fn, *args)

    monkeypatch.setattr(service_module.asyncio, "to_thread", closed_after_shutdown)
    _SlowSource.first_yielded.clear()

    future = service.start_source("goout", trigger="test")
    assert _SlowSource.first_yielded.wait(timeout=10)
    service.shutdown()

    assert future.result(timeout=10).status == "interrupted"
    with db.session() as session:
        assert [e.source_event_id for e in session.query(EventRow)] == ["before-shutdown"]
        assert session.query(ScrapeRunRow).one().status == "interrupted"


def test_no_new_runs_start_after_shutdown(tmp_path: Path) -> None:
    service, _ = make_service(tmp_path)
    service.shutdown()
    with pytest.raises(service_module.SourceBusyError):
        service.start_source("goout")


# ------------------------------------------------------------------ 2. deadlock retry
def test_a_deadlock_is_retried_until_it_clears(monkeypatch: Any) -> None:
    monkeypatch.setattr(db_module.time, "sleep", lambda seconds: None)
    calls: list[int] = []

    def flaky() -> str:
        calls.append(1)
        if len(calls) < 3:
            raise OperationalError("UPDATE events", {}, Exception("deadlock detected"))
        return "saved"

    assert _with_db_retry("save", flaky) == "saved" and len(calls) == 3


def test_a_deadlock_gives_up_after_the_retry_budget(monkeypatch: Any) -> None:
    monkeypatch.setattr(db_module.time, "sleep", lambda seconds: None)
    calls: list[int] = []

    def always_locked() -> None:
        calls.append(1)
        raise OperationalError("UPDATE events", {}, Exception("deadlock detected"))

    with pytest.raises(OperationalError):
        _with_db_retry("save", always_locked)
    assert len(calls) == db_module.get_settings().database.retries


def test_parallel_read_then_write_sessions_all_commit(tmp_path: Path) -> None:
    """Several threads each read, then write, at once: every write commits (row locks, no lost rows)."""
    db = Database(os.environ["PARTYLINKS_DATABASE__URL"])
    db.create_schema()
    errors: list[BaseException] = []

    def worker(n: int) -> None:
        try:
            for i in range(20):
                with db.session() as session:
                    session.scalars(select(GeoCacheRow)).all()
                    session.merge(GeoCacheRow(query=f"{n}-{i}", found=False, looked_up_at=utcnow()))
        except BaseException as exc:  # noqa: BLE001  collected for the assert
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    with db.session(write=False) as session:
        assert len(session.scalars(select(GeoCacheRow)).all()) == 160


def test_other_database_errors_are_not_retried(monkeypatch: Any) -> None:
    monkeypatch.setattr(db_module.time, "sleep", lambda seconds: None)
    calls: list[int] = []

    def broken() -> None:
        calls.append(1)
        raise OperationalError("SELECT", {}, Exception("no such table: events"))

    with pytest.raises(OperationalError):
        _with_db_retry("save", broken)
    assert len(calls) == 1


# ------------------------------------------------------------------ 3. row-by-row fallback
def test_rejected_batch_falls_back_to_row_by_row(tmp_path: Path, monkeypatch: Any) -> None:
    service, db = make_service(tmp_path)
    real_save_batch = service._save_batch

    def reject_bad_rows(events: list[ScrapedEvent]) -> int:
        if any(e.source_event_id == "bad" for e in events):  # what PostgreSQL does for one bad value
            raise IntegrityError("INSERT INTO events", {}, Exception("value too long for type character varying(96)"))
        return real_save_batch(events)

    monkeypatch.setattr(service, "_save_batch", reject_bad_rows)
    failures: list[str] = []
    saved = service._save([event("ok-1"), event("bad"), event("ok-2")], failures)

    assert saved == 2
    assert len(failures) == 1 and failures[0].startswith("goout:bad not saved: IntegrityError")
    with db.session() as session:
        assert sorted(e.source_event_id for e in session.query(EventRow)) == ["ok-1", "ok-2"]


# ------------------------------------------------------------------ 4. scheduled jobs keep running
class _BrokenService:
    class health:  # stands in for RunHealth
        @staticmethod
        def paused(source: str) -> bool:
            return False

    def start_source(self, source: str, trigger: str) -> None:
        raise RuntimeError("database exploded before the run row existed")

    async def purge_expired(self) -> int:
        raise RuntimeError("disk full during purge")


def test_scheduled_jobs_survive_unexpected_errors(caplog: Any) -> None:
    broken: Any = _BrokenService()
    asyncio.run(scheduler_module._scheduled_run(broken, "goout"))  # must not raise
    asyncio.run(scheduler_module._scheduled_retention(broken))  # must not raise
    assert "scheduled run of goout failed" in caplog.text and "scheduled retention failed" in caplog.text


def test_a_scheduler_rebuild_leaves_a_waiting_run_in_the_queue() -> None:
    """A config apply rebuilds the scheduler while runs wait for a slot (since 1.12.2026); the job's task is
    cancelled, and that cancel dropped the waiting run from the queue. The run is shielded from it now."""
    from concurrent.futures import Future

    waiting: Future = Future()  # a run still waiting in the queue

    class Service:
        health = _BrokenService.health

        def start_source(self, source: str, trigger: str) -> Future:
            return waiting

    async def scenario() -> None:
        job = asyncio.ensure_future(scheduler_module._scheduled_run(Service(), "goout"))  # type: ignore[arg-type]
        await asyncio.sleep(0.05)  # the job waits on the run
        job.cancel()  # the old scheduler shuts down
        await asyncio.gather(job, return_exceptions=True)

    asyncio.run(scenario())
    assert not waiting.cancelled()  # still the queue's, it starts when a slot frees


def test_failed_retention_is_reported_for_health(tmp_path: Path, monkeypatch: Any) -> None:
    service, _ = make_service(tmp_path)

    def failing_purge(*args: Any, **kwargs: Any) -> int:
        raise RuntimeError("disk full during purge")

    monkeypatch.setattr(service_module, "purge_expired", failing_purge)
    with pytest.raises(RuntimeError):
        asyncio.run(service.purge_expired())
    assert service.retention_state.last_error == "RuntimeError: disk full during purge"
    assert not service.retention_running
    service.shutdown()


def test_event_without_artwork_keeps_or_borrows_one() -> None:
    from datetime import UTC, datetime

    from partylinks.models import ScrapedEvent
    from partylinks.service import artwork_keys, fill_artwork, title_key

    def event(eid: str, title: str, city: str | None = "תל אביב") -> ScrapedEvent:
        return ScrapedEvent(source="mevalim", source_event_id=eid, url="https://x.example", title=title, city=city,
                            start_at=datetime(2026, 11, 1, 20, tzinfo=UTC))  # fmt: skip

    assert title_key("יוסי וג'אגר - תיאטרון הבימה") == title_key("יוסי וג׳אגר") is not None
    assert title_key("A-1") is None  # too short to match safely
    by_title = {k: "https://img/borrowed.jpg" for k in artwork_keys("Yossi & Jagger", "תל אביב")}

    kept = event("1", "Yossi & Jagger - Habima")
    fill_artwork(kept, {"1": ["https://img/own.jpg"]}, by_title)
    assert kept.image_url == "https://img/own.jpg"  # its own earlier artwork wins

    borrowed = event("2", "Yossi & Jagger - Habima")
    fill_artwork(borrowed, {}, by_title)
    assert borrowed.images == ["https://img/borrowed.jpg"] == [borrowed.image_url]

    unknown = event("3", "Something else")
    fill_artwork(unknown, {}, by_title)
    assert unknown.images == [] and unknown.image_url is None

    # A short common title lends its poster only in its own city (another city's venue and date are on it).
    elsewhere = event("4", "Yossi & Jagger - Haifa", city="חיפה")
    fill_artwork(elsewhere, {}, by_title)
    assert elsewhere.images == []
    distinctive = {k: "https://img/tour.jpg" for k in artwork_keys("The Rocky Horror Show", "תל אביב")}
    touring = event("5", "The Rocky Horror Show", city="חיפה")
    fill_artwork(touring, {}, distinctive)  # a distinctive title: the same show on tour
    assert touring.images == ["https://img/tour.jpg"]


def test_artwork_by_title_is_read_in_pages_and_the_source_s_own_wins(tmp_path: Path) -> None:
    """Read whole, its ~210k rows were cut by the statement timeout while the worker was busy (2026-11-23)."""
    from sqlalchemy import event as sa_event

    from partylinks.db import ImageRow
    from partylinks.service import artwork_keys

    service, db = make_service(tmp_path)
    now = datetime.now(UTC)
    with db.session() as s:
        titles = {"a:1": "Yossi & Jagger - Habima", "b:1": "Yossi & Jagger", "b:2": "Only at b", "c:1": "No file"}
        for eid, title in titles.items():
            s.add(EventRow(id=eid, source=eid[0], source_event_id=eid[2:], url=f"https://x.example/{eid}", title=title,
                           city="תל אביב", start_at=now + timedelta(days=1)))  # fmt: skip
        s.flush()
        for eid in ("a:1", "b:1", "b:2"):
            s.add(ImageRow(event_id=eid, position=0, url=f"https://img/{eid}.jpg", downloaded_at=now))
        s.add(ImageRow(event_id="c:1", position=0, url="https://img/c.jpg"))  # found, never downloaded
    options: list[Any] = []
    sa_event.listen(db.engine, "before_cursor_execute",
                    lambda conn, cur, sql, params, ctx, many: "event_images" in sql and options.append(ctx.execution_options))  # fmt: skip
    shared = artwork_keys("Yossi & Jagger", "תל אביב")  # two words: lent in its city only
    only_b = artwork_keys("Only at b", "תל אביב")  # three: in its city and by title alone
    assert len(shared) == 1 and len(only_b) == 2
    b2 = dict.fromkeys(only_b, "https://img/b:2.jpg")
    assert service._artwork_by_title("a") == {shared[0]: "https://img/a:1.jpg", **b2}
    assert service._artwork_by_title("b") == {shared[0]: "https://img/b:1.jpg", **b2}
    assert options and all(o.get("yield_per") and o.get("stream_results") for o in options)


class _StuckSource(_SlowSource):
    """Yields one event, then hangs without ever finding another."""

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        yield event("before-stall")
        await asyncio.sleep(3600)


def test_a_source_that_stops_finding_events_is_closed_by_the_stall_limit(tmp_path: Path, monkeypatch: Any) -> None:
    service, db = make_service(tmp_path)
    service.settings.scheduler.stall_timeout_seconds = 0.5  # long before the run limit
    monkeypatch.setattr(service_module, "build_scraper", lambda name, settings: _StuckSource(service._stopping))

    result = service.start_source("goout", trigger="test").result(timeout=30)

    assert (result.status, result.error) == ("failed", "stuck: no progress for 0.5s")
    with db.session() as session:
        assert [e.source_event_id for e in session.query(EventRow)] == ["before-stall"]  # kept


class _ReadingSource(_SlowSource):
    """Yields one event, then reads the site for a while (answers, but no event), then one more."""

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        yield event("first")
        for _ in range(12):  # 1.2 s of answers, past a 0.5 s stall limit
            await asyncio.sleep(0.1)
            self.progress()
        yield event("after-reading")


def test_a_source_still_getting_answers_is_not_stuck(tmp_path: Path, monkeypatch: Any) -> None:
    """A slowed-down source reading pages it yields nothing from (shotgun's sitemaps, 2026-11-10)."""
    service, db = make_service(tmp_path)
    service.settings.scheduler.stall_timeout_seconds = 0.5
    monkeypatch.setattr(service_module, "build_scraper", lambda name, settings: _ReadingSource(service._stopping))

    result = service.start_source("goout", trigger="test").result(timeout=30)

    assert result.status == "success", result.error
    with db.session() as session:
        assert sorted(e.source_event_id for e in session.query(EventRow)) == ["after-reading", "first"]


class _SilentSource(_SlowSource):
    """Hangs before its first event."""

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        await asyncio.sleep(3600)
        yield event("never")


def test_a_source_that_finds_nothing_at_all_is_closed_by_the_stall_limit(tmp_path: Path, monkeypatch: Any) -> None:
    service, _ = make_service(tmp_path)
    service.settings.scheduler.stall_timeout_seconds = 0.5
    monkeypatch.setattr(service_module, "build_scraper", lambda name, settings: _SilentSource(service._stopping))

    result = service.start_source("goout", trigger="test").result(timeout=30)

    assert (result.status, result.error) == ("failed", "stuck: no progress for 0.5s")


class _BusySource(_SlowSource):
    """Keeps finding events, never finishing."""

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        for i in range(100_000):
            yield event(f"e{i % 5}")
            await asyncio.sleep(0.05)


def test_a_source_that_keeps_finding_events_stops_at_the_one_run_limit(tmp_path: Path, monkeypatch: Any) -> None:
    service, _ = make_service(tmp_path)
    service.settings.scheduler.run_timeout_seconds = 1
    monkeypatch.setattr(service_module, "build_scraper", lambda name, settings: _BusySource(service._stopping))

    result = service.start_source("goout", trigger="test").result(timeout=30)

    assert (result.status, result.error) == ("failed", "timed out after 1s")


class _LongSource(_SlowSource):
    """Keeps finding events for longer than the stall limit, then finishes."""

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        for i in range(30):  # 1.5 s, three times a 0.5 s stall limit
            yield event(f"long{i}")
            await asyncio.sleep(0.05)


def test_no_run_limit_by_default_a_live_run_goes_on_until_done(tmp_path: Path, monkeypatch: Any) -> None:
    """The 3 h cap cut makore and shotgun mid-run while they still found events (2026-11-10)."""
    service, _ = make_service(tmp_path)
    assert service.settings.scheduler.run_timeout_seconds == 0  # no cap: only the stall watchdog stops a run
    service.settings.scheduler.stall_timeout_seconds = 0.5
    monkeypatch.setattr(service_module, "build_scraper", lambda name, settings: _LongSource(service._stopping))

    result = service.start_source("goout", trigger="test").result(timeout=30)

    assert (result.status, result.events_found) == ("success", 30), result.error


class _ManySource(_SlowSource):
    """Two save batches and more, fast."""

    scrape_done_at: float | None = None

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        for i in range(450):
            yield event(f"many{i}")
            await asyncio.sleep(0)
        _ManySource.scrape_done_at = time.monotonic()


def test_a_batch_s_images_download_beside_the_scrape_never_holding_it(tmp_path: Path, monkeypatch: Any) -> None:
    """makore's first batch waited 25 min on a backlog of pictures while the scrape stood still (2026-11-11)."""
    service, _ = make_service(tmp_path)
    service.settings.media.download = True
    passes: list[float] = []
    _ManySource.scrape_done_at = None

    async def slow_pictures(source: str, http: Any, progress: Any = None) -> tuple[int, int]:
        # Waits for the scrape to end (20 s at most): a pass that held the scrape could never see it end.
        # Not a fixed sleep: on a busy machine 450 saves took over a second and the test failed for nothing.
        for _ in range(400):
            if _ManySource.scrape_done_at is not None:
                break
            await asyncio.sleep(0.05)
        passes.append(time.monotonic())
        return 0, 0

    monkeypatch.setattr(service.media, "download_pending", slow_pictures)
    monkeypatch.setattr(service_module, "build_scraper", lambda name, settings: _ManySource(service._stopping))

    result = service.start_source("goout", trigger="test").result(timeout=30)

    assert (result.status, result.events_found) == ("success", 450), result.error
    done = _ManySource.scrape_done_at
    assert passes and done is not None and done < passes[0]  # the scrape ran on while the first pass worked
