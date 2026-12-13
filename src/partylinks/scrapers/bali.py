"""Ba-Li (ba-li.co.il, "Ba-li Israel"): a Russian-language box office and producer selling its own seats to the
tours of Russian-speaking artists in Israel: concerts, plays, stand-up, children's shows, film festivals, New Year
nights, in culture halls nationwide.

Its own PHP platform (no API, no sitemap; robots.txt disallows ``/assets/``, ``/sbadmin/``, ``/storage/`` and
``/includes/``, so neither its AJAX endpoints nor its pictures are read). Each show has one server-rendered page,
``/ru/event/<id>``: the title (``h1``), the category (``input#genre``: 1 concerts, 2 theatre, 3 entertainment, 5
festivals), the description (``.desc_height``) and the schedule: one row per performance with the day, the month
and the weekday ("24 Dec Thursday" - no year), the hour, the town, the hall, the session id (``data-session``) and
either the lowest price ("От ₪130") or "Билетов нет" (sold out). The year is the first one from this year on in
which that date falls on the row's weekday (a row whose weekday matches no year is left out).

Listing: the home page (``/ru/home``) names the shows on sale; it misses some (7 of 29 on 13.12.2026), so the ids
are also scanned from ``scan_from`` to ``scan_past_last`` past the highest known one (a missing id answers a 302 to
the home page, not followed), with other sources' links to the site (``linked_urls``). One request per id.

The site's own map points (``input.hallsave``) are often empty or wrong (Petah Tikva's Beit Golda at Be'er Sheva's
point), so they are not read: the halls are matched to OpenStreetMap points in config (``halls``), the towns to
their Hebrew names (``cities``). The category id gives the genre, with words of the title (``title_words``: the
"entertainment" category holds stand-up evenings and a New Year party). A row whose place names a hotel package (the Dead Sea New Year festival's rooms) is
no performance. No end on the site: enrichment's end rule.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import date, datetime, time
from decimal import Decimal
from html import unescape
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, ConfigDict, Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, to_decimal, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10,
    "nov": 11, "dec": 12,
    "янв": 1, "фев": 2, "мар": 3, "апр": 4, "май": 5, "мая": 5, "июн": 6, "июл": 7, "авг": 8, "сен": 9,
    "окт": 10, "ноя": 11, "дек": 12,
    "ינו": 1, "פבר": 2, "מרץ": 3, "מרס": 3, "אפר": 4, "מאי": 5, "יונ": 6, "יול": 7, "אוג": 8, "ספט": 9,
    "אוק": 10, "נוב": 11, "דצמ": 12,
}  # fmt: skip
_WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
    "понедельник": 0, "вторник": 1, "среда": 2, "четверг": 3, "пятница": 4, "суббота": 5, "воскресенье": 6,
    "שני": 0, "שלישי": 1, "רביעי": 2, "חמישי": 3, "שישי": 4, "שבת": 5, "ראשון": 6,
}  # fmt: skip
_CLOCK = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
_DAY = re.compile(r"^\s*(\d{1,2})\b")
_PRICE = re.compile(r"₪\s*(\d[\d,]*(?:\.\d+)?)")
_EVENT_LINK = re.compile(r"/event/(\d+)\b")
_SITE_SUFFIX = re.compile(r"\s*-\s*Ba-li Israel\s*$", re.IGNORECASE)


class BaliHall(BaseModel):
    """A hall the site names: the words of its name (``match``, all of them) in a town -> its Hebrew name and its
    OpenStreetMap point, or its street for geocoding."""

    model_config = ConfigDict(extra="forbid")

    town: str  # the site's town, as it writes it ("Ришон-ле-Цион")
    match: list[str]
    venue: str
    address: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    city: str | None = None  # the official locality, when the site's town is a neighbourhood (Кирьят Хаим)


class BaliSettings(SourceSettings):
    site_url: str = "https://ba-li.co.il"
    home_path: str = "/ru/home"
    event_path: str = "/ru/event/{id}"
    scan_from: int = 1000  # the lowest id scanned (no id below it had a schedule on 13.12.2026)
    scan_past_last: int = 30  # ids tried past the highest known one
    # The site's town -> the official locality's Hebrew name.
    cities: dict[str, str] = Field(default_factory=dict)
    halls: list[BaliHall] = Field(default_factory=list)
    # The page's category id -> the words our genres read for it.
    genres: dict[str, list[str]] = Field(default_factory=dict)
    # A word of the title -> the words our genres read for it (the categories are broad: stand-up is "entertainment").
    title_words: dict[str, list[str]] = Field(default_factory=dict)
    sold_out_words: list[str] = Field(default_factory=lambda: ["Билетов нет", "אזלו הכרטיסים", "Sold out"])
    # A row whose place names a hotel package or room is no performance.
    package_words: list[str] = Field(default_factory=lambda: ["חבילה", "חדר", "пакет", "номер"])
    free_words: list[str] = Field(default_factory=lambda: ["бесплатно", "вход свободный", "חינם", "כניסה חופשית"])


class BaliScraper(BaseScraper[BaliSettings]):
    name = "bali"
    settings_model = BaliSettings
    link_hosts = ("ba-li.co.il",)
    reads_linked_urls = True

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        home = await self.get_text(s.site_url + s.home_path)  # the listing: its failure fails the run
        known = list(dict.fromkeys([*event_ids(home), *(i for u in self.linked_urls if (i := linked_id(u)))]))
        top = max((int(i) for i in known), default=s.scan_from)
        scanned = [str(i) for i in range(s.scan_from, top + s.scan_past_last + 1) if str(i) not in known]
        ids = known + scanned  # the listed shows first
        self.log.info("%d listed / linked ids, %d more scanned", len(known), len(scanned))
        today = datetime.now(zone(self.timezone)).date()
        retention = RetentionSettings()

        async def read(event_id: str) -> list[ScrapedEvent]:
            url = s.site_url + s.event_path.format(id=event_id)
            try:
                html = await self.get_text(url, follow_redirects=False)
            except httpx.HTTPStatusError as exc:
                if exc.response.is_redirect:  # no such id: the site sends it home
                    return []
                raise
            return parse_page(html, url, s, self.timezone, today)

        async for events in self.stream_isolated(ids, read, lambda i: f"event {i}"):
            for event in events:
                if is_current(event.start_at, event.end_at, retention, self.timezone):
                    yield event


def event_ids(html: str) -> list[str]:
    """The show ids a page links, in its order."""
    return list(dict.fromkeys(_EVENT_LINK.findall(html)))


def linked_id(url: str) -> str | None:
    """The show id of another source's link to the site ("https://ba-li.co.il/ru/event/1350"); None for others."""
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return None
    if parsed.netloc.lower().removeprefix("www.") != "ba-li.co.il":
        return None
    m = _EVENT_LINK.search(parsed.path)
    return m.group(1) if m else None


