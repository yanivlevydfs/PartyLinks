"""4sport (4sport-live.com, "פורספורט") - a race-timing and registration platform: the coming road, trail and
night runs it registers (the Jerusalem, Tel Aviv and Eilat desert marathons, the Tavor and Crane half
marathons, the Hermon challenge, the Ashkelon and Petah Tikva night runs...), with each race's heats, start
times and prices.

The home page's "אירועים עתידיים" tab (``/?activeTab=UPCOMING_EVENTS&page=N``, 10 cards a page; 10 races on
13.12.2026, page 2 empty) is server-rendered: each card (``go(<id>)``: title, full date, the race's logo) and the
page's own ``lineInMain`` array (per race: id, name, date, sport, status, ``redirect`` and its own site). Every
page is read until one holds no card (bounded by ``max_pages``). A race whose registration 4sport runs
(``redirect: 0``) opens its registration form (``/registration/preHome2?event=<id>`` -> ``/registration/form1``):
the heats table (heat, start time, ages, price), the notes above it and, for some, "מיקום האירוע". A race whose
card sends people to its own site (``redirect: 1``: the Tel Aviv marathon, Ashkelon) is not opened (its form
answers 500 or "ההרשמה לאירוע זה הסתיימה"): its own site is the link.

The time: the earliest heat's start; a race with no heat table (the Jerusalem marathon asks the runner's
country first; a redirect race) is dated only. The place: the race's entry in ``races`` (config: venue, city
and a measured pin per race, matched on its name), else the form's "מיקום האירוע". No end on the site: the end
rule applies. Prices: each heat's price; no heat is free on the site (a bare 0 is no price).
robots.txt: none (404); the sitemap lists only result pages.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal

from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, to_decimal, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_LINES = re.compile(r"lineInMain\s*=\s*\[(.*?)\]\s*;", re.DOTALL)
_OBJECT = re.compile(r"\{(.*?)\}", re.DOTALL)
# One field of the page's JS object literal: ``comp: "4034"``, ``redirect: 0``.
_FIELD = re.compile(r"(\w+)\s*:\s*(?:\"((?:[^\"\\]|\\.)*)\"|'((?:[^'\\]|\\.)*)'|(-?\d+))")
_CLOCK = re.compile(r"^(\d{1,2}):(\d{2})$")
_CARD_ID = re.compile(r"go\(\s*['\"]?(\d+)['\"]?\s*\)")


class RacePlace(BaseModel):
    """Where one race gathers: ``match`` is a part of the race's name ("התבור")."""

    match: str
    venue_name: str | None = None
    address: str | None = None
    city: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class FourSportSettings(SourceSettings):
    site_url: str = "https://www.4sport-live.com"
    list_query: str = "/?page={page}&type=0&year=0&search=0&lan=H&activeTab=UPCOMING_EVENTS"
    form_path: str = "/registration/preHome2?event={id}&lan=H"
    image_path: str = "https://public.4sport-live.com/events/{id}/graphics/Event.png"
    max_pages: int = 30
    # The card's sport (``type``) as the site names it in its filter.
    sports: dict[str, str] = Field(
        default_factory=lambda: {"run": "ריצה", "triathlon": "טריאתלון", "bike": "אופניים", "swim": "שחייה"}
    )
    # Where each race gathers, measured (see the config block).
    races: list[RacePlace] = Field(default_factory=list)


@dataclass
class Line:
    """One race of the page's ``lineInMain`` array."""

    id: str
    title: str
    day: date
    sport: str
    status: str
    redirect: bool
    website: str | None


@dataclass
class Heat:
    name: str
    start: time | None
    price: Decimal | None


@dataclass
class Form:
    heats: list[Heat]
    location: str | None
    notes: list[str]
    closed: bool


class FourSportScraper(BaseScraper[FourSportSettings]):
    name = "foursport"
    settings_model = FourSportSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        today = datetime.now(zone(self.timezone)).date()
        lines: list[Line] = []
        for page in range(1, s.max_pages + 1):
            found = parse_lines(await self.get_text(s.site_url + s.list_query.format(page=page)))
            if not found:
                break
            lines += [line for line in found if line.id not in {x.id for x in lines}]
        coming = sorted((x for x in lines if x.status == "registration" and x.day >= today), key=lambda x: x.day)
        self.log.debug("%d coming races", len(coming))
        retention = RetentionSettings()
        async for event in self.stream_isolated(coming, self._race, label=lambda x: f"race {x.id}"):
            if event and is_current(
                event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known
            ):
                yield event

    async def _race(self, line: Line) -> ScrapedEvent | None:
        s = self.settings
        form = None
        if not line.redirect:
            form = parse_form(await self.get_text(s.site_url + s.form_path.format(id=line.id)))
        return build_event(line, form, s, self.timezone)


