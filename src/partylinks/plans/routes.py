"""The plan endpoints: make a plan, read it, rename it, add or remove an event, answer, remove an answer, decide
(see ``partylinks.plans``). "My groups" is ``groups``, the clean-up hooks ``cleanup``, the link preview ``preview``."""

from __future__ import annotations

import secrets
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request, Response, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from partylinks.accounts.guard import SameOrigin, limited
from partylinks.accounts.models import UserRow
from partylinks.accounts.sessions import OptionalUserDep, UserDep
from partylinks.db import utcnow
from partylinks.parsing import tidy_text
from partylinks.plans.groups import router as groups_router
from partylinks.plans.models import PlanEventRow, PlanRow, PlanVoteRow
from partylinks.plans.schemas import DecisionIn, NameIn, OptionIn, PlanIn, PlanOut, VoteIn
from partylinks.plans.service import get_event, get_plan, option_ids, owned, plan_out, signed_in

NO_STORE = {"Cache-Control": "private, no-store"}
WRITE = [SameOrigin, limited("me", "me")]

router = APIRouter(tags=["plans"])
router.include_router(groups_router)


def _one_line(text: str | None) -> str | None:
    return tidy_text((text or "").replace("\n", " ")) or None


def _max(request: Request) -> int:
    return request.app.state.settings.plans.max_options  # type: ignore[no-any-return]


@router.post(
    "/plans", response_model=PlanOut, status_code=status.HTTP_201_CREATED, dependencies=[limited("plans", "plans")]
)
def create_plan(body: PlanIn, request: Request) -> PlanOut:
    """A new plan for an event; the link to send is ``/plan/<id>``. Made signed in, it is a group in
    the creator's account (``/api/me/groups``) and may carry a name."""
    user = signed_in(request)
    with request.app.state.db.session() as session:
        plan = PlanRow(id=secrets.token_urlsafe(9), event_id=get_event(session, body.event_id).id)
        if user is not None:
            plan.owner_id, plan.name = user.id, _one_line(body.name)
        session.add(plan)
        session.flush()
        return plan_out(session, plan, None, _max(request), user)


@router.get("/plans/{plan_id}", response_model=PlanOut)
def read_plan(
    plan_id: str, request: Request, response: Response, user: OptionalUserDep,
    voter: Annotated[str | None, Header(alias="x-plan-voter", max_length=36)] = None,
) -> PlanOut:  # fmt: skip
    """The plan's events and every answer; the browser's voter key (a header, so no log or proxy keeps
    it with the URL) or the signed-in account marks its own."""
    response.headers.update(NO_STORE)  # per viewer: never in a shared cache
    with request.app.state.db.session(write=False) as session:
        return plan_out(session, get_plan(session, plan_id), voter, _max(request), user)


@router.patch("/plans/{plan_id}", response_model=PlanOut, dependencies=WRITE)
def rename(plan_id: str, body: NameIn, user: UserDep, request: Request) -> PlanOut:
    """The group's name; only its creator."""
    with request.app.state.db.session() as session:
        plan = owned(session, plan_id, user)
        plan.name = _one_line(body.name)
        session.flush()
        return plan_out(session, plan, None, _max(request), user)


@router.post("/plans/{plan_id}/events", response_model=PlanOut, dependencies=[limited("plans", "plans")])
def add_option(plan_id: str, body: OptionIn, request: Request) -> PlanOut:
    """Another event of the same day to compare ("which party on Friday?"), up to ``plans.max_options``; anyone
    with the link. Another day: 422 (the plan's heading names one day)."""
    with request.app.state.db.session() as session:
        plan = get_plan(session, plan_id)
        event, ids = get_event(session, body.event_id), option_ids(session, plan)
        if event.id not in ids:
            first = session.get(type(event), plan.event_id)
            if first is not None and first.local_date and event.local_date and event.local_date != first.local_date:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT, "another day: a plan compares one day's events"
                )
            if len(ids) >= _max(request):
                raise HTTPException(status.HTTP_409_CONFLICT, "this plan has the most events it can compare")
            session.add(PlanEventRow(plan_id=plan.id, event_id=event.id, position=len(ids)))
            session.flush()
        return plan_out(session, plan, None, _max(request), signed_in(request))


@router.delete("/plans/{plan_id}/events/{event_id}", response_model=PlanOut, dependencies=WRITE)
def remove_option(plan_id: str, event_id: str, user: UserDep, request: Request) -> PlanOut:
    """The creator takes an added event off (not the plan's own: that one is the plan); its picks go with it."""
    with request.app.state.db.session() as session:
        plan = owned(session, plan_id, user)
        if event_id == plan.event_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "the plan's own event stays")
        session.execute(delete(PlanEventRow).where(PlanEventRow.plan_id == plan_id, PlanEventRow.event_id == event_id))
        if plan.decided_event_id == event_id:
            plan.decided_event_id = plan.meet_time = plan.meet_place = None
        session.flush()
        return plan_out(session, plan, None, _max(request), user)


