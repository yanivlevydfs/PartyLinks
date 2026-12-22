"""Eventati (eventati.org, إڤنتاتي) - a box office for culture in Arab society in Israel (Nazareth, Haifa,
Umm al-Fahm, Bu'eine, Daliyat al-Karmel, Jerusalem...): concerts, plays, children's shows, film screenings.

On 22.12.2026 the site moved from a Wix site to its own pages built from its Wix dashboard ("headless"): the old
``/allevents`` widget, the event sitemap and ``/he/event-details/<slug>`` answer 404. Every upcoming event is now a
card of ``/he/events`` (the Hebrew copy of ``/events``): title, category, town, venue, date and time, the lowest
price, the booking state, the poster and the slug of its page. The event page (``/he/events-details?slug=<slug>``)
is the same file for every slug, filled in the browser: nothing more to read there without the Wix API, so the card
is the event. No coordinates: the town is the card's (Hebrew) town, an Israeli one by ``localities.town_in``; a town
abroad ("עמאן") by ``abroad``. A card with no date yet ("יפורסם בהמשך") is skipped. A page that is only the
"Checking Your Request" challenge stops the run as blocked; the source goes direct (``proxied: false``).

The Wix Events page helpers below (``list_slugs``, ``sitemap_slugs``, ``parse_event``) read the Wix sites of
aspaklaria, blackowl, hamiflezet, lewinsohn and mots; eventati itself no longer uses them.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from datetime import datetime
from decimal import Decimal
from typing import Any

import httpx
from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.localities import town_in
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, jsonld_nodes, parse_iso, schema_types, to_decimal, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.ticket4u import town_at

_LOC = re.compile(r"<loc>([^<]+)</loc>\s*(?:<lastmod>([^<]+)</lastmod>)?")
_EVENT_SLUG = re.compile(r"event-details/([a-z0-9][a-z0-9-]*)")
_PRICE = re.compile(r"(\d+(?:[.,]\d+)?)")
# Wix Events status: 0 scheduled, 1 started, 2 ended, 3 canceled.
_CANCELED = 3


class Abroad(BaseModel):
    country: str  # ISO code, as the other sources write it
    timezone: str


class EventatiSettings(SourceSettings):
    site_url: str = "https://www.eventati.org"
    list_path: str = "/he/events"
    event_path: str = "/he/events-details?slug={slug}"
    # Towns abroad as the Hebrew cards write them (22.12.2026: a New Year's Eve at the W Amman).
    abroad: dict[str, Abroad] = Field(default_factory=lambda: {"עמאן": Abroad(country="JO", timezone="Asia/Amman")})
    block_marker: str = "Checking Your Request"


class EventatiScraper(BaseScraper[EventatiSettings]):
    name = "eventati"
    settings_model = EventatiSettings

    def is_blocked(self, response: httpx.Response) -> bool:
        return response.status_code == 403 and self.settings.block_marker in response.text[:3000]

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        retention = RetentionSettings()
        for event in parse_cards(await self.get_text(s.site_url + s.list_path), s, self.timezone):
            if is_current(event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known):
                yield event


def _text(card: LexborNode, selector: str) -> str | None:
    node = card.css_first(selector)
    return clean_str(node.text()) if node is not None else None


def parse_cards(page_html: str, s: EventatiSettings, timezone: str) -> list[ScrapedEvent]:
    """The events of the ``/he/events`` cards; a card without a date or a slug is left out."""
    out = []
    for card in LexborHTMLParser(page_html).css("li.event-card[data-event]"):
        if (event := _card(card, s, timezone)) is not None:
            out.append(event)
    return out


def _card(card: LexborNode, s: EventatiSettings, timezone: str) -> ScrapedEvent | None:
    link = card.css_first("a.card__link")
    href = (link.attributes.get("href") or "") if link is not None else ""
    slug = href.partition("slug=")[2].strip()
    date = (card.attributes.get("data-date") or "").strip()
    if not slug or not date:
        return None
    town = _text(card, ".event-card__city")
    abroad = s.abroad.get(town or "")
    start = datetime.fromisoformat(date).replace(tzinfo=zone(abroad.timezone if abroad else timezone))
    price = to_decimal(card.attributes.get("data-price"))
    image = card.css_first("img.card__image")
    image_url = (image.attributes.get("src") or "") if image is not None else ""
    category = _text(card, ".event-card__category")
    url = s.site_url + s.event_path.format(slug=slug)
    return ScrapedEvent(
        source="eventati",
        source_event_id=slug,
        url=url,
        title=clean_str(link.text() if link is not None else None) or slug,
        start_at=start,
        time_known=True,
        venue_name=_text(card, ".event-card__place span"),
        city=town if abroad else (town_in(town) or town),
        country=abroad.country if abroad else None,
        images=[image_url] if image_url.startswith("https://") else [],
        source_genres=[category] if category else [],
        min_price=price,
        max_price=None,
        has_free_entry=price == Decimal(0),
        is_sold_out=card.attributes.get("data-status") == "closed",
        extra={"purchase_url": url},
    )


def _objects(page_html: str, marker: str) -> Any:
    """The JSON value after the first ``marker`` in the page's Wix data. The marker ends with the value's
    opening (``"event":{"id"``): a page has other, empty ``"event":`` keys before the event's own
    (``/he/event-details/anhyar``, 27.11.2026: the first is not the event)."""
    start = page_html.find(marker)
    if start < 0:
        return None
    opening = start + marker.index(":") + 1
    try:
        value, _ = json.JSONDecoder().raw_decode(page_html, opening)
    except json.JSONDecodeError:
        return None
    return value


def list_slugs(page_html: str) -> list[str]:
    """The slugs of the events the ``/allevents`` widget lists."""
    rows = _objects(page_html, '"events":[{"id"')
    if not isinstance(rows, list):
        return list(dict.fromkeys(_EVENT_SLUG.findall(page_html)))
    return [str(r["slug"]) for r in rows if isinstance(r, dict) and r.get("slug")]


def sitemap_slugs(sitemap_xml: str, since: str) -> list[str]:
    """Event slugs of the sitemap whose page changed on or after ``since`` (YYYY-MM-DD)."""
    out = []
    for loc, lastmod in _LOC.findall(sitemap_xml):
        if (m := _EVENT_SLUG.search(loc)) and (not lastmod or lastmod[:10] >= since):
            out.append(m.group(1))
    return out


def _tiers(page_html: str) -> list[TicketTier]:
    tiers: list[TicketTier] = []
    for node in jsonld_nodes(page_html):
        if "offer" not in schema_types(node) or not node.get("name"):
            continue
        price = to_decimal(node.get("price"))
        tiers.append(
            TicketTier(
                name=str(node["name"]),
                price=price,
                currency="ILS",
                is_free=price == 0,
                is_sold_out="SoldOut" in str(node.get("availability") or ""),
            )
        )
    return tiers


def rich_text(document: Any) -> str | None:
    """Wix rich content (``{"nodes": [...]}``) as plain text: a paragraph a line, an empty paragraph a blank line,
    headings as Markdown titles, list items as bullets (partylinks.event_text lays them out). Pictures, videos
    and dividers are left out."""
    if not isinstance(document, dict):
        return None
    lines: list[str] = []

    def words(node: Any) -> str:
        if not isinstance(node, dict):
            return ""
        text = (node.get("textData") or {}).get("text") if node.get("type") == "TEXT" else None
        return str(text or "") + "".join(words(n) for n in node.get("nodes") or [])

    def block(node: Any, bullet: str = "") -> None:
        if not isinstance(node, dict):
            return
        kind = node.get("type")
        if kind in ("PARAGRAPH", "BLOCKQUOTE"):
            lines.append(f"{bullet}{words(node).strip()}" if words(node).strip() else "")
        elif kind == "HEADING":
            title = words(node).strip()
            lines.extend(["", f"**{title}**"] if title else [])
        elif kind in ("BULLETED_LIST", "ORDERED_LIST"):
            for item in node.get("nodes") or []:
                for child in (item.get("nodes") or []) if isinstance(item, dict) else []:
                    block(child, "• ")
        elif kind not in ("IMAGE", "VIDEO", "GALLERY", "DIVIDER", "GIF", "EMBED"):
            for child in node.get("nodes") or []:
                block(child, bullet)

    for node in document.get("nodes") or []:
        block(node)
    return clean_str("\n".join(lines))


def _join(*parts: str | None) -> str | None:
    """Texts one after another; a part another already holds, once."""
    out: list[str] = []
    for part in parts:
        if part and not any(part in o for o in out):
            out = [o for o in out if o not in part] + [part]
    return "\n\n".join(out) or None


def parse_event(page_html: str, url: str, timezone: str) -> ScrapedEvent | None:
    """One event page: the embedded Wix event object, its JSON-LD offers. None for a cancelled or
    undated event ("Date and time is TBD"), or a page without the event."""
    event = _objects(page_html, '"event":{"id"')
    if not isinstance(event, dict) or not event.get("id") or event.get("status") == _CANCELED:
        return None
    config = (event.get("scheduling") or {}).get("config") or {}
    if config.get("scheduleTbd") or not config.get("startDate"):
        return None
    tz = zone(config.get("timeZoneId") or timezone)
    start = parse_iso(config["startDate"])
    if start is None:
        return None
    start = start.astimezone(tz)
    end = parse_iso(config.get("endDate")) if not config.get("endDateHidden") else None
    location = event.get("location") or {}
    coordinates = location.get("coordinates") or {}
    full = location.get("fullAddress") or {}
    ld_place = next((n for n in jsonld_nodes(page_html) if "place" in schema_types(n)), {})
    ticketing = (event.get("registration") or {}).get("ticketing") or {}
    tiers = _tiers(page_html)
    prices = [t.price for t in tiers if t.price is not None]
    if not prices:  # "₪30": the widget's lowest / highest price
        for value in (ticketing.get("lowestPrice"), ticketing.get("highestPrice")):
            if (m := _PRICE.search(str(value or ""))) and (
                price := to_decimal(m.group(1).replace(",", "."))
            ) is not None:
                prices.append(price)
    image = ((event.get("mainImage") or {}).get("url")) or None
    return ScrapedEvent(
        source="eventati",
        source_event_id=str(event["id"]),
        url=url,
        title=clean_str(event.get("title")) or str(event.get("slug")),
        description=_join(clean_str(event.get("description")), rich_text(event.get("longDescription"))),
        start_at=start,
        end_at=end.astimezone(tz) if end and end > start else None,
        time_known=True,
        venue_name=clean_str((location.get("name") or "").strip(" -")),
        address=clean_str(ld_place.get("address")) or clean_str(location.get("address")),
        # The town of the pin: the page writes it in Arabic ("سخنين", "أم الفحم،"), which names no town of ours.
        city=town_at(coordinates.get("lat"), coordinates.get("lng")) or clean_str(full.get("city")),
        latitude=coordinates.get("lat") if coordinates.get("lng") is not None else None,
        longitude=coordinates.get("lng") if coordinates.get("lat") is not None else None,
        images=[image] if image else [],
        tickets=tiers,
        min_price=min(prices) if prices else None,
        max_price=max(prices) if prices else None,
        is_sold_out=bool(ticketing.get("soldOut")),
        extra={"purchase_url": url},
    )
