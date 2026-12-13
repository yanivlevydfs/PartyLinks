"""RealTiming (realtiming.co.il, "ריל טיימינג") - a race-timing company's race calendar and registration: road,
trail and kids' runs across Israel (Or Yehuda, Rosh HaAyin, Herzliya, Kiryat Ata, the Dead Sea and Jerusalem
marathons...), registered and paid on the site itself.

``/events``, the calendar: every coming public race (12 on 13.12.2026). Not the sitemap's race pages: the ones the
calendar leaves out are closed community races ("six-2026", 16.12.2026: "המרוץ הינו לקהילת ברנר", a school's), and
the rest are past (about 50 a year, ordered by date). Each race page (``/events/<slug>``) carries a
schema.org ``SportsEvent`` (name, date, region, the open registration tiers as ``offers`` with their price), the
kicker tags (sport, surface, region: "ריצה · שטח · הנגב והערבה"), the gun time (``data-gun-at``, epoch ms), the
gathering place when published ("מקום הכינוס: ..."), a Waze link (``ll=`` or a ``/ul/h<geohash>`` point) and the
race's text. Its "פרטים מלאים" / "לוח זמנים" sub-page, when it has one, holds the timetable ("7:00 זינוק מקצה 5
ק"מ") and the gathering place: it is read too (one request more).

The time: the timetable's first start; else the gun time, unless it is the site's placeholder (``default_gun``,
07:00: Yoni's race shows 07:00 while its timetable starts at 8:30, 13.12.2026); else the date alone. The place:
the race's entry in ``races`` (config: venue, address, city and a measured pin per race, matched on its name), else
the gathering place written on the page with the Waze point. No end on the site: the end rule applies.
robots.txt: race pages, the calendar and the registration pages are open to every crawler; results, runner lists
and statistics are not read. ``Crawl-delay: 4``: the requests are spaced (``http.request_delay_seconds``).
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from datetime import date, datetime, time
from urllib.parse import unquote

from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, to_decimal, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

# "7:00זינוק מקצה 5 ק"מ", "8:30- זינוק מקצה 10 ק"מ": the clock written right before a start.
_START = re.compile(r"(\d{1,2}:\d{2})\s*[-–]?\s*זינוק")
_GATHER = re.compile(r"מקום הכינוס\s*:\s*([^.\n]{3,120})")
_GATHER_WORDS = "מקום הכינוס"
_WAZE_LL = re.compile(r"waze\.com/ul\?[^\"'\s]*?ll=(-?\d+\.\d+)(?:%2C|,)(-?\d+\.\d+)", re.IGNORECASE)
_WAZE_HASH = re.compile(r"waze\.com/ul/h([0-9b-hjkmnp-z]{7,12})\b")
_GUN = re.compile(r'data-gun-at="(\d{12,14})"')
_IMG_VAR = re.compile(r"--img:\s*url\('([^']+)'\)")
_GEOHASH = "0123456789bcdefghjkmnpqrstuvwxyz"


class RacePlace(BaseModel):
    """Where one race gathers: ``match`` is a part of the race's name ("אור יהודה")."""

    match: str
    venue_name: str | None = None
    address: str | None = None
    city: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class RealTimingSettings(SourceSettings):
    site_url: str = "https://www.realtiming.co.il"
    list_path: str = "/events"
    # The gun time the site shows when a race has none set (see the module docstring).
    default_gun: str = "07:00"
    # A sub-page whose menu name holds one of these words carries the timetable and the gathering place.
    detail_words: list[str] = Field(default_factory=lambda: ["פרטים", "לוח זמנים", "לוח הזמנים"])
    # The site's own logo as a page's picture: no artwork.
    logo_words: list[str] = Field(default_factory=lambda: ["/images/brand/"])
    # Where each race gathers, measured (see the config block).
    races: list[RacePlace] = Field(default_factory=list)


