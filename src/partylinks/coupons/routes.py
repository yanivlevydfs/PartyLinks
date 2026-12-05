"""Coupons: an event's codes (every store of its group), adding one, the crowd's votes, the user's own list and
removal, the admin's removal, and the per-card count behind the "coupon" tag."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from partylinks.accounts.guard import SameOrigin, limited
from partylinks.accounts.sessions import OptionalUserDep, UserDep
from partylinks.admin import AdminDep
from partylinks.coupons.config import CouponsSettings
from partylinks.coupons.models import CouponRow, CouponVoteRow
from partylinks.coupons.rules import (
    CouponError,
    clean_code,
    clean_note,
    code_key,
    guest_key,
    hidden_clause,
    is_hidden,
    shown_clause,
)
from partylinks.db import EventRow, like_pattern, upcoming_filter

NO_STORE = {"Cache-Control": "private, no-store"}
WRITE = [SameOrigin, limited("me", "me")]

router = APIRouter(tags=["coupons"], include_in_schema=False)
admin_router = APIRouter(prefix="/admin/api", tags=["admin"], dependencies=[AdminDep], include_in_schema=False)


class CouponIn(BaseModel):
    store: str = Field(max_length=32)
    event_id: str = Field(max_length=200)  # the store's listing (events.id)
    code: str = Field(max_length=200)
    note: str | None = Field(None, max_length=1000)


class VoteIn(BaseModel):
    store: str = Field(max_length=32)
    event_id: str = Field(max_length=200)
    code: str = Field(max_length=200)
    worked: bool | None  # None: take my vote back


def _cfg(request: Request) -> CouponsSettings:
    cfg: CouponsSettings = request.app.state.settings.coupons
    if not cfg.enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "coupons are off")
    return cfg


def _reject(error: CouponError) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, error.code)


def _listings(session: Session, event_ref: str) -> list[EventRow]:
    """Every store's listing of this event (its whole group), the asked one first; [] when unknown."""
    row = session.scalars(select(EventRow).where(or_(EventRow.id == event_ref, EventRow.slug == event_ref))).first()
    if row is None:
        return []
    if not row.group_id:
        return [row]
    rest = session.scalars(
        select(EventRow).where(EventRow.group_id == row.group_id, EventRow.id != row.id).order_by(EventRow.id)
    ).all()
    return [row, *rest]


def _item(c: CouponRow, cfg: CouponsSettings, *, mine: bool, vote: bool | None) -> dict[str, Any]:
    return {
        "store": c.store,
        "event_id": c.event_id,
        "code": c.code,
        "note": c.note,
        "works": c.works,
        "fails": c.fails,
        "last_worked_at": c.last_worked_at,
        "created_at": c.created_at,
        "mine": mine,
        "my_vote": vote,
        "hidden": is_hidden(c.works, c.fails, cfg),
    }


def _rank(c: CouponRow) -> tuple[int, datetime, datetime]:
    """Best first: most net "worked", then the latest to work, then the newest."""
    epoch = datetime.min.replace(tzinfo=UTC)
    return (c.works - c.fails, c.last_worked_at or epoch, c.created_at or epoch)


@router.get("/api/coupons/{event_ref}")
def event_coupons(event_ref: str, request: Request, response: Response, user: OptionalUserDep) -> dict[str, Any]:
    """The coupons of every store selling this event, best first; a hidden one only for its owner (and the admin)."""
    cfg = _cfg(request)
    response.headers.update(NO_STORE)
    with request.app.state.db.session(write=False) as session:
        listings = _listings(session, event_ref)
        if not listings:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "event not found")
        admin = user is not None and user.role == "admin"
        ids = [r.id for r in listings]
        visible: list[ColumnElement[bool]] = [CouponRow.event_id.in_(ids)]
        if not admin:
            visible.append(or_(shown_clause(cfg), CouponRow.user_id == (user.id if user else "")))
        rows = sorted(session.scalars(select(CouponRow).where(*visible)).all(), key=_rank, reverse=True)
        rows = rows[: cfg.shown_per_event]
        votes: dict[tuple[str, str, str], bool] = {}
        if user is not None and rows:
            votes = {
                (v.store, v.event_id, v.code_key): v.worked
                for v in session.scalars(
                    select(CouponVoteRow).where(CouponVoteRow.user_id == user.id, CouponVoteRow.event_id.in_(ids))
                )
            }
        upcoming = set(session.scalars(select(EventRow.id).where(EventRow.id.in_(ids), upcoming_filter())))
        return {
            # Where a coupon can be added: each store's listing still to come (second-hand marketplaces flagged).
            "stores": [
                {"store": r.source, "event_id": r.id, "resale": bool((r.extra or {}).get("resale"))}
                for r in listings
                if r.id in upcoming
            ],
            "items": [
                _item(
                    c,
                    cfg,
                    mine=user is not None and c.user_id == user.id,
                    vote=votes.get((c.store, c.event_id, c.code_key)),
                )
                for c in rows
            ],
            "admin": admin,
        }


