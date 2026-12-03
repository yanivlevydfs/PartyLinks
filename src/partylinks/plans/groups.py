""" "My groups" (/api/me/groups): the plans a user made or answered signed in; leaving one, or deleting it (its creator)."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response, status
from sqlalchemy import delete, func, or_, select

from partylinks.accounts.guard import SameOrigin, limited
from partylinks.accounts.sessions import UserDep
from partylinks.plans.models import PlanEventRow, PlanRow, PlanVoteRow
from partylinks.plans.schemas import GroupOut
from partylinks.plans.service import live, summaries

NO_STORE = {"Cache-Control": "private, no-store"}
router = APIRouter(tags=["plans"])


@router.get("/api/me/groups", response_model=list[GroupOut], include_in_schema=False)
def my_groups(user: UserDep, request: Request, response: Response) -> list[GroupOut]:
    """The user's groups (made or answered signed in), soonest event first; each goes with its event
    (``cleanup.delete_plans``)."""
    response.headers.update(NO_STORE)
    with request.app.state.db.session(write=False) as session:
        joined = select(PlanVoteRow.plan_id).where(PlanVoteRow.user_id == user.id)
        plans = session.scalars(select(PlanRow).where(or_(PlanRow.owner_id == user.id, PlanRow.id.in_(joined)))).all()
        events = live(session, [p.event_id for p in plans])
        plans = [p for p in plans if p.event_id in events]
        plans.sort(key=lambda p: (events[p.event_id].start_at is None, events[p.event_id].start_at or 0, p.id))
        cards = summaries(session, [events[p.event_id] for p in plans])
        ids = [p.id for p in plans]
        votes = session.scalars(select(PlanVoteRow).where(PlanVoteRow.plan_id.in_(ids))).all()
        extra = dict(session.execute(
            select(PlanEventRow.plan_id, func.count()).where(PlanEventRow.plan_id.in_(ids)).group_by(PlanEventRow.plan_id)
        ).all())  # fmt: skip
        out = []
        for p, card in zip(plans, cards, strict=True):
            vs = [v for v in votes if v.plan_id == p.id]
            own = next((v for v in vs if v.user_id == user.id), None)
            out.append(GroupOut(
                id=p.id, name=p.name, owner=p.owner_id == user.id, event=card, options=1 + extra.get(p.id, 0),
                answer=own.answer if own else None,  # type: ignore[arg-type]
                going=sum(v.answer == "yes" for v in vs), maybe=sum(v.answer == "maybe" for v in vs),
                seats=sum(v.seats or 0 for v in vs if v.ride == "drive"), riders=sum(v.ride == "need" for v in vs),
                men=sum(v.gender == "male" and v.answer != "no" for v in vs),
                women=sum(v.gender == "female" and v.answer != "no" for v in vs),
            ))  # fmt: skip
        return out


@router.delete(
    "/api/me/groups/{plan_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[SameOrigin, limited("me", "me")]
)
def leave(plan_id: str, user: UserDep, request: Request) -> Response:
    """The creator deletes the group, for everyone; a friend leaves it (their answer goes)."""
    with request.app.state.db.session() as session:
        plan = session.get(PlanRow, plan_id)
        if plan is not None and plan.owner_id == user.id:
            session.execute(delete(PlanVoteRow).where(PlanVoteRow.plan_id == plan_id))
            session.execute(delete(PlanEventRow).where(PlanEventRow.plan_id == plan_id))
            session.delete(plan)
        elif plan is not None:
            session.execute(delete(PlanVoteRow).where(PlanVoteRow.plan_id == plan_id, PlanVoteRow.user_id == user.id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
