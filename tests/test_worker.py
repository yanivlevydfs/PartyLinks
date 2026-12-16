"""The worker process and its link to the web process (partylinks/worker)."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from partylinks.config import SchedulerSettings
from partylinks.db import Database
from partylinks.worker import supervisor
from partylinks.worker.link import WorkerLink
from partylinks.worker.runner import Worker
from tests.test_storage_api import settings_for


def test_the_worker_publishes_its_state_and_obeys_admin_commands(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    settings.scheduler.heartbeat_seconds = 0.1
    db = Database(os.environ["PARTYLINKS_DATABASE__URL"])
    db.create_schema()
    link = WorkerLink(db, settings.scheduler)

    async def scenario() -> tuple[dict, dict, dict, int]:
        worker = Worker(settings, db)
        worker.scheduler.start()
        beat = asyncio.create_task(worker._beat())
        job = worker.scheduler.get_jobs()[0].id
        paused = await asyncio.to_thread(link.send, "pause_job", {"id": job})
        await asyncio.sleep(0.3)  # the next heartbeat publishes it
        state = await asyncio.to_thread(link.state)
        missing = await asyncio.to_thread(link.send, "resume_job", {"id": "no-such-job"})
        beat.cancel()
        worker.scheduler.shutdown(wait=False)
        worker.service.shutdown()
        return paused, state or {}, missing, len(worker.scheduler.get_jobs())

    paused, state, missing, jobs = asyncio.run(scenario())
    assert paused["next_run_at"] is None  # paused
    assert state["alive"] and state["scheduler"] == "running" and len(state["jobs"]) == jobs
    assert next(j for j in state["jobs"] if j["id"] == paused["id"])["paused"]
    assert "error" in missing


def test_the_web_process_sees_the_workers_writes(tmp_path: Path) -> None:
    """Cached pages go stale when the worker commits data, not on its heartbeat."""
    settings = settings_for(tmp_path)
    settings.scheduler.heartbeat_seconds = 0.05
    db = Database(os.environ["PARTYLINKS_DATABASE__URL"])
    db.create_schema()

    async def scenario() -> tuple[int, int]:
        worker = Worker(settings, db)
        await asyncio.to_thread(worker._publish)
        follow = asyncio.create_task(WorkerLink(db, settings.scheduler).follow_writes())
        await asyncio.sleep(0.2)
        before = Database.changes
        await asyncio.to_thread(worker._publish)  # a heartbeat alone: no data change
        await asyncio.sleep(0.2)
        quiet = Database.changes - before
        Database.changes += 5  # the worker committed data (in production: another process's counter)
        await asyncio.to_thread(worker._publish)
        await asyncio.sleep(0.2)
        follow.cancel()
        worker.service.shutdown()
        return quiet, Database.changes - before

    quiet, moved = asyncio.run(scenario())
    assert quiet == 0 and moved > 5


def test_a_worker_that_exits_is_started_again(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    starts: list[list[str]] = []
    stopped = threading.Event()

    class FakeProcess:
        def __init__(self, args: list[str]) -> None:
            starts.append(args)
            self.pid = len(starts)

        def wait(self, timeout: float | None = None) -> int:
            if len(starts) < 3:
                return 1  # crashed
            stopped.wait(timeout)
            return 0

        def poll(self) -> int | None:
            return 0 if stopped.is_set() else None

        def terminate(self) -> None:
            stopped.set()

        kill = terminate

    monkeypatch.setattr(supervisor.subprocess, "Popen", FakeProcess)
    process = supervisor.WorkerProcess(SchedulerSettings(restart_backoff_max_seconds=0.01))
    process.start()
    deadline = time.monotonic() + 5
    while len(starts) < 3 and time.monotonic() < deadline:
        time.sleep(0.01)
    process.stop()
    assert len(starts) == 3 and starts[0][-1] == "worker" and stopped.is_set()


def test_a_hung_worker_is_stopped_and_started_again(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Stale heartbeat of this process: stopped and restarted. Starting up (no heartbeat of its own yet), a
    fresh heartbeat or an unreadable state never stop it."""
    processes: list[Any] = []
    read = [0]

    class FakeProcess:
        def __init__(self, args: list[str]) -> None:
            self.pid, self.ended = 100 + len(processes), threading.Event()
            processes.append(self)

        def wait(self, timeout: float | None = None) -> int:
            if not self.ended.wait(timeout):
                raise subprocess.TimeoutExpired("worker", timeout or 0)
            return -15

        def poll(self) -> int | None:
            return -15 if self.ended.is_set() else None

        def terminate(self) -> None:
            self.stopped_at_read = read[0]
            self.ended.set()

        kill = terminate

    reads = iter([
        None,  # starting: no state yet
        {"pid": 1, "started_at": datetime.now(UTC), "heartbeat_age_seconds": 999},  # another process's row
        RuntimeError("database down"),
        {"pid": 100, "started_at": datetime.now(UTC) + timedelta(seconds=1), "heartbeat_age_seconds": 30},  # busy, alive
    ])

    def state() -> dict[str, Any] | None:
        read[0] += 1
        value = next(reads, {"pid": 100, "started_at": datetime.now(UTC) + timedelta(seconds=1), "heartbeat_age_seconds": 301})
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(supervisor.subprocess, "Popen", FakeProcess)
    process = supervisor.WorkerProcess(SchedulerSettings(heartbeat_seconds=0.01, restart_backoff_max_seconds=0.01), state)
    process.start()
    deadline = time.monotonic() + 5
    while len(processes) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    process.stop()
    assert len(processes) == 2 and processes[0].stopped_at_read == 5  # only the stale heartbeat stopped it


