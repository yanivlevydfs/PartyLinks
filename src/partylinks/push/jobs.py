"""After each alert matcher pass (``alerts:match``): the new matches of alerts with push on, one notification per
user, to every browser the user turned push on in. No daily cap (the owner, 3.12.2026). Nothing goes in a day of
mourning's hours (partylinks.mourning.quiet): the matches wait, up to ``push.max_age_hours``, and go after it."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import delete, exists, select, tuple_, update
from sqlalchemy.orm import Session

from partylinks.accounts.models import UserRow
from partylinks.alerts.models import AlertHitRow, AlertRow
from partylinks.db import utcnow
from partylinks.mourning.core import quiet
from partylinks.push.models import PushSubscriptionRow
from partylinks.push.send import Outcome, Target, send

if TYPE_CHECKING:
    from partylinks.config import Settings
    from partylinks.db import Database

log = logging.getLogger(__name__)
MAX_FAILURES = 20  # sends in a row a browser's push service refused (not 404 / 410): the subscription is dropped
SHOWN_TITLES = 3  # event names in a notification of several

TEXT = {
    "he": {"many": "{n} אירועים חדשים להתראות שלך", "more": "ועוד {n}",
           "days": ["שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון"]},
    "en": {"many": "{n} new events for your alerts", "more": "and {n} more",
           "days": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]},
}  # fmt: skip


@dataclass
class Notice:
    user_id: str
    message: dict[str, Any]
    targets: list[tuple[int, Target]]


def when(card: dict[str, Any], tz_name: str, lang: str) -> str:
    """The event's day and time, "חמישי 10/12 22:00": the event's day and time in its own clock (the date alone when the time is unknown)."""
    start = datetime.fromisoformat(str(card["start_at"]))  # Python 3.11+ reads the "Z"
    local = start.astimezone(ZoneInfo(card.get("time_zone") or tz_name))
    day = f"{TEXT[lang]['days'][local.weekday()]} {local.day}/{local.month}"
    return f"{day} {local:%H:%M}" if card.get("time_known", True) else day


def message(cards: list[dict[str, Any]], alert_names: list[str], settings: Settings, lang: str) -> dict[str, Any]:
    """The notification: one event -> its name, day, venue and picture, a tap opens it; several -> how many and
    the first names, a tap opens /alerts."""
    t = TEXT[lang]
    base = settings.site.base_url.rstrip("/")
    if len(cards) == 1:
        card = cards[0]
        place = " · ".join(p for p in (card.get("venue_name"), card.get("city")) if p)
        body = " · ".join(p for p in (when(card, settings.timezone, lang), place) if p)
        out = {
            "title": card["title"],
            "body": body,
            "url": f"{base}/event/{card['slug']}",
            "tag": f"event-{card['id']}",
        }
        if card.get("cover_url"):
            out["image"] = base + str(card["cover_url"])  # our own copy (/images/<id>): never another site's picture
        return out | {"icon": f"{base}/icon-192.png", "alerts": alert_names}
    names = [c["title"] for c in cards[:SHOWN_TITLES]]
    rest = len(cards) - len(names)
    body = " · ".join(names) + (f" · {t['more'].format(n=rest)}" if rest else "")
    return {"title": t["many"].format(n=len(cards)), "body": body, "url": f"{base}/alerts", "tag": "alerts",
            "icon": f"{base}/icon-192.png", "alerts": alert_names}  # fmt: skip


def pending(settings: Settings, db: Database) -> tuple[list[Notice], dict[str, list[tuple[int, str]]]]:
    """The notices to send, and per user the matches (alert, event) they cover, stamped once sent."""
    from partylinks.saved.routes import cards  # local: saved.routes imports the api module

    fresh = utcnow() - timedelta(hours=settings.push.max_age_hours)
    has_browser = exists().where(PushSubscriptionRow.user_id == AlertHitRow.user_id)
    with db.session(write=False) as session:
        rows = session.execute(
            select(AlertHitRow.user_id, AlertHitRow.alert_id, AlertHitRow.event_id, AlertRow.name)
            .join(AlertRow, AlertRow.id == AlertHitRow.alert_id)
            .join(UserRow, UserRow.id == AlertHitRow.user_id)
            .where(
                AlertHitRow.push_sent_at.is_(None), AlertHitRow.cleared_at.is_(None), AlertHitRow.matched_at >= fresh,
                AlertRow.active.is_(True), AlertRow.push.is_(True), UserRow.blocked_at.is_(None), has_browser,
            )
            .order_by(AlertHitRow.user_id, AlertHitRow.matched_at)
        ).all()  # fmt: skip
        if not rows:
            return [], {}
        hits: dict[str, list[tuple[int, str]]] = {}
        names: dict[str, list[str]] = {}
        for user_id, alert_id, event_id, name in rows:
            hits.setdefault(user_id, []).append((alert_id, event_id))
            if name not in names.setdefault(user_id, []):
                names[user_id].append(name)
        users = {u.id: u for u in session.scalars(select(UserRow).where(UserRow.id.in_(hits)))}
        subs: dict[str, list[tuple[int, Target]]] = {}
        for sub in session.scalars(select(PushSubscriptionRow).where(PushSubscriptionRow.user_id.in_(hits))):
            subs.setdefault(sub.user_id, []).append((sub.id, Target(sub.endpoint, sub.p256dh, sub.auth)))
        notices: list[Notice] = []
        for user_id, pairs in hits.items():
            events = cards(session, list(dict.fromkeys(e for _, e in pairs)))  # upcoming, soonest first, once each
            if not events:
                continue  # every match ended: stamped below with the rest, nothing to say
            lang = users[user_id].locale if users[user_id].locale in TEXT else "he"
            notices.append(Notice(user_id, message(events, names[user_id], settings, lang), subs.get(user_id, [])))
    return notices, hits


def settle(session: Session, outcomes: dict[int, Outcome], now: datetime) -> tuple[list[int], list[int], list[int]]:
    """What the push services answered, kept on the subscriptions: sent resets the failures, gone (404 / 410) drops
    the browser, failed counts up and drops it at ``MAX_FAILURES``. Returns (sent, gone, failed) subscription ids.
    Shared with partylinks.notifications."""
    sent = [s for s, o in outcomes.items() if o == "sent"]
    gone = [s for s, o in outcomes.items() if o == "gone"]
    failed = [s for s, o in outcomes.items() if o == "failed"]
    if sent:
        session.execute(
            update(PushSubscriptionRow).where(PushSubscriptionRow.id.in_(sent)).values(last_sent_at=now, failures=0)
        )
    if failed:
        session.execute(
            update(PushSubscriptionRow)
            .where(PushSubscriptionRow.id.in_(failed))
            .values(failures=PushSubscriptionRow.failures + 1)
        )
        session.execute(
            delete(PushSubscriptionRow).where(
                PushSubscriptionRow.id.in_(failed), PushSubscriptionRow.failures >= MAX_FAILURES
            )
        )
    if gone:
        session.execute(delete(PushSubscriptionRow).where(PushSubscriptionRow.id.in_(gone)))
    return sent, gone, failed


def run(settings: Settings, db: Database, client: httpx.Client | None = None) -> int:
    """One pass: returns the notifications delivered (one per browser)."""
    if not settings.push.ready or quiet(settings, datetime.now(ZoneInfo(settings.timezone))):
        return 0
    notices, hits = pending(settings, db)
    if not hits:
        return 0
    outcomes: dict[int, Outcome] = {}
    own = client is None
    http = client or httpx.Client(follow_redirects=False)
    try:
        for notice in notices:
            for sub_id, target in notice.targets:
                outcomes[sub_id] = send(settings.push, target, notice.message, http)
    finally:
        if own:
            http.close()
    reached = {n.user_id for n in notices if any(outcomes.get(s) == "sent" for s, _ in n.targets)}
    # Users with no event left to show are done too; a user whose every browser failed is tried at the next pass.
    done = reached | (set(hits) - {n.user_id for n in notices})
    now = utcnow()
    with db.session() as session:
        sent, gone, failed = settle(session, outcomes, now)
        stamped = [pair for user_id in done for pair in hits[user_id]]
        for i in range(0, len(stamped), 500):
            session.execute(
                update(AlertHitRow)
                .where(tuple_(AlertHitRow.alert_id, AlertHitRow.event_id).in_(stamped[i : i + 500]))
                .values(push_sent_at=now)
            )
    log.info("push: %d users, %d sent, %d gone, %d failed", len(notices), len(sent), len(gone), len(failed))
    return len(sent)