class RealTimingScraper(BaseScraper[RealTimingSettings]):
    name = "realtiming"
    settings_model = RealTimingSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        slugs = list_slugs(await self.get_text(s.site_url + s.list_path), s.site_url)
        self.log.debug("%d races in the calendar", len(slugs))
        retention = RetentionSettings()
        async for event in self.stream_isolated(slugs, self._race, label=lambda slug: f"race {slug}"):
            if event and is_current(
                event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known
            ):
                yield event

    async def _race(self, slug: str) -> ScrapedEvent | None:
        s = self.settings
        url = f"{s.site_url}/events/{slug}"
        page = await self.get_text(url)
        detail = None
        if link := detail_link(page, s):
            detail = await self.optional(f"details {slug}", self.get_text(link))
        return parse_race(page, detail, url, slug, s, self.timezone)


def _root_slug(href: str, site_url: str) -> str | None:
    """``https://.../events/<slug>`` -> ``<slug>`` (decoded); None for a race's sub-pages or another path."""
    prefix = f"{site_url}/events/"
    if not href.startswith(prefix):
        return None
    rest = href[len(prefix) :].split("?")[0].split("#")[0].strip("/")
    if not rest or "/" in rest or rest in {"map"}:
        return None
    return unquote(rest)


def list_slugs(page_html: str, site_url: str) -> list[str]:
    """The calendar page's race slugs, in its order (nearest first)."""
    found: list[str] = []
    for node in LexborHTMLParser(page_html).css("a[href]"):
        if (slug := _root_slug(node.attributes.get("href") or "", site_url)) and slug not in found:
            found.append(slug)
    return found


def detail_link(page_html: str, s: RealTimingSettings) -> str | None:
    """The race's sub-page that holds its timetable ("פרטים מלאים", "לוח זמנים"), if its menu has one."""
    for node in LexborHTMLParser(page_html).css("nav a[href]"):
        href = node.attributes.get("href") or ""
        if "/page/" in href and any(w in (node.text() or "") for w in s.detail_words):
            return href
    return None


