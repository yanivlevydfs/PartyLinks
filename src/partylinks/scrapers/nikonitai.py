"""Niko Nitai Theatre (nikonitai.smarticket.co.il) - a fringe theatre hall in Jaffa: plays, festivals, talks.

Its Smarticket tenant answers ``/api/shows`` and the calendar feed with ``[]``, so the generic Smarticket
source finds nothing (the same case as ``beershevatheatre``, whose JSON-LD parser this reuses). Listing:
the tenant's home page links every bookable performance as ``<slug>/?id=<id>`` (~35, upcoming only; ids
missing from it answer without an Event, old ones the header links 404). Details: each ``/event/<id>`` page has a schema.org ``Event``
with name, start/end, address, one price, availability and the artwork. No category: genres come from
the theatre itself and the title / text. No robots.txt on tenant hosts.

The page's body is read too (``page_details``, since 4.12.2026): the JSON-LD's description is one line ("הצגה על
בגידה, חברות ומחיר הנאמנות") and its price the cheapest, while the page's "פרטים נוספים" has the synopsis, the
writer, director, cast and creators, the way in and the access arrangements; its header the length, the door time
and the price range ("מחיר 45 עד 90 ₪"). The text (without its title line) is the description, the length and
door time its last lines; the range's top is the max price. Left out: the trailer, the gallery and the hall's own
directions and access lines (the same on every page; its hearing headsets read as an accessible show).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from decimal import Decimal

import httpx
from selectolax.lexbor import LexborHTMLParser

from partylinks.models import ScrapedEvent
from partylinks.parsing import clean_str, html_to_text, jsonld_nodes, schema_types, to_decimal
from partylinks.retention import RetentionSettings, is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.beershevatheatre import parse_performance

_PERFORMANCE = re.compile(r'href="[^"]*\?id=(\d+)"')
_SPACES = re.compile(r"\s+")
_HALL_SECTIONS = {"הוראות הגעה", "הסדרי נגישות"}
_AMOUNTS = re.compile(r"\d+(?:\.\d+)?")


class NikoNitaiSettings(SourceSettings):
    tenant_url: str  # https://nikonitai.smarticket.co.il
    venue_name: str
    address: str
    city: str
    latitude: float
    longitude: float


class NikoNitaiScraper(BaseScraper[NikoNitaiSettings]):
    name = "nikonitai"
    settings_model = NikoNitaiSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        ids = performance_ids(await self.get_text(self.settings.tenant_url + "/"))
        self.log.debug("listed %d performances", len(ids))
        retention = RetentionSettings()
        async for event in self.stream_isolated(ids, self._fetch, label=lambda i: i):
            if event is not None and is_current(
                event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known
            ):
                yield event

    async def _fetch(self, performance_id: str) -> ScrapedEvent | None:
        try:
            page = await self.get_text(f"{self.settings.tenant_url}/event/{performance_id}")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:  # an old show the header still links (?id=307): gone
                return None
            raise
        return parse(page, performance_id, self.settings, self.timezone)


def performance_ids(page_html: str) -> list[str]:
    return list(dict.fromkeys(_PERFORMANCE.findall(page_html)))


def parse(page_html: str, performance_id: str, s: NikoNitaiSettings, timezone: str) -> ScrapedEvent | None:
    """One performance; None for a page with no Event (a closed or unlisted id) or a cancelled one."""
    if not any("event" in schema_types(n) for n in jsonld_nodes(page_html)):
        return None
    event = parse_performance(page_html, performance_id, s.tenant_url, timezone)
    if event is None:
        return None
    text, top = page_details(page_html, event.title)
    prices = [p for p in (event.min_price, event.max_price, top) if p is not None]
    return event.model_copy(update={
        "description": text or event.description,
        "max_price": max(prices, default=None),
        "source": NikoNitaiScraper.name,
        "venue_name": s.venue_name,
        "address": s.address,
        "city": s.city,
        "latitude": s.latitude,
        "longitude": s.longitude,
        "organizer": s.venue_name,
        "event_types": ["theatre"],
        "extra": {},
    })  # fmt: skip


def page_details(page_html: str, title: str) -> tuple[str | None, Decimal | None]:
    """The page's "פרטים נוספים" text (its first line, the show's name again, left out) with the length and door
    time from its header as last lines, and the top of the header's price range ("מחיר 45 עד 90 ₪": 90).

    The hall's own sections every page ends with ("הוראות הגעה", "הסדרי נגישות") are left out: about the hall,
    not the show, and its hearing headsets ("אוזניות לאנשים לקויי שמיעה") made every play an accessible show."""
    tree = LexborHTMLParser(page_html)
    body = tree.css_first("section.txt .txt_container")
    lines: list[str] = []
    for p in body.css("p") if body is not None else []:
        # The editor's source breaks lines after each <br>: one line per <br>, not a blank one between.
        text = html_to_text(_SPACES.sub(" ", p.html or "")) or ""
        if text.rstrip(":") in _HALL_SECTIONS:
            break
        lines += text.splitlines()
    if lines and lines[0].strip() == title.strip():
        lines = lines[1:]
    facts = [clean_str(n.text()) for sel in (".show_duration", ".show_entrance_time") if (n := tree.css_first(sel))]
    blocks = ["\n".join(lines).strip(), "\n".join(f for f in facts if f)]
    price = tree.css_first(".price_range")
    amounts = [to_decimal(v) for v in _AMOUNTS.findall(price.text())] if price is not None else []
    return "\n\n".join(b for b in blocks if b) or None, max((a for a in amounts if a is not None), default=None)