def test_a_config_version_applies_while_sources_run(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The worker used to refuse a version while any source ran; with 8 slots always busy a Config-tab change
    waited for the next restart (1.12.2026). Now the live service takes it, the running source keeps its claim."""
    from partylinks.worker import runner

    settings = settings_for(tmp_path)
    db = Database(os.environ["PARTYLINKS_DATABASE__URL"])
    db.create_schema()
    newer = settings.model_copy(deep=True)
    newer.retention.assumed_duration_hours = settings.retention.assumed_duration_hours + 1
    newer.scheduler.max_parallel_runs = settings.scheduler.max_parallel_runs + 1
    monkeypatch.setattr(runner.config_overrides, "load", lambda _db: newer)

    async def scenario() -> tuple[dict, bool, bool, bool]:
        worker = Worker(settings, db)
        service, old_scheduler = worker.service, worker.scheduler
        lock = service._locks["goout"]
        lock.acquire()  # goout runs
        try:
            answer = worker._execute("reload", {})
            still_claimed = service.is_running("goout")
        finally:
            lock.release()
        worker.scheduler.shutdown(wait=False)
        same = worker.service is service and service.settings is newer and worker.settings is newer
        rebuilt = worker.scheduler is not old_scheduler
        for task in list(worker._tasks):  # recompute_areas, off the loop
            await task
        service.shutdown()
        return answer, same, rebuilt, still_claimed

    answer, same, rebuilt, still_claimed = asyncio.run(scenario())
    assert answer["applied"] and answer["restart_required"] == ["scheduler.max_parallel_runs"]
    assert same and rebuilt and still_claimed


def test_the_source_run_endpoint_goes_through_the_worker(tmp_path: Path) -> None:
    """POST /sources/{name}/run ran the scan in the web process, outside the run queue (looping it once
    exhausted the web's DB pool); with a worker it is the worker's scan command."""
    from fastapi.testclient import TestClient

    from partylinks.api import create_app

    sent: list[tuple[str, Any]] = []

    class FakeWorker:
        def send(self, command: str, args: Any = None) -> dict:
            sent.append((command, args))
            busy = args["sources"] == ["barby"]
            return {"started": [] if busy else args["sources"], "busy": args["sources"] if busy else []}

    app = create_app(settings_for(tmp_path), start_scheduler=False)
    with TestClient(app) as client:
        app.state.service.start_source = lambda *a, **k: (_ for _ in ()).throw(AssertionError("ran in the web"))
        app.state.worker = FakeWorker()
        try:
            ok = client.post("/sources/goout/run")
            busy = client.post("/sources/barby/run")
        finally:
            app.state.worker = None
    assert ok.status_code == 202 and ok.json() == {"status": "started", "source": "goout"}
    assert busy.status_code == 409
    assert sent == [("scan", {"sources": ["goout"]}), ("scan", {"sources": ["barby"]})]


def test_a_stop_signal_stops_the_worker_before_uvicorn_closes(tmp_path: Path) -> None:
    """A deploy's SIGTERM: the worker was stopped only once uvicorn returned (28 s on open connections) and Railway
    killed the container at 30 s, so every running run died unrecorded (1.12.2026). The first signal stops it now."""
    import signal

    import uvicorn

    from partylinks.cli import _uvicorn_server

    calls: list[int] = []
    server = _uvicorn_server(uvicorn.Config(lambda *a: None, timeout_graceful_shutdown=5), lambda: calls.append(1))
    server.handle_exit(signal.SIGTERM, None)
    server.handle_exit(signal.SIGTERM, None)  # a second signal (force exit) does not stop it twice
    assert calls == [1] and server.should_exit
    assert server.config.timeout_graceful_shutdown == 5


def test_a_stopping_service_waits_for_its_runs_to_record_their_end(tmp_path: Path) -> None:
    """The run threads are daemons: the worker exited before they wrote "interrupted"."""
    db = Database(os.environ["PARTYLINKS_DATABASE__URL"])
    db.create_schema()
    from partylinks.service import ScrapeService

    service = ScrapeService(settings_for(tmp_path), db)
    lock = service._locks["goout"]
    lock.acquire()  # goout runs
    threading.Timer(0.3, lock.release).start()  # and records its end a moment later
    started = time.monotonic()
    assert service.wait_stopped(5) == [] and time.monotonic() - started >= 0.25
    lock.acquire()  # one that never ends in time
    try:
        assert service.wait_stopped(0.3) == ["goout"]
    finally:
        lock.release()
        service.shutdown()


def test_the_scrapers_start_while_the_genres_are_still_re_read(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """A changed genre config re-reads every stored event (~25 min at 343k rows); the scrapers waited for it
    after a deploy (2.12.2026). Now the scheduler starts first and the re-read runs beside it."""
    settings = settings_for(tmp_path)
    settings.scheduler.startup_delay_seconds = 0.1
    db = Database(os.environ["PARTYLINKS_DATABASE__URL"])
    db.create_schema()
    release, began = threading.Event(), threading.Event()

    async def scenario() -> tuple[bool, bool]:
        worker = Worker(settings, db)

        def slow_genres(force: bool = False) -> int:
            began.set()
            release.wait(10)
            return 0

        monkeypatch.setattr(worker.service, "recompute_genres", slow_genres)
        monkeypatch.setattr(worker.service, "geocode", lambda: None)
        await asyncio.wait_for(worker._startup(), 10)  # returns while the genres are still being re-read
        running = worker.scheduler.running
        await asyncio.to_thread(began.wait, 5)
        still_reading = not release.is_set()
        release.set()
        for task in list(worker._tasks):
            await task
        worker.scheduler.shutdown(wait=False)
        worker.service.shutdown()
        return running, still_reading

    running, still_reading = asyncio.run(scenario())
    assert running and still_reading


def test_the_whole_table_passes_leave_the_sites_first_minutes_alone(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """They read every event and picture file beside the pages a deploy left cold (16.12.2026)."""
    settings = settings_for(tmp_path)
    settings.scheduler.startup_delay_seconds = 0.5
    db = Database(os.environ["PARTYLINKS_DATABASE__URL"])
    db.create_schema()
    ran: list[str] = []

    async def scenario() -> list[str]:
        worker = Worker(settings, db)
        monkeypatch.setattr(worker.service, "recompute_genres", lambda: ran.append("genres"))
        monkeypatch.setattr(worker.service.media, "build_missing_variants", lambda: ran.append("copies"))
        monkeypatch.setattr(worker.service, "geocode", lambda: None)
        await worker._startup()
        early = list(ran)
        await asyncio.sleep(1)
        worker.scheduler.shutdown(wait=False)
        worker.service.shutdown()
        return early

    assert asyncio.run(scenario()) == []
    assert sorted(ran) == ["copies", "genres"]


def test_a_run_the_stopping_worker_no_longer_waits_for_is_a_clean_stop(tmp_path: Path) -> None:
    """The site is down while the worker stops: it waits a few seconds, records what is left and ends."""
    from sqlalchemy import select

    from partylinks.db import SHUTDOWN_ERROR, ScrapeRunRow, utcnow

    settings = settings_for(tmp_path)
    settings.scheduler.worker_stop_seconds = 5.5  # half a second's wait
    db = Database(os.environ["PARTYLINKS_DATABASE__URL"])
    db.create_schema()

    async def scenario() -> float:
        worker = Worker(settings, db)
        worker.service.media.build_missing_variants = lambda: None  # type: ignore[method-assign]
        with db.session() as session:
            session.add(ScrapeRunRow(source="goout", trigger="manual", status="running", started_at=utcnow()))
        worker.service._locks["goout"].acquire()  # goout runs and does not stop
        worker._stop.set()
        started = time.monotonic()
        await worker.run()
        return time.monotonic() - started

    took = asyncio.run(scenario())
    with Database(os.environ["PARTYLINKS_DATABASE__URL"]).session() as session:
        run = session.scalars(select(ScrapeRunRow).where(ScrapeRunRow.source == "goout")).one()
        assert (run.status, run.error) == ("interrupted", SHUTDOWN_ERROR) and run.finished_at is not None
    assert took < 5


def test_the_worker_process_ends_without_joining_its_threads() -> None:
    """asyncio.run waits for every thread of a pass still going; the site waited for that at each deploy."""
    code = """
import asyncio, threading, time
from partylinks.worker.runner import _run_and_exit

class Busy:
    async def run(self):
        asyncio.get_running_loop().run_in_executor(None, time.sleep, 60)
        await asyncio.sleep(0.1)

asyncio.run(_run_and_exit(Busy()))
"""
    done = subprocess.run([sys.executable, "-c", code], timeout=40, check=False)
    assert done.returncode == 0
