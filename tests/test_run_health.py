"""Run manager: a bad run is retried, a source still bad after the retries is paused, a healthy run unpauses it."""

from __future__ import annotations

import os
import threading

from partylinks.config import Settings
from partylinks.db import Database, ScrapeRunRow
from partylinks.runs import health
from partylinks.runs.health import RunHealth
from partylinks.service import RunResult


def _health(monkeypatch, retries: list) -> RunHealth:
    db = Database(os.environ["PARTYLINKS_DATABASE__URL"])
    db.create_schema()
    settings = Settings()
    settings.scheduler.retry_after_minutes = [15, 60, 180]
    timers: list = []

    class Timer:  # records the delay instead of waiting
        def __init__(self, seconds, fn, args) -> None:
            timers.append(seconds)
            self.daemon = False

        def start(self) -> None:
            retries.append(timers[-1] / 60)

    monkeypatch.setattr(health.threading, "Timer", Timer)
    monkeypatch.setattr(RunHealth, "_email", lambda self, *a: retries.append("email"))
    return RunHealth(settings, db, lambda source, trigger: None, threading.Event())


def _run(db: Database, found: int, status: str = "success", failed: int = 0) -> RunResult:
    with db.session() as session:
        row = ScrapeRunRow(source="goout", trigger="schedule", status=status, events_found=found)
        session.add(row)
        session.flush()
        return RunResult(row.id, "goout", status, found, found, failed, None if status == "success" else "boom")


def test_bad_runs_retry_then_pause_and_a_healthy_run_unpauses(monkeypatch) -> None:
    retries: list = []
    h = _health(monkeypatch, retries)
    for _ in range(5):
        h.after_run(_run(h.db, 100), "schedule")  # usual: 100 events
    assert retries == [] and h.problem(_run(h.db, 50)) is None
    assert "usually 100" in (h.problem(_run(h.db, 20)) or "")  # under 30% of usual
    assert h.problem(_run(h.db, 0)) == "no events found"
    assert "20 of 100 items failed" in (h.problem(_run(h.db, 80, "partial", failed=20)) or "")  # schema drift
    assert h.problem(_run(h.db, 95, "partial", failed=5)) is None  # 5%: a few odd items
    assert "items failed" not in (h.problem(_run(h.db, 30, "partial", failed=4)) or "")  # under failure_min
    for _ in range(3):
        h.after_run(_run(h.db, 0, "failed"), "retry")
    assert retries == [15, 60, 180] and not h.paused("goout")
    h.after_run(_run(h.db, 0, "blocked"), "retry")
    assert retries[-1] == "email" and h.paused("goout")
    h.after_run(_run(h.db, 0, "failed"), "admin")  # an admin's failed run: no strike, no email
    assert retries.count("email") == 1 and h.paused("goout")
    h.after_run(_run(h.db, 0, "failed"), "probe")  # a paused source's scheduled try: site still down, nothing new
    assert retries.count("email") == 1 and h.paused("goout")
    h.after_run(_run(h.db, 90), "probe")  # the site is back: unpaused with no admin
    assert not h.paused("goout")


def test_a_source_that_may_be_empty_is_healthy_with_no_events(monkeypatch) -> None:
    retries: list = []
    h = _health(monkeypatch, retries)
    for _ in range(5):
        h.after_run(_run(h.db, 100), "schedule")  # usual: 100 events (a festival on)
    h.settings.sources["goout"] = {"may_be_empty": True}
    assert h.problem(_run(h.db, 0)) is None  # the festival is over: not "only 0, usually 100"
    assert "usually 100" in (h.problem(_run(h.db, 20)) or "")  # still some on but a drop: checked as before
    for _ in range(4):
        h.after_run(_run(h.db, 0), "retry")
    assert retries == [] and not h.paused("goout")


def test_runs_wait_for_a_free_slot(monkeypatch) -> None:
    from partylinks.service import ScrapeService

    settings = Settings()
    settings.scheduler.max_parallel_runs = 2
    db = Database(os.environ["PARTYLINKS_DATABASE__URL"])
    db.create_schema()
    service = ScrapeService(settings, db)
    try:
        assert service._runs.slots == 2
    finally:
        service.shutdown()


