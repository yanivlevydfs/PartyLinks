"""The worker process (``partylinks worker``): the scheduler, every source, retention and the startup
passes, away from the web process. Every ``scheduler.heartbeat_seconds`` it runs the admin's commands
and publishes its state; neither write counts as a data change (they go through the engine, not a
session), so the web's cached pages only go stale when the worker saves real data."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import mmap
import os
import signal
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any

from apscheduler.jobstores.base import JobLookupError
from apscheduler.schedulers.base import STATE_PAUSED, STATE_RUNNING
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert

from partylinks import page_codes, shortlinks
from partylinks.config import Settings
from partylinks.config_store import store as config_overrides
from partylinks.db import SHUTDOWN_ERROR, Database, utcnow
from partylinks.run_priority.live import APPLY_COMMAND, QUEUE_COMMAND, with_levels
from partylinks.scheduler import build_scheduler, retime_startup
from partylinks.scrapers import configured_sources
from partylinks.service import RunResult, ScrapeService, SourceBusyError
from partylinks.worker.models import STATE_ID, WorkerCommandRow, WorkerStateRow

log = logging.getLogger(__name__)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


class Worker:
    def __init__(self, settings: Settings, db: Database) -> None:
        self.settings, self.db = settings, db
        self.started_at = utcnow()
        # The worker owns the runs: a run still "running" from a worker that died is marked interrupted.
        self.service = ScrapeService(settings, db)
        self.service.recompute_areas()
        self.scheduler = build_scheduler(settings, self.service)
        self._stop = asyncio.Event()
        self._tasks: set[asyncio.Future[Any]] = set()
        # The heartbeat's own thread: geocoding, WebP backfill, artwork and alerts fill the loop's default
        # executor (cpu_count + 4 threads) for minutes, and a heartbeat queued behind them looked like a dead worker.
        self._beat_thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="worker-beat")

    # ------------------------------------------------------------------ lifecycle
    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            with contextlib.suppress(NotImplementedError):  # Windows: Ctrl+C still raises KeyboardInterrupt
                loop.add_signal_handler(sig, self._stop.set)
        await asyncio.to_thread(self._publish)
        self._spawn(self._startup())
        self._spawn(self._beat())
        log.info("worker: started (pid %d), %d scheduled jobs", os.getpid(), len(self.scheduler.get_jobs()))
        try:
            await self._stop.wait()
        finally:
            log.info("worker: stopping")
            if self.scheduler.running:
                self.scheduler.shutdown(wait=False)
            for task in self._tasks:
                task.cancel()
            self.service.shutdown()
            # The runs record "interrupted" at their next event; the supervisor kills the worker after
            # worker_stop_seconds. The site is down until this process ends, so a run that does not stop by then is
            # marked here: a clean stop (it starts again after the deploy), not one that died with the process.
            wait = max(0.0, min(20.0, self.settings.scheduler.worker_stop_seconds - 5))
            if left := await self._off_loop(self.service.wait_stopped, wait):
                log.warning("worker: %d sources still running after %.0fs: %s", len(left), wait, ", ".join(sorted(left)))
                with contextlib.suppress(Exception):
                    await self._off_loop(self.db.mark_interrupted_runs, SHUTDOWN_ERROR)
            with contextlib.suppress(Exception):  # the database may be the reason we stop
                await self._off_loop(self._publish, "stopped")
            self._beat_thread.shutdown(wait=False)
            self.db.engine.dispose()

    def _spawn(self, job: Any) -> None:
        task = asyncio.ensure_future(job)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        task.add_done_callback(_log_failure)  # a background step that raised said nothing before

    async def _startup(self) -> None:
        """Before any source writes: artwork still in the database moves to files; then the scrapers start,
        genres are re-read in the background if their config changed, and map coordinates are filled."""
        try:
            await asyncio.to_thread(self.service.media.move_to_files)
        except Exception:  # the scrapers run regardless
            log.exception("worker: startup step move_to_files failed")
        self._spawn(self._passes())
        retime_startup(self.scheduler, self.settings)  # their slots from now: the step above can take minutes
        self.scheduler.start()
        await asyncio.to_thread(self.service.geocode)

    async def _passes(self) -> None:
        """The whole-table passes, once the site had its first minutes (scheduler.startup_delay_seconds): they read every
        event and every picture file beside the pages being built cold after a deploy (16.12.2026)."""
        await asyncio.sleep(self.settings.scheduler.startup_delay_seconds)
        # Beside the scrapers, not before them: a changed genre config re-reads every stored event (~25 min at 343k
        # rows), and the scrapers waited for it after a deploy (2.12.2026). A source saving an event meanwhile may keep
        # its older genres until its next run (ScrapeService.recompute_genres); a restart midway re-reads it all.
        self._spawn(asyncio.to_thread(self.service.recompute_genres))
        # WebP copies older files still lack: in the background.
        self._spawn(asyncio.to_thread(self.service.media.build_missing_variants))
        # Short-link codes for rows stored before events.code (new rows get theirs when stored): a no-op query once done.
        self._spawn(asyncio.to_thread(shortlinks.backfill, self.db))
        # Short /v/ and /a/ codes for the venues and artists with a page (partylinks.page_codes); again every ~15 min.
        self._spawn(asyncio.to_thread(page_codes.fill_all, self.db, self.settings.site.artists_verified_only))

    async def _beat(self) -> None:
        """Run pending commands and publish the state, every heartbeat; a failure never stops the loop."""
        every = self.settings.scheduler.heartbeat_seconds
        beats = 0
        while True:
            try:
                for command in await self._off_loop(self._pending):
                    result = self._execute(command.command, command.args or {})  # on the loop: scheduler calls
                    await self._off_loop(self._finish, command.id, result)
                await self._off_loop(self._publish)
                beats += 1
                if beats % max(1, round(900 / every)) == 0:  # ~15 min: new venues' and artists' short codes
                    self._spawn(asyncio.to_thread(page_codes.fill_all, self.db, self.settings.site.artists_verified_only))
                if beats % 720 == 0:  # about hourly: old answered commands go (worker_commands_keep_hours)
                    await self._off_loop(self._prune)
                    # Running and waiting apart: is_running() counts a source waiting for a slot too, so the line read
                    # "45 sources running" with 8 slots (1.12.2026).
                    queue = self.service.run_queue()
                    log.info("worker: memory %s MB, web %s MB, %d sources running, %d waiting", _rss_mb(os.getpid()),
                             _rss_mb(os.getppid()), sum(queue["running"].values()), len(queue["waiting"]))  # fmt: skip
            except Exception:
                log.exception("worker: heartbeat failed")
            await asyncio.sleep(every)

    async def _off_loop(self, fn: Callable[..., Any], *args: Any) -> Any:
        return await asyncio.get_running_loop().run_in_executor(self._beat_thread, fn, *args)

    # ------------------------------------------------------------------ commands
    def _execute(self, command: str, args: dict[str, Any]) -> dict[str, Any]:
        log.debug("worker: command %s %s", command, args or "")
        try:
            if command == "pause":
                self.scheduler.pause()
                return {"status": "pause"}
            if command == "resume":
                self.scheduler.resume()
                return {"status": "resume"}
            if command in ("pause_job", "resume_job"):
                job = (self.scheduler.pause_job if command == "pause_job" else self.scheduler.resume_job)(args["id"])
                return {"id": args["id"], "next_run_at": _iso(getattr(job, "next_run_time", None))}
            if command == "scan":
                return self._scan(args.get("sources") or [])
            if command == "reload":
                return self._reload()
            if command == APPLY_COMMAND:
                return self._apply_run_priority()
            if command == QUEUE_COMMAND:
                return self.service.run_queue()
        except JobLookupError:
            return {"error": f"no scheduled job {args.get('id')!r}"}
        except Exception as exc:  # reported to the admin, never kills the worker
            log.exception("worker: command %s failed", command)
            return {"error": f"{type(exc).__name__}: {exc}"}
        return {"error": f"unknown command {command!r}"}

    def _scan(self, sources: list[str]) -> dict[str, list[str]]:
        started, busy = [], []
        for name in sources:
            try:
                future = self.service.start_source(name, trigger="admin")
            except SourceBusyError:
                busy.append(name)
                continue
            started.append(name)
            future.add_done_callback(_report(name))
        return {"started": started, "busy": busy}

    def _reload(self) -> dict[str, Any]:
        """Settings re-read from disk and environment; the scheduler rebuilt with them. With no source running
        the service is rebuilt too; with sources running the new settings go into the live service
        (ScrapeService.apply_settings) instead of waiting: they ran all day after a deploy and a version waited
        for the next restart (1.12.2026)."""
        old = self.service
        settings = config_overrides.load(self.db)  # file + the admin's overrides from the database
        running = [n for n in configured_sources(self.settings) if old.is_running(n)]
        restart: list[str] = []
        if running:
            restart = old.apply_settings(settings)
            self._spawn(asyncio.to_thread(old.recompute_areas))  # a whole-table pass: off the loop
            log.info("worker: config applied beside %d running sources%s", len(running),
                     f" (restart needed for {restart})" if restart else "")  # fmt: skip
        else:
            self.service = ScrapeService(settings, self.db)
            self._spawn(asyncio.to_thread(self.service.recompute_areas))  # a whole-table pass: off the loop
        self.settings = settings
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
        self.scheduler = build_scheduler(self.settings, self.service)
        self.scheduler.start()
        if not running:
            old.shutdown()
        return {"applied": True, "restart_required": restart}

    def _apply_run_priority(self) -> dict[str, Any]:
        """The admin's newest run priority levels in force now; the rest of that version waits for a reload."""
        newest = config_overrides.newest_settings(self.db)
        self.settings = with_levels(self.settings, newest)
        self.service.settings = with_levels(self.service.settings, newest)
        return {"applied": True}

    # ------------------------------------------------------------------ the two tables
    def _pending(self) -> list[Any]:
        with self.db.engine.connect() as conn:
            return list(conn.execute(select(WorkerCommandRow).where(WorkerCommandRow.done_at.is_(None)).order_by(WorkerCommandRow.id)))

    def _finish(self, command_id: int, result: dict[str, Any]) -> None:
        with self.db.engine.begin() as conn:
            conn.execute(update(WorkerCommandRow).where(WorkerCommandRow.id == command_id).values(done_at=utcnow(), result=result))

    def _prune(self) -> None:
        keep = timedelta(hours=self.settings.scheduler.worker_commands_keep_hours)
        with self.db.engine.begin() as conn:
            conn.execute(delete(WorkerCommandRow).where(WorkerCommandRow.done_at < utcnow() - keep))

    def _job(self, job: Any) -> dict[str, Any]:
        nxt = getattr(job, "next_run_time", None)  # a job added before the scheduler starts has none yet
        return {"id": job.id, "name": job.name, "next_run_at": _iso(nxt), "paused": self.scheduler.running and nxt is None}

    def _publish(self, status: str | None = None) -> None:
        state = self.scheduler.state
        r = self.service.retention_state
        row = {
            "id": STATE_ID,
            "pid": os.getpid(),
            "started_at": self.started_at,
            "heartbeat_at": utcnow(),
            "scheduler": status or {STATE_RUNNING: "running", STATE_PAUSED: "paused"}.get(state, "starting"),
            "jobs": [self._job(j) for j in self.scheduler.get_jobs()],
            "retention": {
                "last_run_at": _iso(r.last_run_at),
                "last_success_at": _iso(r.last_success_at),
                "last_removed": r.last_removed,
                "last_error": r.last_error,
                "running": self.service.retention_running,
            },
            "changes": Database.changes,
        }
        with self.db.engine.begin() as conn:
            stmt = insert(WorkerStateRow).values(row)  # on the engine: the heartbeat is no data change
            conn.execute(stmt.on_conflict_do_update(index_elements=["id"], set_={k: stmt.excluded[k] for k in row if k != "id"}))


