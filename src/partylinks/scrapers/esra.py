"""ESRA (esra.org.il, the English Speaking Residents Association, head office in Herzliya): lectures, meet-the-author
evenings at its English bookshops (Ra'anana, Haifa), a documentary film club at the Herzliya Cinematheque, camera-club
outings, day trips and hikes, family activities, in English, across the country.

WordPress with its own ``em_event`` type. The events page (``events_path``, one request) holds the site's calendar as a
script array, ``eventsData``: every dated event post (150 on 13.12.2026, past ones too) with its start ("2027-02-17
19:00:00"), an end that is often wrong (before the start, or a series' last date), the page URL and a title made of the
place and the event's title ("Tsivoni Community Centre, Emek HaHula 15 ... - The Musical Magic of Andrew Lloyd Webber -
"). The wp-json rows (172) carry no date, place or text: the 22 not in the calendar are branches, clubs and programmes
with no date. Each coming event's page (one request) gives the title (h1), the subtitle (a "sold out" note), the
audience line ("Gold - for retirees"), the price line, the text, the registration form link and og:image.

The place is free text. It is read from the calendar title: a Zoom-only event is online (not stored); "TBC" / "TBD"
with no town is no place yet (not stored until it has one); a place in ``places`` (each measured: OSM / GovMap) gets
its venue and pin; any other place keeps only its town (``towns``, the English spellings the site writes), with no
venue and no pin (never guessed), and its text goes into the description: a private home, a trip's pick-up points
(the first one's town), an outdoor meeting point. A town ``towns`` lacks is found among all Israeli localities
(``partylinks.localities``); a place naming none is stored with its text and no town (16.12.2026: a tour of Bnei Brak
was lost for a town missing from the list).

Prices: "ESRA members: ₪45 | Non-members: ₪65": the non-members' price is the public one (the ticket's price), the
members' a second tier. "Complimentary" is free; a bare number or a price for a group only ("Special Price for New Olim
₪30") is no price. A page that sells a package (``package_words`` in the price line: a film series' seats, a hotel
weekend) is no single event; multi-day trips, weekly clubs and volunteer gatherings are left out (``skip_title_words``).
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from datetime import date, datetime, time
from decimal import Decimal
from html import unescape
from typing import Any

from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.localities import town_in
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, og_image, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_CALENDAR = re.compile(r"var\s+eventsData\s*=\s*(\[.*?\])\s*;", re.DOTALL)
_POST_ID = re.compile(r"\bpostid-(\d+)\b")
_APOSTROPHES = re.compile(r"[’'`´‘]")
_SPACES = re.compile(r"[\s\-–—_]+")
_MEMBERS = re.compile(
    r"(?<!non)(?<!non-)(?<!non )members?(?:\s+only)?\s*:?\s*(?:₪|nis)\s*(\d+(?:\.\d+)?)", re.IGNORECASE
)
_NON_MEMBERS = re.compile(r"non[\s-]*members?\s*:?\s*(?:₪|nis)\s*(\d+(?:\.\d+)?)", re.IGNORECASE)
_FREE = re.compile(r"\b(?:complimentary|free(?:\s+of\s+charge)?|no\s+charge)\b", re.IGNORECASE)


class EsraPlace(BaseModel):
    """A place the site names, matched when every one of ``match`` is in its folded text."""

    match: list[str]
    venue_name: str
    address: str | None = None
    city: str
    latitude: float | None = None
    longitude: float | None = None


class EsraSettings(SourceSettings):
    site_url: str = "https://www.esra.org.il"
    events_path: str = "/events/"
    places: list[EsraPlace] = Field(default_factory=list)
    # The site's spellings of towns (folded: lower case, no apostrophes, spaces for dashes) -> the town.
    towns: dict[str, str] = Field(default_factory=dict)
    # Arab-society towns (the site's spelling, or the Hebrew name): a place there is not stored.
    skip_towns: list[str] = Field(default_factory=list)
    online_words: list[str] = Field(default_factory=lambda: ["zoom", "online", "webinar", "virtual"])
    no_place_words: list[str] = Field(default_factory=lambda: ["tbc", "tbd", "to be confirmed", "to be announced"])
    # A price line naming one of these sells a package, not one event: a series' seats, a hotel weekend.
    package_words: list[str] = Field(default_factory=lambda: ["full series", "occupancy", "full board"])
    # Title words (folded) -> declared labels; every event also gets ``declared``.
    kinds: dict[str, list[str]] = Field(default_factory=dict)
    declared: list[str] = Field(default_factory=lambda: ["english speakers"])
    # The audience line's programme ("Gold") -> declared labels.
    audiences: dict[str, list[str]] = Field(default_factory=dict)
    # The registration forms' host (FormTitan): the page's other links are share buttons.
    register_hosts: list[str] = Field(default_factory=lambda: ["formtitan.com"])
    # The text says the event is for members only: not public.
    members_only_words: list[str] = Field(
        default_factory=lambda: ["members only hike", "members only event", "for members only", "for esra members only"]
    )
    # Tickets sold in pairs: the price is for two (``admits`` 2).
    pair_words: list[str] = Field(default_factory=lambda: ["sold in pairs", "pair of tickets"])
    public_tier: str = "כרטיס"
    member_tier: str = "חברי ESRA"
    free_tier: str = "כניסה חופשית"


class CalendarEntry(BaseModel):
    url: str
    start: datetime
    time_known: bool
    end: datetime | None
    label: str  # "<place> - <title> -"


class Place(BaseModel):
    venue_name: str | None = None
    address: str | None = None
    city: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    note: str | None = None  # the site's own place text, when it gives no venue


class EsraScraper(BaseScraper[EsraSettings]):
    name = "esra"
    settings_model = EsraSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        today = datetime.now(zone(self.timezone)).date()
        entries = parse_calendar(await self.get_text(s.site_url + s.events_path), self.timezone)
        coming = [e for e in coming_dates(entries, today) if not online(place_text(e.label, None) or "", s)]
        self.log.debug("%d calendar entries, %d coming in person", len(entries), len(coming))
        retention = RetentionSettings()

        async def read(entry: CalendarEntry) -> ScrapedEvent | None:
            return parse_event(entry, await self.get_text(entry.url), s, self.timezone)

        async for event in self.stream_isolated(coming, read, label=lambda e: e.url):
            if event and is_current(
                event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known
            ):
                yield event


def coming_dates(entries: list[CalendarEntry], today: date) -> list[CalendarEntry]:
    """The entries from ``today`` on, nearest first."""
    return sorted((e for e in entries if e.start.date() >= today), key=lambda e: e.start)


def fold(text: str | None) -> str:
    """Lower case, no apostrophes, one space for dashes and runs of spaces: "Ra’anana" -> "raanana"."""
    return _SPACES.sub(" ", _APOSTROPHES.sub("", unescape(text or "").lower())).strip()


def _when(value: Any, timezone: str) -> tuple[datetime, bool] | None:
    raw = clean_str(str(value or ""))
    if not raw:
        return None
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError:
        return None
    clock = moment.time()
    return moment.replace(tzinfo=zone(timezone)), clock != time(0, 0)


def parse_calendar(html: str, timezone: str) -> list[CalendarEntry]:
    """The events page's ``eventsData`` array -> one entry per dated event post."""
    match = _CALENDAR.search(html)
    if match is None:
        raise ValueError("the events page holds no eventsData calendar")
    rows = json.loads(match.group(1))
    out: list[CalendarEntry] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        url = str(row.get("url") or "").strip()
        start = _when(row.get("start"), timezone)
        if not url.startswith("http") or start is None:
            continue
        end = _when(row.get("end"), timezone)
        # The calendar's end is often wrong (before the start, a series' last date): kept only on the start's day.
        end_at = end[0] if end and end[1] and end[0].date() == start[0].date() and end[0] > start[0] else None
        out.append(
            CalendarEntry(url=url, start=start[0], time_known=start[1], end=end_at, label=str(row.get("title") or ""))
        )
    return out


