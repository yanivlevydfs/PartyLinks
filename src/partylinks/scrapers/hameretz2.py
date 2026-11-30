"""HaMeretz2 (hameretz2.org, "המרץ2") - the independent culture house in Kiryat HaMelacha, Tel Aviv (שביל המרץ 2):
live shows ("לייב"), theatre, dance and performance ("מופע"), club nights ("לילה") and its festivals.

A custom WordPress + WooCommerce site that sells its own tickets. Every page (home, /schedule/, /live/, /stage/,
/night/ ...) draws the same programme from one public JSON call, ``/wp-json/hm2/v1/events`` (~50 rows,
30.11.2026, nearest last): the event code, name, type, department (music / theatre / night), status, start / doors /
end ("2027-01-23T21:45", Israel time, no zone), promo text, notices, artwork (every picture's full size), the
public page (``ticket_sale_link`` = /e/<slug>/), price, platform fee, ticket types (name, price, in stock,
closed), the free-entry flag ("register": free with registration), min age and tags (series: "לייב 2027
(הופעות)", "פסטיבל2 2026", "מחול 2026", "ילדים"). One request a run. A cancelled or private (``is_public``
false) row is left out. A 0 price is free only with the free-entry flag; else it is no price.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote, urljoin

from pydantic import Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier, TierStatus
from partylinks.parsing import clean_str, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_YEAR = re.compile(r"\s*\(?\b(?:19|20)\d{2}\b\)?")


class Hameretz2Settings(SourceSettings):
    site_url: str = "https://hameretz2.org"
    events_path: str = "/wp-json/hm2/v1/events"
    event_path: str = "/e/{slug}/"
    venue_name: str = "המרץ2"
    address: str = "שביל המרץ 2, תל אביב-יפו"
    city: str = "תל אביב-יפו"
    latitude: float | None = None
    longitude: float | None = None
    organizer: str = "המרץ2"
    # The rows kept: status / site_status values of a public, current listing.
    statuses: list[str] = Field(default_factory=lambda: ["upcoming"])
    # The site's type ("לייב" / "מופע" / "לילה") and department (music / theatre / night) -> a label the genres know.
    dept_labels: dict[str, str] = Field(default_factory=dict)
    type_labels: dict[str, str] = Field(default_factory=dict)
    # Tags (years dropped: "מחול 2026" -> "מחול") -> a label the genres know.
    tag_labels: dict[str, str] = Field(default_factory=dict)
    door_tier_words: list[str] = Field(default_factory=lambda: ["בדלת", "בכניסה", "בקופה"])
    free_tier_name: str = "כניסה חופשית בהרשמה"
    ticket_name: str = "כרטיס"


class Hameretz2Scraper(BaseScraper[Hameretz2Settings]):
    name = "hameretz2"
    settings_model = Hameretz2Settings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        rows = await self.get_json(urljoin(s.site_url, s.events_path), expect=list)
        events: list[ScrapedEvent] = []
        for row in rows:
            try:
                event = parse_event(row, s, self.timezone)
            except Exception as exc:  # noqa: BLE001 - one bad row must not cost the others
                self.record_failure(f"event {row.get('event_code') if isinstance(row, dict) else row!r}", exc)
                continue
            if event:
                events.append(event)
        far = datetime.max.replace(tzinfo=zone(self.timezone))
        events.sort(key=lambda e: e.start_at or far)  # nearest first (the API lists the farthest first)
        retention = RetentionSettings()
        for event in events:
            if is_current(event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known):
                yield event


def parse_time(value: Any, timezone: str) -> datetime | None:
    """The API's "2027-01-23T21:45" / "2027-02-13T21:45:00" (Israel time, no zone)."""
    text = clean_str(value)
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace(" ", "T"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=zone(timezone))


def _price(value: Any) -> Decimal | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        price = Decimal(str(value))
    except InvalidOperation:
        return None
    return price if price >= 0 else None


def _label(tag: str) -> str:
    return " ".join(_YEAR.sub(" ", tag).split())


