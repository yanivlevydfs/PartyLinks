"""Resilience: failures stay local, nothing collected is lost, bad config disables one source."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from partylinks.api import create_app
from partylinks.config import HttpSettings, Settings
from partylinks.db import Database, EventRow, ScrapeRunRow, bulk_update_by_id, upsert_events
from partylinks.media import MediaStore
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import ParseError, from_unix, parse_iso
from partylinks.scrapers import configured_sources, source_errors
from partylinks.scrapers.base import BaseScraper, SourceBlockedError, SourceSettings
from partylinks.service import ScrapeService


# ------------------------------------------------------------------ transport / listing helpers
class _Probe(BaseScraper[SourceSettings]):
    name = "probe"
    settings_model = SourceSettings

    async def scrape(self):  # type: ignore[override]
        if False:
            yield


def probe(handler: Any) -> _Probe:
    scraper = _Probe(SourceSettings(cron="0 * * * *"), HttpSettings(request_delay_seconds=0, backoff_seconds=0), "UTC")
    scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return scraper


def test_failing_listing_page_is_skipped_not_fatal() -> None:
    async def fetch(index: int) -> tuple[list[int], int | None]:
        if index == 2:
            raise RuntimeError("page 2 broke")
        return list(range(index * 10, index * 10 + 10)), 40

    scraper = probe(lambda r: httpx.Response(200))
    items = asyncio.run(scraper.paginate(fetch, page_size=10, max_pages=10))
    assert len(items) == 30 and 25 not in items  # pages 0, 1, 3 kept
    assert scraper.failures and "listing page 2" in scraper.failures[0]


def test_string_total_from_api_is_accepted() -> None:
    async def fetch(index: int) -> tuple[list[int], Any]:
        return list(range(10)), "25"  # some APIs send counts as strings

    assert len(asyncio.run(probe(lambda r: httpx.Response(200)).paginate(fetch, 10, 10))) == 30


def test_short_pages_with_a_larger_total_are_all_read() -> None:
    sizes = [19, 18, 17, 19, 20, 13]  # viagogo: every page of 20 hides a few, 114 in all

    async def fetch(index: int) -> tuple[list[int], int]:
        return list(range(sizes[index])) if index < len(sizes) else [], 114

    assert len(asyncio.run(probe(lambda r: httpx.Response(200)).paginate(fetch, 20, 50))) == sum(sizes)


def test_html_page_instead_of_json_is_a_parse_error() -> None:
    scraper = probe(lambda r: httpx.Response(200, text="<html>maintenance</html>", headers={"content-type": "text/html"}))
    with pytest.raises(ParseError, match="expected JSON"):
        asyncio.run(scraper.get_json("https://x.example/api"))
    scraper = probe(lambda r: httpx.Response(200, content=b"null", headers={"content-type": "application/json"}))
    with pytest.raises(ParseError, match="expected dict"):
        asyncio.run(scraper.get_json("https://x.example/api", expect=dict))


def test_retry_after_is_honoured_then_succeeds() -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(429, headers={"Retry-After": "0"}) if len(calls) == 1 else httpx.Response(200, json={})

    assert asyncio.run(probe(handler).get_json("https://x.example/api")) == {} and len(calls) == 2


def test_stream_isolated_skips_bad_items_and_stops_on_block() -> None:
    scraper = probe(lambda r: httpx.Response(200))

    async def fn(item: int) -> int:
        if item == 3:
            raise ValueError("bad item")
        return item * 2

    async def collect(items: list[int], fn: Any) -> list[int]:
        return [x async for x in scraper.stream_isolated(items, fn, label=str)]

    assert sorted(asyncio.run(collect([1, 2, 3, 4], fn))) == [2, 4, 8]

    async def blocked(item: int) -> int:
        raise SourceBlockedError("checkpoint")

    with pytest.raises(SourceBlockedError):
        asyncio.run(collect([1, 2], blocked))


def test_a_page_without_its_data_is_tried_once_more() -> None:
    scraper = probe(lambda r: httpx.Response(200))
    tries: dict[int, int] = {}

    async def fn(item: int) -> int:
        tries[item] = tries.get(item, 0) + 1
        if item == 1 and tries[item] == 1:
            raise ParseError("event missing from pageProps")  # half-built page: fine the second time
        if item == 2:
            raise ParseError("never there")
        return item

    async def collect() -> list[int]:
        return [x async for x in scraper.stream_isolated([1, 2], fn, label=str)]

    assert asyncio.run(collect()) == [1]
    assert tries == {1: 2, 2: 2} and len(scraper.failures) == 1  # once more, never more


def test_odd_scalars_never_raise() -> None:
    assert parse_iso("20/10/2026 22:00") is None and parse_iso(1700000000) is None
    fallback = parse_iso("2026-10-20T22:00:00", "Not/AZone")
    assert fallback is not None and fallback.tzinfo is not None
    assert from_unix(1_794_506_430_000) == from_unix(1_794_506_430)  # milliseconds


# ------------------------------------------------------------------ config
def test_one_invalid_source_block_disables_only_that_source() -> None:
    settings = Settings()
    settings.sources["goout"] = {**(settings.sources["goout"] or {}), "cron": "15 */3 * *"}  # 4 fields
    settings.sources["zygo"] = None  # all keys commented out
    valid = configured_sources(settings)
    assert "goout" not in valid and "zygo" not in valid and "eventer" in valid
    assert set(source_errors(settings)) == {"goout", "zygo"}


# ------------------------------------------------------------------ persistence
def db_for(tmp_path: Path) -> tuple[Settings, Database]:
    settings = Settings(
        scheduler={"enabled": False},
        media={"download": False, "storage": "filesystem", "directory": str(tmp_path / "media")},
    )
    db = Database(settings.database.url)
    db.create_schema()
    return settings, db


def event(eid: str, **extra: Any) -> ScrapedEvent:
    fields: dict[str, Any] = {
        "source": "test", "source_event_id": eid, "url": f"https://e.example/{eid}", "title": f"Party {eid}",
        "start_at": datetime.now(UTC) + timedelta(days=2), "images": ["https://img.example/flyer.jpg"],
        "tickets": [TicketTier(name="Entry", price=Decimal(50))],
    }  # fmt: skip
    return ScrapedEvent(**(fields | extra))


def test_bulk_update_skips_rows_deleted_meanwhile(tmp_path: Path) -> None:
    _, db = db_for(tmp_path)
    with db.session() as session:
        upsert_events(session, [event("a")])
    with db.session() as session:  # "b" vanished (e.g. retention) - must not raise StaleDataError
        bulk_update_by_id(session, EventRow, [{"id": "test:a", "group_size": 3}, {"id": "test:b", "group_size": 3}])
    with db.session() as session:
        assert session.get(EventRow, "test:a").group_size == 3  # type: ignore[union-attr]


def test_a_source_reads_its_own_stored_upcoming_pages_again(tmp_path: Path) -> None:
    """An unlisted event found once (archive.org, a search) is read again on a run where that discovery fails."""
    settings, db = db_for(tmp_path)
    with db.session() as session:
        upsert_events(session, [event("a"), event("old", start_at=datetime.now(UTC) - timedelta(days=3))])
    service = ScrapeService(settings, db)
    try:
        assert service._linked_urls("test") == ["https://e.example/a"]  # upcoming only
        assert service._linked_urls("other") == []  # another source's page is not its own
    finally:
        service.shutdown()


def test_shared_artwork_file_survives_deleting_one_event(tmp_path: Path) -> None:
    settings, db = db_for(tmp_path)
    media = MediaStore(settings.media, db)
    shared = "test/flyer.jpg"
    media.path_for(shared).parent.mkdir(parents=True)
    media.path_for(shared).write_bytes(b"jpg")
    with db.session() as session:
        upsert_events(session, [event("a"), event("b")])
        session.execute(text("UPDATE event_images SET local_path = :p, downloaded_at = CURRENT_TIMESTAMP"), {"p": shared})
    with db.session() as session:
        session.execute(text("DELETE FROM event_images WHERE event_id = 'test:a'"))
    assert media.delete_files([shared]) == 0 and media.path_for(shared).exists()  # still used by "b"
    with db.session() as session:
        session.execute(text("DELETE FROM event_images"))
    assert media.delete_files([shared]) == 1 and not media.path_for(shared).exists()


def test_migration_backfills_defaults_for_existing_rows(tmp_path: Path) -> None:
    _, db = db_for(tmp_path)
    with db.session() as session:
        upsert_events(session, [event("a")])
    with db.engine.begin() as conn:  # simulate a DB created before these columns existed
        conn.execute(text("ALTER TABLE events DROP COLUMN group_size"))
    db.create_schema()
    with db.session() as session:
        assert session.get(EventRow, "test:a").group_size == 1  # type: ignore[union-attr]


def test_stuck_running_runs_are_marked_interrupted(tmp_path: Path) -> None:
    settings, db = db_for(tmp_path)
    with db.session() as session:
        session.add(ScrapeRunRow(source="test", trigger="schedule", status="running", started_at=datetime.now(UTC)))
    ScrapeService(settings, db).shutdown()  # startup recovery
    with db.session() as session:
        assert [r.status for r in session.query(ScrapeRunRow)] == ["interrupted"]


def test_events_that_started_before_yesterday_are_never_shown(tmp_path: Path) -> None:
    settings, db = db_for(tmp_path)
    long_running = event(
        "season", start_at=datetime.now(UTC) - timedelta(days=20), end_at=datetime.now(UTC) + timedelta(days=10)
    )
    with db.session() as session:
        upsert_events(session, [long_running, event("next")])
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        assert [e["id"] for e in client.get("/events").json()["items"]] == ["test:next"]
        health = client.get("/health")
        assert health.status_code == 200 and health.json()["checks"]["database"] == "ok"
        assert client.get("/events", params={"q": "100%_off"}).status_code == 200  # wildcards escaped
        assert client.get("/events", params={"genre": ["x"] * 50}).status_code == 422  # bounded params


def test_current_event_rule_at_2am() -> None:
    from zoneinfo import ZoneInfo

    from partylinks.retention import is_current

    s, tz = Settings().retention, "Asia/Jerusalem"
    at = lambda d, h, m=0: datetime(2026, 10, d, h, m, tzinfo=ZoneInfo(tz))
    now = at(20, 2)  # Tuesday 02:00
    assert not is_current(at(19, 21), None, s, tz, now)  # yesterday's 21:00 show (the screenshot): over
    assert not is_current(at(19, 21), at(19, 23), s, tz, now)  # ended before midnight: over
    assert is_current(at(19, 23), at(20, 5), s, tz, now)  # last night's party still going: kept until 05:00
    assert not is_current(at(19, 23), at(20, 5), s, tz, at(20, 6))  # ...and gone after it ends
    assert not is_current(at(1, 22), at(30, 4), s, tz, now)  # "season" listing that started weeks ago
    assert not is_current(at(19, 20), at(21, 3), s, tz, now)  # a market spanning days, started last night: over
    assert not is_current(at(19, 21), at(20, 12), s, tz, now)  # 15 h "from 21:00 to noon": no one-night party
    assert is_current(at(20, 22), None, s, tz, now)  # tonight
    assert is_current(at(20, 8), at(20, 10), s, tz, at(20, 9))  # this morning's show, still on
    assert not is_current(at(20, 8), at(20, 10), s, tz, at(20, 21))  # ...ended at 10:00: over by the evening


def test_listing_drops_todays_events_that_already_ended(tmp_path: Path) -> None:
    from zoneinfo import ZoneInfo

    from sqlalchemy import select

    from partylinks.retention import current_clause

    settings, db = db_for(tmp_path)
    tz = ZoneInfo(settings.timezone)
    day = datetime.now(tz).date()
    at = lambda h, m=0: datetime(day.year, day.month, day.day, h, m, tzinfo=tz)
    with db.session() as session:
        upsert_events(session, [
            event("morning", start_at=at(8), end_at=at(10)),  # ended at 10:00
            event("allday", start_at=at(8), end_at=at(23, 30)),  # still on at 23:00
            event("late", start_at=at(22)),  # no end given
        ])  # fmt: skip
    with db.session() as session:
        clause = current_clause(settings.retention, settings.timezone, at(23))
        shown = session.scalars(select(EventRow.id).where(clause)).all()
    assert sorted(shown) == ["test:allday", "test:late"]


def test_no_end_time_ends_after_assumed_duration_all_day_at_midnight(tmp_path: Path) -> None:
    from zoneinfo import ZoneInfo

    from sqlalchemy import select

    from partylinks.retention import current_clause, is_current

    settings, db = db_for(tmp_path)
    s, tz = settings.retention, settings.timezone
    assert s.assumed_duration_hours == 3
    zone = ZoneInfo(tz)
    day = datetime.now(zone).date()
    at = lambda h, m=0: datetime(day.year, day.month, day.day, h, m, tzinfo=zone)
    yesterday = lambda h: at(h) - timedelta(days=1)
    now = at(20)
    cases = {
        "screening": (at(16, 15), None, True, False),  # started 3h45 ago, no end: over
        "justin": (at(17, 30), None, True, True),  # started 2h30 ago: still shown
        "tonight": (at(22), None, True, True),
        "allday": (at(0), None, True, True),  # a 00:00 start is an all-day listing: until midnight
        "untimed": (at(9), None, False, True),  # no hour given: until midnight
        "lastnight": (yesterday(23), None, True, False),  # yesterday 23:00, no end: over at midnight
        "ended": (at(8), at(10), True, False),
        "running": (at(18), at(23), True, True),
    }
    for key, (start, end, known, current) in cases.items():
        assert is_current(start, end, s, tz, now, time_known=known) is current, key
    with db.session() as session:
        upsert_events(session, [event(k, start_at=a, end_at=b, time_known=t) for k, (a, b, t, _) in cases.items()])
    with db.session() as session:
        shown = set(session.scalars(select(EventRow.id).where(current_clause(s, tz, now))))
    assert shown == {f"test:{k}" for k, (*_, current) in cases.items() if current}
    # No end = its own calendar day at most (owner's rule, 10.12.2026): last night's 23:00 show is on at
    # 23:59 and gone at 00:01, not kept until 02:00; the SQL filter agrees.
    assert is_current(yesterday(23), None, s, tz, yesterday(23) + timedelta(minutes=59), time_known=True)
    assert not is_current(yesterday(23), None, s, tz, at(0, 1), time_known=True)
    with db.session() as session:
        shown = set(session.scalars(select(EventRow.id).where(current_clause(s, tz, at(0, 1)))))
    assert "test:lastnight" not in shown


def test_artwork_run_with_successes_and_failures_persists_both(tmp_path: Path, monkeypatch: Any) -> None:
    settings, db = db_for(tmp_path)
    settings.media.storage = "database"
    with db.session() as session:
        upsert_events(session, [event("a", images=["https://img.example/ok.jpg", "https://img.example/broken.jpg"])])
    media = MediaStore(settings.media, db)

    async def fake_fetch(client: Any, url: str) -> tuple[bytes, str]:
        if "broken" in url:
            raise ValueError("not an image")
        return b"\xff\xd8\xffjpeg", "image/jpeg"

    monkeypatch.setattr(media, "_fetch", fake_fetch)
    stored, failed = asyncio.run(media.download_pending("test", HttpSettings()))
    assert (stored, failed) == (1, 1)
    with db.session() as session:
        rows = {r.url: (r.downloaded_at is not None, r.error) for r in session.execute(text("select url, downloaded_at, error from event_images"))}
    assert rows["https://img.example/ok.jpg"] == (True, None)
    assert rows["https://img.example/broken.jpg"][0] is False and "not an image" in rows["https://img.example/broken.jpg"][1]


def test_a_throttled_picture_is_tried_again_next_batch_not_parked(tmp_path: Path, monkeypatch: Any) -> None:
    """A 429 from the image host was saved with error_at like a dead link and the picture waited
    retry_failed_after_hours (6 h) on a drawn card (1.12.2026). A throttled one is left as never tried."""
    settings, db = db_for(tmp_path)
    settings.media.storage = "database"
    with db.session() as session:
        upsert_events(session, [event("a", images=["https://img.example/busy.jpg", "https://img.example/broken.jpg"])])
    media = MediaStore(settings.media, db)

    async def fake_fetch(client: Any, url: str) -> tuple[bytes, str]:
        request = httpx.Request("GET", url)
        code = 429 if "busy" in url else 404
        raise httpx.HTTPStatusError(f"{code}", request=request, response=httpx.Response(code, request=request))

    monkeypatch.setattr(media, "_fetch", fake_fetch)
    asyncio.run(media.download_pending("test", HttpSettings()))
    with db.session() as session:
        rows = {r.url: r.error_at for r in session.execute(text("select url, error_at from event_images"))}
    assert rows["https://img.example/busy.jpg"] is None  # not parked: the next batch tries it
    assert rows["https://img.example/broken.jpg"] is not None  # a dead link still waits its hours


def test_a_picture_error_never_stores_the_proxy_password(tmp_path: Path, monkeypatch: Any) -> None:
    """The source's client goes through its proxy and an HTTP library may echo the proxy URL in its error; the
    error is stored and shown in the admin (1.12.2026)."""
    settings, db = db_for(tmp_path)
    settings.media.storage = "database"
    with db.session() as session:
        upsert_events(session, [event("a", images=["https://img.example/p.jpg"])])
    media = MediaStore(settings.media, db)

    async def fake_fetch(client: Any, url: str) -> tuple[bytes, str]:
        raise httpx.ProxyError("Cannot connect to proxy http://user1:s3cret@proxy.example:8080")

    monkeypatch.setattr(media, "_fetch", fake_fetch)
    asyncio.run(media.download_pending("test", HttpSettings()))
    with db.session() as session:
        error = session.execute(text("select error from event_images")).scalar_one()
    assert "s3cret" not in error and "user1" not in error and "proxy.example" in error


def test_source_proxy_reaches_every_source_unless_opted_out() -> None:
    http = HttpSettings(source_proxy="http://p:1")
    default = _Probe(SourceSettings(cron="0 * * * *"), http, "UTC")
    opted_out = _Probe(SourceSettings(cron="0 * * * *", proxied=False), http, "UTC")
    assert default.http.proxy == "http://p:1" and opted_out.http.proxy is None
    assert _Probe(SourceSettings(cron="0 * * * *"), HttpSettings(), "UTC").http.proxy is None  # local: direct


def test_proxy_pool_moves_on_when_the_proxy_fails() -> None:
    http = HttpSettings(source_proxy="http://u:p@a:1, http://u:p@b:2")
    scraper = _Probe(SourceSettings(cron="0 * * * *", proxied=True), http, "UTC")
    assert scraper.http.proxy == "http://u:p@a:1" and scraper._spare_proxies == ["http://u:p@b:2"]

    async def run() -> None:
        async with scraper:
            first = scraper._client
            assert first is not None
            scraper._next_proxy(first, httpx.ProxyError("CONNECT 500"))
            second = scraper._client
            assert second is not None and second is not first and scraper._spare_proxies == []
            scraper._next_proxy(first, httpx.ProxyError("late failure of the old client"))
            assert scraper._client is second  # parallel failures of one client move on once
            scraper._next_proxy(second, httpx.ProxyError("pool spent"))
            assert scraper._client is second  # nothing left: stays, the retries then give up
        assert scraper._client is None and scraper._retired_clients == []

    asyncio.run(run())


def test_direct_source_throttled_at_the_slowest_pace_moves_to_the_proxy() -> None:
    """Shotgun (proxied: false) rationed on Railway's IP to a page per 10 s; the proxy is the way out."""
    http = HttpSettings(source_proxy="http://p:1", backoff_seconds=0, max_retries=1)
    http.pace.max_delay_seconds = http.pace.min_delay_seconds = 0.01
    scraper = _Probe(SourceSettings(cron="0 * * * *", proxied=False), http, "UTC")
    assert scraper.http.proxy is None and scraper._reserve == ["http://p:1"]
    seen: list[str | None] = []

    def client(proxy: str | None) -> httpx.AsyncClient:
        seen.append(proxy)
        return httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(429 if proxy is None else 200)))

    scraper._new_client = client  # type: ignore[method-assign]

    async def run() -> int:
        async with scraper:
            return (await scraper.request("GET", "https://site.example/")).status_code

    assert asyncio.run(run()) == 200
    assert seen == [None, "http://p:1"] and scraper.working_http.proxy == "http://p:1"