def place_text(label: str, title: str | None) -> str | None:
    """The place part of a calendar title "<place> - <title> - " (None when it names none)."""
    text = re.sub(r"\s+", " ", unescape(unescape(label))).strip().rstrip("-– ").strip()
    if title:
        name = re.sub(r"\s+", " ", unescape(title)).strip()
        if text.lower().endswith(name.lower()) and len(text) > len(name):
            return clean_str(text[: len(text) - len(name)].rstrip(" -–")) or None
    if " - " not in text:
        return None
    return clean_str(text.rsplit(" - ", 1)[0]) or None


def online(place: str, s: EsraSettings) -> bool:
    """Only an online place ("Zoom"); "Herzliya Cinematheque/Zoom" is the cinema."""
    folded = fold(place)
    if not folded or not any(w in folded for w in s.online_words):
        return False
    rest = folded
    for word in s.online_words:
        rest = rest.replace(word, " ")
    return not re.search(r"[a-z֐-׿]{3,}", rest)


def _first_town(folded: str, s: EsraSettings) -> str | None:
    hits = [(m.start(), city) for name, city in s.towns.items() if (m := re.search(rf"\b{re.escape(name)}\b", folded))]
    return min(hits)[1] if hits else None


class NoPlaceError(ValueError):
    """The event has no place yet (TBC): not stored, not a failure."""


def find_place(place: str | None, s: EsraSettings) -> Place | None:
    """The place text -> venue and pin from ``places``, else its town only. None: online or an Arab-society town."""
    folded = fold(place)
    if not folded:
        raise NoPlaceError("no place")
    if online(folded, s):
        return None
    if any(re.search(rf"\b{re.escape(fold(t))}\b", folded) for t in s.skip_towns):
        return None
    folded = re.sub(r"\s*/\s*(?:zoom|online)\b", "", folded)
    for known in s.places:
        if all(fold(m) in folded for m in known.match):
            return Place(**known.model_dump(exclude={"match"}))
    city = _first_town(folded, s) or town_in(place)
    if city in s.skip_towns:
        return None
    if city is None and any(w in folded for w in s.no_place_words):
        raise NoPlaceError(f"place not set: {place!r}")
    return Place(city=city, note=clean_str(place))


