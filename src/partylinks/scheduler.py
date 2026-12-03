"""One independent cron job per enabled source."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from weakref import WeakKeyDictionary
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from partylinks import indexnow
from partylinks.config import Settings
from partylinks.run_priority import Priority, by_priority
from partylinks.scrapers import configured_sources
from partylinks.service import ScrapeService, SourceBusyError

log = logging.getLogger(__name__)


class _ShutdownIsNotAnError(logging.Filter):
    """A job cancelled because the server stops (a deploy) is logged by APScheduler as "raised an exception:
    CancelledError" with a traceback (mail:welcome, 2026-11-12): one info line instead, for every job."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.exc_info and isinstance(record.exc_info[1], asyncio.CancelledError):
            record.levelno, record.levelname, record.exc_info, record.exc_text = logging.INFO, "INFO", None, None
            record.msg = "Job %r stopped: server shutting down"
        return True


logging.getLogger("apscheduler.executors.default").addFilter(_ShutdownIsNotAnError())


class _StillRunningIsNotAWarning(logging.Filter):
    """A cron time that comes while the source's last run still goes (or waits for a slot: the long resumed runs
    after a deploy, makore / posh / eventbrite 29.11.2026) is skipped by design (max_instances=1, the run reads
    everything anyway); APScheduler logs it as a WARNING. An info line instead, like SourceBusyError."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno == logging.WARNING and "maximum number of running instances reached" in str(record.msg):
            record.levelno, record.levelname = logging.INFO, "INFO"
        return True


logging.getLogger("apscheduler.scheduler").addFilter(_StillRunningIsNotAWarning())

RETENTION_JOB_ID = "retention"


async def _scheduled_run(service: ScrapeService, source: str) -> None:
    try:
        # A paused source (a site down, gagarin 502 2026-11-15) is still tried at each of its scheduled times: a
        # "probe" run that never strikes or emails, and unpauses it once the site answers again.
        paused = await asyncio.to_thread(service.health.paused, source)
        if paused:
            log.info("scheduled %s run while paused: probing whether the site is back", source)
        future = service.start_source(source, trigger="probe" if paused else "schedule")
        # Shielded: rebuilding the scheduler (a config apply, which since 1.12.2026 happens while sources run and
        # wait) cancels this job's task, and that cancel reached the run and dropped every run waiting in the queue.
        # The run stays the queue's: a real shutdown stops it through ScrapeService.shutdown.
        await asyncio.shield(asyncio.wrap_future(future))
    except SourceBusyError:
        log.debug("skipping scheduled %s run: previous run still in progress", source)
    except asyncio.CancelledError:
        log.info("scheduled %s job ended (scheduler rebuilt or stopping); its run is left to the run queue", source)
    except Exception:
        log.exception("scheduled run of %s failed before it could be recorded", source)


async def _scheduled_retention(service: ScrapeService) -> None:
    try:
        await service.purge_expired()
    except SourceBusyError:
        log.info("skipping scheduled retention: already running")
    except Exception:
        log.exception("scheduled retention failed")


async def _scheduled_indexnow(service: ScrapeService) -> None:
    try:
        await asyncio.to_thread(indexnow.submit, service.settings, service.db)
    except Exception:
        log.exception("indexnow submit failed")


def overdue_sources(
    enabled: list[tuple[str, Any]],
    latest: dict[str, tuple[datetime, str]],
    now: datetime,
    resumed: set[str] | frozenset[str] = frozenset(),
) -> list[str]:
    """Enabled sources whose cron fired since their newest run started (or that never ran), with no run
    started since: the scheduled run sat in the run queue and a restart dropped it (no run row, so it is
    not "interrupted"). Oldest first. A source the resume rule restarts (``resumed``) is left to it.

    An interrupted source the resume rule gave up on (too many runs died with the process) is still
    overdue once a cron time passed: not resumed at once, but never left without its scheduled run.
    bonire's runs were cut three times in a row and it lost two cron turns to restarts, 30 h unrun
    (27-29.11.2026).

    klika ran once (an admin run, 2026-11-11) and never again: ~40 sources queued behind long runs lost
    their turn to seven deploys a day."""
    found: list[tuple[datetime, str]] = []
    for name, source in enabled:
        started, status = latest.get(name, (None, ""))
        if status == "interrupted" and name in resumed:
            continue
        trigger = CronTrigger.from_crontab(source.cron, timezone=now.tzinfo)
        due = trigger.get_next_fire_time(None, started) if started else None
        if started is None or (due is not None and due <= now):
            found.append((started or datetime.min.replace(tzinfo=UTC), name))
    return [name for _, name in sorted(found)]


def startup_order(
    overdue: list[str], resume: set[str] | frozenset[str], level_of: Callable[[str], Priority], by_level: bool
) -> list[str]:
    """The startup runs: overdue first, oldest first (a source that never ran leads), then the interrupted ones:
    those are the long runs (makore, posh, eventbrite) that held every slot for an hour while the overdue waited.
    Within that, by run priority (``by_level``, partylinks.run_priority): high first, low last."""
    order = [*overdue, *sorted(resume)]
    return by_priority(order, level_of) if by_level else order


# Each scheduler's startup runs in their order (retime_startup): kept beside it, not on it.
_STARTUP: WeakKeyDictionary[AsyncIOScheduler, list[str]] = WeakKeyDictionary()


def retime_startup(scheduler: AsyncIOScheduler, settings: Settings) -> None:
    """Give the startup runs their slots from now, just before the scheduler starts. The worker starts it
    only after its startup steps (a genre re-read took 19 minutes, 28.11.2026): slots set when it was built
    had passed misfire_grace_seconds by then, and every resumed and overdue run was dropped unrun."""
    first = datetime.now(ZoneInfo(settings.timezone)) + timedelta(seconds=settings.scheduler.startup_delay_seconds)
    stagger = timedelta(seconds=settings.scheduler.startup_stagger_seconds)
    startup = _STARTUP.get(scheduler, [])
    for slot, name in enumerate(startup):
        if scheduler.get_job(name) is not None:
            scheduler.modify_job(name, next_run_time=first + slot * stagger)
    # The other jobs' first runs (artist links, place info, artwork, alerts: "in 5 minutes" when built) had
    # passed too, and APScheduler dropped them ("was missed by 0:13:59", 29.11.2026): place info waited a day.
    now = datetime.now(UTC)
    for job in scheduler.get_jobs():
        nxt = getattr(job, "next_run_time", None)
        if job.id not in startup and nxt is not None and nxt < now:
            scheduler.modify_job(job.id, next_run_time=first)


def build_scheduler(settings: Settings, service: ScrapeService) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone=settings.timezone)
    now = datetime.now(ZoneInfo(settings.timezone))
    enabled = [(n, s) for n, s in configured_sources(settings).items() if s.enabled]
    stagger = timedelta(seconds=settings.scheduler.startup_stagger_seconds)
    # A run a deploy cut short starts again now, not at its next cron (up to half a day later).
    resume = service.db.interrupted_sources(settings.scheduler.resume_max_in_a_row)
    if resume:
        log.warning("resuming %d sources a restart interrupted: %s", len(resume), ", ".join(sorted(resume)))
    overdue = (
        overdue_sources(enabled, service.db.latest_runs(), now, resume) if settings.scheduler.resume_overdue else []
    )
    overdue = [n for n in overdue if n not in resume]
    if overdue:
        log.warning("starting %d sources whose scheduled run never started: %s", len(overdue), ", ".join(overdue))
    order = startup_order(overdue, resume, service.run_level, settings.run_priority.enabled)
    if settings.run_priority.enabled:
        enabled = by_priority(enabled, lambda pair: service.run_level(pair[0]))
    if order:
        log.info("startup runs by priority: %s", ", ".join(f"{n} ({service.run_level(n)})" for n in order))
    slot = {n: i for i, n in enumerate(order)}
    first = now + timedelta(seconds=settings.scheduler.startup_delay_seconds)  # the site's pages build first
    _STARTUP[scheduler] = [n for n, _ in enabled] if settings.scheduler.run_on_startup else order
    for index, (name, source) in enumerate(enabled):
        # Startup runs are spread out so a deploy never fires every source at once.
        # APScheduler treats an explicit next_run_time=None as "paused", so only pass it when set.
        startup = {"next_run_time": first + index * stagger} if settings.scheduler.run_on_startup else {}
        if not startup and name in slot:
            startup = {"next_run_time": first + slot[name] * stagger}
        try:  # one bad trigger skips only that source
            scheduler.add_job(
                _scheduled_run,
                CronTrigger.from_crontab(source.cron, timezone=settings.timezone),
                args=(service, name),
                id=name,
                name=f"scrape:{name}",
                max_instances=1,
                coalesce=True,
                misfire_grace_time=settings.scheduler.misfire_grace_seconds,
                **startup,
            )
        except ValueError as exc:
            log.error("source %s not scheduled: %s", name, exc)
    if settings.retention.enabled:
        scheduler.add_job(
            _scheduled_retention,
            CronTrigger.from_crontab(settings.retention.cron, timezone=settings.timezone),
            args=(service,),
            id=RETENTION_JOB_ID,
            name="retention:purge-expired",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=settings.scheduler.misfire_grace_seconds,
        )
    if settings.site.indexnow.key:
        scheduler.add_job(
            _scheduled_indexnow,
            CronTrigger.from_crontab(settings.site.indexnow.cron, timezone=settings.timezone),
            args=(service,),
            id="indexnow",
            name="indexnow:submit",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=settings.scheduler.misfire_grace_seconds,
        )
    from partylinks.alerts.jobs import schedule as schedule_alerts  # local: alerts imports the api

    schedule_alerts(scheduler, settings, service)  # alert matching (and the email jobs)
    from partylinks.notifications.jobs import schedule as schedule_notifications

    schedule_notifications(scheduler, settings, service)  # reminders, price drops, plan answers (push)
    from partylinks.artwork.jobs import schedule as schedule_artwork

    schedule_artwork(scheduler, settings, service)  # drawn cards for events with no picture
    from partylinks.artist_links.jobs import schedule as schedule_artist_links

    schedule_artist_links(scheduler, settings, service)  # artists' music / social links from MusicBrainz
    from partylinks.placeinfo.jobs import schedule as schedule_place_info

    schedule_place_info(scheduler, settings, service)  # places' Ontopo venues and own websites
    from partylinks.films.jobs import schedule as schedule_films

    schedule_films(scheduler, settings, service)  # every film's release date and kids' flag (new-films rows)
    from partylinks.bot.telegram.jobs import schedule as schedule_bot

    schedule_bot(scheduler, settings, service)  # the Telegram bot's alerts
    return scheduler


def next_run_times(scheduler: AsyncIOScheduler | None) -> dict[str, datetime | None]:
    if scheduler is None:
        return {}
    # A job added before the scheduler starts has no next_run_time attribute yet.
    return {job.id: getattr(job, "next_run_time", None) for job in scheduler.get_jobs()}