def test_refused_proxy_ip_moves_to_the_next_proxy() -> None:
    http = HttpSettings(source_proxy="http://a:1, http://b:2", backoff_seconds=0)
    scraper = _Probe(SourceSettings(cron="0 * * * *"), http, "UTC")
    seen: list[str | None] = []

    def client(proxy: str | None) -> httpx.AsyncClient:
        seen.append(proxy)
        return httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(403 if proxy == "http://a:1" else 200)))

    scraper._new_client = client  # type: ignore[method-assign]

    async def run() -> int:
        async with scraper:
            first = (await scraper.request("GET", "https://site.example/")).status_code
            # Pool spent: the next refusal is the site's answer, not retried again and again.
            scraper._client = client("http://a:1")
            with pytest.raises(httpx.HTTPStatusError):
                await scraper.request("GET", "https://site.example/")
            return first

    assert asyncio.run(run()) == 200
    assert seen[:2] == ["http://a:1", "http://b:2"]


CHECK_PAGE = "<!DOCTYPE html><html><head><title>רק רגע, בבקשה…</title></head><body><div class=spinner></div></body></html>"


def test_a_bot_check_on_the_source_proxy_sends_the_run_direct() -> None:
    """5.12.2026: a host answered the source proxy's IPs with "רק רגע, בבקשה…" (HTTP 200) on 20 sources at once."""
    http = HttpSettings(source_proxy="http://a:1, http://b:2", backoff_seconds=0)
    scraper = _Probe(SourceSettings(cron="0 * * * *"), http, "UTC")
    seen: list[str | None] = []

    def client(proxy: str | None) -> httpx.AsyncClient:
        seen.append(proxy)
        body = CHECK_PAGE if proxy and proxy.startswith("http://") else '{"ok": true}'
        return httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=body)))

    scraper._new_client = client  # type: ignore[method-assign]

    async def run() -> tuple[str, str]:
        async with scraper:
            first = (await scraper.request("GET", "https://site.example/api")).text
            second = (await scraper.request("GET", "https://site.example/api")).text  # stays direct
            return first, second

    assert asyncio.run(run()) == ('{"ok": true}', '{"ok": true}')
    # Straight from the first proxy to our own IP: the pool's next proxy meets the same host.
    assert seen == ["http://a:1", "direct"] and scraper.working_http.proxy is None