@router.post("/api/coupons", dependencies=WRITE, status_code=status.HTTP_201_CREATED)
def add_coupon(body: CouponIn, user: OptionalUserDep, request: Request, response: Response) -> dict[str, Any]:
    """Share a code for one store's listing, signed in or as a guest (``allow_guests``). 409 ``duplicate`` when
    that store's listing already has it. A guest's coupon has no owner: only the admin edits or removes it."""
    cfg = _cfg(request)
    response.headers.update(NO_STORE)
    if user is None and not cfg.allow_guests:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "sign in")
    try:
        code, note = clean_code(body.code, cfg), clean_note(body.note, cfg)
    except CouponError as e:
        raise _reject(e) from None
    guest = None
    if user is None:
        secret = request.app.state.settings.accounts.session_secret
        guest = guest_key(
            request.client.host if request.client else "unknown", secret.get_secret_value() if secret else ""
        )
    with request.app.state.db.session() as session:
        listing = session.scalars(
            select(EventRow).where(EventRow.id == body.event_id, EventRow.source == body.store, upcoming_filter())
        ).first()
        if listing is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "event_gone")
        day = datetime.now(UTC) - timedelta(hours=24)
        if user is not None:
            mine = select(func.count()).select_from(CouponRow).where(CouponRow.user_id == user.id)
            if (session.scalar(mine) or 0) >= cfg.max_per_user:
                raise HTTPException(status.HTTP_409_CONFLICT, "limit_user")
            if (session.scalar(mine.where(CouponRow.created_at >= day)) or 0) >= cfg.max_per_user_day:
                raise HTTPException(status.HTTP_409_CONFLICT, "limit_day")
        else:
            today = (
                select(func.count())
                .select_from(CouponRow)
                .where(CouponRow.guest_key == guest, CouponRow.created_at >= day)
            )
            if (session.scalar(today) or 0) >= cfg.max_per_guest_day:
                raise HTTPException(status.HTTP_409_CONFLICT, "limit_day")
        on_listing = (
            select(func.count())
            .select_from(CouponRow)
            .where(CouponRow.store == body.store, CouponRow.event_id == body.event_id)
        )
        if (session.scalar(on_listing) or 0) >= cfg.max_per_listing:
            raise HTTPException(status.HTTP_409_CONFLICT, "limit_listing")
        added = session.execute(
            insert(CouponRow)
            .values(
                store=body.store,
                event_id=body.event_id,
                code_key=code_key(code),
                code=code,
                note=note,
                user_id=user.id if user else None,
                guest_key=guest,
                created_at=datetime.now(UTC),
                works=0,
                fails=0,
            )
            .on_conflict_do_nothing()
            .returning(CouponRow.code_key)
        ).first()
        if added is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "duplicate")
        row = session.get(CouponRow, (body.store, body.event_id, code_key(code)))
        assert row is not None
        return _item(row, cfg, mine=user is not None, vote=None)


@router.post("/api/coupons/vote", dependencies=WRITE)
def vote(body: VoteIn, user: UserDep, request: Request, response: Response) -> dict[str, Any]:
    """ "Worked" / "didn't work" (None takes it back); the coupon's counts are recounted from the votes."""
    cfg = _cfg(request)
    response.headers.update(NO_STORE)
    key = (body.store, body.event_id, code_key(body.code))
    with request.app.state.db.session() as session:
        row = session.get(CouponRow, key, with_for_update=True)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such coupon")
        if row.user_id == user.id:
            raise HTTPException(status.HTTP_409_CONFLICT, "own_coupon")
        match = (
            CouponVoteRow.store == key[0],
            CouponVoteRow.event_id == key[1],
            CouponVoteRow.code_key == key[2],
        )
        if body.worked is None:
            session.execute(delete(CouponVoteRow).where(*match, CouponVoteRow.user_id == user.id))
        else:
            now = datetime.now(UTC)
            stmt = insert(CouponVoteRow).values(
                store=key[0], event_id=key[1], code_key=key[2], user_id=user.id, worked=body.worked, at=now
            )
            session.execute(
                stmt.on_conflict_do_update(
                    index_elements=["store", "event_id", "code_key", "user_id"],
                    set_={"worked": stmt.excluded.worked, "at": stmt.excluded.at},
                )
            )
        counts = dict(
            session.execute(
                select(CouponVoteRow.worked, func.count()).where(*match).group_by(CouponVoteRow.worked)
            ).all()
        )
        last = session.scalar(select(func.max(CouponVoteRow.at)).where(*match, CouponVoteRow.worked.is_(True)))
        session.execute(
            update(CouponRow)
            .where(CouponRow.store == key[0], CouponRow.event_id == key[1], CouponRow.code_key == key[2])
            .values(works=counts.get(True, 0), fails=counts.get(False, 0), last_worked_at=last)
        )
        session.refresh(row)
        return _item(row, cfg, mine=False, vote=body.worked)


