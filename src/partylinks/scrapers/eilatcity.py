"""Eilat+ (eilat.city, "אילת+ | אתר התיירות הרשמי של אילת"), the Eilat Tourism Corporation's events calendar:
the city's free "101 חוויות" activities (guided walks, birding and desert tours, beach workouts, yoga, SUP, boat
trips, workshops, meetups), festivals ("שבוע תרבות ויין"), shows at Beit Philip Murray, the musical fountain, the
Eilot council's community hikes.

An ASP.NET site with no API. ``/sitemap-events.xml`` lists every calendar day that has events
(``/events/<yyyy-mm-dd>``, 5,388 days since 2000); the run reads the days from Israel's today on, nearest first.
A day page lists that day's cards (``a.c-media-object``): the event page (``/event/<id>``), title, start hour,
place and the site's labels (a category, "הרשמה מראש", "FREE"). Cards that are no event page (the Shabbat candle
times, ``/שבתות-וחגים/...``) are skipped. Each event page is read once: its calendar line ("20/12/2026, 05:45"; a
"- 07:00" end when written), the meeting point ("נקודת מפגש: <place> - <street> | <neighbourhood>"), the Waze
link's point, the text and its notes, the gallery picture (the category's stock picture under
``/images/events/types/`` is no artwork) and the "לינק לאירוע" link (the organizer's page; registration is on the
event page itself). A parent page of a multi-day programme has no calendar line: its days are their own events.

The site gives a start hour, almost never an end: enrichment's end rule then. Free only by the card's "FREE" label
or the text ("הכניסה חופשית"); the no-show deposit of registrations (10 ₪) is no price.
"""

from __future__ import annotations

import math
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, tzinfo
from decimal import Decimal
from functools import cache
from html import unescape

from pydantic import Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, zone
from partylinks.places import PlaceIndex, israeli_places
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.text_prices import says_free, text_tickets

_DAY_LOC = re.compile(r"<loc>https?://[^<]*/events/(\d{4}-\d{2}-\d{2})</loc>")
_EVENT_ID = re.compile(r"/event/(\d+)/?$")
_CALENDAR = re.compile(
    r"(\d{1,2})/(\d{1,2})/(\d{4})\s*[,|]?\s*([01]?\d|2[0-3]):([0-5]\d)(?:\s*[-–]\s*([01]?\d|2[0-3]):([0-5]\d))?"
)
_WAZE = re.compile(r"ul\.waze\.com/ul\?ll=(-?\d+(?:\.\d+)?)%2C(-?\d+(?:\.\d+)?)")


class EilatCitySettings(SourceSettings):
    site_url: str = "https://eilat.city"
    days_sitemap_path: str = "/sitemap-events.xml"
    day_path: str = "/events/{day}"
    city: str = "אילת"
    # The city's centre and radius: a point farther out (an Arava hike) takes the locality its place names, else
    # ``region_city``.
    city_latitude: float = 29.558
    city_longitude: float = 34.952
    city_radius_km: float = 12.0
    region_city: str = "מועצה אזורית חבל אילות"
    # Meeting points the site gives without a Waze point: venue -> [lat, lon, city] (OpenStreetMap, checked by hand).
    # Timna Park is in the Eilot regional council, ~25 km north of the city, though its cards say "פארק תמנע - אילת".
    places: dict[str, tuple[float, float, str]] = Field(default_factory=dict)
    # Days read per step, nearest first: their cards, then their event pages.
    days_per_chunk: int = 7
    # Card labels that are no category: registration, the free badge.
    flag_labels: list[str] = Field(default_factory=lambda: ["הרשמה מראש", "FREE"])
    free_label: str = "FREE"
    # A card with this label is no public event: Shabbat candle-lighting times, a cancelled event.
    skip_labels: list[str] = Field(default_factory=lambda: ["שבתות וחגים", "האירוע בוטל"])
    # Category -> the words our genres read for it; a category not listed passes as it is.
    labels: dict[str, list[str]] = Field(default_factory=dict)
    # The category's stock picture, not the event's own.
    stock_image_paths: list[str] = Field(default_factory=lambda: ["/images/events/types/"])
    # Meeting points that name no place ("the exact link is sent to those who register").
    no_place_words: list[str] = Field(default_factory=lambda: ["ישלח לנרשמים", "יישלח לנרשמים", "תמסר לנרשמים"])
    # Ticket links that are a social profile, not a page of the event.
    social_hosts: list[str] = Field(default_factory=lambda: ["facebook.com", "instagram.com", "wa.me", "whatsapp.com"])