def _meta(tree: LexborHTMLParser, alt: str) -> str | None:
    for item in tree.css("ul.event-meta li"):
        icon = item.css_first("img")
        if icon is not None and (icon.attributes.get("alt") or "").strip().lower() == alt:
            span = item.css_first("span")
            return clean_str(span.text(separator=" ")) if span is not None else None
    return None


def tickets(line: str | None, s: EsraSettings) -> list[TicketTier]:
    """The price line -> the public (non-members') tier and the members' tier; "Complimentary" is free."""
    text = line or ""
    if m := re.search(r"single\s+session\s*:?", text, re.IGNORECASE):  # "Full Series: ... | Single Session: ..."
        text = text[m.end() :]
    public = _NON_MEMBERS.search(text)
    member = _MEMBERS.search(text)
    tiers: list[TicketTier] = []
    if public and Decimal(public.group(1)) > 0:
        tiers.append(TicketTier(name=s.public_tier, price=Decimal(public.group(1))))
    if member and Decimal(member.group(1)) > 0:
        tiers.append(TicketTier(name=s.member_tier, price=Decimal(member.group(1))))
    if not tiers and _FREE.search(text):
        tiers.append(TicketTier(name=s.free_tier, price=Decimal(0), is_free=True))
    return tiers


def _register_link(tree: LexborHTMLParser, s: EsraSettings) -> str | None:
    """The registration form (the first one: a film's live screening before its Zoom session); no share link."""
    links = [(a.attributes.get("href") or "").strip() for a in tree.css(".event-details-wrapper a[href]")]
    links = [h for h in links if h.startswith("http")]
    form = next((h for h in links if any(host in h for host in s.register_hosts)), None)
    return form


def _text(node: LexborNode | None) -> str | None:
    return html_to_text(node.html) if node is not None and node.html else None


def _labels(title: str, audience: str | None, s: EsraSettings) -> list[str]:
    folded = fold(title)
    out = [label for word, labels in s.kinds.items() if fold(word) in folded for label in labels]
    who = fold(audience)
    out += [label for name, labels in s.audiences.items() if who.startswith(fold(name)) for label in labels]
    return list(dict.fromkeys([*s.declared, *out]))


def parse_event(entry: CalendarEntry, html: str, s: EsraSettings, timezone: str) -> ScrapedEvent | None:
    """A calendar entry and its page -> the event; None when it is online or in a town we do not list."""
    tree = LexborHTMLParser(html)
    heading = tree.css_first("h1.event-title") or tree.css_first("h1")
    title = clean_str(heading.text(separator=" ")) if heading is not None else None
    if not title:
        raise ValueError("the page has no title")
    try:
        place = find_place(place_text(entry.label, title), s)
    except NoPlaceError:
        return None
    if place is None:
        return None
    subtitle = _text(tree.css_first(".event-subtitle"))
    body = _text(tree.css_first(".event-more-text"))
    audience_node = tree.css_first("li.event-audience")
    audience = clean_str(audience_node.text(separator=" ")) if audience_node is not None else None
    price_line = _meta(tree, "price")
    if any(fold(w) in fold(price_line) for w in s.package_words):
        return None
    said = fold(f"{subtitle or ''} {body or ''}")
    if any(fold(w) in said for w in s.members_only_words):
        return None
    tiers = tickets(price_line, s)
    if any(fold(w) in said for w in s.pair_words):
        tiers = [t.model_copy(update={"admits": 2}) for t in tiers]
    if "sold out" in fold(subtitle):
        tiers = [t.model_copy(update={"is_sold_out": True}) for t in tiers]
    public = next((t.price for t in tiers if t.name != s.member_tier), None)
    where = f"Location: {place.note}" if place.note and fold(place.note) not in fold(body) else None
    description = "\n\n".join(t for t in (subtitle, where, body) if t) or None
    found = _POST_ID.search(html)
    post_id = found.group(1) if found else entry.url.rstrip("/").rsplit("/", 1)[-1]
    image = og_image(html)
    register = _register_link(tree, s)
    return ScrapedEvent(
        source=EsraScraper.name,
        source_event_id=f"{post_id}-{entry.start:%Y%m%d}",
        url=entry.url,
        title=title,
        description=description,
        start_at=entry.start,
        end_at=entry.end,
        time_known=entry.time_known,
        venue_name=place.venue_name,
        address=place.address,
        city=place.city,
        latitude=place.latitude,
        longitude=place.longitude,
        source_genres=_labels(title, audience, s),
        images=[image] if image else [],
        tickets=tiers,
        min_price=public,
        max_price=public,
        extra={"purchase_url": register or entry.url},
    )