@router.get("/api/me/coupons")
def my_coupons(user: UserDep, request: Request, response: Response) -> dict[str, Any]:
    """The user's own coupons with their event (the profile's list), soonest event first; past ones are gone."""
    cfg = _cfg(request)
    response.headers.update(NO_STORE)
    with request.app.state.db.session(write=False) as session:
        rows = session.execute(
            select(CouponRow, EventRow.title, EventRow.slug, EventRow.code, EventRow.start_at)
            .join(EventRow, EventRow.id == CouponRow.event_id)
            .where(CouponRow.user_id == user.id)
            .order_by(EventRow.start_at.asc().nulls_last(), CouponRow.created_at.desc())
        ).all()
        return {
            "items": [
                {
                    **_item(c, cfg, mine=True, vote=None),
                    "title": title,
                    "slug": slug,
                    "event_code": ecode,
                    "start_at": start,
                }
                for c, title, slug, ecode, start in rows
            ]
        }


# One coupon's key (store, event_id, code) travels in the query string on edit and delete, never in the path:
# a code may hold "/", "#" or "%" (special characters are allowed), which a path would split or cut.


def _delete(session: Session, store: str, event_id: str, code: str, user_id: str | None) -> bool:
    """Delete one coupon (only if it is ``user_id``'s, when given); its votes go by the foreign key's cascade."""
    where: list[ColumnElement[bool]] = [
        CouponRow.store == store,
        CouponRow.event_id == event_id,
        CouponRow.code_key == code_key(code),
    ]
    if user_id is not None:
        where.append(CouponRow.user_id == user_id)
    return session.execute(delete(CouponRow).where(*where).returning(CouponRow.code_key)).first() is not None


@router.delete("/api/me/coupons", dependencies=WRITE, status_code=status.HTTP_204_NO_CONTENT)
def remove_mine(store: str, event_id: str, code: str, user: UserDep, request: Request) -> Response:
    """Remove a coupon I added (404 if it isn't mine: no one removes another's code but the admin)."""
    _cfg(request)
    with request.app.state.db.session() as session:
        if not _delete(session, store, event_id, code, user.id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such coupon of yours")
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers=NO_STORE)


@admin_router.delete("/coupons", status_code=status.HTTP_204_NO_CONTENT)
def admin_remove(store: str, event_id: str, code: str, request: Request) -> Response:
    """The admin removes any coupon (a scam, a referral link in disguise)."""
    with request.app.state.db.session() as session:
        if not _delete(session, store, event_id, code, None):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such coupon")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class CouponEdit(BaseModel):
    code: str | None = Field(None, max_length=200)  # None: unchanged
    note: str | None = Field(None, max_length=1000)  # None: unchanged; "" clears it


