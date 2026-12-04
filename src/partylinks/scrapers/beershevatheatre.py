"""Be'er Sheva Theatre (b7t.co.il) - repertoire, guest shows and children's theatre.

Sells on a Smarticket tenant (``b7t``) whose ``/api/shows`` and calendar feed are both empty, so
the generic Smarticket source finds nothing. robots.txt allows everything. Listing: the theatre's
WordPress home page and schedule page (``/לוח-הצגות/``) link every bookable performance as
``b7t.smarticket.co.il/(iframe/)event/<id>`` (~40). Details: each performance's iframe page has a
schema.org ``Event`` with name, start/end, hall, street address, one price, availability and the
artwork; the page title adds the show's category ("תיאטרון בחירה").

The iframe page says nothing about the show; the listing links each performance through its show page on the
theatre's site (``/shows/<slug>/?event_link=...event/<id>``), which has it all: the subtitle and the producing
theatre of a guest show ("תיאטרון הקאמרי"), the synopsis, the creators and the cast (an Elementor page). Each
show page is read once (~10 a run) and its text is every performance's description (none was stored before,
4.12.2026); its trailer, gallery and ticket list are left out.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from urllib.parse import quote, unquote

from selectolax.lexbor import LexborHTMLParser

from partylinks.models import ScrapedEvent, TicketTier, TierStatus
from partylinks.parsing import (
    ParseError,
    clean_str,
    has_time,
    html_to_text,
    jsonld_nodes,
    parse_iso,
    schema_types,
    to_decimal,
)
from partylinks.scrapers.base import BaseScraper, SourceSettings

_EVENT_ID = re.compile(r"smarticket\.co\.il/+(?:iframe/)?event/(\d+)")
_TITLE = re.compile(r"<title>(.*?)</title>", re.DOTALL)
# A performance's link on the listing: through its show page ("/shows/<slug>/?event_link=<the tenant's page>").
_SHOW_LINK = re.compile(
    r'href="(https?://[^"?#]+/shows/[^"?#]+/)\?event_link=[^"]*?smarticket\.co\.il/+(?:iframe/)?event/(\d+)'
)
VENUE = "תיאטרון באר שבע"


class BeerShevaTheatreSettings(SourceSettings):
    listing_urls: list[str]
    tenant_url: str  # https://b7t.smarticket.co.il


class BeerShevaTheatreScraper(BaseScraper[BeerShevaTheatreSettings]):
    name = "beershevatheatre"
    settings_model = BeerShevaTheatreSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        ids: dict[str, None] = {}
        shows: dict[str, str] = {}  # performance id -> its show page
        for index, url in enumerate(self.settings.listing_urls):
            fetch = self.get_text(quote(url, safe=":/"))  # the first page must load
            page = await (self.optional(f"listing {url}", fetch) if index else fetch)
            ids.update(dict.fromkeys(performance_ids(page or "")))
            for performance_id, show in show_pages(page or "").items():
                shows.setdefault(performance_id, show)
        self.log.debug("listed %d performances of %d shows", len(ids), len(set(shows.values())))
        texts: dict[str, str | None] = {}
        for show in dict.fromkeys(shows.values()):
            page = await self.optional(f"show {show}", self.get_text(quote(show, safe=":/%")))
            texts[show] = show_text(page) if page else None
        async for event in self.stream_isolated(list(ids), self._fetch, label=lambda i: i):
            if (show := shows.get(event.source_event_id)) and (text := texts.get(show)):
                event.description = text
            yield event

    async def _fetch(self, performance_id: str) -> ScrapedEvent | None:
        base = self.settings.tenant_url
        page = await self.get_text(f"{base}/iframe/event/{performance_id}")
        return parse_performance(page, performance_id, base, self.timezone)


def performance_ids(page_html: str) -> list[str]:
    return list(dict.fromkeys(_EVENT_ID.findall(page_html)))


def show_pages(page_html: str) -> dict[str, str]:
    """Each performance's show page on the theatre's site, by performance id."""
    return {performance_id: unquote(show) for show, performance_id in _SHOW_LINK.findall(page_html)}


# The widgets of a show page that hold its text; not its title (the event's own), buttons, trailer, gallery or
# ticket list.
_TEXT_WIDGETS = {"heading.default", "theme-post-content.default", "text-editor.default"}


def show_text(page_html: str) -> str | None:
    """A show page's words, as the page lays them out: the subtitle lines (its kind, a guest show's theatre),
    the synopsis, then each titled section ("יוצרים", "משתתפים") with its lines. A title nothing follows (the
    trailer's, the gallery's, the ticket list's) is left out."""
    root = LexborHTMLParser(page_html).css_first(".elementor-location-single")
    if root is None:
        return None
    blocks: list[str] = []
    heading: str | None = None
    subtitles: list[str] = []
    in_body = False  # past the synopsis: a heading is a section's title
    credits = False  # the last block is a section's lines ("בימוי ...", "תפאורה ...", over a few widgets)
    for widget in root.css(".elementor-widget"):
        kind = widget.attributes.get("data-widget_type") or ""
        if kind not in _TEXT_WIDGETS:
            continue
        if kind == "heading.default":
            words = " ".join(widget.text().split())
            if in_body:
                heading = words or None
            elif words:
                subtitles.append(words)
            continue
        text = html_to_text(widget.html)
        if not text:
            continue
        if not in_body:
            in_body = True
            if subtitles:
                blocks.append("\n".join(subtitles))
        if kind == "text-editor.default":  # one credit a line, one block per section
            text = "\n".join(line for line in text.splitlines() if line)
            if credits and not heading:
                blocks[-1] += f"\n{text}"
                continue
        credits = kind == "text-editor.default"
        blocks.append(f"**{heading}**\n{text}" if heading else text)
        heading = None
    return "\n\n".join(blocks) or None


def parse_performance(page_html: str, performance_id: str, base: str, timezone: str) -> ScrapedEvent | None:
    """One performance from its iframe page's Event JSON-LD; None when cancelled."""
    event = next((n for n in jsonld_nodes(page_html) if "event" in schema_types(n)), None)
    if event is None:
        raise ParseError(f"b7t {performance_id}: no Event JSON-LD")
    if str(event.get("eventStatus") or "").endswith("EventCancelled"):
        return None
    title, start = clean_str(event.get("name")), parse_iso(event.get("startDate"), timezone)
    if not title or not start:
        raise ParseError(f"b7t {performance_id}: Event without name or start")
    place = event.get("location") if isinstance(event.get("location"), dict) else {}
    offer = event.get("offers") if isinstance(event.get("offers"), dict) else {}
    price = to_decimal(offer.get("price"))
    sold_out = str(offer.get("availability") or "").endswith("SoldOut")
    page_title = _TITLE.search(page_html)
    # "<show> • תיאטרון באר שבע • <category>"
    parts = [p.strip() for p in (page_title[1] if page_title else "").split("•")]
    category = clean_str(parts[2]) if len(parts) > 2 else None
    images = event.get("image") if isinstance(event.get("image"), list) else [event.get("image")]
    return ScrapedEvent(
        source=BeerShevaTheatreScraper.name,
        source_event_id=performance_id,
        url=clean_str(offer.get("url")) or f"{base}/event/{performance_id}",
        title=title,
        description=html_to_text(event.get("description")),
        start_at=start,
        time_known=has_time(event.get("startDate")),
        end_at=parse_iso(event.get("endDate"), timezone),
        venue_name=VENUE,
        address=clean_str(place.get("streetAddress")),
        city="באר שבע",
        event_types=["theatre", *([category] if category else [])],
        organizer=VENUE,
        images=[i.replace("//uploads/", "/uploads/") for i in images if isinstance(i, str)],
        min_price=price,
        max_price=price,
        is_sold_out=sold_out,
        tickets=[TicketTier(name="כרטיס", price=price, status=TierStatus.SOLD_OUT if sold_out else TierStatus.ON_SALE)],
        extra={"hall": clean_str(place.get("name"))},
    )
