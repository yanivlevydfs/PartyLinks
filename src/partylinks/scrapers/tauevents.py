"""Tel Aviv University (tau.ac.il, "אוניברסיטת תל אביב"): the university's events board ("אירועים", /main-event,
under "קהל רחב > תרבות ופנאי"): the Institute for Advanced Studies' lectures open to the public ("הציבור מוזמן"),
book forums, conferences, exhibitions and cultural evenings on the Ramat Aviv campus.

A Drupal 7 view (``new_events_view``) rendered on the page: 6 occurrences a page, ``?page=N``, nearest first. Its
infinite-scroll pager is not stable (a page without a "next" link is followed by pages with new events, and pages
past the end repeat the last one), so pages are read until ``stop_after`` pages in a row add no new event (cap
``max_pages``). A row gives the event's node id (its "add to calendar" link), page, type ("הרצאה", "כנס",
"תערוכה"...), title, picture, the start and end dates and the site's price line ("ללא תשלום"). Each event page on
tau.ac.il is then read once: its schema.org microdata start (``startDate``), the date line with the end hour
("21 בדצמבר 2026, 12:00 - 13:10"), the place (a room and a building on the campus) and the whole text.

Left out: open days, info meetings, careers fairs, hackathons, ceremonies (``skip_types``), events whose start date
is before today (a running exhibition or a weekly slot: not an event of that day), online events (YouTube, Zoom).
Rows that link off the site (the libraries' exhibitions on soclib.tau.ac.il) have no page here: the row alone.
Free only when the site's price line says so; otherwise no price (the site states none). The campus buildings are
pinned from OSM (``buildings``); robots.txt asks for 10 s between requests.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import date, datetime, time, tzinfo
from decimal import Decimal
from urllib.parse import urljoin, urlsplit

from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import ParseError, clean_str, html_to_text, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_ID = re.compile(r"event_id=(\d+)")
_DMY = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")
_CLOCK = re.compile(r"\b(\d{1,2}):(\d{2})\b")
_ONLINE = re.compile(r"youtube|zoom|יוטיוב|זום|מקוון|אונליין|online", re.IGNORECASE)


class Building(BaseModel):
    venue_name: str
    latitude: float
    longitude: float


class TauEventsSettings(SourceSettings):
    site_url: str = "https://www.tau.ac.il"
    listing_path: str = "/main-event"
    max_pages: int = Field(40, ge=1)  # a stop for the pager that never ends (pages past the end repeat)
    stop_after: int = Field(2, ge=1)  # pages in a row that add no new event end the listing
    # Types that are not public events: open days, info meetings, careers, hackathons, ceremonies.
    skip_types: list[str] = Field(default_factory=lambda: ["יום פתוח", "יום היכרות", "קריירה", "האקתון", "טקס"])
    free_words: list[str] = Field(default_factory=lambda: ["ללא תשלום", "הכניסה חופשית", "כניסה חופשית", "חינם"])
    # A word of the event page's place -> the building's name and OSM point.
    buildings: dict[str, Building] = Field(default_factory=dict)
    venue_name: str = "אוניברסיטת תל אביב"
    city: str = "תל אביב"


class TauEventsScraper(BaseScraper[TauEventsSettings]):
    name = "tauevents"
    settings_model = TauEventsSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        tz = zone(self.timezone)
        today = datetime.now(tz).date()
        rows: dict[str, LexborNode] = {}
        idle = 0
        for page in range(s.max_pages):
            url = s.site_url + s.listing_path + (f"?page={page}" if page else "")
            found = parse_listing(await self.get_text(url))
            new = [(key, row) for key, row in found if key not in rows]
            rows.update(new)
            idle = 0 if new else idle + 1
            if not found or idle >= s.stop_after:
                break
        self.log.debug("listed %d events", len(rows))
        for key, row in rows.items():
            try:
                event = parse_row(key, row, s, tz, today)
            except (ParseError, ValueError) as exc:
                self.record_failure(f"event {key}", exc)
                continue
            if event is None:
                continue
            if urlsplit(str(event.url)).netloc == urlsplit(s.site_url).netloc:
                page_html = await self.optional(f"{event.url} page", self.get_text(str(event.url)))
                if page_html and not add_page(event, page_html, s, tz):
                    continue  # an online event
            if not is_current(event.start_at, event.end_at, RetentionSettings(), self.timezone):
                continue
            yield event


def parse_listing(page_html: str) -> list[tuple[str, LexborNode]]:
    """The page's rows as (node id, row), in the page's order."""
    out = []
    for row in LexborHTMLParser(page_html).css(".view-new-events-view .views-row"):
        cal = row.css_first(".add_to_calendar a")
        found = _ID.search(cal.attributes.get("href") or "") if cal else None
        if found:
            out.append((found.group(1), row))
    return out


def _text(node: LexborNode, selector: str) -> str | None:
    found = node.css_first(selector)
    return clean_str(found.text()) if found else None


def _day(value: str | None) -> date | None:
    found = _DMY.search(value or "")
    if not found:
        return None
    day = date(int(found.group(3)), int(found.group(2)), int(found.group(1)))
    return None if day.year < 2000 else day  # "01/01/1970": no end date


def _is_free(text: str | None, s: TauEventsSettings) -> bool:
    return text is not None and any(word in text for word in s.free_words)


def parse_row(key: str, row: LexborNode, s: TauEventsSettings, tz: tzinfo, today: date) -> ScrapedEvent | None:
    kind = _text(row, ".event_type")
    if kind in s.skip_types:
        return None
    title = _text(row, ".title")
    start_day = _day(_text(row, ".start_event"))
    link = row.css_first(".title a") or row.css_first("a")
    href = clean_str(link.attributes.get("href")) if link else None
    if not title or start_day is None or not href:
        raise ParseError("row without title, start date or page")
    if start_day < today:
        return None  # a running exhibition or a weekly slot that began before today
    clocks = [(int(h), int(m)) for h, m in _CLOCK.findall(_text(row, ".event_time") or "")]
    # The row writes "end-start" ("12:00-10:30" for 10:30-12:00); the event page has the true pair.
    start_clock = min(clocks) if clocks else None
    start = datetime.combine(start_day, time(*start_clock) if start_clock else time(0, 0), tz)
    end_day = _day(_text(row, ".end_event"))
    end = None
    if len(clocks) > 1 and (end_day is None or end_day == start_day):
        end = datetime.combine(start_day, time(*max(clocks)), tz)
    image = row.css_first(".content-image img")
    image_url = clean_str(image.attributes.get("src")) if image else None
    price_line = " ".join(t for t in (_text(row, ".price"), _text(row, ".marketing-text")) if t)
    body = _text(row, ".body_content_event")
    return ScrapedEvent(
        source="tauevents",
        source_event_id=key,
        url=urljoin(s.site_url + "/", href),
        title=title,
        description=body,
        start_at=start,
        end_at=end,
        time_known=start_clock is not None,
        venue_name=s.venue_name,
        city=s.city,
        source_genres=[kind.lower()] if kind else [],
        images=[urljoin(s.site_url + "/", image_url)] if image_url else [],
        tickets=[TicketTier(name="ללא תשלום", price=Decimal(0), is_free=True)] if _is_free(price_line, s) else [],
    )


def add_page(event: ScrapedEvent, page_html: str, s: TauEventsSettings, tz: tzinfo) -> bool:
    """The event page's start, end, place and whole text. False when the event is online (no place)."""
    tree = LexborHTMLParser(page_html)
    place = None
    node = tree.css_first('.event-information [itemprop="address"]')
    if node is not None:
        place = clean_str(node.text())
    if place and _ONLINE.search(place):
        return False
    meta = tree.css_first('.event-information meta[itemprop="startDate"]')
    started = clean_str(meta.attributes.get("content")) if meta else None
    if started:
        start = datetime.strptime(started, "%Y-%m-%d %H:%M").replace(tzinfo=tz)
        event.start_at, event.time_known = start, True
        line = tree.css_first(".event-information .date")
        clocks = _CLOCK.findall(line.text() if line else "")
        event.end_at = None
        if len(clocks) > 1:
            end = datetime.combine(start.date(), time(int(clocks[1][0]), int(clocks[1][1])), tz)
            event.end_at = end if end > start else None
    if place:
        building = next((b for word, b in s.buildings.items() if word in place), None)
        if building:
            event.venue_name = building.venue_name
            event.latitude, event.longitude = building.latitude, building.longitude
        event.address = f"{place}, {s.venue_name}"
    price = tree.css_first('.event-information [itemprop="price"]')
    if not event.tickets and price is not None and _is_free(price.text(), s):
        event.tickets = [TicketTier(name="ללא תשלום", price=Decimal(0), is_free=True)]
    parts = []
    for selector in (".node-event .body", ".event_description"):
        found = tree.css_first(selector)
        if found is not None and (text := html_to_text(found.html)):
            parts.append(text)
    if parts:
        event.description = "\n\n".join(parts)
    return True
