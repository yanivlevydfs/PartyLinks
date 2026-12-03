"""The plan logic the endpoints share: a plan's events still current, the plan as the page sees it, who writes."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from partylinks.accounts.guard import same_origin
from partylinks.accounts.models import UserRow
from partylinks.accounts.sessions import optional_user
from partylinks.db import EventRow
from partylinks.plans.models import PlanEventRow, PlanRow, PlanVoteRow
from partylinks.plans.schemas import DecisionOut, PlanOut, VoteOut


def option_ids(session: Session, plan: PlanRow) -> list[str]:
    extra = session.scalars(
        select(PlanEventRow.event_id).where(PlanEventRow.plan_id == plan.id).order_by(PlanEventRow.position)
    )
    return [plan.event_id, *extra]


def live(session: Session, ids: list[str]) -> dict[str, EventRow]:
    """The events of ``ids`` still current (``retention.is_current``): one over but not purged yet (the
    hourly pass; never, locally) is gone for a plan already, as for its event page."""
    from partylinks.config import get_settings  # local, as db.upcoming_filter: config loads lazily
    from partylinks.retention import current_clause

    cfg = get_settings()
    now = or_(EventRow.start_at.is_(None), current_clause(cfg.retention, cfg.timezone))
    return {r.id: r for r in session.scalars(select(EventRow).where(EventRow.id.in_(ids), now))}


def summaries(session: Session, events: list[EventRow]) -> list[dict[str, Any]]:
    from partylinks.api import EventSummaryOut, _summary_extras  # local: api imports this module

    extras = _summary_extras(session, events)
    return [EventSummaryOut.model_validate(e).model_copy(update=extras[e.id]).model_dump(mode="json") for e in events]


def plan_out(
    session: Session, plan: PlanRow, voter: str | None, max_options: int, user: UserRow | None = None
) -> PlanOut:
    ids = option_ids(session, plan)
    rows = live(session, ids)
    events = [rows[i] for i in ids if i in rows]
    if plan.event_id not in rows:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "plan not found")  # its event is over or gone
    options = summaries(session, events)
    votes = session.scalars(select(PlanVoteRow).where(PlanVoteRow.plan_id == plan.id).order_by(PlanVoteRow.id)).all()
    uid = user.id if user else None
    owner = uid is not None and plan.owner_id == uid
    decided = plan.decided_event_id in rows
    return PlanOut(
        id=plan.id,
        name=plan.name,
        owner=owner,
        in_groups=owner or any(uid is not None and v.user_id == uid for v in votes),
        event=options[0],
        options=options,
        votes=[
            VoteOut(
                id=v.id, name=v.name, answer=v.answer, gender=v.gender,  # type: ignore[arg-type]  (answer: str column, Literal API)
                # By the browser's key only while the answer is anonymous: on a shared browser, someone
                # else's signed-in answer is not "mine" after they sign out.
                mine=(voter is not None and v.voter == voter and v.user_id in (None, uid)) or (uid is not None and v.user_id == uid),
                picks=[p for p in v.picks or [] if p in rows], ride=v.ride, seats=v.seats, note=v.note,  # type: ignore[arg-type]
            )
            for v in votes
        ],
        max_options=max_options,
        decision=DecisionOut(event_id=plan.decided_event_id, meet_time=plan.meet_time, meet_place=plan.meet_place)  # type: ignore[arg-type]
        if decided else None,
    )  # fmt: skip


def signed_in(request: Request) -> UserRow | None:
    """The signed-in user behind a plan write from our own pages; a cross-site post stays anonymous
    (it can never put a group in someone's account)."""
    try:
        same_origin(request)
    except HTTPException:
        return None
    return optional_user(request)


def get_plan(session: Session, plan_id: str) -> PlanRow:
    plan = session.get(PlanRow, plan_id)
    if plan is None or not live(session, [plan.event_id]):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "plan not found")
    return plan


def get_event(session: Session, ref: str) -> EventRow:
    event = session.scalar(select(EventRow).where(or_(EventRow.id == ref, EventRow.slug == ref)))
    if event is None or not live(session, [event.id]):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "event not found")
    return event


def owned(session: Session, plan_id: str, user: UserRow) -> PlanRow:
    """The plan, when ``user`` made it (removing answers and options, the decision); else 403."""
    plan = get_plan(session, plan_id)
    if plan.owner_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only the group's creator does this")
    return plan
