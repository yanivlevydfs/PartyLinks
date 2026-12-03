"""/api/me/push: the VAPID public key, a browser turning push on or off, every browser off, a test notification."""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select

from partylinks.accounts.guard import SameOrigin, limited
from partylinks.accounts.sessions import UserDep
from partylinks.push.config import PushSettings
from partylinks.push.models import PushSubscriptionRow
from partylinks.push.send import Target, allowed_endpoint, send

NO_STORE = {"Cache-Control": "private, no-store"}
WRITE = [SameOrigin, limited("me", "me")]
router = APIRouter(prefix="/api/me/push", tags=["push"], include_in_schema=False)

TEST = {
    "he": {"title": "ההתראות פועלות 🎉", "body": "מעכשיו אירועים חדשים שמתאימים להתראות שלך יגיעו לכאן"},
    "en": {"title": "Notifications are on 🎉", "body": "New events that match your alerts will show up here"},
}


class Keys(BaseModel):
    p256dh: str = Field(min_length=20, max_length=128)
    auth: str = Field(min_length=8, max_length=64)


class SubscriptionIn(BaseModel):
    """What the browser's PushSubscription.toJSON() gives."""

    endpoint: str = Field(min_length=10, max_length=1000)
    keys: Keys


class EndpointIn(BaseModel):
    endpoint: str = Field(min_length=10, max_length=1000)


def _cfg(request: Request) -> PushSettings:
    cfg: PushSettings = request.app.state.settings.push
    if not cfg.ready:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "push is off")
    return cfg


def _device(request: Request) -> str:
    agent = request.headers.get("user-agent", "")
    return "mobile" if any(w in agent for w in ("Mobile", "Android", "iPhone", "iPad")) else "desktop"


@router.get("")
def status_(user: UserDep, request: Request, response: Response) -> dict[str, Any]:
    """Whether push can be used, the key to subscribe with, and how many browsers of this user have it on."""
    response.headers.update(NO_STORE)
    cfg: PushSettings = request.app.state.settings.push
    with request.app.state.db.session(write=False) as session:
        count = session.scalar(select(func.count()).where(PushSubscriptionRow.user_id == user.id)) or 0
    return {"enabled": cfg.ready, "public_key": cfg.vapid_public_key if cfg.ready else "", "devices": count}


@router.post("", status_code=201, dependencies=WRITE)
def subscribe(body: SubscriptionIn, user: UserDep, request: Request, response: Response) -> dict[str, Any]:
    """This browser takes push for this user (again: its keys are replaced; another user's on this browser moves)."""
    response.headers.update(NO_STORE)
    cfg = _cfg(request)
    if not allowed_endpoint(cfg, body.endpoint):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "not a push service")
    with request.app.state.db.session() as session:
        row = session.scalar(select(PushSubscriptionRow).where(PushSubscriptionRow.endpoint == body.endpoint))
        if row is None:
            row = PushSubscriptionRow(endpoint=body.endpoint)
            session.add(row)
        row.user_id, row.p256dh, row.auth, row.device, row.failures = (
            user.id, body.keys.p256dh, body.keys.auth, _device(request), 0,
        )  # fmt: skip
        session.flush()
        mine = session.scalars(
            select(PushSubscriptionRow.id).where(PushSubscriptionRow.user_id == user.id)
            .order_by(PushSubscriptionRow.created_at.desc(), PushSubscriptionRow.id.desc())
        ).all()  # fmt: skip
        if len(mine) > cfg.max_subscriptions:  # the oldest browsers go
            session.execute(
                delete(PushSubscriptionRow).where(PushSubscriptionRow.id.in_(mine[cfg.max_subscriptions :]))
            )
        return {"devices": min(len(mine), cfg.max_subscriptions)}


@router.delete("", status_code=204, dependencies=WRITE)
def unsubscribe(body: EndpointIn, user: UserDep, request: Request) -> Response:
    """This browser turns push off."""
    with request.app.state.db.session() as session:
        session.execute(
            delete(PushSubscriptionRow).where(PushSubscriptionRow.user_id == user.id, PushSubscriptionRow.endpoint == body.endpoint)
        )  # fmt: skip
    return Response(status_code=204)


@router.delete("/all", status_code=204, dependencies=WRITE)
def unsubscribe_all(user: UserDep, request: Request) -> Response:
    """Push off on every browser of this user (the alerts page's "turn off everywhere")."""
    with request.app.state.db.session() as session:
        session.execute(delete(PushSubscriptionRow).where(PushSubscriptionRow.user_id == user.id))
    return Response(status_code=204)


@router.post("/test", dependencies=[SameOrigin, limited("me", "push_test")])
def test(body: EndpointIn, user: UserDep, request: Request, response: Response) -> dict[str, Any]:
    """A notification to this browser now, right after turning push on: the user sees that it works."""
    response.headers.update(NO_STORE)
    cfg = _cfg(request)
    with request.app.state.db.session() as session:
        row = session.scalar(
            select(PushSubscriptionRow).where(PushSubscriptionRow.user_id == user.id, PushSubscriptionRow.endpoint == body.endpoint)
        )  # fmt: skip
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "this browser has no push")
        target = Target(row.endpoint, row.p256dh, row.auth)
    base = request.app.state.settings.site.base_url.rstrip("/")
    text = TEST[user.locale if user.locale in TEST else "he"]
    with httpx.Client(follow_redirects=False) as client:
        outcome = send(
            cfg, target, {**text, "url": f"{base}/alerts", "icon": f"{base}/icon-192.png", "tag": "test"}, client
        )
    if outcome == "gone":
        with request.app.state.db.session() as session:
            session.execute(delete(PushSubscriptionRow).where(PushSubscriptionRow.endpoint == target.endpoint))
    return {"outcome": outcome}
