"""The events list's "has a coupon" filter (``GET /events?coupon=true``, the site's 🏷️ chip beside "discount")."""

from __future__ import annotations

from sqlalchemy import ColumnElement, not_, or_, select
from sqlalchemy.orm import aliased

from partylinks.coupons.config import CouponsSettings
from partylinks.coupons.models import CouponRow
from partylinks.coupons.rules import shown_clause
from partylinks.db import EventRow


def has_coupon(cfg: CouponsSettings, wanted: bool) -> ColumnElement[bool]:
    """Events with a shown coupon on any store of their group (or, ``wanted`` false, with none).
    Off: every event has none (true matches nothing, false matches everything)."""
    if not cfg.enabled:
        return EventRow.id.is_(None) if wanted else EventRow.id.is_not(None)
    listing = aliased(EventRow)
    with_coupon = select(CouponRow.event_id).where(shown_clause(cfg))
    groups = select(listing.group_id).where(listing.id.in_(with_coupon), listing.group_id.is_not(None))
    clause = or_(EventRow.group_id.in_(groups), EventRow.id.in_(with_coupon))
    return clause if wanted else not_(clause)
