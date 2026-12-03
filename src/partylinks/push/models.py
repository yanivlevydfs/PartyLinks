"""The push table. On the app's one Base, so ``Database.create_schema`` creates it (partylinks.db imports this
module)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from partylinks.db import Base, UTCDateTime, utcnow


class PushSubscriptionRow(Base):
    """One browser of a user that takes push notifications: its push service endpoint and its keys (the
    browser's P-256 public key and auth secret, base64url) to encrypt for it. Deleted with the user, when the
    user turns push off on that browser or everywhere, and when the push service answers 404 / 410."""

    __tablename__ = "push_subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    endpoint: Mapped[str] = mapped_column(Text, unique=True)
    p256dh: Mapped[str] = mapped_column(String(128))
    auth: Mapped[str] = mapped_column(String(64))
    device: Mapped[str | None] = mapped_column(String(16))  # mobile | desktop (from the user agent, for the admin)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    failures: Mapped[int] = mapped_column(Integer, default=0)  # sends in a row that failed (not 404 / 410)
