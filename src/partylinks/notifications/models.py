"""The notification tables. On the app's one Base, so ``Database.create_schema`` creates them (partylinks.db
imports this module)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, ForeignKey, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from partylinks.db import Base, UTCDateTime, utcnow

KINDS = ("reminders", "prices", "answers", "maybes")


class NotificationPrefsRow(Base):
    """A user's switch for each kind. No row: every kind on."""

    __tablename__ = "notification_prefs"

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    reminders: Mapped[bool] = mapped_column(Boolean, default=True)
    prices: Mapped[bool] = mapped_column(Boolean, default=True)
    answers: Mapped[bool] = mapped_column(Boolean, default=True)
    maybes: Mapped[bool] = mapped_column(Boolean, default=True)  # a day before, to a plan I answered "maybe"
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class NotificationSentRow(Base):
    """What a user was told, so nothing goes twice. ``kind``: ``remind:24`` / ``remind:2`` (``ref`` the event),
    ``price`` (the event; ``value`` the price the user last heard of, or saw first: the next drop counts from it),
    ``answers`` (the plan; ``at`` the answers up to when were told), ``maybe`` (the plan)."""

    __tablename__ = "notifications_sent"

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    ref: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