def test_after_a_bot_check_our_vpn_still_stands_behind_the_direct_route() -> None:
    """tiktik, 5.12.2026: the proxy met a bot check, Railway's IP a Cloudflare 403; only the VPN got the Store API."""
    http = HttpSettings(source_proxy="http://a:1", israel_vpn="http://vpn:8888", backoff_seconds=0)
    scraper = _Probe(SourceSettings(cron="0 * * * *"), http, "UTC")
    seen: list[str | None] = []

    def client(proxy: str | None) -> httpx.AsyncClient:
        seen.append(proxy)

        def answer(request: httpx.Request) -> httpx.Response:
            if proxy == "http://a:1":
                return httpx.Response(200, text=CHECK_PAGE)
            if proxy == "direct":
                return httpx.Response(403)
            return httpx.Response(200, json={"ok": True})

        return httpx.AsyncClient(transport=httpx.MockTransport(answer))

    scraper._new_client = client  # type: ignore[method-assign]

    async def run() -> int:
        async with scraper:
            return (await scraper.request("GET", "https://site.example/wp-json/x")).status_code

    assert asyncio.run(run()) == 200
    assert seen[:2] == ["http://a:1", "direct"] and seen[-1] is not None and "vpn:8888" in seen[-1]


def test_a_bot_check_page_direct_or_a_big_page_is_left_alone() -> None:
    """Direct already, or a real page that happens to hold the words: the answer is the site's."""
    direct = _Probe(SourceSettings(cron="0 * * * *", proxied=False), HttpSettings(source_proxy="http://a:1"), "UTC")
    direct._new_client = lambda proxy: httpx.AsyncClient(  # type: ignore[method-assign]
        transport=httpx.MockTransport(lambda r: httpx.Response(200, text=CHECK_PAGE))
    )
    big = _Probe(SourceSettings(cron="0 * * * *"), HttpSettings(source_proxy="http://a:1"), "UTC")
    page = CHECK_PAGE + "x" * 70_000
    big._new_client = lambda proxy: httpx.AsyncClient(  # type: ignore[method-assign]
        transport=httpx.MockTransport(lambda r: httpx.Response(200, text=page))
    )

    async def run(scraper: _Probe) -> str:
        async with scraper:
            return (await scraper.request("GET", "https://site.example/")).text

    assert asyncio.run(run(direct)) == CHECK_PAGE and direct._proxy is None
    assert asyncio.run(run(big)) == page and big._proxy == "http://a:1"