def _text(node: LexborNode | None) -> str:
    return " ".join((node.text() if node else "").split())


def parse_day(cell: str, today: date) -> tuple[datetime, bool] | None:
    """A schedule's date cell ("24 Dec Thursday 20:30") -> the start and whether its hour is given. No year on the
    site: the first year from this one in which the date falls on the cell's weekday, and not before today."""
    words = cell.replace(".", " ").split()
    m = _DAY.match(cell)
    month = next((_MONTHS[w.lower()[:3]] for w in words[1:] if w.lower()[:3] in _MONTHS), None)
    weekday = next((_WEEKDAYS[w.lower()] for w in words if w.lower() in _WEEKDAYS), None)
    if not m or month is None:
        return None
    day = None
    for year in (today.year, today.year + 1):
        try:
            candidate = date(year, month, int(m.group(1)))
        except ValueError:
            continue
        # Without a weekday only this year's date is taken: a past date must not move to next year.
        if candidate >= today and (candidate.weekday() == weekday if weekday is not None else year == today.year):
            day = candidate
            break
    if day is None:
        return None
    c = _CLOCK.search(cell)
    return datetime.combine(day, time(int(c.group(1)), int(c.group(2))) if c else time(0, 0)), c is not None


def _town(name: str) -> str:
    """One spelling of a town: the site writes "Петах-Тиква" and "Петах Тиква", "Беэр-Шева" and "Беер Шева"."""
    return " ".join(name.lower().replace("-", " ").replace("э", "е").split())


