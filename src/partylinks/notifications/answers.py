"""👥 Friends answered a "who's coming?" plan (partylinks.plans) the user made signed in: one notification per plan
and pass, with who answered what. The user's own answer is not news, nor a ride or the same answer sent again
(``answered_at``), nor a plan whose event is over. A plan the job meets for the first time
counts answers of the last ``notifications.answers_lookback_minutes`` only (no flood of old answers on the first
pass). Marked first (``answers`` in notifications_sent, ``at`` the answers up to when): at most once."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from partylinks.db import EventRow, upcoming_filter
from partylinks.notifications.common import Recipient
from partylinks.notifications.models import NotificationSentRow
from partylinks.plans.models import PlanRow, PlanVoteRow
from partylinks.push.jobs import Notice

if TYPE_CHECKING:
    from partylinks.config import Settings

KIND = "answers"
SENT = "answers"
SHOWN = 4  # names in the text; the rest as "and N more"
MARK = {"yes": "✓", "maybe": "🤔", "no": "✗"}
TEXT = {
    "he": {"one": "👥 תשובה חדשה: {plan}", "many": "👥 {n} תשובות חדשות: {plan}", "more": "ועוד {n}"},
    "en": {"one": "👥 A new answer: {plan}", "many": "👥 {n} new answers: {plan}", "more": "and {n} more"},
}


def due(settings: Settings, session: Session, now: datetime, users: dict[str, Recipient]) -> list[Notice]:
    """The plans with answers since the last notice, marked in ``session``."""
    if not users:
        return []
    plans = {
        p.id: p
        for p in session.scalars(
            select(PlanRow)
            .join(EventRow, EventRow.id == PlanRow.event_id)
            .where(PlanRow.owner_id.in_(users), upcoming_filter())  # an event over: no news about it
        )
    }
    if not plans:
        return []
    marks = {
        r.ref: r
        for r in session.scalars(
            select(NotificationSentRow).where(NotificationSentRow.kind == SENT, NotificationSentRow.ref.in_(plans))
        )
    }
    first = now - timedelta(minutes=settings.notifications.answers_lookback_minutes)
    # When the answer itself came (a ride, or the same answer sent again on signing in, is no news); older rows: at.
    answered = func.coalesce(PlanVoteRow.answered_at, PlanVoteRow.at)
    votes = session.scalars(
        select(PlanVoteRow)
        .join(PlanRow, PlanRow.id == PlanVoteRow.plan_id)
        .where(PlanVoteRow.plan_id.in_(plans), answered > min([first, *(m.at for m in marks.values())]),
               or_(PlanVoteRow.user_id.is_(None), PlanVoteRow.user_id != PlanRow.owner_id))
        .order_by(answered)
    ).all()  # fmt: skip
    news: dict[str, list[PlanVoteRow]] = {}
    for vote in votes:
        since = marks[vote.plan_id].at if vote.plan_id in marks else first
        if (vote.answered_at or vote.at) > since:
            news.setdefault(vote.plan_id, []).append(vote)
    if not news:
        return []
    titles = dict(
        session.execute(
            select(EventRow.id, EventRow.title).where(EventRow.id.in_({plans[p].event_id for p in news}))
        ).all()
    )
    base = settings.site.base_url.rstrip("/")
    notices: list[Notice] = []
    for plan_id, fresh in news.items():
        plan = plans[plan_id]
        owner = plan.owner_id
        if owner is None or owner not in users:
            continue
        if plan_id in marks:
            marks[plan_id].at = now
        else:
            session.add(NotificationSentRow(user_id=owner, kind=SENT, ref=plan_id, at=now))
        who, t = users[owner], TEXT[users[owner].lang]
        name = plan.name or titles.get(plan.event_id) or ""
        shown = [f"{v.name} {MARK.get(v.answer, '')}".strip() for v in fresh[-SHOWN:]]
        rest = len(fresh) - len(shown)
        body = " · ".join(shown) + (f" · {t['more'].format(n=rest)}" if rest else "")
        head = t["one"].format(plan=name) if len(fresh) == 1 else t["many"].format(n=len(fresh), plan=name)
        message = {"title": head, "body": body, "url": f"{base}/plan/{plan_id}", "tag": f"plan-{plan_id}",
                   "icon": f"{base}/icon-192.png"}  # fmt: skip
        notices.append(Notice(owner, message, who.targets))
    return notices
