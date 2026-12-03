"""Plans go with their event and with an account (hooks called from ``db.delete_events`` and ``delete_user``)."""

from __future__ import annotations

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from partylinks.plans.models import PlanEventRow, PlanRow, PlanVoteRow


def delete_plans(session: Session, event_ids: list[str]) -> None:
    """Called by ``db.delete_events``: a plan whose own event goes is deleted with its answers and
    options; an event compared in another plan just leaves that plan's options (and its decision, if it was it)."""
    plans = select(PlanRow.id).where(PlanRow.event_id.in_(event_ids))
    session.execute(delete(PlanVoteRow).where(PlanVoteRow.plan_id.in_(plans)))
    session.execute(
        delete(PlanEventRow).where(or_(PlanEventRow.plan_id.in_(plans), PlanEventRow.event_id.in_(event_ids)))
    )
    session.execute(delete(PlanRow).where(PlanRow.event_id.in_(event_ids)))
    session.execute(
        update(PlanRow)
        .where(PlanRow.decided_event_id.in_(event_ids))
        .values(decided_event_id=None, meet_time=None, meet_place=None)
    )


def forget_user(session: Session, user_id: str) -> None:
    """Called by ``accounts.service.delete_user``: the account's answers go; its groups stay for the
    friends, with no creator (no one renames or deletes them, and they go with their event)."""
    session.execute(delete(PlanVoteRow).where(PlanVoteRow.user_id == user_id))
    session.execute(update(PlanRow).where(PlanRow.owner_id == user_id).values(owner_id=None))