@dataclass
class Card:
    event_id: str
    url: str
    title: str
    hour: str
    place: str
    labels: list[str] = field(default_factory=list)
    free: bool = False


class EilatCityScraper(BaseScraper[EilatCitySettings]):
    name = "eilatcity"
    settings_model = EilatCitySettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        today = datetime.now(zone(self.timezone)).date()
        days = upcoming_days(await self.get_text(s.site_url + s.days_sitemap_path), today)
        self.log.info("%d calendar days from %s", len(days), today)
        retention = RetentionSettings()
        seen: set[str] = set()
        for start in range(0, len(days), s.days_per_chunk):
            chunk = days[start : start + s.days_per_chunk]
            cards: dict[str, Card] = {}
            async for found in self.stream_isolated(chunk, self._day, lambda d: f"day {d}"):
                for card in found:
                    cards.setdefault(card.event_id, card)
            todo = [c for i, c in cards.items() if i not in seen]
            seen.update(cards)
            fresh = [c for c in todo if c.event_id in self.fresh_ids]
            self.fresh_skipped += len(fresh)

            async def read(card: Card) -> ScrapedEvent | None:
                return parse_event(await self.get_text(card.url), card, s, self.timezone)

            async for event in self.stream_isolated(
                [c for c in todo if c.event_id not in self.fresh_ids], read, lambda c: f"event {c.event_id}"
            ):
                if event and is_current(event.start_at, event.end_at, retention, self.timezone):
                    yield event

    async def _day(self, day: date) -> list[Card]:
        s = self.settings
        return parse_day(await self.get_text(s.site_url + s.day_path.format(day=day.isoformat())), s)


def upcoming_days(sitemap: str, today: date) -> list[date]:
    """The calendar days the sitemap lists, from ``today`` on, nearest first."""
    days = {date.fromisoformat(d) for d in _DAY_LOC.findall(sitemap)}
    return sorted(d for d in days if d >= today)


def _text(node: LexborNode | None) -> str:
    text = node.text() if node is not None else ""
    return " ".join(unescape(text).split())


def parse_day(html: str, s: EilatCitySettings) -> list[Card]:
    """A day page's event cards, in the page's order (by hour)."""
    tree = LexborHTMLParser(html)
    cards = []
    for a in tree.css("a.c-media-object"):
        url = (a.attributes.get("href") or "").strip()
        m = _EVENT_ID.search(url)
        badges = [_text(b) for b in a.css(".badge")]
        if not m or any(b in s.skip_labels for b in badges):
            continue  # Shabbat times and other non-event cards
        cards.append(
            Card(
                event_id=m.group(1),
                url=s.site_url + f"/event/{m.group(1)}",
                title=_text(a.css_first(".c-media-object__title")),
                hour=_text(a.css_first(".c-media-object__time")),
                place=_text(a.css_first(".c-media-object__address")),
                labels=[b for b in badges if b and b not in s.flag_labels],
                free=s.free_label in badges,
            )
        )
    return cards


def split_place(place: str, s: EilatCitySettings) -> tuple[str | None, str | None]:
    """The meeting point "<place> - <street> | <neighbourhood>" -> (venue, address); none when "sent to registrants"."""
    place = clean_str(re.sub(r"^נקודת מפגש:\s*", "", place)) or ""
    if not place or any(w in place for w in s.no_place_words):
        return None, None
    venue, sep, rest = place.partition(" - ")
    address = ", ".join(p.strip() for p in rest.split("|") if p.strip()) if sep else None
    return clean_str(venue.split("|")[0]), clean_str(address)


@cache
def _localities() -> PlaceIndex:
    return PlaceIndex(list(israeli_places(500)))


def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    return 6371.0 * math.hypot(dlat, dlon)


def city_of(lat: float | None, lon: float | None, place: str, s: EilatCitySettings) -> str:
    """Eilat, unless the point lies outside the city and the place does not say Eilat ("פארק תמנע - אילת"): then
    the locality the place names, else the Eilot regional council (the Arava north of the city). Only the place is
    read: a title's "לאזור הקשתות" is no town (Azor)."""
    if lat is None or lon is None or _km(lat, lon, s.city_latitude, s.city_longitude) <= s.city_radius_km:
        return s.city
    hits = [name for _, name in _localities().find(place)]
    if s.city in hits:
        return s.city
    return hits[0] if hits else s.region_city