def parse_tickets(row: dict[str, Any], s: Hameretz2Settings) -> list[TicketTier]:
    """Every ticket type; free only with the site's free-entry flag (a bare 0 is no price)."""
    if clean_str(row.get("free_entry")):
        return [TicketTier(name=s.free_tier_name, price=Decimal(0), is_free=True)]
    tiers: list[TicketTier] = []
    for t in row.get("ticket_types") or []:
        if not isinstance(t, dict):
            continue
        name = clean_str(t.get("name")) or s.ticket_name
        price = _price(t.get("price")) or None  # a 0 without the free flag: no price
        sold_out = t.get("in_stock") is False or bool(t.get("closed"))
        tiers.append(
            TicketTier(
                source_ticket_id=str(t["id"]) if t.get("id") is not None else None,
                name=name,
                price=price,
                service_fee=_price(t.get("fee")) or None,
                pay_at_door=any(w in name for w in s.door_tier_words),
                is_sold_out=sold_out,
                status=TierStatus.SOLD_OUT if sold_out else TierStatus.ON_SALE,
                remaining=t["stock"] if isinstance(t.get("stock"), int) and not sold_out else None,
            )
        )
    if not tiers and (price := _price(row.get("price"))):
        tiers.append(TicketTier(name=s.ticket_name, price=price, service_fee=_price(row.get("fee")) or None))
    return tiers


def _images(row: dict[str, Any], base: str) -> list[str]:
    urls: list[str] = []
    for meta in row.get("images_meta") or []:
        if isinstance(meta, dict) and (src := clean_str(meta.get("full") or meta.get("src"))):
            urls.append(urljoin(base, src))
    if not urls:
        urls = [urljoin(base, u) for u in row.get("images") or [] if isinstance(u, str) and u.strip()]
    return [u for u in dict.fromkeys(urls) if u.startswith(("http://", "https://"))]


def parse_event(row: dict[str, Any], s: Hameretz2Settings, timezone: str) -> ScrapedEvent | None:
    """One API row; None for a cancelled / private row, or one without a name, date or page."""
    if row.get("status") not in s.statuses or row.get("is_public") is False or row.get("sales_state") == "cancelled":
        return None
    title = clean_str(row.get("name"))
    start = parse_time(row.get("start"), timezone)
    slug = clean_str(row.get("link_slug") or row.get("event_slug"))
    url = clean_str(row.get("ticket_sale_link")) or (
        urljoin(s.site_url, s.event_path.format(slug=quote(slug))) if slug else None
    )
    code = clean_str(row.get("event_code"))
    if not title or start is None or not url or not code:
        return None
    end = parse_time(row.get("end"), timezone)
    if end is not None and end <= start:
        end = None
    kind = clean_str(row.get("type"))
    dept = clean_str(row.get("dept"))
    # The type and department only through their labels: a theatre play's type "מופע" is no concert.
    genres = [s.type_labels.get(kind or "", ""), s.dept_labels.get(dept or "", "")]
    for tag in row.get("tags") or []:
        if label := _label(str(tag)):
            genres += [label, s.tag_labels.get(label, "")]
    source_genres = [g.lower() for g in dict.fromkeys(genres) if g]
    tickets = parse_tickets(row, s)
    priced = [t.price for t in tickets if t.price is not None]
    sold_out = row.get("sales_state") == "soldout" or (bool(tickets) and all(t.is_sold_out for t in tickets))
    parts = [clean_str(row.get("short")), clean_str(row.get("promo"))]
    notices = [n for n in (clean_str(x) for x in row.get("notices") or []) if n]
    description = "\n\n".join(p for p in [*parts, "\n".join(notices)] if p) or None
    min_age = row.get("min_age")
    return ScrapedEvent(
        source=Hameretz2Scraper.name,
        source_event_id=code,
        url=url,
        title=title,
        description=description,
        start_at=start,
        end_at=end,
        venue_name=s.venue_name,
        address=s.address,
        city=s.city,
        latitude=s.latitude,
        longitude=s.longitude,
        source_genres=source_genres,
        min_age=min_age if isinstance(min_age, int) and min_age > 0 else None,
        organizer=s.organizer,
        images=_images(row, s.site_url),
        tickets=tickets,
        min_price=min(priced) if priced else None,
        max_price=max(priced) if priced else None,
        is_sold_out=sold_out,
        extra={"purchase_url": url},
    )
