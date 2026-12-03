"""⏰ A saved event is near: ``notifications.reminder_hours`` (24, 2) before it starts, one notification each.

Only the nearest offset that came goes: an event saved 3 h before its start gets no "tomorrow", only the 2 h one;
saved 1 h before, nothing (the user just chose it). An event with no known hour (the date only, at midnight) gets
no reminder under 24 h. Each one is marked first (``remind:<hours>`` in notifications_sent): at most once."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from partylinks.db import EventRow, upcoming_filter
from partylinks.notifications.common import Recipient, event_message
from partylinks.notifications.models import NotificationSentRow
from partylinks.push.jobs import Notice
from partylinks.saved.models import SavedEventRow

if TYPE_CHECKING:
    from partylinks.config import Settings

KIND = "reminders"
TEXT = {
    "he": {"tomorrow": "⏰ מחר: {title}", "hour": "⏰ בעוד שעה: {title}", "hours": "⏰ בעוד {n} שעות: {title}"},
    "en": {"tomorrow": "⏰ Tomorrow: {title}", "hour": "⏰ In an hour: {title}", "hours": "⏰ In {n} hours: {title}"},
}  # fmt: skip


def key(hours: float) -> str:
    return f"remind:{hours:g}"


def title(left: timedelta, name: str, lang: str) -> str:
    t, hours = TEXT[lang], left.total_seconds() / 3600
    if hours >= 18:
        return t["tomorrow"].format(title=name)
    return t["hour"].format(title=name) if hours < 1.5 else t["hours"].format(n=round(hours), title=name)


def due(settings: Settings, session: Session, now: datetime, users: dict[str, Recipient]) -> list[Notice]:
    """The reminders whose time came, marked sent in ``session``."""
    from partylinks.saved.routes import cards  # local: saved.routes imports the api module

    offsets = sorted(settings.notifications.reminder_hours)
    if not users or not offsets:
        return []
    rows = session.execute(
        select(SavedEventRow.user_id, SavedEventRow.event_id, SavedEventRow.saved_at, EventRow.start_at, EventRow.time_known)
        .join(EventRow, EventRow.id == SavedEventRow.event_id)
        .where(SavedEventRow.user_id.in_(users), EventRow.start_at > now,
               EventRow.start_at <= now + timedelta(hours=offsets[-1]), upcoming_filter())
    ).all()  # fmt: skip
    if not rows:
        return []
    told = set(
        session.execute(
            select(NotificationSentRow.user_id, NotificationSentRow.kind, NotificationSentRow.ref).where(
                tuple_(NotificationSentRow.user_id, NotificationSentRow.ref).in_([(r[0], r[1]) for r in rows]),
                NotificationSentRow.kind.like("remind:%"),
            )
        ).all()
    )
    notices: list[Notice] = []
    for user_id, event_id, saved_at, start_at, time_known in rows:
        if start_at is None:
            continue  # never: the query asks for a start ahead
        came = [h for h in offsets if start_at - timedelta(hours=h) <= now and (time_known or h >= 24)]
        if not came or (user_id, key(came[0]), event_id) in told:
            continue  # none yet, or the nearest one went already
        session.add_all(
            NotificationSentRow(user_id=user_id, kind=key(h), ref=event_id, at=now)
            for h in came if (user_id, key(h), event_id) not in told
        )  # fmt: skip
        if saved_at > start_at - timedelta(hours=came[0]):
            continue  # saved after this reminder's time: the user knows
        card = next(iter(cards(session, [event_id])), None)
        if card is None:
            continue
        who = users[user_id]
        message = event_message(
            card, title(start_at - now, card["title"], who.lang), "", f"remind-{event_id}", settings, who.lang
        )
        notices.append(Notice(user_id, message, who.targets))
    return notices
