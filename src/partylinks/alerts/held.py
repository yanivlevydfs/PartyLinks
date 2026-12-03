"""Matches over a user's daily cap wait here instead of being dropped (``alert_held``).

The matcher (partylinks.alerts.matcher) gives a user at most ``accounts.max_hits_per_day`` new bell notifications in
any 24 hours. What did not fit used to be lost: a user at the cap on 1.12.2026 never heard of 5 matching events. Now
each pass puts the waiting matches beside the new ones, the soonest events take the room the 24 hours have freed, and
the rest wait for a later pass. The bell says how many wait and when room opens (``status``).
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from partylinks.accounts.models import UserRow
from partylinks.alerts.models import AlertHeldRow, AlertHitRow, AlertRow
from partylinks.config import Settings
from partylinks.db import EventRow, upcoming_filter

log = logging.getLogger(__name__)

DAY = timedelta(days=1)  # the window max_hits_per_day counts in

# user -> event -> the alerts it matched
Pool = dict[str, dict[str, list[int]]]


def _live_event() -> Any:
    return AlertHeldRow.event_id.in_(select(EventRow.id).where(upcoming_filter()))


def prune(session: Session) -> int:
    """Drop waiting matches that can no longer be sent: the event is over, the alert switched off or its user blocked."""
    gone = (
        ~_live_event()
        | AlertHeldRow.alert_id.in_(select(AlertRow.id).where(AlertRow.active.is_(False)))
        | AlertHeldRow.user_id.in_(select(UserRow.id).where(UserRow.blocked_at.is_not(None)))
    )
    removed = session.execute(delete(AlertHeldRow).where(gone)).rowcount or 0  # type: ignore[attr-defined]
    if removed:
        log.info("alerts held: dropped %d waiting matches (event over, alert off or user blocked)", removed)
    return removed


def waiting(session: Session) -> Pool:
    """Every waiting match, by user and event."""
    pool: Pool = defaultdict(lambda: defaultdict(list))
    for alert_id, event_id, user_id in session.execute(
        select(AlertHeldRow.alert_id, AlertHeldRow.event_id, AlertHeldRow.user_id)
    ):
        pool[user_id][event_id].append(alert_id)
    log.debug("alerts held: %d users have matches waiting", len(pool))
    return pool


def replace(session: Session, users: list[str], rows: list[tuple[int, str, str]], stamp: datetime, keep: int) -> int:
    """The waiting matches of ``users`` become ``rows`` (alert, event, user), at most ``keep`` events per user in the
    given order (the soonest first). Returns the rows held."""
    if users:
        session.execute(delete(AlertHeldRow).where(AlertHeldRow.user_id.in_(users)))
    kept: dict[str, list[str]] = defaultdict(list)
    out = []
    for alert_id, event_id, user_id in rows:
        events = kept[user_id]
        if event_id not in events:
            if len(events) >= keep:
                continue
            events.append(event_id)
        out.append(AlertHeldRow(alert_id=alert_id, event_id=event_id, user_id=user_id, held_at=stamp))
    session.add_all(out)
    over = {u for u, ev in kept.items() if len(ev) >= keep}
    if over:
        log.warning("alerts held: %d users at the %d waiting matches cap (the soonest kept)", len(over), keep)
    return len(out)


def status(session: Session, settings: Settings, user_id: str, now: datetime) -> dict[str, Any]:
    """For the bell: how many events wait, and when the 24 hours next free room (None: room now or nothing waits)."""
    count = session.scalar(
        select(func.count(AlertHeldRow.event_id.distinct())).where(AlertHeldRow.user_id == user_id, _live_event())
    ) or 0  # fmt: skip
    if not count:
        return {"count": 0, "until": None, "per_day": settings.accounts.max_hits_per_day}
    recent = session.execute(
        select(func.count(AlertHitRow.event_id.distinct()), func.min(AlertHitRow.matched_at))
        .where(AlertHitRow.user_id == user_id, AlertHitRow.matched_at >= now - DAY)
    ).one()  # fmt: skip
    full = bool(settings.accounts.max_hits_per_day) and recent[0] >= settings.accounts.max_hits_per_day  # 0: no cap
    return {"count": count, "until": recent[1] + DAY if full and recent[1] else None,
            "per_day": settings.accounts.max_hits_per_day}  # fmt: skip