def test_artwork_in_the_database_moves_to_files_and_is_still_served(tmp_path: Path) -> None:
    settings, db = db_for(tmp_path)
    with db.session() as session:
        upsert_events(session, [event("a", images=["https://img.example/a.jpg", "https://img.example/b.png"])])
        session.execute(
            text("UPDATE event_images SET data = :d, content_type = 'image/jpeg', downloaded_at = CURRENT_TIMESTAMP"),
            {"d": b"\xff\xd8\xffjpeg"},
        )
    settings.media.storage = "filesystem"
    media = MediaStore(settings.media, db)
    assert media.move_to_files(batch=1) == 2  # one per batch: resumes after a restart
    assert media.move_to_files() == 0
    with db.session() as session:
        rows = session.execute(text("SELECT id, data, local_path FROM event_images")).all()
    assert all(data is None and path and media.path_for(path).read_bytes() == b"\xff\xd8\xffjpeg" for _, data, path in rows)
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        served = client.get(f"/images/{rows[0][0]}")
    assert served.status_code == 200 and served.content == b"\xff\xd8\xffjpeg"




def test_one_run_limit_for_every_source() -> None:
    import yaml

    from partylinks.scrapers.base import SourceSettings

    assert "run_timeout_seconds" not in SourceSettings.model_fields  # no source sets its own
    with open("config/settings.yaml", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    assert not [name for name, block in raw["sources"].items() if "run_timeout_seconds" in (block or {})]


def test_a_timeout_is_retried_the_usual_times_not_pool_size_more() -> None:
    http = HttpSettings(source_proxy="http://a:1, http://b:2, http://c:3, http://d:4", max_retries=1, backoff_seconds=0)
    scraper = _Probe(SourceSettings(cron="0 * * * *"), http, "UTC")
    tries: list[str | None] = []

    def client(proxy: str | None) -> httpx.AsyncClient:
        def timeout(request: httpx.Request) -> httpx.Response:
            tries.append(proxy)
            raise httpx.ReadTimeout("slow site", request=request)

        return httpx.AsyncClient(transport=httpx.MockTransport(timeout))

    scraper._new_client = client  # type: ignore[method-assign]

    async def run() -> None:
        async with scraper:
            await scraper.request("GET", "https://slow.example/")

    with pytest.raises(httpx.ReadTimeout):
        asyncio.run(run())
    assert len(tries) == 2  # max_retries + 1, on the same proxy (a read timeout is the site, not the proxy)


def test_israel_proxy_sources_try_israeli_ips_first_then_the_usual_pool() -> None:
    http = HttpSettings(source_proxy="http://pool:1", israel_proxy="http://il1:1, http://il2:2")
    scraper = _Probe(SourceSettings(cron="0 * * * *", israel_proxy=True), http, "UTC")
    assert {scraper.http.proxy, scraper._spare_proxies[0]} == {"http://il1:1", "http://il2:2"}
    assert scraper._spare_proxies[-1] == "http://pool:1"
    plain = _Probe(SourceSettings(cron="0 * * * *"), http, "UTC")
    assert plain.http.proxy == "http://pool:1" and plain._spare_proxies == []


def test_every_proxied_source_falls_back_to_the_vpn_and_a_proxy_500_goes_straight_there() -> None:
    """holon, 2026-11-12: evomi's exits answered 500 (they cannot reach the site); our VPN can."""
    http = HttpSettings(source_proxy="http://u:p@a:1, http://u:p@b:2", israel_vpn="http://vpn:8888")
    scraper = _Probe(SourceSettings(cron="0 * * * *"), http, "UTC")
    vpn = f"http://{scraper.name}@vpn:8888"
    assert scraper.http.proxy == "http://u:p@a:1" and scraper._spare_proxies == ["http://u:p@b:2", vpn]
    direct = _Probe(SourceSettings(cron="0 * * * *", proxied=False), http, "UTC")
    assert direct.http.proxy is None  # a direct source stays direct

    async def run() -> None:
        async with scraper:
            first = scraper._client
            assert first is not None
            scraper._next_proxy(first, httpx.ProxyError("500 Internal Server Error"))
            assert scraper._proxy == vpn and scraper._spare_proxies == ["http://u:p@b:2"]

    asyncio.run(run())
    other = _Probe(SourceSettings(cron="0 * * * *"), http, "UTC")

    async def dead() -> None:
        async with other:
            first = other._client
            assert first is not None
            other._next_proxy(first, httpx.ConnectTimeout("dead proxy"))  # a dead proxy: the next one of the pool
            assert other._proxy == "http://u:p@b:2" and other._spare_proxies == [vpn]

    asyncio.run(dead())


def test_israel_vpn_replaces_every_other_proxy() -> None:
    http = HttpSettings(source_proxy="http://pool:1", israel_proxy="http://il1:1, http://il2:2", israel_vpn="http://vpn:8888")
    scraper = _Probe(SourceSettings(cron="0 * * * *", israel_proxy=True, vpn=True), http, "UTC")
    assert scraper.http.proxy == f"http://{scraper.name}@vpn:8888" and scraper._spare_proxies == []
    no_vpn = _Probe(SourceSettings(cron="0 * * * *", israel_proxy=True), http, "UTC")  # barak: the free proxies
    assert no_vpn.http.proxy in {"http://il1:1", "http://il2:2"}
    plain = _Probe(SourceSettings(cron="0 * * * *"), http, "UTC")
    assert plain.http.proxy == "http://pool:1"


def test_israel_proxy_feed_goes_first_and_is_cached(monkeypatch) -> None:
    from partylinks.scrapers import base

    calls = []
    rows = {"data": [{"ip": "1.2.3.4", "port": "80", "protocols": ["https"]}, {"ip": "5.6.7.8", "port": "1080", "protocols": ["socks5"]}, {"ip": "9.9.9.9", "port": "4145", "protocols": ["socks4"]}]}
    monkeypatch.setattr(base.httpx, "get", lambda url, timeout: calls.append(url) or httpx.Response(200, json=rows, request=httpx.Request("GET", url)))
    base._feed_cache.clear()
    http = HttpSettings(israel_proxy_feed="http://feed", israel_proxy="http://il1:1")
    for _ in range(2):
        scraper = _Probe(SourceSettings(cron="0 * * * *", israel_proxy=True), http, "UTC")
    assert {scraper.http.proxy, *scraper._spare_proxies} == {"http://1.2.3.4:80", "socks5://5.6.7.8:1080", "http://il1:1"}  # socks4 skipped
    assert calls == ["http://feed"]


def test_a_working_israeli_proxy_is_shared_until_it_dies() -> None:
    from partylinks.scrapers import base

    base._israel_good = None
    http = HttpSettings(israel_proxy="http://il1:1, http://il2:2, http://il3:3", backoff_seconds=0)
    dead = {"http://il1:1"}

    def probe() -> _Probe:
        scraper = _Probe(SourceSettings(cron="0 * * * *", israel_proxy=True), http, "UTC")

        def client(proxy: str | None) -> httpx.AsyncClient:
            def answer(request: httpx.Request) -> httpx.Response:
                if proxy in dead:
                    raise httpx.ConnectError("proxy down", request=request)
                return httpx.Response(200)

            return httpx.AsyncClient(transport=httpx.MockTransport(answer))

        scraper._new_client = client  # type: ignore[method-assign]
        return scraper

    async def fetch(scraper: _Probe) -> str | None:
        async with scraper:
            await scraper.request("GET", "https://site.example/")
        return scraper._proxy

    first = asyncio.run(fetch(probe()))
    assert first in {"http://il2:2", "http://il3:3"} and base._israel_good == first
    for _ in range(5):  # every later source starts on it, whatever the shuffle
        assert probe()._proxy == first
    dead.add(first)  # it dies: the next one that works takes over
    second = asyncio.run(fetch(probe()))
    assert second not in dead and base._israel_good == second
    base._israel_good = None


def test_a_dead_israeli_pool_is_found_in_one_parallel_check() -> None:
    from partylinks.scrapers import base

    base._israel_good, base._israel_dead = None, {}
    http = HttpSettings(israel_proxy=", ".join(f"http://il{i}:{i}" for i in range(50)), backoff_seconds=0)

    def probe(live: set[str]) -> _Probe:
        scraper = _Probe(SourceSettings(cron="0 * * * *", israel_proxy=True), http, "UTC")

        def client(proxy: str | None) -> httpx.AsyncClient:
            def answer(request: httpx.Request) -> httpx.Response:
                if proxy not in live:
                    raise httpx.ConnectTimeout("proxy down", request=request)
                return httpx.Response(403)  # refused by the site: the proxy itself works

            return httpx.AsyncClient(transport=httpx.MockTransport(answer))

        scraper._new_client = client  # type: ignore[method-assign]
        return scraper

    async def fetch(scraper: _Probe) -> str | None:
        async with scraper:
            await asyncio.gather(*(scraper.request("GET", "https://site.example/") for _ in range(3)))
        return scraper._proxy

    with pytest.raises(base.SourceBlockedError, match="no Israeli proxy answers"):
        asyncio.run(fetch(probe(set())))
    scraper = probe({"http://il7:7"})  # all 50 just marked dead: the next run still checks every one
    with pytest.raises(httpx.HTTPStatusError):  # 403 on the one live proxy, nothing else left
        asyncio.run(fetch(scraper))
    assert scraper._proxy == "http://il7:7" and base._israel_good is None
    base._israel_good, base._israel_dead = None, {}


def test_a_refusal_on_the_fallback_proxy_blames_the_dead_israeli_pool() -> None:
    """Every Israeli proxy dead, the site refuses the usual pool: the error names the Israeli pool, not a 403."""
    from partylinks.scrapers import base

    base._israel_good, base._israel_dead = None, {}
    http = HttpSettings(source_proxy="http://pool:1", israel_proxy="http://il1:1, http://il2:2", backoff_seconds=0)
    scraper = _Probe(SourceSettings(cron="0 * * * *", israel_proxy=True), http, "UTC")

    def client(proxy: str | None) -> httpx.AsyncClient:
        def answer(request: httpx.Request) -> httpx.Response:
            if proxy != "http://pool:1":
                raise httpx.ConnectTimeout("proxy down", request=request)
            return httpx.Response(403)

        return httpx.AsyncClient(transport=httpx.MockTransport(answer))

    scraper._new_client = client  # type: ignore[method-assign]

    async def run() -> None:
        async with scraper:
            await scraper.request("GET", "https://site.example/")

    with pytest.raises(base.SourceBlockedError, match="no Israeli proxy answers; the site refuses the other proxies"):
        asyncio.run(run())
    base._israel_good, base._israel_dead = None, {}


def test_no_route_to_an_israeli_only_site_is_blocked_not_a_crash() -> None:
    """holon (Nov 2026): every Israeli proxy dead, evomi's exits answer "500" (they cannot reach the site):
    the run is blocked, naming the dead pool. Once the site has answered, a failed page stays the proxy error."""
    from partylinks.scrapers import base

    base._israel_good, base._israel_dead = None, {}
    http = HttpSettings(source_proxy="http://pool:1, http://pool:2", israel_proxy="http://il1:1", max_retries=1, backoff_seconds=0)

    def probe(reach_once: bool) -> _Probe:
        scraper = _Probe(SourceSettings(cron="0 * * * *", israel_proxy=True), http, "UTC")
        answered = [not reach_once]

        def client(proxy: str | None) -> httpx.AsyncClient:
            def answer(request: httpx.Request) -> httpx.Response:
                if proxy == "http://il1:1":
                    raise httpx.ConnectTimeout("proxy down", request=request)
                if not answered[0]:
                    answered[0] = True
                    return httpx.Response(200)
                raise httpx.ProxyError("500 Internal Server Error", request=request)

            return httpx.AsyncClient(transport=httpx.MockTransport(answer))

        scraper._new_client = client  # type: ignore[method-assign]
        return scraper

    async def run(scraper: _Probe, pages: int) -> None:
        async with scraper:
            for _ in range(pages):
                await scraper.request("GET", "https://site.example/")

    with pytest.raises(base.SourceBlockedError, match="no Israeli proxy answers, and the other routes cannot reach the site"):
        asyncio.run(run(probe(reach_once=False), 1))
    with pytest.raises(httpx.ProxyError):  # the first page came back: the second page's failure is that page's
        asyncio.run(run(probe(reach_once=True), 2))
    base._israel_good, base._israel_dead = None, {}


def test_the_israeli_probe_goes_over_https() -> None:
    """A free proxy that intercepts TLS passes a plain-HTTP check, then fails every request with
    CERTIFICATE_VERIFY_FAILED: the probe asks over HTTPS, so it counts as dead there."""
    from partylinks.scrapers import base

    base._israel_good, base._israel_dead = None, {}
    http = HttpSettings(israel_proxy="http://mitm:1, http://il2:2", backoff_seconds=0)
    scraper = _Probe(SourceSettings(cron="0 * * * *", israel_proxy=True), http, "UTC")
    probed: list[str] = []

    def client(proxy: str | None) -> httpx.AsyncClient:
        def answer(request: httpx.Request) -> httpx.Response:
            probed.append(request.url.scheme)
            if proxy == "http://mitm:1" and request.url.scheme == "https":
                raise httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed", request=request)
            return httpx.Response(200)

        return httpx.AsyncClient(transport=httpx.MockTransport(answer))

    scraper._new_client = client  # type: ignore[method-assign]

    async def run() -> None:
        async with scraper:
            await scraper._probe_israeli("http://site.example/")

    asyncio.run(run())
    assert set(probed) == {"https"} and scraper._proxy == "http://il2:2" and scraper._spare_proxies == []
    base._israel_good, base._israel_dead = None, {}


def test_failures_and_log_lines_keep_an_errors_first_line() -> None:
    """httpx puts "For more information check: <MDN link>" on a second line of every status error."""
    import logging

    from partylinks.logs import _OneLineErrors

    request = httpx.Request("GET", "https://x.example/")
    message = "Client error '403 Forbidden'\nFor more information check: https://mdn"
    exc = httpx.HTTPStatusError(message, request=request, response=httpx.Response(403))
    scraper = probe(lambda r: httpx.Response(200))
    scraper.record_failure("item 1", exc)
    assert scraper.failures == ["item 1: HTTPStatusError: Client error '403 Forbidden'"]
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "no artwork for %s: %s", ("e1", exc), None)
    assert _OneLineErrors().filter(record) and record.getMessage() == "no artwork for e1: Client error '403 Forbidden'"


