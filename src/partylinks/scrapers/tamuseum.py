"""Tel Aviv Museum of Art (tamuseum.org.il) - concerts, gallery talks, exhibition tours, lectures, films,
family workshops and special nights at the museum's main building and the Helena Rubinstein Pavilion.

The site's own JSON: ``/api/v2/he/events/filter/?offset=N`` (upcoming events only), grouped by day.
Its ``meta.total_count`` (~74) is short of the real count and its pages overlap (an offset counts
items, a page ends on a whole day): the offset steps by 16 until a page is empty or adds no new id
and start (~11 pages, ~150 dates). Each item has its title (with ``<i>`` tags), local start, category
(קונצרט / מפגש / סיור בתערוכה / פעילות / סרט / אירוע מיוחד) and page. A page per event (dated pages
repeat per day, read once) gives the artwork (og:image), its own ticket link on the museum's
Smarticket box office (``tickets.tamuseum.org.il/show/<id>``; show 1366 is plain admission) and its
price: the "מחיר" row of the page's details table ("₪55", or one line per ticket "<name>: ₪70"); a
series page (concerts, ``#<event>`` in the URL) has that row in each event's ``li#<event>``. The box
office's robots.txt disallows everything, so it is linked, never read. One venue: the main building (address and point in the config). The site has no robots.txt.

Exhibitions: ``/api/v2/he/exhibitions/filter/`` (one request, every current and coming exhibition, ~12:
title, page, start / end date, ``for_children`` "family", artwork sizes). An exhibition has no hours of
its own (the museum's): like a place it is one all-day listing (midnight, no end) per day it is on over
the next ``exhibition_days`` days, flagged as a place listing (one card per exhibition page, see
partylinks.placecards), under the "תערוכה" category. No purchase link: every exhibition is the same
admission ticket, and a shared link would merge them in dedup.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from pydantic import Field
from selectolax.lexbor import LexborHTMLParser

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, parse_iso, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.venues import PLACE_LISTING

_TICKETS = re.compile(r"https://tickets\.tamuseum\.org\.il/show/(\d+)")
_SHEKELS = re.compile(r"₪\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*₪")
_PRICE_ROW = "מחיר"
EXHIBITION = "תערוכה"  # the events' own category word for exhibitions (enrichment.genres.exhibitions)
FAMILY = "לכל המשפחה"  # an exhibition for children (enrichment.genres.kids)


class TaMuseumSettings(SourceSettings):
    site_url: str = "https://www.tamuseum.org.il"
    listing_path: str = "/api/v2/he/events/filter/"
    page_size: int = Field(16, ge=1)  # the offset's step
    max_pages: int = Field(50, ge=1)  # a guard only: the walk stops on an empty or all-seen page
    # The box office's admission show, linked from every page: not the event's own ticket.
    admission_shows: list[str] = Field(default_factory=lambda: ["1366"])
    exhibitions_path: str = "/api/v2/he/exhibitions/filter/"
    # An exhibition becomes one all-day listing per day it is on, this many days ahead (today included).
    exhibition_days: int = Field(7, ge=1, le=31)
    venue_name: str
    address: str
    city: str
    latitude: float | None = None
    longitude: float | None = None


class TaMuseumScraper(BaseScraper[TaMuseumSettings]):
    name = "tamuseum"
    settings_model = TaMuseumSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        unique: dict[str, ScrapedEvent] = {}  # pages overlap: one event per id and start
        for page in range(s.max_pages):
            payload = await self.get_json(
                s.site_url + s.listing_path, params={"offset": page * s.page_size}, expect=dict
            )
            found = [i for day in (payload.get("items") or {}).values() for i in day or [] if isinstance(i, dict)]
            seen = len(unique)
            unique.update((e.source_event_id, e) for i in found if (e := listing_event(i, s, self.timezone)))
            if not found or len(unique) == seen:
                break
        events = list(unique.values())
        events = [e for e in events if is_current(e.start_at, e.end_at, RetentionSettings(), self.timezone)]
        self.log.debug("listed %d upcoming events", len(events))

        pages: dict[str, str] = {}  # one request per page, shared by its dates (and a series' events)

        async def read(event: ScrapedEvent) -> ScrapedEvent:
            page_url, _, fragment = str(event.url).partition("#")
            if page_url not in pages:
                pages[page_url] = await self.get_text(page_url)
            details = page_details(pages[page_url], s.admission_shows, fragment or None)
            event.images = details["images"]
            event.tickets = details["prices"]
            if details["tickets"]:
                event.extra = {**(event.extra or {}), "purchase_url": details["tickets"]}
            return event

        async for event in self.stream_isolated(events, read, lambda e: f"event {e.source_event_id}"):
            yield event

        shows = await self.optional("exhibitions", self.get_json(s.site_url + s.exhibitions_path, expect=dict))
        today = datetime.now(zone(self.timezone)).date()
        seen_ids: set[str] = set()
        for item in (shows or {}).get("items") or []:
            if not isinstance(item, dict) or str(item.get("id")) in seen_ids:
                continue
            seen_ids.add(str(item.get("id")))
            for exhibition in exhibition_events(item, s, self.timezone, today):
                if is_current(exhibition.start_at, exhibition.end_at, RetentionSettings(), self.timezone):
                    yield exhibition


def listing_event(item: dict[str, Any], s: TaMuseumSettings, timezone: str) -> ScrapedEvent | None:
    """One listing item -> event (artwork and ticket link come from its page)."""
    title = clean_str(html_to_text(item.get("title") or ""))
    start = parse_iso(item.get("date"), timezone)
    path = clean_str(item.get("url"))
    if not title or start is None or not path:
        return None
    series = (item.get("event_series") or {}).get("title") if isinstance(item.get("event_series"), dict) else None
    return ScrapedEvent(
        source=TaMuseumScraper.name,
        source_event_id=f"{item.get('id')}:{start.isoformat()}",
        url=s.site_url + path,
        title=title,
        start_at=start,
        venue_name=s.venue_name,
        address=s.address,
        city=s.city,
        latitude=s.latitude,
        longitude=s.longitude,
        source_genres=[g for g in (clean_str(item.get("category")), clean_str(series)) if g],
    )


def _largest_image(value: Any) -> list[str]:
    """The API's artwork sizes (a list of {media_rule, url}, smallest first): the last one."""
    urls = (
        [u for i in value if isinstance(i, dict) and (u := clean_str(i.get("url")))] if isinstance(value, list) else []
    )
    return [u for u in urls[-1:] if u.startswith("http")]


