"""💸 A saved event got cheaper: its lowest price (the group's, as the cards show it) fell by at least
``notifications.min_drop_percent`` from the price the user last heard of. The first time the job sees a saved
event, its price is noted, nothing sent; a rise is noted too (the next drop counts from it), a small drop not
(small steps add up). Sold-out events are
skipped. Marked first (``price`` in notifications_sent, ``value`` the price): at most once per drop."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from partylinks.db import EventRow, upcoming_filter
from partylinks.notifications.common import Recipient, event_message, money
from partylinks.notifications.models import NotificationSentRow
from partylinks.push.jobs import Notice
from partylinks.saved.models import SavedEventRow

if TYPE_CHECKING:
    from partylinks.config import Settings

KIND = "prices"
SENT = "price"
TEXT = {
    "he": {"title": "💸 המחיר ירד: {title}", "lead": "{was} ← {now}"},
    "en": {"title": "💸 Price drop: {title}", "lead": "{was} → {now}"},
}


def dropped(price: Decimal | None, was: Decimal | None, min_drop_percent: float) -> bool:
    if price is None or was is None:
        return False
    return price < was and price <= was * Decimal(1 - min_drop_percent / 100)


def due(settings: Settings, session: Session, now: datetime, users: dict[str, Recipient]) -> list[Notice]:
    """The price drops of saved events, marked in ``session``."""
    from partylinks.saved.routes import cards  # local: saved.routes imports the api module

    if not users:
        return []
    rows = session.execute(
        select(SavedEventRow.user_id, SavedEventRow.event_id, EventRow.group_min_price, EventRow.currency)
        .join(EventRow, EventRow.id == SavedEventRow.event_id)
        .where(SavedEventRow.user_id.in_(users), EventRow.is_sold_out.is_(False), upcoming_filter())
    ).all()  # fmt: skip
    if not rows:
        return []
    noted = {
        (r.user_id, r.ref): r
        for r in session.scalars(
            select(NotificationSentRow).where(
                NotificationSentRow.kind == SENT, NotificationSentRow.user_id.in_({r[0] for r in rows})
            )
        )
    }
    notices: list[Notice] = []
    for user_id, event_id, price, currency in rows:
        row = noted.get((user_id, event_id))
        if row is None:
            session.add(NotificationSentRow(user_id=user_id, kind=SENT, ref=event_id, value=price, at=now))
            continue  # first seen: its price is where drops count from
        was = row.value
        if price is None or price == was:
            continue
        if was is None or price > was:
            row.value, row.at = price, now  # a price again, or a rise: the next drop counts from it
            continue
        if not dropped(price, was, settings.notifications.min_drop_percent):
            continue  # a small drop: still counted from the old price, so small steps add up
        row.value, row.at = price, now
        card = next(iter(cards(session, [event_id])), None)
        if card is None:
            continue
        who, t = users[user_id], TEXT[users[user_id].lang]
        lead = t["lead"].format(was=money(was, currency), now=money(price, currency))
        message = event_message(
            card, t["title"].format(title=card["title"]), lead, f"price-{event_id}", settings, who.lang
        )
        notices.append(Notice(user_id, message, who.targets))
    return notices