def _when(day: date, h: str, m: str, tz: tzinfo) -> datetime:
    return datetime.combine(day, time(int(h), int(m)), tz)


def declared(labels: list[str], s: EilatCitySettings) -> list[str]:
    words: list[str] = []
    for label in labels:
        words += s.labels.get(label, [label])
    return list(dict.fromkeys(w.lower() for w in words))


def price_tiers(text: str, free: bool) -> list[TicketTier]:
    """Free by the site's "FREE" label (an amount in its text is then an extra: "a glass of wine for 20 ₪"); else
    the prices the text writes, or free when the text says so. The registration's no-show deposit is not in the text.
    """
    free_tier = TicketTier(name="כניסה חופשית", price=Decimal(0), is_free=True)
    if free:
        return [free_tier]
    tiers = [t for t in text_tickets(text) if not t.is_free and t.price]
    return tiers if tiers else ([free_tier] if says_free(text) else [])


def parse_event(html: str, card: Card, s: EilatCitySettings, timezone: str) -> ScrapedEvent | None:
    """An event page -> its event; None for a page with no calendar line (a programme's parent page)."""
    tree = LexborHTMLParser(html)
    info = tree.css_first("section.c-biz-card__info")
    if info is None:
        return None
    points: list[tuple[str, str]] = []  # (icon class, text) per line of the data box
    for li in info.css("ul.c-data-points-list li"):
        icon = li.css_first("i")
        points.append(((icon.attributes.get("class") or "") if icon is not None else "", _text(li)))
    calendar = next((v for k, v in points if "fa-calendar" in k), "")
    m = _CALENDAR.search(calendar)
    if not m:
        return None
    tz = zone(timezone)
    day = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    start = _when(day, m.group(4), m.group(5), tz)
    end = _when(day, m.group(6), m.group(7), tz) if m.group(6) else None
    if end is not None and end <= start:
        end += timedelta(days=1)
    h1 = tree.css_first("h1")
    if h1 is not None:
        for small in h1.css("small"):
            small.decompose()
    title = _text(h1) or card.title
    place = next((v for k, v in points if "fa-map-marker" in k), "") or card.place
    venue, address = split_place(place, s)
    notes = [v for k, v in points if "fa-info" in k and v]
    paragraph = info.css_first("p.c-paragraph")
    body = html_to_text(paragraph.html) if paragraph is not None and paragraph.html else None
    subtitle = _text(tree.css_first("h2.c-page-header__subtitle"))
    description = "\n\n".join(p for p in [subtitle, body or "", *notes] if p) or None
    waze = _WAZE.search(html)
    lat = float(waze.group(1)) if waze else None
    lon = float(waze.group(2)) if waze else None
    if venue is None or (lat is not None and lon is not None and not (29.0 < lat < 33.6 and 34.0 < lon < 36.0)):
        lat = lon = None  # no meeting point named ("sent to registrants"): the pin is no place; or a blank pin
    # A known place outside the city keeps its council even when the card has its own Waze point: with the city
    # left as Eilat, the enrichment dropped Timna's point as too far from Eilat (13.12.2026: 62 events off the map).
    known = s.places.get(venue or "")
    if known is not None and lat is None:
        lat, lon = known[0], known[1]
    images = [
        u
        for img in tree.css("img.c-thumbnail-gallery__image")
        if (u := (img.attributes.get("data-lazy") or img.attributes.get("src") or "").strip()).startswith("http")
        and not any(p in u for p in s.stock_image_paths)
    ]
    link = tree.css_first('a.btn[title="לינק לאירוע"]')
    href = (link.attributes.get("href") or "").strip() if link is not None else ""
    purchase = href if href.startswith("http") and not any(h in href for h in s.social_hosts) else card.url
    tiers = price_tiers(description or "", card.free)
    prices = [t.price for t in tiers if t.price is not None and not t.is_free]
    return ScrapedEvent(
        source=EilatCityScraper.name,
        source_event_id=card.event_id,
        url=card.url,
        title=title,
        description=description,
        start_at=start,
        end_at=end,
        venue_name=venue,
        address=address,
        city=known[2] if known is not None else city_of(lat, lon, place, s),
        latitude=lat,
        longitude=lon,
        source_genres=declared(card.labels, s),
        images=list(dict.fromkeys(images)),
        tickets=tiers,
        min_price=min(prices, default=None),
        max_price=max(prices, default=None),
        extra={"purchase_url": purchase},
    )
