"""🤔 A friend answered "maybe" to a "who's coming?" plan (signed in) and the event is tomorrow: one nudge, a day
before it starts, to answer for real. The event is the plan's decision when it has one ("we're going to X"), else
its own. An answer "maybe" given less than a day before is not nudged (just given). Marked first (``maybe`` in
notifications_sent, the plan): at most once."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from partylinks.db import EventRow, upcoming_filter
from partylinks.notifications.common import Recipient, event_message
from partylinks.notifications.models import NotificationSentRow
from partylinks.plans.models import PlanRow, PlanVoteRow
from partylinks.push.jobs import Notice

if TYPE_CHECKING:
    from partylinks.config import Settings

KIND = "maybes"
SENT = "maybe"
AHEAD = timedelta(hours=24)
TEXT = {
    "he": {"title": "🤔 {title} מחר. באים?", "lead": 'ענית "אולי"'},
    "en": {"title": "🤔 {title} is tomorrow. Coming?", "lead": 'You said "maybe"'},
}


def due(settings: Settings, session: Session, now: datetime, users: dict[str, Recipient]) -> list[Notice]:
    """The "maybe"s whose event is a day away, marked in ``session``."""
    from partylinks.saved.routes import cards  # local: saved.routes imports the api module

    if not users:
        return []
    event_id = func.coalesce(PlanRow.decided_event_id, PlanRow.event_id)
    rows = session.execute(
        select(PlanVoteRow.user_id, PlanRow.id, EventRow.id, EventRow.start_at, func.coalesce(PlanVoteRow.answered_at, PlanVoteRow.at))
        .join(PlanRow, PlanRow.id == PlanVoteRow.plan_id)
        .join(EventRow, EventRow.id == event_id)
        .where(PlanVoteRow.user_id.in_(users), PlanVoteRow.answer == "maybe", EventRow.start_at > now,
               EventRow.start_at <= now + AHEAD, upcoming_filter())
    ).all()  # fmt: skip
    if not rows:
        return []
    sent = select(NotificationSentRow.user_id, NotificationSentRow.ref).where(
        NotificationSentRow.kind == SENT, NotificationSentRow.ref.in_({r[1] for r in rows})
    )
    told: set[tuple[str, str]] = {(user, plan) for user, plan in session.execute(sent).all()}
    base = settings.site.base_url.rstrip("/")
    notices: list[Notice] = []
    for user_id, plan_id, event, start_at, answered in rows:
        if user_id is None or start_at is None or (user_id, plan_id) in told:
            continue
        session.add(NotificationSentRow(user_id=user_id, kind=SENT, ref=plan_id, at=now))
        told.add((user_id, plan_id))
        if answered > start_at - AHEAD:
            continue  # "maybe" given within the last day: the friend just said it
        card = next(iter(cards(session, [event])), None)
        if card is None:
            continue
        who, t = users[user_id], TEXT[users[user_id].lang]
        message = event_message(
            card, t["title"].format(title=card["title"]), t["lead"], f"maybe-{plan_id}", settings, who.lang
        )
        notices.append(Notice(user_id, message | {"url": f"{base}/plan/{plan_id}"}, who.targets))
    return notices