def _fields(block: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for m in _FIELD.finditer(block):
        value = m.group(2) if m.group(2) is not None else m.group(3) if m.group(3) is not None else m.group(4)
        out[m.group(1)] = value.replace('\\"', '"').replace("\\'", "'")
    return out


def _day(value: str) -> date | None:
    """``"19/03/27"`` (the array's date, day first) -> 19.3.2027."""
    try:
        return datetime.strptime(value.strip(), "%d/%m/%y").date()
    except ValueError:
        return None


def parse_lines(page_html: str) -> list[Line]:
    """The page's races: its ``lineInMain`` array, kept to the cards the page shows."""
    m = _LINES.search(page_html)
    if not m:
        return []
    cards = set(_CARD_ID.findall(" ".join(n.attributes.get("onclick") or "" for n in _cards(page_html))))
    lines: list[Line] = []
    for block in _OBJECT.findall(m.group(1)):
        f = _fields(block)
        ident, title, day = (f.get("comp") or "").strip(), clean_str(f.get("description")), _day(f.get("date", ""))
        if not ident or not title or not day or (cards and ident not in cards):
            continue
        lines.append(
            Line(
                id=ident,
                title=title,
                day=day,
                sport=(f.get("type") or "").strip().lower(),
                status=(f.get("status") or "").strip().lower(),
                redirect=(f.get("redirect") or "0").strip() == "1",
                website=clean_str(f.get("website")) or None,
            )
        )
    return lines


def _cards(page_html: str) -> list[LexborNode]:
    return LexborHTMLParser(page_html).css(".event-card[onclick]")


def _clock(value: str) -> time | None:
    if (m := _CLOCK.match(value.strip())) and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        return time(int(m.group(1)), int(m.group(2)))
    return None


def parse_form(page_html: str) -> Form:
    """The registration form's first step: its heats (name, start, price), "מיקום האירוע" and the notes above."""
    tree = LexborHTMLParser(page_html)
    heats: list[Heat] = []
    for row in tree.css("tr"):
        name_cell = row.css_first("td.col-heat")
        if not name_cell or not (name := clean_str(name_cell.text())):
            continue
        cells = [clean_str(c.text()) or "" for c in row.css("td.col-num")]
        start = next((c for c in (_clock(x) for x in cells) if c), None)
        price = None
        for cell in cells:
            if "₪" in cell:
                value = to_decimal(cell.replace("₪", "").strip())
                price = value if value and value > 0 else None  # a bare 0 is no price
        heats.append(Heat(name=name, start=start, price=price))
    location = None
    for row in tree.css("tr"):
        cells = [clean_str(c.text()) for c in row.css("th, td")]
        if "מיקום האירוע" in cells and (i := cells.index("מיקום האירוע")) + 1 < len(cells):
            location = cells[i + 1]
    notes: list[str] = []
    # The organizer's notes: a line above the heats ("ערכת המשתתפים לא כוללת חולצה") and the notes list below.
    for node in tree.css(".row.dir-auto label, .notes-list li"):
        text = clean_str((node.text() or "").strip(" *"))
        if text and text not in notes:
            notes.append(text)
    closed = any("ההרשמה לאירוע זה הסתיימה" in (n.text() or "") for n in tree.css("h1, h2, h3"))
    return Form(heats=heats, location=location, notes=notes, closed=closed)


def race_place(title: str, s: FourSportSettings) -> RacePlace | None:
    return next((r for r in s.races if r.match in title), None)


def _description(form: Form | None, line: Line) -> str | None:
    parts: list[str] = []
    if form:
        parts += form.notes
        if form.heats:
            parts.append("מקצים:")
            for heat in form.heats:
                bits = [heat.name]
                if heat.start:
                    bits.append(f"זינוק {heat.start.strftime('%H:%M')}")
                if heat.price is not None:
                    bits.append(f"₪{heat.price.normalize():f}")
                parts.append(" · ".join(bits))
        if form.closed:
            parts.append("ההרשמה ב-4sport הסתיימה.")
    if line.redirect and line.website:
        parts.append("ההרשמה באתר המרוץ.")
    return "\n".join(parts) or None


def build_event(line: Line, form: Form | None, s: FourSportSettings, tz: str) -> ScrapedEvent:
    """One race (its card line and, when 4sport registers it, its form) -> the event."""
    local = zone(tz)
    starts = [h.start for h in form.heats if h.start] if form else []
    if starts:
        start, known = datetime.combine(line.day, min(starts), local), True
    else:
        start, known = datetime.combine(line.day, time(0, 0), local), False
    place = race_place(line.title, s)
    tiers = [TicketTier(name=h.name, price=h.price) for h in form.heats] if form and not form.closed else []
    prices = [t.price for t in tiers if t.price is not None]
    form_url = s.site_url + s.form_path.format(id=line.id)
    url = line.website if line.redirect and line.website else form_url
    sport = s.sports.get(line.sport)
    return ScrapedEvent(
        source=FourSportScraper.name,
        source_event_id=line.id,
        url=url,
        title=line.title,
        description=_description(form, line),
        start_at=start,
        time_known=known,
        venue_name=(place.venue_name if place and place.venue_name else None) or (form.location if form else None),
        address=place.address if place else None,
        city=place.city if place else None,
        latitude=place.latitude if place else None,
        longitude=place.longitude if place else None,
        source_genres=["מרוץ", *([sport] if sport else [])],
        images=[s.image_path.format(id=line.id)],
        tickets=tiers,
        min_price=min(prices) if prices else None,
        max_price=max(prices) if prices else None,
        extra={"purchase_url": url},
    )