def _rss_mb(pid: int) -> int | None:
    """Resident memory of a process (Linux /proc; None elsewhere)."""
    try:
        with open(f"/proc/{pid}/statm") as f:
            return int(f.read().split()[1]) * mmap.PAGESIZE // 2**20
    except (OSError, ValueError):
        return None


def _log_failure(task: asyncio.Future[Any]) -> None:
    if not task.cancelled() and (exc := task.exception()) is not None:
        log.error("worker: background step failed", exc_info=exc)


def _report(name: str) -> Callable[[Future[RunResult]], None]:
    def done(future: Future[RunResult]) -> None:
        # Cancelled by a shutdown (a deploy): exception() would raise CancelledError and log one traceback
        # per queued run; the run is resumed after the restart.
        if not future.cancelled() and (exc := future.exception()):
            log.error("worker: admin run of %s failed: %s", name, exc)

    return done


def main(settings: Settings) -> int:
    db = Database(settings.database.url, settings.database.echo, settings.database)
    db.create_schema()
    settings = config_overrides.load(db)  # settings.yaml + the admin's overrides from the database
    asyncio.run(_run_and_exit(Worker(settings, db)))
    return 0


async def _run_and_exit(worker: Worker) -> None:
    """Run until the stop signal, then end at once: asyncio.run would first join the threads of the passes still going
    (WebP copies, geocoding: minutes), and the site stays down until this process is gone."""
    await worker.run()
    logging.shutdown()
    os._exit(0)