@router.post("/plans/{plan_id}/votes", response_model=PlanOut, dependencies=[limited("plan-votes", "plan_votes")])
def vote(plan_id: str, body: VoteIn, request: Request) -> PlanOut:
    """Answer, or change this browser's answer (same voter key): in / maybe / no, which of the plan's
    events (when it compares several), a car with free seats or the need of a ride, a short note."""
    name = tidy_text(body.name.replace("\n", " "))
    if not name:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "name is empty")
    user = signed_in(request)
    with request.app.state.db.session() as session:
        plan = get_plan(session, plan_id)
        ids = option_ids(session, plan)
        picks = (
            [p for p in dict.fromkeys(body.picks or []) if p in ids] if len(ids) > 1 and body.answer != "no" else None
        )
        votes = select(PlanVoteRow).where(PlanVoteRow.plan_id == plan_id)
        # Signed in, the account's answer (from any device) comes first; then this browser's.
        row = session.scalar(votes.where(PlanVoteRow.user_id == user.id)) if user else None
        if row is not None:
            # This browser's earlier anonymous answer, from before signing in, is the same person: one row.
            session.execute(delete(PlanVoteRow).where(
                PlanVoteRow.plan_id == plan_id, PlanVoteRow.voter == body.voter,
                PlanVoteRow.user_id.is_(None), PlanVoteRow.id != row.id,
            ))  # fmt: skip
        else:
            row = session.scalar(votes.where(PlanVoteRow.voter == body.voter))
            if row is not None and row.user_id is not None and (user is None or row.user_id != user.id):
                # An account's answer changes only signed in as that account, whatever key is sent.
                raise HTTPException(status.HTTP_403_FORBIDDEN, "sign in to change this answer")
        if row is None:
            if (
                session.scalar(select(func.count()).where(PlanVoteRow.plan_id == plan_id)) or 0
            ) >= request.app.state.settings.plans.max_votes:
                raise HTTPException(status.HTTP_409_CONFLICT, "this plan is full")
            row = PlanVoteRow(plan_id=plan_id, voter=body.voter)
            session.add(row)
        ride = body.ride if body.answer != "no" else None
        if row.answer != body.answer:
            row.answered_at = utcnow()  # a new answer, or a changed one: news for the plan's maker
        row.name, row.answer, row.picks = name, body.answer, picks
        row.ride, row.seats = ride, (body.seats or 1) if ride == "drive" else None
        row.gender = body.gender or row.gender
        if body.note is not None:
            row.note = _one_line(body.note)
        if user is not None:
            row.user_id = user.id
            if body.gender and user.gender != body.gender:  # remembered for the next group
                session.execute(update(UserRow).where(UserRow.id == user.id).values(gender=body.gender))
        try:
            session.flush()
        except IntegrityError:  # the same browser or account answering twice at once: the other one landed
            raise HTTPException(status.HTTP_409_CONFLICT, "answered at the same time, try again") from None
        return plan_out(session, plan, body.voter, _max(request), user)


@router.delete("/plans/{plan_id}/votes/{vote_id}", response_model=PlanOut, dependencies=WRITE)
def remove_vote(plan_id: str, vote_id: int, user: UserDep, request: Request) -> PlanOut:
    """The creator removes an answer (spam, a joke name): anyone with the link can answer, so someone must clean."""
    with request.app.state.db.session() as session:
        plan = owned(session, plan_id, user)
        session.execute(delete(PlanVoteRow).where(PlanVoteRow.plan_id == plan_id, PlanVoteRow.id == vote_id))
        session.flush()
        return plan_out(session, plan, None, _max(request), user)


@router.put("/plans/{plan_id}/decision", response_model=PlanOut, dependencies=WRITE)
def decide(plan_id: str, body: DecisionIn, user: UserDep, request: Request) -> PlanOut:
    """ "We're going to X!": the creator picks one of the plan's events, with a meeting time and place."""
    with request.app.state.db.session() as session:
        plan = owned(session, plan_id, user)
        if body.event_id not in option_ids(session, plan):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "not one of the plan's events")
        plan.decided_event_id, plan.meet_time, plan.meet_place = (
            body.event_id,
            body.meet_time,
            _one_line(body.meet_place),
        )
        session.flush()
        return plan_out(session, plan, None, _max(request), user)


@router.delete("/plans/{plan_id}/decision", response_model=PlanOut, dependencies=WRITE)
def undecide(plan_id: str, user: UserDep, request: Request) -> PlanOut:
    with request.app.state.db.session() as session:
        plan = owned(session, plan_id, user)
        plan.decided_event_id = plan.meet_time = plan.meet_place = None
        session.flush()
        return plan_out(session, plan, None, _max(request), user)
