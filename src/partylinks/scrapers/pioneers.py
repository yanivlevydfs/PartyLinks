"""HaEmek Museum (pioneers.co.il, "מוזיאון העמק"), Kibbutz Yifat - the Jezreel Valley pioneers' museum: family
Saturdays and holiday days, sing-along evenings and acoustic shows, film screenings with their makers, workshops,
fairs, all in the museum.

The site is WordPress (Elementor + JetEngine). Its ``events`` post type is in wp-json (one call: ids and links,
~40 posts, most past), but the date, time and price are only on each event page: three icon-list lines (the
calendar icon "יום חמישי 3.12" / "5-11.12.26" / "יום שישי 15.5 | יום שבת 16.5", the clock "20:00 פתיחת שערים |
20:30 מתחילים", the money "50 ש"ח" / "הכניסה חופשית"), the text, the featured picture (``og:image``) and the
ticket button (a Tickchak page, a Google form). So: the wp-json list, the events sitemap and the two listing
pages (home, "אירועים ופעילויות", the upcoming ones first) give the pages, one request each.

The year is on the page only sometimes: a day without one is the first such day from 60 days before the post's
publication (Yoast's ``datePublished``). Several days on one page are one event each; a range ("6-10.12.26",
"שבת 26.9 עד שבת 3.10") is one event from its first to its last day. Undated pages (a recruitment post, a group
booking "לפי הזמנה", "ראשון - חמישי") and course series ("ימי שלישי | 6.10 | 13.10", "10 מפגשים") are skipped
quietly. Every event is in the museum: venue, address and point come from the config. robots.txt allows all.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from html import unescape
from typing import Any
from urllib.parse import unquote, urljoin, urlparse

from pydantic import Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, is_site_logo, og_image, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.text_prices import says_free

_CLOCK = re.compile(r"(?<![\d.:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])")
_YEAR = r"(?:\.(\d{4}|\d{2}))?(?![\d])"
# "16.8-31.8", "26.9 עד שבת 3.10": a range over two months.
_SPAN = re.compile(
    rf"(?<![\d.])(\d{{1,2}})\.(\d{{1,2}}){_YEAR}\.?\s*(?:[-–]|עד)\s*(?:[א-ת'\"]+\s+)*(\d{{1,2}})\.(\d{{1,2}}){_YEAR}"
)
# "5-11.12.26", "1-21.7.2026": days of one month.
_DAYS = re.compile(rf"(?<![\d.])(\d{{1,2}})\s*[-–]\s*(\d{{1,2}})\.(\d{{1,2}}){_YEAR}")
_DAY = re.compile(rf"(?<![\d.])(\d{{1,2}})\.(\d{{1,2}}){_YEAR}")
_PRICE = re.compile(r"(\d{1,4})\s*(?:₪|ש\"ח|ש״ח|שח(?![א-ת]))")
_POST_ID = re.compile(r"\bpost-(\d+)\b")
_PUBLISHED = re.compile(r'"datePublished":"(\d{4}-\d{2}-\d{2})')
_SITEMAP_LOC = re.compile(r"<loc>([^<]+)</loc>")
_ICON = {"calendar-alt": "date", "clock": "time", "money-bill-alt": "price"}


class PioneersSettings(SourceSettings):
    site_url: str = "https://pioneers.co.il"
    events_api_path: str = "/wp-json/wp/v2/events"
    sitemap_path: str = "/events-sitemap.xml"
    # Pages that link the upcoming events (read first: nearest first).
    listing_paths: list[str] = Field(default_factory=lambda: ["/", "/אירועים-ופעילויות/"])
    event_path_prefix: str = "/events/"
    title_suffix: str = " - מוזיאון העמק"
    # A date line naming these is a course's series of meetings, not an event.
    series_words: list[str] = Field(default_factory=lambda: ["ימי ", "מפגשים", "פעם ב"])
    # A clock part naming these is the doors, not the start ("20:00 פתיחת שערים | 20:30 מתחילים").
    doors_words: list[str] = Field(default_factory=lambda: ["פתיחת שערים", "פתיחת דלתות", "התכנסות"])
    # Button links that are no ticket or registration page (a flyer on Google Drive).
    not_ticket_hosts: list[str] = Field(default_factory=lambda: ["drive.google.com"])
    # The page says its tickets / places are gone.
    sold_out_words: list[str] = Field(default_factory=lambda: ["ההרשמה לאירוע זה הסתיימה", "אזלו הכרטיסים"])
    # Title word -> the words declared for it (our genres read them); the site has no categories.
    labels: dict[str, list[str]] = Field(default_factory=dict)
    # Days before the post's publication a yearless day may fall (a post written after the day it names).
    year_back_days: int = 60
    venue_name: str
    address: str
    city: str
    latitude: float | None = None
    longitude: float | None = None


@dataclass(frozen=True)
class Occurrence:
    start: datetime
    end: datetime | None
    time_known: bool


class PioneersScraper(BaseScraper[PioneersSettings]):
    name = "pioneers"
    settings_model = PioneersSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        urls: list[str] = []
        for path in s.listing_paths:
            html = await self.optional(f"listing {path}", self.get_text(s.site_url + path))
            urls += event_links(html or "", s)
        posts = await self.optional(
            "wp-json events", self.wp_rows(s.site_url + s.events_api_path, 100, {"_fields": "id,link"})
        )
        urls += [str(p["link"]) for p in posts or [] if isinstance(p, dict) and p.get("link")]
        sitemap = await self.optional("events sitemap", self.get_text(s.site_url + s.sitemap_path))
        urls += event_links(sitemap or "", s)
        pages = list(dict.fromkeys(canonical(u) for u in urls))
        if not pages:
            return
        self.log.debug("%d event pages", len(pages))
        today = datetime.now(zone(self.timezone)).date()

        async def read(url: str) -> list[ScrapedEvent]:
            return parse_page(await self.get_text(url), url, s, self.timezone, today)

        async for events in self.stream_isolated(pages, read, lambda u: f"event {unquote(u)}"):
            for event in events:
                if is_current(
                    event.start_at, event.end_at, RetentionSettings(), self.timezone, time_known=event.time_known
                ):
                    yield event


def canonical(url: str) -> str:
    """One spelling per page: percent-encoded or not, with its trailing slash."""
    url = unquote(unescape(url)).split("#")[0]
    return url if url.endswith("/") else url + "/"


def event_links(text: str, s: PioneersSettings) -> list[str]:
    """Event page links in a listing page or the sitemap (the archive ``/events/`` and its feed are none)."""
    found: list[str] = []
    for raw in [*_SITEMAP_LOC.findall(text), *re.findall(r'href="([^"]+)"', text)]:
        url = canonical(urljoin(s.site_url + "/", raw.strip()))
        parts = urlparse(url)
        if parts.hostname != urlparse(s.site_url).hostname or not parts.path.startswith(s.event_path_prefix):
            continue
        rest = parts.path[len(s.event_path_prefix) :].strip("/")
        if rest and "/" not in rest and rest != "feed":
            found.append(url)
    return found


def parse_page(html: str, url: str, s: PioneersSettings, timezone: str, today: date) -> list[ScrapedEvent]:
    """One event page -> one event per date it names; [] for a page with no date (or a course series)."""
    tree = LexborHTMLParser(html)
    body = tree.css_first('[data-elementor-type="single-page"]') or tree.body
    if body is None:
        return []
    post = _POST_ID.search(body.attributes.get("class") or "")
    title = _title(tree, body, s)
    lines = icon_lines(body)
    if not post or not title or not lines.get("date"):
        return []
    published = _PUBLISHED.search(html)
    anchor = date.fromisoformat(published.group(1)) if published else today
    found = occurrences(lines["date"], lines.get("time", ""), anchor, s, timezone)
    if not found:
        return []
    text = body.css_first(".elementor-widget-text-editor")
    description = clean_str(text.text(separator="\n")) if text else None
    tickets = price_tiers(lines.get("price", ""))
    prices = [t.price for t in tickets if t.price is not None]
    extra: dict[str, Any] = {}
    if link := ticket_link(body, s):
        extra["purchase_url"] = link
    image = og_image(html)
    images = (
        [image]
        if image and not is_site_logo(image) and not any(w in unquote(image).lower() for w in ("logo", "לוגו"))
        else []
    )
    page_text = body.text(separator=" ")
    sold_out = any(w in page_text for w in s.sold_out_words)
    declared = [w for word, words in s.labels.items() if word in title for w in words]
    events = []
    for occurrence in found:
        event_id = post.group(1) if len(found) == 1 else f"{post.group(1)}-{occurrence.start:%Y%m%d}"
        events.append(
            ScrapedEvent(
                source=PioneersScraper.name,
                source_event_id=event_id,
                url=url,
                title=title,
                description=description,
                start_at=occurrence.start,
                end_at=occurrence.end,
                time_known=occurrence.time_known,
                venue_name=s.venue_name,
                address=s.address,
                city=s.city,
                latitude=s.latitude,
                longitude=s.longitude,
                source_genres=list(dict.fromkeys(d.lower() for d in declared)),
                images=images,
                tickets=tickets,
                min_price=min(prices, default=None),
                max_price=max(prices, default=None),
                is_sold_out=sold_out,
                extra=dict(extra),
            )
        )
    return events


def _title(tree: LexborHTMLParser, body: LexborNode, s: PioneersSettings) -> str | None:
    node = tree.css_first('meta[property="og:title"]')
    title = clean_str(unescape(node.attributes.get("content") or "")) if node else None
    if title and title.endswith(s.title_suffix):
        title = title[: -len(s.title_suffix)].strip()
    if not title:
        heads = [clean_str(h.text()) for h in body.css("h2.elementor-heading-title")]
        title = heads[1] if len(heads) > 1 else None
    return title


def icon_lines(body: LexborNode) -> dict[str, str]:
    """The first calendar / clock / money line of the page's icon lists (the footer's are phone and address)."""
    lines: dict[str, str] = {}
    for item in body.css("li.elementor-icon-list-item"):
        svg = item.css_first("svg")
        classes = (svg.attributes.get("class") or "") if svg else ""
        for icon, key in _ICON.items():
            if re.search(rf"\be-fa[rs]-{icon}\b", classes) and key not in lines:
                lines[key] = clean_str(item.text(separator=" ")) or ""
    return lines


def _year(value: str | None) -> int | None:
    if not value:
        return None
    return int(value) + 2000 if len(value) == 2 else int(value)


def _day(day: str, month: str, year: int | None, anchor: date, back: int) -> date | None:
    """The day, in ``year`` or else the first such day from ``back`` days before ``anchor``."""
    try:
        if year:
            return date(year, int(month), int(day))
        found = date(anchor.year, int(month), int(day))
        return found if found >= anchor - timedelta(days=back) else date(anchor.year + 1, int(month), int(day))
    except ValueError:
        return None


def _days(text: str, anchor: date, back: int) -> list[tuple[date, date | None]]:
    """(first day, last day or None) for each day or range the date line names, in its order."""
    found: list[tuple[int, date, date | None]] = []
    taken: list[tuple[int, int]] = []

    def free(m: re.Match[str]) -> bool:
        return all(m.end() <= a or m.start() >= b for a, b in taken)

    for m in _SPAN.finditer(text):
        last = _day(m.group(4), m.group(5), _year(m.group(6)), anchor, back)
        year = _year(m.group(3)) or (last.year if last else None)
        first = _day(m.group(1), m.group(2), year, anchor, back)
        if first and last:
            first = first if first <= last else first.replace(year=first.year - 1)
            found.append((m.start(), first, last))
            taken.append(m.span())
    for m in _DAYS.finditer(text):
        if not free(m):
            continue
        last = _day(m.group(2), m.group(3), _year(m.group(4)), anchor, back)
        if last and 1 <= int(m.group(1)) < last.day:
            found.append((m.start(), last.replace(day=int(m.group(1))), last))
            taken.append(m.span())
    for m in _DAY.finditer(text):
        if free(m) and (day := _day(m.group(1), m.group(2), _year(m.group(3)), anchor, back)):
            found.append((m.start(), day, None))
    return [(first, last) for _, first, last in sorted(found, key=lambda f: f[0])]


def _clocks(text: str, s: PioneersSettings) -> list[tuple[time, time | None]]:
    """(start, end) of each part of the clock line that has a clock; the doors part only when it is alone."""
    parts: list[tuple[bool, time, time | None]] = []
    for part in text.split("|"):
        clocks = [time(int(h), int(m)) for h, m in _CLOCK.findall(part)]
        if clocks:
            end = clocks[1] if len(clocks) > 1 and clocks[1] > clocks[0] else None
            parts.append((any(w in part for w in s.doors_words), clocks[0], end))
    kept = [(start, end) for doors, start, end in parts if not doors]
    return kept or [(start, end) for _, start, end in parts[:1]]


def occurrences(date_text: str, time_text: str, anchor: date, s: PioneersSettings, timezone: str) -> list[Occurrence]:
    """The dated occurrences a page's date and clock lines give."""
    date_text = date_text.replace("/", ".")
    if any(w in date_text for w in s.series_words):
        return []
    days = _days(date_text, anchor, s.year_back_days)
    clocks = _clocks(time_text, s)
    tz = zone(timezone)
    result = []
    for index, (first, last) in enumerate(days):
        clock = clocks[index] if len(clocks) == len(days) else (clocks[0] if clocks else None)
        start_clock, end_clock = clock if clock else (time.min, None)
        start = datetime.combine(first, start_clock, tzinfo=tz)
        if last:
            end: datetime | None = datetime.combine(last, end_clock or start_clock, tzinfo=tz)
        else:
            end = datetime.combine(first, end_clock, tzinfo=tz) if end_clock else None
        result.append(Occurrence(start, end, clock is not None))
    return result


def price_tiers(text: str) -> list[TicketTier]:
    """The money line's amounts ("40 ש"ח לסדנה | 30 ש"ח כניסה"; not "50% הנחה"), or a free tier when it says
    so ("הכניסה חופשית", "ללא עלות", "חינם"). A line without either ("כמפורט מעלה") gives no price."""
    amounts = sorted({Decimal(a) for a in _PRICE.findall(text) if 0 < int(a)})
    if amounts:
        return [TicketTier(name="כרטיס", price=a) for a in amounts]
    if says_free(text):
        return [TicketTier(name="כניסה חופשית", price=Decimal(0), is_free=True)]
    return []


def ticket_link(body: LexborNode, s: PioneersSettings) -> str | None:
    """The page's ticket / registration button: the first button leading off the site."""
    site = urlparse(s.site_url).hostname
    for a in body.css("a.elementor-button"):
        href = (a.attributes.get("href") or "").strip()
        host = (urlparse(href).hostname or "").removeprefix("www.")
        if href.startswith("http") and host and host != site and host not in s.not_ticket_hosts:
            return href
    return None