def test_a_shutdown_stops_the_run_instead_of_skipping_every_item() -> None:
    """A deploy closes the thread pools: every item left would fail alike and log one line each."""
    scraper = probe(lambda r: httpx.Response(200))

    async def fetch(item: int) -> int:
        raise RuntimeError("cannot schedule new futures after shutdown")

    async def run() -> list[int]:
        return [x async for x in scraper.stream_isolated(range(100), fetch, label=str)]

    with pytest.raises(RuntimeError, match="after shutdown"):
        asyncio.run(run())
    assert scraper.failures == []
    with pytest.raises(RuntimeError, match="client has been closed"):
        scraper.record_failure("item 1", RuntimeError("Cannot send a request, as the client has been closed."))


def test_an_item_page_the_site_removed_is_not_a_failure() -> None:
    """A 404 / 410 item page (a stale sitemap entry): the run stays a success; other errors still count."""
    scraper = probe(lambda r: httpx.Response(200))
    request = httpx.Request("GET", "https://x.example/e/1")
    for code in (404, 410, 500):
        exc = httpx.HTTPStatusError(f"error {code}", request=request, response=httpx.Response(code))
        scraper.record_failure(f"event {code}", exc)
    assert scraper.failures == ["event 500: HTTPStatusError: error 500"]