def hall_of(town: str, hall: str, s: BaliSettings) -> BaliHall | None:
    low = hall.lower()
    for known in s.halls:
        if _town(known.town) == _town(town) and all(w.lower() in low for w in known.match):
            return known
    return None


def city_of(town: str, s: BaliSettings) -> str | None:
    return next((city for name, city in s.cities.items() if _town(name) == _town(town)), None)


def title_of(tree: LexborHTMLParser) -> str | None:
    title = clean_str(unescape(_text(tree.css_first("h1"))))
    if not title:
        node = tree.css_first('meta[property="og:title"]')
        title = clean_str(unescape(node.attributes.get("content") or "")) if node else None
    return _SITE_SUFFIX.sub("", title) if title else None


def parse_page(html: str, url: str, s: BaliSettings, timezone: str, today: date) -> list[ScrapedEvent]:
    """A show's page -> one event per upcoming performance of its schedule."""
    tree = LexborHTMLParser(html)
    schedule = tree.css_first(".table.schedule")
    title = title_of(tree)
    if schedule is None or not title:
        return []  # no schedule: an ended show's page (or not a show page at all)
    show = _EVENT_LINK.search(url)
    show_id = show.group(1) if show else ""
    genre_node = tree.css_first("input#genre")
    genre_id = (genre_node.attributes.get("value") or "").strip() if genre_node else ""
    words = list(s.genres.get(genre_id, []))
    for key, extra in s.title_words.items():
        if key.lower() in title.lower():
            words += extra
    genres = list(dict.fromkeys(w.lower() for w in words))
    about = tree.css_first(".desc_height")
    description = html_to_text(about.html or "") if about is not None else None
    out: list[ScrapedEvent] = []
    for row in schedule.css(".tr"):
        when = parse_day(_text(row.css_first(".td.date")), today)
        where = row.css_first(".td.where")
        buy = row.css_first("[data-session]")
        if when is None or where is None or buy is None:
            continue
        start, time_known = when
        session = (buy.attributes.get("data-session") or "").strip()
        town = _text(where.css_first("strong"))
        place = " ".join(where.text(deep=True).split())
        hall_name = place.removeprefix(town).strip()
        if not session or any(w.lower() in hall_name.lower() for w in s.package_words):
            continue
        hall = hall_of(town, hall_name, s)
        city = (hall.city if hall and hall.city else None) or city_of(town, s)
        row_text = _text(row)
        sold_out = any(w.lower() in row_text.lower() for w in s.sold_out_words)
        price = None
        if m := _PRICE.search(row_text):
            price = to_decimal(m.group(1).replace(",", ""))
        tiers: list[TicketTier] = []
        if price is not None and price > 0:
            tiers = [TicketTier(name="כרטיס", price=price)]
        elif any(w.lower() in row_text.lower() for w in s.free_words):
            tiers = [TicketTier(name="כניסה חופשית", price=Decimal(0), is_free=True)]
        else:
            price = None  # a bare 0 is no price
        out.append(
            ScrapedEvent(
                source=BaliScraper.name,
                source_event_id=session,
                url=url,
                title=title,
                description=description,
                start_at=start.replace(tzinfo=zone(timezone)),
                time_known=time_known,
                venue_name=hall.venue if hall else (hall_name or None),
                address=hall.address if hall else None,
                city=city,
                latitude=hall.latitude if hall else None,
                longitude=hall.longitude if hall else None,
                source_genres=genres,
                tickets=tiers,
                min_price=price if tiers and not tiers[0].is_free else None,
                is_sold_out=sold_out,
                extra={"purchase_url": url, "show_id": show_id},
            )
        )
    return out