def _sports_event(page_html: str) -> dict | None:
    for raw in re.findall(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', page_html, re.DOTALL):
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        for node in data if isinstance(data, list) else [data]:
            if isinstance(node, dict) and node.get("@type") == "SportsEvent":
                return node
    return None


def _text(page_html: str | None) -> str:
    if not page_html:
        return ""
    tree = LexborHTMLParser(page_html)
    for node in tree.css("script, style, svg, header, footer"):
        node.decompose()
    root = tree.css_first("main") or tree.body
    return re.sub(r"\s+", " ", root.text(separator=" ") if root else "")


def first_start(text: str) -> time | None:
    """The earliest start ("זינוק") of the timetable."""
    clocks = []
    for value in _START.findall(text):
        hour, minute = (int(p) for p in value.split(":"))
        if hour < 24 and minute < 60:
            clocks.append(time(hour, minute))
    return min(clocks) if clocks else None


def decode_geohash(code: str) -> tuple[float, float]:
    """A geohash (Waze's ``/ul/h<hash>`` links) -> the centre of its cell (lat, lon)."""
    lat, lon = [-90.0, 90.0], [-180.0, 180.0]
    even = True
    for char in code:
        value = _GEOHASH.index(char)
        for mask in (16, 8, 4, 2, 1):
            bounds = lon if even else lat
            mid = (bounds[0] + bounds[1]) / 2
            if value & mask:
                bounds[0] = mid
            else:
                bounds[1] = mid
            even = not even
    return (lat[0] + lat[1]) / 2, (lon[0] + lon[1]) / 2


def waze_point(*pages: str | None) -> tuple[float, float] | None:
    """The race's own Waze point: ``ll=lat,lon`` or a geohash link."""
    for page in pages:
        if not page:
            continue
        if m := _WAZE_LL.search(page):
            return float(m.group(1)), float(m.group(2))
        if m := _WAZE_HASH.search(page):
            return decode_geohash(m.group(1))
    return None


def _gun(page_html: str, tz: str) -> datetime | None:
    if m := _GUN.search(page_html):
        return datetime.fromtimestamp(int(m.group(1)) / 1000, zone(tz))
    return None


def _kicker(page_html: str) -> list[str]:
    tree = LexborHTMLParser(page_html)
    node = tree.css_first(".msx-kicker") or tree.css_first(".dossier-banner")
    if not node:
        return []
    return [t for span in node.css("span") if (t := clean_str(span.text())) and t not in {"·", "."}]


def _images(page_html: str, s: RealTimingSettings) -> list[str]:
    tree = LexborHTMLParser(page_html)
    found: list[str] = list(_IMG_VAR.findall(page_html))
    for node in tree.css("article img[src]"):
        src = node.attributes.get("src") or ""
        if src.startswith(s.site_url + "/storage/"):
            found.append(src)
    meta = tree.css_first('meta[property="og:image"]')
    if meta and (og := meta.attributes.get("content")):
        found.append(og)
    return [u for u in dict.fromkeys(found) if u.startswith("https://") and not any(w in u for w in s.logo_words)]


def _tiers(node: dict) -> list[TicketTier]:
    offers = node.get("offers") or []
    tiers: list[TicketTier] = []
    for offer in offers if isinstance(offers, list) else [offers]:
        if not isinstance(offer, dict):
            continue
        price = to_decimal(offer.get("price"))
        name = clean_str(offer.get("name")) or "הרשמה"
        # A bare 0 is no price (never free): the site names no free tier.
        tiers.append(TicketTier(name=name, price=price if price and price > 0 else None))
    return tiers


def gathering_place(page_html: str | None) -> str | None:
    """The gathering place the page writes ("מקום הכינוס: גן סאקר"), read from the smallest element naming it."""
    if not page_html:
        return None
    tree = LexborHTMLParser(page_html)
    texts = [
        n.text(separator=" ") for n in tree.css("span, p, li, td, h3, h4, strong, div") if _GATHER_WORDS in n.text()
    ]
    for value in sorted(texts, key=len):
        if m := _GATHER.search(re.sub(r"\s+", " ", value)):
            return clean_str(m.group(1))
    return None


def race_place(title: str, s: RealTimingSettings) -> RacePlace | None:
    return next((r for r in s.races if r.match in title), None)


def parse_race(
    page_html: str, detail_html: str | None, url: str, slug: str, s: RealTimingSettings, tz: str
) -> ScrapedEvent | None:
    """One race page (and its timetable sub-page) -> the race; None without a name or a date."""
    node = _sports_event(page_html)
    if not node or not (title := clean_str(node.get("name"))):
        return None
    try:
        day = date.fromisoformat(str(node.get("startDate"))[:10])
    except ValueError:
        return None
    local = zone(tz)
    start, known = datetime.combine(day, time(0, 0), local), False
    gun = _gun(page_html, tz)
    if clock := first_start(_text(detail_html)) or first_start(_text(page_html)):
        start, known = datetime.combine(day, clock, local), True
    elif gun and gun.date() == day and gun.strftime("%H:%M") != s.default_gun:
        start, known = gun, True
    region = clean_str(((node.get("location") or {}).get("address") or {}).get("addressRegion"))
    tags = [t for t in _kicker(page_html) if t != region]
    place = race_place(title, s)
    venue = (
        place.venue_name if place and place.venue_name else gathering_place(detail_html) or gathering_place(page_html)
    )
    point = (
        (place.latitude, place.longitude)
        if place and place.latitude is not None
        else waze_point(detail_html, page_html)
    )
    tiers = _tiers(node)
    prices = [t.price for t in tiers if t.price is not None]
    article = LexborHTMLParser(page_html).css_first("article")
    description = html_to_text(article.html) if article and article.html else clean_str(node.get("description"))
    organizer = clean_str((node.get("organizer") or {}).get("name"))
    heats = f"{url}/heats" if f'{url}/heats"' in page_html else url
    return ScrapedEvent(
        source=RealTimingScraper.name,
        source_event_id=slug,
        url=url,
        title=title,
        description=description,
        start_at=start,
        time_known=known,
        venue_name=venue,
        address=place.address if place else None,
        city=place.city if place else None,
        latitude=point[0] if point else None,
        longitude=point[1] if point else None,
        source_genres=["מרוץ", *tags],
        organizer=organizer if organizer and organizer.casefold() != "realtiming" else None,
        images=_images(page_html, s),
        tickets=tiers,
        min_price=min(prices) if prices else None,
        max_price=max(prices) if prices else None,
        extra={"purchase_url": heats, "region": region},
    )