def test_many_sources_finishing_together_share_one_rerun_of_a_whole_table_pass() -> None:
    import threading
    import time

    from partylinks.service import Coalesced

    runs: list[int] = []
    gate = threading.Event()

    def slow_pass() -> None:
        runs.append(1)
        gate.wait(2)

    shared = Coalesced(slow_pass)
    first = threading.Thread(target=shared)
    first.start()
    time.sleep(0.05)  # the first pass is running
    others = [threading.Thread(target=shared) for _ in range(20)]
    for t in others:
        t.start()
    time.sleep(0.05)
    gate.set()
    for t in [first, *others]:
        t.join(5)
    assert len(runs) == 2  # the running pass + one re-run for all 20 that asked meanwhile


def test_broken_socks_proxy_and_a_foreign_exit_page_move_to_the_next_proxy() -> None:
    from socksio.exceptions import ProtocolError

    from partylinks.scrapers.issta import IsstaScraper, IsstaSettings

    http = HttpSettings(source_proxy="socks5://bad:1, http://foreign:2, http://good:3", backoff_seconds=0)
    scraper = IsstaScraper(IsstaSettings(cron="0 * * * *", site_url="https://www.issta.co.il", listing_path="/tickets"), http, "UTC")

    def client(proxy: str | None) -> httpx.AsyncClient:
        def answer(request: httpx.Request) -> httpx.Response:
            if proxy == "socks5://bad:1":
                raise ProtocolError("Malformed reply")  # httpx lets socksio's errors through raw
            body = '<div class="deal-item-container"></div>' if proxy == "http://good:3" else "<html>other country</html>"
            return httpx.Response(200, text=body)

        return httpx.AsyncClient(transport=httpx.MockTransport(answer))

    scraper._new_client = client  # type: ignore[method-assign]

    async def run() -> str:
        async with scraper:
            return (await scraper.request("GET", "https://www.issta.co.il/tickets")).text

    assert "deal-item-container" in asyncio.run(run()) and scraper._proxy == "http://good:3"


