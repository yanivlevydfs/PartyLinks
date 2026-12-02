"""The coupon tables. On the app's one Base, so ``Database.create_schema`` creates them
(partylinks.db imports this module)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    delete,
)
from sqlalchemy.orm import Mapped, Session, mapped_column

from partylinks.db import Base, UTCDateTime, utcnow


class CouponRow(Base):
    """A discount code a user shared for one store's listing of an event.

    The key is (store, event_id, code_key): a code is there once per store and listing, whoever adds it again
    gets a 409. ``store`` is the listing's ``events.source`` and ``event_id`` its ``events.id`` (a listing is one
    store's page of the event, so the same show on two sites has two listings, each with its own codes).
    No foreign key to events (like saved hearts): ``delete_coupons`` removes them with their event.
    """

    __tablename__ = "event_coupons"

    store: Mapped[str] = mapped_column(String(32), primary_key=True)
    event_id: Mapped[str] = mapped_column(Text, primary_key=True)
    code_key: Mapped[str] = mapped_column(String(64), primary_key=True)  # rules.code_key: NFKC, case-folded
    code: Mapped[str] = mapped_column(String(64))  # as the user typed it (trimmed): what visitors copy
    note: Mapped[str | None] = mapped_column(Text)  # "10% הנחה", "1+1 עד 22:00"
    # Who shared it; None: a guest (signed out). A guest's coupon is edited or removed by the admin only.
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # A guest's address as a keyed hash (rules.guest_key), never the address itself: their daily cap only.
    guest_key: Mapped[str | None] = mapped_column(String(32), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    # The crowd's votes, counted from coupon_votes on every vote (never written from anything else).
    works: Mapped[int] = mapped_column(Integer, default=0)
    fails: Mapped[int] = mapped_column(Integer, default=0)
    last_worked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


# An event's coupons (the event page, the cards' tag): by listing, whatever the store.
Index("ix_event_coupons_event", CouponRow.event_id)


class CouponVoteRow(Base):
    """One user's "worked / didn't work" on a coupon; changing it rewrites the row, unsetting deletes it."""

    __tablename__ = "coupon_votes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["store", "event_id", "code_key"],
            ["event_coupons.store", "event_coupons.event_id", "event_coupons.code_key"],
            ondelete="CASCADE",
        ),
    )

    store: Mapped[str] = mapped_column(String(32), primary_key=True)
    event_id: Mapped[str] = mapped_column(Text, primary_key=True)
    code_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True)
    worked: Mapped[bool] = mapped_column(Boolean)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


def delete_coupons(session: Session, event_ids: list[str]) -> None:
    """Called by ``db.delete_events``: an event's coupons and their votes go with it."""
    session.execute(delete(CouponVoteRow).where(CouponVoteRow.event_id.in_(event_ids)))
    session.execute(delete(CouponRow).where(CouponRow.event_id.in_(event_ids)))
