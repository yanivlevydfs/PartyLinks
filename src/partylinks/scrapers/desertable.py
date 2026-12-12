"""Desert Table ("שולחן במדבר", desertable.co.il): the Pithat Nitzana culinary festival of the Ramat Negev council's
community centre: chef meals, farm tours and workshops, wine evenings, a producers' market, night tours of Shivta and
Nitzana, music, over three days each winter.

One page: the festival's home page holds the whole programme (``article.day``: the day's name and "DD.MM", then per
session its clock "17:00" or "10:00-15:00", title, text, notes and either a ticket link (``tic.li`` short links and
``tickchak.co.il/<id>`` pages: Tickchak, sold by "מתנס רמת הנגב") or a map link). Then each ticket page once: its
schema.org Event gives the full start and end (with the year), the price tiers and the artwork, and its Google Maps
link the session's point and place name. A session with no ticket page takes its year from the weekday the page names
(it must match), its point from ``map_links`` (the site's own map link, measured) or is left out; its end from its
clock range, else none (enrichment's end rule). Items with no clock (the lounge, food trucks) are no sessions.

Every place is out of town in the Ramat Negev council (farms, dunes, Shivta, Nitzana youth village): the city is the
council. A 0 price is no price; free only when the notes say "כניסה חופשית". Empty between editions (``may_be_empty``).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date, datetime, time, tzinfo
from html import unescape
from typing import Any
from urllib.parse import unquote_plus

from pydantic import BaseModel, Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import ParseError, clean_str, html_to_text, jsonld_nodes, parse_iso, schema_types, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.seller_page import jsonld_tiers

_DAY = re.compile(r'<article class="day"[^>]*data-label="([^"]*)".*?</article>', re.DOTALL)
_DAY_DATE = re.compile(r'class="day__date">\s*(\d{1,2})\.(\d{1,2})\s*<')
_ITEM = re.compile(r"<li>(.*?)</li>", re.DOTALL)
_TIME = re.compile(r"<time>([^<]*)</time>")
_TITLE = re.compile(r'class="ev__title">(.*?)</h4>', re.DOTALL)
_PARA = re.compile(r"<p(?: class=\"([^\"]*)\")?>(.*?)</p>", re.DOTALL)
_HREF = re.compile(r'href="([^"]+)"')
_CLOCK = re.compile(r"\b(\d{1,2}):(\d{2})\b")
_TICKET = re.compile(r"^https?://(?:tic\.li/|(?:www\.)?tickchak\.co\.il/\d+)")
_TICKCHAK_ID = re.compile(r"tickchak\.co\.il/(\d+)")
_MAP_Q = re.compile(r'google\.com/maps\?q=(-?\d+\.\d+)%2C(-?\d+\.\d+)(?:\+%28([^"&]*)%29)?')
_FREE = re.compile(r"כניסה חופשית|ללא עלות|ללא תשלום|\bחינם\b")
_WEEKDAYS = {"שני": 0, "שלישי": 1, "רביעי": 2, "חמישי": 3, "שישי": 4, "שבת": 5, "ראשון": 6}


class MapPlace(BaseModel):
    """A map link of the site (no ticket page to read it from) -> its place and point (measured from the link)."""

    venue: str
    latitude: float
    longitude: float


class DesertableSettings(SourceSettings):
    site_url: str = "https://desertable.co.il/"
    city: str = "מועצה אזורית רמת נגב"
    # Every session: the festival. Words in the title / notes -> the words our genres read.
    base_labels: list[str] = Field(default_factory=lambda: ["festival"])
    title_labels: dict[str, list[str]] = Field(default_factory=dict)
    # Words in the session's text -> the words our genres read (a meal or a tour its title does not name).
    text_labels: dict[str, list[str]] = Field(default_factory=dict)
    # A map label in another language -> the Hebrew place name.
    venue_names: dict[str, str] = Field(default_factory=dict)
    map_links: dict[str, MapPlace] = Field(default_factory=dict)


@dataclass
class Session:
    """One programme item: its day (no year yet), clock line, title, text and links."""

    day_name: str
    day: int
    month: int
    clock: str
    title: str
    text: str | None
    notes: list[str] = field(default_factory=list)
    ticket: str | None = None
    map_link: str | None = None


def parse_program(page: str) -> list[Session]:
    """The programme's sessions in page order; an item with no clock (the lounge, food trucks) is none."""
    sessions: list[Session] = []
    for day_match in _DAY.finditer(page):
        block = day_match.group(0)
        when = _DAY_DATE.search(block)
        if not when:
            continue
        name = clean_str(unescape(day_match.group(1))) or ""
        for item in _ITEM.findall(block):
            clock = _TIME.search(item)
            title = _TITLE.search(item)
            if not clock or not title or not _CLOCK.search(clock.group(1)):
                continue
            text_parts: list[str] = []
            notes: list[str] = []
            for css, body in _PARA.findall(item):
                value = html_to_text(unescape(body))
                if not value:
                    continue
                (notes if "ev__note" in (css or "") else text_parts).append(value)
            links = [unescape(h) for h in _HREF.findall(item)]
            ticket = next((h for h in links if _TICKET.match(h)), None)
            map_link = next((h for h in links if "maps.app.goo.gl" in h or "google.com/maps" in h), None)
            sessions.append(
                Session(
                    day_name=name,
                    day=int(when.group(1)),
                    month=int(when.group(2)),
                    clock=clean_str(clock.group(1)) or "",
                    title=clean_str(html_to_text(unescape(title.group(1)))) or "",
                    text="\n\n".join(text_parts) or None,
                    notes=[n for n in notes if n.strip() and "מפות גוגל" not in n],
                    ticket=ticket,
                    map_link=map_link,
                )
            )
    return sessions


