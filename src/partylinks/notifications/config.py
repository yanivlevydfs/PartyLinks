"""``notifications:`` in settings.yaml (partylinks.notifications)."""

from __future__ import annotations

from pydantic import BaseModel, Field


class NotificationSettings(BaseModel):
    enabled: bool = True  # also needs push ready (partylinks.push: both VAPID keys)
    interval_minutes: int = Field(5, ge=1, le=60)  # how often the job looks
    reminder_hours: list[float] = Field(default_factory=lambda: [24.0, 2.0])  # before a saved event starts
    min_drop_percent: float = Field(5, ge=0, le=90)  # a smaller price drop is no news (as the bot's watches)
    # A plan the job meets for the first time: its answers of the last this many minutes are news, older ones not.
    answers_lookback_minutes: int = Field(30, ge=5, le=1440)
    keep_days: int = Field(120, ge=7, le=730)  # rows of notifications_sent older than this are deleted