def test_a_run_a_restart_cut_short_starts_again_at_startup() -> None:
    db = Database(os.environ["PARTYLINKS_DATABASE__URL"])
    db.create_schema()
    runs = {"goout": ["success", "interrupted"], "zygo": ["interrupted", "success"],
            "posh": ["interrupted", "interrupted", "interrupted"], "ogo": ["interrupted", "interrupted"]}  # fmt: skip
    with db.session() as session:
        for source, statuses in runs.items():
            session.add_all(ScrapeRunRow(source=source, trigger="schedule", status=s) for s in statuses)
    # zygo finished after it was cut; posh was cut 3 times in a row (it may be what kills the process).
    assert db.interrupted_sources(3) == {"goout", "ogo"}


def test_a_run_deploys_keep_cutting_is_still_resumed() -> None:
    db = Database(os.environ["PARTYLINKS_DATABASE__URL"])
    db.create_schema()
    shutdown, died = "service shutting down", "process stopped before the run finished"
    runs = {"makore": [shutdown] * 5, "shotgun": [died, died, died], "eventer": [died, shutdown, shutdown, died, died]}
    with db.session() as session:
        for source, errors in runs.items():
            session.add_all(
                ScrapeRunRow(source=source, trigger="schedule", status="interrupted", error=e) for e in errors
            )
    # makore was only ever cut by deploys (ogo, Nov 2026: 13 in a row); shotgun died with the process 3
    # times. eventer's last 3 runs hold 2 deaths, under the limit.
    assert {"makore", "eventer"} <= db.interrupted_sources(3)
    assert "shotgun" not in db.interrupted_sources(3)


def test_a_source_deploys_kill_19_times_in_a_row_is_still_resumed() -> None:
    # Most deploys kill the process before its clean stop: bonire stopped resuming after 2-3 (29.11.2026).
    from partylinks.config import SchedulerSettings

    limit = SchedulerSettings().resume_max_in_a_row
    assert limit == 20
    db = Database(os.environ["PARTYLINKS_DATABASE__URL"])
    db.create_schema()
    died = "process stopped before the run finished"
    runs = {"bonire": limit - 1, "hangar11": limit}
    with db.session() as session:
        for source, n in runs.items():
            session.add_all(
                ScrapeRunRow(source=source, trigger="schedule", status="interrupted", error=died) for _ in range(n)
            )
    resumed = db.interrupted_sources(limit)
    assert "bonire" in resumed
    assert "hangar11" not in resumed


def test_a_scheduled_run_a_restart_dropped_from_the_queue_starts_at_startup() -> None:
    from datetime import datetime, timedelta
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo

    from partylinks.scheduler import overdue_sources

    tz = ZoneInfo("Asia/Jerusalem")
    now = datetime(2026, 11, 13, 14, 0, tzinfo=tz)
    cron = SimpleNamespace(cron="53 11,23 * * *")
    enabled = [(n, cron) for n in ("klika", "fresh", "cut", "never", "older")]
    latest = {
        "klika": (datetime(2026, 11, 11, 9, 41, tzinfo=tz), "success"),  # missed four crons
        "fresh": (now - timedelta(minutes=30), "success"),  # ran after the 11:53 cron
        "cut": (now - timedelta(days=2), "interrupted"),  # the resume rule's
        "older": (datetime(2026, 11, 10, 1, 0, tzinfo=tz), "success"),
    }
    assert overdue_sources(enabled, latest, now, {"cut"}) == ["never", "older", "klika"]
    # The resume rule gave up on "cut" (its runs kept dying with the process): its missed crons still run.
    assert overdue_sources(enabled, latest, now, set()) == ["never", "older", "klika", "cut"]
    db = Database(os.environ["PARTYLINKS_DATABASE__URL"])
    db.create_schema()
    with db.session() as session:
        session.add_all(ScrapeRunRow(source="lr", trigger="schedule", status=s) for s in ("failed", "success"))
    assert db.latest_runs()["lr"][1] == "success"


def test_a_paused_source_emails_nobody_unless_asked(monkeypatch) -> None:
    from partylinks.mail import send as mailer

    h = RunHealth(Settings(), Database(os.environ["PARTYLINKS_DATABASE__URL"]), lambda *a: None, threading.Event())
    h.settings.accounts.admin_emails = ["owner@example.com"]
    sent: list = []
    monkeypatch.setattr(mailer, "ready", lambda settings: True)
    monkeypatch.setattr(mailer, "send", lambda settings, messages, key: sent.extend(messages))
    h._email("zappa", 4, "failed: timed out", 1)
    assert sent == []
    h.settings.scheduler.email_on_pause = True
    h._email("zappa", 4, "failed: timed out", 1)
    assert [m.to for m in sent] == ["owner@example.com"]