def _edit(
    session: Session, cfg: CouponsSettings, store: str, event_id: str, code: str, body: CouponEdit, user_id: str | None
) -> CouponRow:
    """Change one coupon's code and / or note (only ``user_id``'s, when given). A new code is a new coupon to the
    crowd: its votes were for the old one and go; a changed note (or only the case of the code) keeps them.
    Raises 404 (not there / not yours), 409 ``duplicate`` (the new code is already on that listing), 422."""
    row = session.get(CouponRow, (store, event_id, code_key(code)), with_for_update=True)
    if row is None or (user_id is not None and row.user_id != user_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such coupon of yours" if user_id else "no such coupon")
    try:
        new_code = clean_code(body.code, cfg) if body.code is not None else row.code
        new_note = clean_note(body.note, cfg) if body.note is not None else row.note
    except CouponError as e:
        raise _reject(e) from None
    new_key = code_key(new_code)
    if new_key == row.code_key:
        row.code, row.note = new_code, new_note
        session.flush()
        return row
    if session.get(CouponRow, (store, event_id, new_key)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "duplicate")
    session.execute(
        delete(CouponVoteRow).where(
            CouponVoteRow.store == store, CouponVoteRow.event_id == event_id, CouponVoteRow.code_key == row.code_key
        )
    )
    session.execute(
        update(CouponRow)
        .where(CouponRow.store == store, CouponRow.event_id == event_id, CouponRow.code_key == row.code_key)
        .values(code_key=new_key, code=new_code, note=new_note, works=0, fails=0, last_worked_at=None)
    )
    session.expunge(row)
    fresh = session.get(CouponRow, (store, event_id, new_key))
    assert fresh is not None
    return fresh


@router.patch("/api/me/coupons", dependencies=WRITE)
def edit_mine(
    store: str, event_id: str, code: str, body: CouponEdit, user: UserDep, request: Request, response: Response
) -> dict[str, Any]:
    """Edit a coupon I added: its code and / or its note."""
    cfg = _cfg(request)
    response.headers.update(NO_STORE)
    with request.app.state.db.session() as session:
        return _item(_edit(session, cfg, store, event_id, code, body, user.id), cfg, mine=True, vote=None)


@admin_router.patch("/coupons")
def admin_edit(store: str, event_id: str, code: str, body: CouponEdit, request: Request) -> dict[str, Any]:
    """The admin edits any coupon (fix a typo, strip a referral link from the note)."""
    cfg: CouponsSettings = request.app.state.settings.coupons
    with request.app.state.db.session() as session:
        row = _edit(session, cfg, store, event_id, code, body, None)
        return _item(row, cfg, mine=False, vote=None)


@admin_router.get("/coupons")
def admin_list(
    request: Request,
    q: Annotated[str | None, Query(max_length=100)] = None,
    show: Annotated[str, Query(pattern="^(all|shown|hidden)$")] = "all",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    """Every coupon, newest first, with its event and who added it; ``q`` matches the code, the note, the store,
    the event's title or the user's name / email; ``show`` keeps the crowd-hidden ones (or the rest) only."""
    from partylinks.accounts.models import UserRow  # local: accounts imports db, which imports this package

    cfg: CouponsSettings = request.app.state.settings.coupons
    where: list[ColumnElement[bool]] = []
    if q and q.strip():
        like = like_pattern(q.strip().lower())
        where.append(
            or_(
                CouponRow.code_key.like(like),
                func.lower(func.coalesce(CouponRow.note, "")).like(like),
                CouponRow.store.like(like),
                func.lower(EventRow.title).like(like),
                func.lower(UserRow.name).like(like),
                UserRow.email.like(like),
            )
        )
    if show == "hidden":
        where.append(hidden_clause(cfg))
    elif show == "shown":
        where.append(shown_clause(cfg))
    base = (
        select(CouponRow, EventRow.title, EventRow.slug, EventRow.code, EventRow.start_at, UserRow.name, UserRow.email)
        .join(EventRow, EventRow.id == CouponRow.event_id)
        .outerjoin(UserRow, UserRow.id == CouponRow.user_id)  # a guest's coupon has no user
        .where(*where)
    )
    with request.app.state.db.session(write=False) as session:
        total = session.scalar(select(func.count()).select_from(base.subquery())) or 0
        rows = session.execute(base.order_by(CouponRow.created_at.desc()).offset(offset).limit(limit)).all()
        return {
            "total": total,
            "items": [
                {
                    **_item(c, cfg, mine=False, vote=None),
                    "title": title,
                    "slug": slug,
                    "event_code": ecode,
                    "start_at": start,
                    "user_name": name,
                    "user_email": email,
                }
                for c, title, slug, ecode, start, name, email in rows
            ],
        }


def group_counts(session: Session, cfg: CouponsSettings, rows: Sequence[EventRow]) -> dict[str, int]:
    """For the cards: the shown coupons of each card's event, over every store of its group."""
    if not cfg.enabled or not rows:
        return {}
    groups = {r.group_id for r in rows if r.group_id}
    lone = [r.id for r in rows if not r.group_id]
    found = session.execute(
        select(EventRow.group_id, EventRow.id, func.count())
        .join(CouponRow, CouponRow.event_id == EventRow.id)
        .where(or_(EventRow.group_id.in_(groups), EventRow.id.in_(lone)), shown_clause(cfg))
        .group_by(EventRow.group_id, EventRow.id)
    ).all()
    by_group: dict[str, int] = defaultdict(int)
    by_id: dict[str, int] = defaultdict(int)
    for group, listing, n in found:
        by_id[listing] += n
        if group:
            by_group[group] += n
    counts = {r.id: by_group[r.group_id] if r.group_id else by_id[r.id] for r in rows}
    return {k: n for k, n in counts.items() if n}