def exhibition_events(item: dict[str, Any], s: TaMuseumSettings, timezone: str, today: date) -> list[ScrapedEvent]:
    """One all-day listing per day the exhibition is on, ``exhibition_days`` days from ``today``."""
    title, path = clean_str(html_to_text(item.get("title") or "")), clean_str(item.get("url"))
    try:
        opens = date.fromisoformat(str(item.get("start_date") or ""))
        closes = date.fromisoformat(str(item.get("end_date") or ""))
    except ValueError:
        return []
    if not title or not path:
        return []
    tz = zone(timezone)
    days = [today + timedelta(days=n) for n in range(s.exhibition_days)]
    family = [FAMILY] if str(item.get("for_children") or "no") not in ("no", "") else []
    subtitle = clean_str(html_to_text(item.get("subtitle") or ""))
    return [
        ScrapedEvent(
            source=TaMuseumScraper.name,
            source_event_id=f"x{item.get('id')}:{day.isoformat()}",
            url=s.site_url + path,
            title=title,
            description=subtitle,
            start_at=datetime.combine(day, time(), tz),
            venue_name=s.venue_name,
            address=s.address,
            city=s.city,
            latitude=s.latitude,
            longitude=s.longitude,
            images=_largest_image(item.get("image")),
            source_genres=[EXHIBITION, *family],
            event_types=[EXHIBITION],
            extra={PLACE_LISTING: True, "until": closes.isoformat()},
        )
        for day in days
        if opens <= day <= closes
    ]


def page_details(page_html: str, admission_shows: list[str], fragment: str | None = None) -> dict[str, Any]:
    """An event page: its artwork, its own box-office link (not the admission show) and its prices
    (on a series page, those of the event ``li#<fragment>``)."""
    tree = LexborHTMLParser(page_html)
    image = tree.css_first('meta[property="og:image"]')
    src = clean_str(image.attributes.get("content")) if image else None
    shows = [m for m in _TICKETS.finditer(page_html) if m.group(1) not in admission_shows]
    return {
        "images": [src] if src and src.startswith("http") else [],
        "tickets": shows[0].group(0) if shows else None,
        "prices": prices(tree, fragment),
    }


def prices(tree: LexborHTMLParser, fragment: str | None) -> list[TicketTier]:
    """The details table's "מחיר" row: "₪55", "140 ₪", or a line per ticket "<name>: ₪70"."""
    scope = tree.css_first(f'li[id="{fragment}"]') if fragment else tree.root
    tiers: list[TicketTier] = []
    for row in scope.css(".metadata_table__metadata") if scope else []:
        name = row.css_first(".metadata_table__metadata_name")
        content = row.css_first(".metadata_table__metadata_content")
        if not name or not content or name.text(strip=True) != _PRICE_ROW:
            continue
        lines = content.css(".metadata_table__metadata-content-inner") or [content]
        for line in lines:
            text = line.text(separator=" ", strip=True)
            if not (m := _SHEKELS.search(text)):
                continue
            price = Decimal(m.group(1) or m.group(2))
            label = clean_str(text[: m.start()].rstrip(" :")) if len(lines) > 1 else None
            tiers.append(TicketTier(name=label or "כרטיס", price=price, is_free=price == 0))
        break
    return tiers
