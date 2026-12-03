"""What every kind shares: who takes a kind (a browser with push on, the kind's switch on, not blocked), the
notification of one event, money in words."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from partylinks.accounts.models import UserRow
from partylinks.notifications.models import NotificationPrefsRow
from partylinks.push.jobs import when
from partylinks.push.models import PushSubscriptionRow
from partylinks.push.send import Target

if TYPE_CHECKING:
    from partylinks.config import Settings

LANGS = ("he", "en")
SYMBOLS = {"ILS": "₪", "USD": "$", "EUR": "€", "GBP": "£"}


@dataclass
class Recipient:
    lang: str
    targets: list[tuple[int, Target]] = field(default_factory=list)  # (subscription id, its browser)


def recipients(session: Session, kind: str) -> dict[str, Recipient]:
    """Users with push on in at least one browser and ``kind`` (reminders | prices | answers) on, not blocked."""
    switch = getattr(NotificationPrefsRow, kind)
    rows = session.execute(
        select(PushSubscriptionRow.id, PushSubscriptionRow.user_id, PushSubscriptionRow.endpoint,
               PushSubscriptionRow.p256dh, PushSubscriptionRow.auth, UserRow.locale)
        .join(UserRow, UserRow.id == PushSubscriptionRow.user_id)
        .outerjoin(NotificationPrefsRow, NotificationPrefsRow.user_id == PushSubscriptionRow.user_id)
        .where(UserRow.blocked_at.is_(None), or_(NotificationPrefsRow.user_id.is_(None), switch.is_(True)))
    ).all()  # fmt: skip
    out: dict[str, Recipient] = {}
    for sub_id, user_id, endpoint, p256dh, auth, locale in rows:
        who = out.setdefault(user_id, Recipient(locale if locale in LANGS else "he"))
        who.targets.append((sub_id, Target(endpoint, p256dh, auth)))
    return out


def money(amount: Decimal, currency: str) -> str:
    number = f"{amount:,.0f}" if amount == amount.to_integral_value() else f"{amount:,.2f}"
    return f"{number} {SYMBOLS.get(currency, currency)}"


def event_message(
    card: dict[str, Any], title: str, lead: str, tag: str, settings: Settings, lang: str
) -> dict[str, Any]:
    """One event's notification: ``title``, then ``lead`` · its day and time · venue · city; its picture (our own
    copy, never another site's); a tap opens its page."""
    base = settings.site.base_url.rstrip("/")
    place = " · ".join(p for p in (card.get("venue_name"), card.get("city")) if p)
    body = " · ".join(p for p in (lead, when(card, settings.timezone, lang), place) if p)
    out = {
        "title": title,
        "body": body,
        "url": f"{base}/event/{card['slug']}",
        "tag": tag,
        "icon": f"{base}/icon-192.png",
    }
    if card.get("cover_url"):
        out["image"] = base + str(card["cover_url"])
    return out