def test_throttled_proxy_ip_moves_to_the_next_proxy() -> None:
    http = HttpSettings(source_proxy="http://a:1, http://b:2", backoff_seconds=0)
    scraper = _Probe(SourceSettings(cron="0 * * * *"), http, "UTC")
    scraper._new_client = lambda proxy: httpx.AsyncClient(  # type: ignore[method-assign]
        transport=httpx.MockTransport(lambda r: httpx.Response(503 if proxy == "http://a:1" else 200))
    )

    async def run() -> int:
        async with scraper:
            return (await scraper.request("GET", "https://site.example/")).status_code

    assert asyncio.run(run()) == 200 and scraper._proxy == "http://b:2"


def test_chillz_drops_a_past_event_and_keeps_no_list_of_them(monkeypatch) -> None:
    """The never-past-events rule: an event that is over is dropped from its page's date, and no
    file of past URLs is kept (pages are skipped by the sitemap's <lastmod> instead)."""
    from partylinks.scrapers import chillz

    assert not hasattr(chillz, "PAST_FILE")
    scraper = chillz.ChillzScraper.__new__(chillz.ChillzScraper)
    scraper.timezone = "Asia/Jerusalem"
    old = datetime.now(UTC) - timedelta(days=5)
    monkeypatch.setattr(chillz, "parse_page", lambda html, url, tz: ScrapedEvent(
        source="chillz", source_event_id="x", url=url, title="t", start_at=old))

    async def text(url: str) -> str:
        return ""

    scraper.get_text = text  # type: ignore[method-assign]
    assert asyncio.run(scraper._fetch_event("https://chillz.com/en/gone")) is None


