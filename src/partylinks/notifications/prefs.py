"""/api/me/notifications: the user's switch for each kind (reminders, price drops, plan answers, "maybe" nudges). All on until
turned off; push itself is turned on and off per browser in partylinks.push."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from partylinks.accounts.guard import SameOrigin, limited
from partylinks.accounts.sessions import UserDep
from partylinks.notifications.models import KINDS, NotificationPrefsRow

NO_STORE = {"Cache-Control": "private, no-store"}
router = APIRouter(prefix="/api/me/notifications", tags=["notifications"], include_in_schema=False)


class PrefsOut(BaseModel):
    reminders: bool = True
    prices: bool = True
    answers: bool = True
    maybes: bool = True


class PrefsIn(BaseModel):
    reminders: bool | None = None
    prices: bool | None = None
    answers: bool | None = None
    maybes: bool | None = None


def _out(row: NotificationPrefsRow | None) -> PrefsOut:
    return PrefsOut() if row is None else PrefsOut(**{k: getattr(row, k) for k in KINDS})


def _row(session: Session, user_id: str) -> NotificationPrefsRow | None:
    return session.scalar(select(NotificationPrefsRow).where(NotificationPrefsRow.user_id == user_id))


@router.get("")
def get_prefs(user: UserDep, request: Request, response: Response) -> PrefsOut:
    response.headers.update(NO_STORE)
    with request.app.state.db.session(write=False) as session:
        return _out(_row(session, user.id))


@router.patch("", dependencies=[SameOrigin, limited("me", "me")])
def set_prefs(body: PrefsIn, user: UserDep, request: Request, response: Response) -> PrefsOut:
    """Turn kinds on or off; the ones not sent stay as they are."""
    response.headers.update(NO_STORE)
    with request.app.state.db.session() as session:
        row = _row(session, user.id)
        if row is None:
            row = NotificationPrefsRow(user_id=user.id, reminders=True, prices=True, answers=True, maybes=True)
            session.add(row)
        for kind, on in body.model_dump(exclude_none=True).items():
            setattr(row, kind, on)
        session.flush()
        return _out(row)