def test_a_run_after_an_interrupted_one_knows_since_when() -> None:
    from datetime import UTC, datetime, timedelta

    db = Database(os.environ["PARTYLINKS_DATABASE__URL"])
    db.create_schema()
    now = datetime.now(UTC)
    runs = {
        "tiktik": ["success", "interrupted", "interrupted"],
        "barby": ["interrupted", "success"],
        "shotgun": ["success", "blocked", "blocked"],  # the site's 429: the next run goes on too
        "zappa": ["interrupted", "failed"],
    }
    with db.session() as session:
        for source, statuses in runs.items():
            session.add_all(
                ScrapeRunRow(source=source, trigger="schedule", status=s, started_at=now - timedelta(hours=3 - i))
                for i, s in enumerate(statuses)
            )
    since = db.resumed_since("tiktik", 12)
    assert since is not None and abs(since - (now - timedelta(hours=2))) < timedelta(seconds=1)  # the streak's start
    assert db.resumed_since("tiktik", 1) is not None and db.resumed_since("tiktik", 0) is None  # capped / off
    assert db.resumed_since("barby", 12) is None  # its last run finished
    assert db.resumed_since("shotgun", 12) is not None
    assert db.resumed_since("zappa", 12) is None  # a failed run is no reason to skip pages


def test_startup_runs_get_their_slots_when_the_scheduler_starts() -> None:
    """The worker starts its scheduler after its startup steps (a genre re-read took 19 minutes): slots set
    when it was built had passed misfire_grace_seconds, and every resumed / overdue run was dropped."""
    from datetime import UTC, datetime, timedelta

    from apscheduler.schedulers.asyncio import AsyncIOScheduler

    from partylinks.config import Settings
    from partylinks.scheduler import _STARTUP, retime_startup

    settings = Settings()
    scheduler = AsyncIOScheduler(timezone=settings.timezone)
    stale = datetime.now(UTC) - timedelta(minutes=30)  # built half an hour ago
    for name in ("never_ran", "long_resumed", "place-info"):
        scheduler.add_job(lambda: None, "interval", hours=12, id=name, next_run_time=stale)
    later = datetime.now(UTC) + timedelta(hours=3)
    scheduler.add_job(lambda: None, "interval", hours=12, id="retention", next_run_time=later)
    _STARTUP[scheduler] = ["never_ran", "long_resumed"]
    retime_startup(scheduler, settings)
    first, second = (scheduler.get_job(n).next_run_time for n in ("never_ran", "long_resumed"))
    assert first > datetime.now(UTC) and second > first  # from now, in their order
    # Another job's first run that passed during the startup steps is not dropped (29.11.2026) ...
    assert scheduler.get_job("place-info").next_run_time == first
    assert scheduler.get_job("retention").next_run_time == later  # ... and one still ahead keeps its time


def test_a_runs_empty_sites_are_logged_not_a_bad_run(monkeypatch, caplog) -> None:
    h = _health(monkeypatch, [])
    empty = h.warn_empty_sites("munievents")  # the test database has no munievents events
    assert "www.beithaam.co.il" in empty
    # Sold through a box office we read (sold_by): Yavne's halls, Ness Ziona's tarbut-nz (eb93a60).
    assert "www.yavne.muni.il" not in empty and "www.nzc.org.il" not in empty
    assert "sites with no upcoming events" in caplog.text
    assert h.warn_empty_sites("goout") == []  # one site: nothing to list


def test_a_cron_time_skipped_while_the_source_still_runs_is_info_not_a_warning() -> None:
    """After a deploy the long resumed runs (makore, posh, eventbrite) wait for a slot past their cron time;
    APScheduler's "skipped: maximum number of running instances reached" is by design (29.11.2026)."""
    import logging

    import partylinks.scheduler  # noqa: F401  (installs the filter)

    seen: list[logging.LogRecord] = []

    class Keep(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            seen.append(record)

    logger, handler = logging.getLogger("apscheduler.scheduler"), Keep()
    logger.addHandler(handler)
    try:
        logger.warning('Execution of job "%s" skipped: maximum number of running instances reached (%d)', "x", 1)
        logger.warning("some other warning")
    finally:
        logger.removeHandler(handler)
    assert [r.levelname for r in seen] == ["INFO", "WARNING"]