def _clocks(line: str) -> tuple[time | None, time | None]:
    found = [time(int(h), int(m)) for h, m in _CLOCK.findall(line) if int(h) < 24 and int(m) < 60]
    return (found[0] if found else None), (found[1] if len(found) > 1 else None)


def session_date(session: Session, today: date) -> date | None:
    """The year from the weekday the page names: this year or the next, the one whose date has that weekday."""
    weekday = next((n for w, n in _WEEKDAYS.items() if session.day_name.endswith(w)), None)
    for year in (today.year, today.year + 1):
        try:
            day = date(year, session.month, session.day)
        except ValueError:
            continue
        if weekday is not None and day.weekday() == weekday and day >= today.replace(day=1):
            return day
    return None


def ticket_event(page: str, url: str) -> dict[str, Any]:
    """The ticket page's own schema.org Event (the one naming its id; else the only one)."""
    events = [n for n in jsonld_nodes(page) if any("event" in t for t in schema_types(n))]
    key = _TICKCHAK_ID.search(url)
    mine = [n for n in events if key and f"/{key.group(1)}/" in str(n.get("offers"))]
    return (mine or events or [{}])[0]


def build_event(
    session: Session,
    s: DesertableSettings,
    tz: tzinfo,
    today: date,
    page: str | None = None,
    page_url: str | None = None,
) -> ScrapedEvent | None:
    """One session -> its event; None with no date or no known place."""
    ld = ticket_event(page, page_url or "") if page else {}
    start = parse_iso(ld.get("startDate"), str(tz)) if ld else None
    end = parse_iso(ld.get("endDate"), str(tz)) if ld else None
    begin, finish = _clocks(session.clock)
    if start is None:
        day = session_date(session, today)
        if day is None or begin is None:
            return None
        start = datetime.combine(day, begin, tzinfo=tz)
        end = datetime.combine(day, finish, tzinfo=tz) if finish else None
    if end is not None and end <= start:
        end = None
    venue: str | None = None
    lat = lng = None
    point = _MAP_Q.search(page or "")
    if point:
        lat, lng = float(point.group(1)), float(point.group(2))
        venue = clean_str(unquote_plus(point.group(3) or "")) or None
        venue = s.venue_names.get(venue or "", venue)
    elif session.map_link and session.map_link in s.map_links:
        known = s.map_links[session.map_link]
        venue, lat, lng = known.venue, known.latitude, known.longitude
    if lat is None or lng is None:
        return None
    notes = " ".join(session.notes)
    tiers = jsonld_tiers(page, page_url) if page else []
    if not tiers and _FREE.search(notes):
        tiers = [TicketTier(name="כניסה חופשית", price=0, currency="ILS", is_free=True)]
    prices = [t.price for t in tiers if t.price is not None]
    words = list(s.base_labels)
    named = f"{session.title} {notes}"
    for phrase, labels in s.title_labels.items():
        if phrase in named:
            words += labels
    for phrase, labels in s.text_labels.items():
        if phrase in (session.text or ""):
            words += labels
    image = ld.get("image") if ld else None
    images = [
        str(i) for i in (image if isinstance(image, list) else [image]) if isinstance(i, str) and i.startswith("http")
    ]
    key = _TICKCHAK_ID.search(page_url or "")
    slug = re.sub(r"\W+", "-", session.title)[:40]
    event_id = key.group(1) if key else f"{start:%Y%m%d%H%M}:{slug}"
    text = "\n\n".join(p for p in (session.text, *session.notes) if p) or None
    extra: dict[str, Any] = {"purchase_url": page_url.split("?", 1)[0]} if page_url else {}
    return ScrapedEvent(
        source=DesertableScraper.name,
        source_event_id=event_id,
        url=page_url.split("?", 1)[0] if page_url else s.site_url,
        title=session.title,
        description=text,
        start_at=start,
        end_at=end,
        time_known=True,
        venue_name=venue,
        city=s.city,
        latitude=lat,
        longitude=lng,
        source_genres=list(dict.fromkeys(w.lower() for w in words if w.strip())),
        images=images,
        tickets=tiers,
        min_price=min(prices) if prices else None,
        max_price=max(prices) if prices else None,
        currency="ILS",
        extra=extra,
    )


class DesertableScraper(BaseScraper[DesertableSettings]):
    name = "desertable"
    settings_model = DesertableSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        tz = zone(self.timezone)
        today = datetime.now(tz).date()
        page = await self.get_text(s.site_url)
        if 'class="program' not in page:
            raise ParseError("no programme on the page")
        sessions = parse_program(page)
        sessions.sort(key=lambda x: (session_date(x, today) or date.max, x.clock))

        async def one(session: Session) -> ScrapedEvent | None:
            if session.ticket:
                response = await self.request("GET", session.ticket)
                event = build_event(session, s, tz, today, response.text, str(response.url))
            else:
                event = build_event(session, s, tz, today)
            if event is None:
                self.log.debug("left out %s (no date or no known place)", session.title)
            return event

        async for event in self.stream_isolated(sessions, one, lambda x: f"session {x.title}"):
            if is_current(event.start_at, event.end_at, RetentionSettings(), self.timezone):
                yield event
