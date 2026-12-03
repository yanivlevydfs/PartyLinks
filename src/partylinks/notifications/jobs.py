"""The notifications job: every ``notifications.interval_minutes``, each kind's due notifications (reminders,
prices, answers, maybes), marked sent first, then sent to the users' browsers; what the push services answer is kept on
the subscriptions (partylinks.push.jobs.settle). Off without push keys, and in a day of mourning's hours."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

import httpx
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import delete

from partylinks.db import utcnow
from partylinks.mourning.core import quiet
from partylinks.notifications import answers, maybes, prices, reminders
from partylinks.notifications.common import recipients
from partylinks.notifications.models import NotificationSentRow
from partylinks.push.jobs import Notice, settle
from partylinks.push.send import Outcome, send

if TYPE_CHECKING:
    from apscheduler.schedulers.asyncio import AsyncIOScheduler

    from partylinks.config import Settings
    from partylinks.db import Database
    from partylinks.service import ScrapeService

log = logging.getLogger(__name__)
JOB_ID = "notifications"
KINDS = (reminders, prices, answers, maybes)


def collect(settings: Settings, db: Database) -> dict[str, list[Notice]]:
    """Every kind's due notifications, marked sent (committed before anything goes: at most once)."""
    now = utcnow()
    out: dict[str, list[Notice]] = {}
    with db.session() as session:
        for kind in KINDS:
            out[kind.KIND] = kind.due(settings, session, now, recipients(session, kind.KIND))
        session.execute(
            delete(NotificationSentRow).where(
                NotificationSentRow.at < now - timedelta(days=settings.notifications.keep_days)
            )
        )
    return out


def run(settings: Settings, db: Database, client: httpx.Client | None = None) -> int:
    """One pass: returns the notifications delivered (one per browser)."""
    cfg = settings.notifications
    if not cfg.enabled or not settings.push.ready or quiet(settings, datetime.now(ZoneInfo(settings.timezone))):
        return 0
    due = collect(settings, db)
    notices = [n for kind in due.values() for n in kind]
    if not notices:
        return 0
    outcomes: dict[int, Outcome] = {}
    own = client is None
    http = client or httpx.Client(follow_redirects=False)
    try:
        for notice in notices:
            for sub_id, target in notice.targets:
                # A browser a notice of this pass already failed on is not tried again in it.
                if outcomes.get(sub_id) in (None, "sent"):
                    outcomes[sub_id] = send(settings.push, target, notice.message, http)
    finally:
        if own:
            http.close()
    with db.session() as session:
        sent, gone, failed = settle(session, outcomes, utcnow())
    log.info(
        "notifications: %d reminders, %d price drops, %d answers, %d maybes; %d browsers sent, %d gone, %d failed",
        len(due[reminders.KIND]),
        len(due[prices.KIND]),
        len(due[answers.KIND]),
        len(due[maybes.KIND]),
        len(sent),
        len(gone),
        len(failed),
    )
    return len(sent)


async def _run(service: ScrapeService) -> None:
    try:
        await asyncio.to_thread(run, service.settings, service.db)
    except Exception:
        log.exception("notifications failed")


def schedule(scheduler: AsyncIOScheduler, settings: Settings, service: ScrapeService) -> None:
    """Called by ``scheduler.build_scheduler``; nothing when accounts or notifications are off."""
    if not settings.accounts.enabled or not settings.notifications.enabled:
        return
    scheduler.add_job(
        _run, IntervalTrigger(minutes=settings.notifications.interval_minutes, timezone=settings.timezone),
        args=(service,), id=JOB_ID, name="notifications:send",
        next_run_time=datetime.now(UTC) + timedelta(minutes=2), max_instances=1, coalesce=True,
        misfire_grace_time=settings.scheduler.misfire_grace_seconds,
    )  # fmt: skip
