"""``coupons:`` in settings.yaml; the admin changes any of it in the config tab (config_overrides)."""

from __future__ import annotations

from pydantic import BaseModel, Field


class CouponsSettings(BaseModel):
    enabled: bool = True  # false: no coupon UI, the routes answer 404, cards carry no tag
    # Up to 16 characters: letters (upper / lower), digits, special characters (the owner, 2.12.2026).
    code_min_length: int = Field(2, ge=1, le=16)
    code_max_length: int = Field(16, ge=2, le=64)
    note_max_length: int = Field(80, ge=0, le=300)  # "10% הנחה", "1+1 עד 22:00"
    # One user's coupons still standing (their events not over), and those added in the last 24 hours.
    max_per_user: int = Field(50, ge=1)
    max_per_user_day: int = Field(15, ge=1)
    max_per_listing: int = Field(20, ge=1)  # codes on one store's page of one event
    # Guests (signed out) may add coupons too (the owner, 2.12.2026); only the admin edits or removes theirs.
    # Their cap: coupons from one address (a keyed hash of it) in the last 24 hours.
    allow_guests: bool = True
    max_per_guest_day: int = Field(5, ge=1)
    # A coupon hides once at least this many users said it didn't work and they outnumber those it worked for
    # by hide_ratio (3 fails vs 1 work hides it; 3 vs 2 stays). Its owner still sees it in their list.
    hide_min_fails: int = Field(3, ge=1)
    hide_ratio: float = Field(2.0, ge=1)
    shown_per_event: int = Field(30, ge=1)  # on the event page, best first