def test_tickchak_reads_every_configured_category_and_tags_its_events() -> None:
    from partylinks.config import Settings
    from partylinks.scrapers.tickchak import TickchakScraper, TickchakSettings

    cfg = TickchakSettings.model_validate(Settings().sources["tickchak"])
    paths = TickchakScraper(cfg, HttpSettings(), "UTC").page_paths()
    assert {"parties", "standup", "theater", "concerts", "childrens-shows"} <= set(paths)
    assert "football" not in paths  # matches are not events here
    assert cfg.categories["standup"] == "stand-up" and cfg.categories["parties"] == ""
    # One category, as before, when none are configured.
    assert TickchakScraper(cfg.model_copy(update={"categories": {}, "category_slug": "parties"}), HttpSettings(), "UTC").page_paths() == ["parties"]


def test_the_shared_israeli_proxy_is_used_without_checking_the_list() -> None:
    from partylinks.scrapers import base

    base._israel_good, base._israel_dead = "http://il3:3", {}
    http = HttpSettings(israel_proxy=", ".join(f"http://il{i}:{i}" for i in range(10)), backoff_seconds=0)
    scraper = _Probe(SourceSettings(cron="0 * * * *", israel_proxy=True), http, "UTC")
    asked: list[str | None] = []

    def client(proxy: str | None) -> httpx.AsyncClient:
        def answer(request: httpx.Request) -> httpx.Response:
            asked.append(proxy)
            return httpx.Response(200)

        return httpx.AsyncClient(transport=httpx.MockTransport(answer))

    scraper._new_client = client  # type: ignore[method-assign]

    async def fetch() -> None:
        async with scraper:
            await scraper.request("GET", "https://site.example/")

    asyncio.run(fetch())
    assert asked == ["http://il3:3"]  # straight on the working one, no other proxy asked
    base._israel_good = None


def test_a_site_refusing_our_vpn_is_blocked_at_once_without_a_probe() -> None:
    http = HttpSettings(israel_vpn="http://vpn:8888", israel_proxy="http://il1:1", request_delay_seconds=0, backoff_seconds=0)
    scraper = _Probe(SourceSettings(cron="0 * * * *", israel_proxy=True, vpn=True), http, "UTC")
    calls: list[str] = []
    scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: calls.append(str(r.url)) or httpx.Response(472)))
    with pytest.raises(SourceBlockedError, match=r"refuses our Israeli VPN \(472\)"):
        asyncio.run(scraper.get_text("https://site/x"))
    assert calls == ["https://site/x"]  # one request: no probe, no retries


def test_cloudflares_530_is_the_sites_own_outage_not_a_refusal_of_our_vpn() -> None:
    http = HttpSettings(israel_vpn="http://vpn:8888", request_delay_seconds=0, backoff_seconds=0)
    scraper = _Probe(SourceSettings(cron="0 * * * *", vpn=True), http, "UTC")
    answers = iter([httpx.Response(530), httpx.Response(200, text="ok")])
    scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: next(answers)))
    assert asyncio.run(scraper.get_text("https://site/x")) == "ok"  # retried, never SourceBlockedError


def test_impersonating_transport_asks_again_when_curl_hands_over_103_early_hints() -> None:
    from types import SimpleNamespace

    from curl_cffi import CurlHttpVersion

    from partylinks.scrapers.base import _ImpersonatingTransport

    calls: list[Any] = []

    class FakeSession:
        async def request(self, *args: Any, **kwargs: Any) -> Any:
            calls.append(kwargs.get("http_version"))
            status = 103 if len(calls) == 1 else 200
            return SimpleNamespace(status_code=status, headers=httpx.Headers(), content=b"ok")

    transport = _ImpersonatingTransport.__new__(_ImpersonatingTransport)
    transport._session = FakeSession()  # type: ignore[assignment]
    response = asyncio.run(transport.handle_async_request(httpx.Request("GET", "https://chillz.com/en/x")))
    assert response.status_code == 200 and response.content == b"ok"
    assert calls == [None, CurlHttpVersion.V1_1]


def test_impersonating_transport_leaves_cookies_to_curls_own_jar() -> None:
    """Beit Berl, 2-5.12.2026: httpx's Cookie header (the F5 "TS..." cookies) beside curl_cffi's own jar made the
    firewall cut every request after the first ("curl: (56) Connection closed abruptly")."""
    from types import SimpleNamespace

    from partylinks.scrapers.base import _ImpersonatingTransport

    sent: list[dict[str, str]] = []

    class FakeSession:
        async def request(self, *args: Any, **kwargs: Any) -> Any:
            sent.append(kwargs["headers"])
            return SimpleNamespace(status_code=200, headers=httpx.Headers(), content=b"ok")

    transport = _ImpersonatingTransport.__new__(_ImpersonatingTransport)
    transport._session = FakeSession()  # type: ignore[assignment]
    request = httpx.Request("GET", "https://www.beitberl.ac.il/event/x/", headers={"Cookie": "TS01=a", "Referer": "r"})
    asyncio.run(transport.handle_async_request(request))
    assert [{k.lower() for k in headers} for headers in sent] == [{"referer"}]


def test_cloudflare_unable_to_reach_the_site_is_retried() -> None:
    """tarbut.events, Nov 2026: one 522 (Cloudflare timed out on the site's server) ended a run of 3,600 events."""
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(522) if len(calls) == 1 else httpx.Response(200, json={})

    assert asyncio.run(probe(handler).get_json("https://x.example/api")) == {} and len(calls) == 2


def test_only_scrapers_that_read_linked_urls_get_them_loaded() -> None:
    """Loading ``linked_urls`` reads every other source's upcoming ticket link (180k rows, the whole events table):
    only the scanners that use them ask for it (happytlv timed out on it under a full queue, 5.12.2026)."""
    import inspect

    from partylinks.scrapers import SCRAPERS
    from partylinks.scrapers.base import BaseScraper

    for name, cls in SCRAPERS.items():
        uses = any(
            "linked_urls" in inspect.getsource(inspect.getmodule(k))  # type: ignore[arg-type]
            for k in cls.__mro__
            if isinstance(k, type) and issubclass(k, BaseScraper) and k is not BaseScraper
        )
        # A subclass that opts out in its own body (arenas: its parent tickchak reads them only with linked_pages on).
        if vars(cls).get("reads_linked_urls") is False:
            uses = False
        assert cls.reads_linked_urls == uses, name
