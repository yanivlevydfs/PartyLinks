"""Hansen House (hansen.co.il, "בית הנסן"), Gdalyahu Alon 14, Jerusalem - the former leper hospital, now a centre
for design, art and technology: exhibitions (its own and the Mamuta art and research centre's), parties in the
attic, fairs, study days, tours and festivals.

WordPress with its own ``event`` type (not in wp-json). One page lists every event the site ever had
(``/ארועים-ותערוכות/``, ~820 cards on 13.12.2026): "עכשיו בבית הנסן" (now), "בקרוב" (coming) and "ארכיון" (past).
A card links the event page (``data-id`` = the post id) and gives its first and last day ("03.12.2026" -
"01.04.2027"); a card without days (the permanent historical exhibition, the café, tours "בתיאום מראש") is no
event. Cards whose last day is today or later are read; so are the event pages that no dated card links (a
"title only" card such as LevelUp 2, 8-10.12.2026): the event sitemap's pages changed within ``sitemap_days``.

Each event page (one request) shows every event in a slideshow; its own slide (``data-page-id`` = the page's post
id) gives the title, the line above it and the date lines ("יום רביעי, 27.5.2026, פתיחת דלתות: 20:00",
"שלישי-חמישי, 8-10.12.26 / מדי יום בין 19:00-12:00", "1.4.2027-3.12.2026" typed right to left). Days of up to
``max_days`` in a row are one event each, with the line's hours. A longer run is an exhibition: like a place, one
listing per day it is open over the next ``exhibition_days`` days, from opening to closing time, read from the
page's own opening hours ("שעות פתיחת הגלריה: ראשון: סגור / שני-חמישי: 18:00-10:00"); an exhibition page without
hours (the Mamuta centre's "עור פנימי", 13.12.2026) is not listed, since an "open today" card must be true. The
page's two columns give the text and the price ("הכניסה חופשית", "40 ₪"); a link to a box office
(``ticket_hosts``) is the purchase link, else the page itself (an exhibition has none: one shared admission would
merge them in dedup). No categories (the site's two event categories hold a handful of old posts): an exhibition
is labelled "תערוכה", the text names the rest. robots.txt allows all; ~5 requests a run.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from urllib.parse import unquote, urlsplit

from pydantic import Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent
from partylinks.parsing import clean_str, html_to_text, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.text_prices import text_tickets
from partylinks.venues import PLACE_LISTING

_DATE = r"(?<![\d.:/])(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})(?![\d:])"
_FULL_RANGE = re.compile(_DATE + r"\s*[-–—]\s*" + _DATE)  # 3.12.2026-1.4.2027 (or typed right to left)
_DAY_RANGE = re.compile(r"(?<![\d.:/])(\d{1,2})\s*[-–—]\s*" + _DATE)  # 8-10.12.26
_SINGLE = re.compile(_DATE)
_CLOCK_RANGE = re.compile(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)\s*[-–—]\s*([01]?\d|2[0-3]):([0-5]\d)(?![\d:])")
_CLOCK = re.compile(r"(?<![\d:.])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])")
_POST_ID = re.compile(r"\bpostid-(\d+)\b")
_EXHIBITION = re.compile(r"תערוכ")
_SITEMAP_ENTRY = re.compile(r"<loc>([^<]+)</loc>\s*<lastmod>([^<]+)</lastmod>")
# Sunday first, as the site writes its week; the value is date.weekday().
_WEEKDAYS = {"ראשון": 6, "שני": 0, "שלישי": 1, "רביעי": 2, "חמישי": 3, "שישי": 4, "שבת": 5}
_WEEK_ORDER = [6, 0, 1, 2, 3, 4, 5]
_DAY_NAME = "(" + "|".join(_WEEKDAYS) + ")"
# "שני-חמישי: 18:00-10:00" (typed right to left), "ראשון: סגור"
_HOURS_LINE = re.compile(
    rf"(?<![א-ת]){_DAY_NAME}(?:\s*[-–]\s*{_DAY_NAME})?\s*:\s*(?:([01]?\d|2[0-3]):([0-5]\d)\s*[-–]\s*([01]?\d|2[0-3]):([0-5]\d)|סגור)"
)
EXHIBITION = "תערוכה"  # the category word of enrichment.genres.exhibitions

Week = dict[int, tuple[time, time]]  # date.weekday() -> (opens, closes); a missing day is closed


class HansenSettings(SourceSettings):
    site_url: str = "https://hansen.co.il"
    events_path: str = "/%d7%90%d7%a8%d7%95%d7%a2%d7%99%d7%9d-%d7%95%d7%aa%d7%a2%d7%a8%d7%95%d7%9b%d7%95%d7%aa/"
    sitemap_path: str = "/event-sitemap.xml"
    # Event pages no dated card links are read when the sitemap says they changed within this many days.
    sitemap_days: int = 90
    # Up to this many days in a row are one event a day; a longer run is an exhibition.
    max_days: int = 7
    # An exhibition is one listing per open day over this many days from today.
    exhibition_days: int = Field(7, ge=1, le=31)
    # Box offices whose link on a page is the event's purchase link (a Google form is registration, not one).
    ticket_hosts: list[str] = Field(
        default_factory=lambda: [
            "eventer.co.il",
            "smarticket.co.il",
            "tickchak.co.il",
            "go-out.co",
            "lineup.co.il",
            "eventbrite.com",
            "fln.co.il",
        ]
    )
    venue_name: str
    address: str
    city: str
    latitude: float | None = None
    longitude: float | None = None


@dataclass(frozen=True)
class Card:
    post_id: str
    url: str
    title: str
    first: date | None
    last: date | None
    image: str | None


class HansenScraper(BaseScraper[HansenSettings]):
    name = "hansen"
    settings_model = HansenSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        today = datetime.now(zone(self.timezone)).date()
        cards = parse_listing(await self.get_text(s.site_url + s.events_path))
        coming = sorted(
            (c for c in cards if c.first and c.last and c.last >= today),
            key=lambda c: (c.first or today, c.post_id),
        )
        linked = {_key(c.url) for c in cards if c.first}
        extra: list[str] = []
        sitemap = await self.optional("event sitemap", self.get_text(s.site_url + s.sitemap_path))
        if sitemap:
            extra = [u for u in sitemap_pages(sitemap, today, s.sitemap_days) if _key(u) not in linked]
        self.log.debug("%d coming cards, %d sitemap pages no dated card links", len(coming), len(extra))
        by_url: dict[str, Card | None] = {c.url: c for c in coming} | {u: None for u in extra}
        retention = RetentionSettings()

        async def read(url: str) -> list[ScrapedEvent]:
            return parse_page(await self.get_text(url), url, by_url[url], s, self.timezone, today)

        async for events in self.stream_isolated(list(by_url), read, label=lambda u: unquote(u)):
            for event in events:
                if is_current(event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known):
                    yield event


def _key(url: str) -> str:
    """A page's path, decoded and without the trailing slash (cards and the sitemap spell it differently)."""
    return unquote(urlsplit(url).path).rstrip("/")


def _day(d: str, m: str, y: str) -> date | None:
    year = int(y) + (2000 if len(y) == 2 else 0)
    try:
        return date(year, int(m), int(d))
    except ValueError:
        return None


def _text(node: LexborNode | None) -> str:
    return node.text().strip() if node is not None else ""


def parse_listing(html: str) -> list[Card]:
    """Every card of the events page that links an event page; first / last day when the card gives them."""
    tree = LexborHTMLParser(html)
    out: list[Card] = []
    for a in tree.css("nav.event-list a.event-list-item[href][data-id]"):
        url = (a.attributes.get("href") or "").strip()
        post_id = (a.attributes.get("data-id") or "").strip()
        title = clean_str(_text(a.css_first(".event-description .news-events-title")))
        if not url or not post_id or not title:
            continue
        first = _SINGLE.search(_text(a.css_first(".event-description .start-date")))
        last = _SINGLE.search(_text(a.css_first(".event-description .end-date")))
        img = a.css_first("img[src]")
        src = (img.attributes.get("src") or "").strip() if img is not None else ""
        out.append(
            Card(
                post_id=post_id,
                url=url,
                title=title,
                first=_day(*first.groups()) if first else None,
                last=_day(*last.groups()) if last else None,
                image=src if src.startswith("http") else None,
            )
        )
    return out


def sitemap_pages(xml: str, today: date, days: int) -> list[str]:
    """The Hebrew event pages the sitemap says changed within ``days`` (the English mirror is the same events)."""
    since = today - timedelta(days=days)
    out = []
    for url, lastmod in _SITEMAP_ENTRY.findall(xml):
        url = url.strip()
        path = urlsplit(url).path
        if not path.startswith("/event/"):
            continue  # /en/event/..., the events page itself, "?post_type=event&p=" drafts
        try:
            changed = date.fromisoformat(lastmod.strip()[:10])
        except ValueError:
            continue
        if changed >= since:
            out.append(url)
    return out


def date_spans(text: str) -> list[tuple[date, date]]:
    """The days a date line names: full ranges ("1.4.2027-3.12.2026", either order), day ranges ("8-10.12.26") and
    single dates ("27.5.2026"), each as (first, last)."""
    spans: list[tuple[date, date]] = []
    taken: list[tuple[int, int]] = []

    def free(m: re.Match[str]) -> bool:
        return all(m.end() <= a or m.start() >= b for a, b in taken)

    for m in _FULL_RANGE.finditer(text):
        one, two = _day(*m.groups()[:3]), _day(*m.groups()[3:])
        if one and two:
            spans.append((min(one, two), max(one, two)))
            taken.append(m.span())
    for m in _DAY_RANGE.finditer(text):
        if not free(m):
            continue
        last = _day(*m.groups()[1:])
        if last and 1 <= int(m.group(1)) < last.day:
            spans.append((last.replace(day=int(m.group(1))), last))
            taken.append(m.span())
    for m in _SINGLE.finditer(text):
        if free(m) and (day := _day(*m.groups())):
            spans.append((day, day))
    return sorted(set(spans))


def clocks(text: str) -> tuple[time | None, time | None]:
    """The date line's hours: a range ("12:00–19:00", or typed right to left "19:00-12:00"), else one hour."""
    if m := _CLOCK_RANGE.search(text):
        one, two = time(int(m.group(1)), int(m.group(2))), time(int(m.group(3)), int(m.group(4)))
        return min(one, two), max(one, two)
    if m := _CLOCK.search(text):
        return time(int(m.group(1)), int(m.group(2))), None
    return None, None


def opening_hours(text: str) -> Week:
    """The week a page's opening hours give ("שני-חמישי: 18:00-10:00", "ראשון: סגור"); empty when it gives none."""
    week: Week = {}
    for m in _HOURS_LINE.finditer(text):
        first, last = _WEEKDAYS[m.group(1)], _WEEKDAYS[m.group(2) or m.group(1)]
        if m.group(3) is None:
            continue  # "סגור": closed
        one, two = time(int(m.group(3)), int(m.group(4))), time(int(m.group(5)), int(m.group(6)))
        span = min(one, two), max(one, two)
        i, j = _WEEK_ORDER.index(first), _WEEK_ORDER.index(last)
        for day in _WEEK_ORDER[i : j + 1] if i <= j else _WEEK_ORDER[i:] + _WEEK_ORDER[: j + 1]:
            week[day] = span
    return week


def _slide(tree: LexborHTMLParser, post_id: str | None) -> LexborNode | None:
    """The slideshow's slide of this page's own event."""
    if post_id:
        for node in tree.css(".cycle-slide[data-page-id]"):
            if (node.attributes.get("data-page-id") or "").strip() == post_id:
                return node
    return None


def _purchase(tree: LexborHTMLParser, hosts: list[str]) -> str | None:
    for a in tree.css(".event-full-text a[href]"):
        href = (a.attributes.get("href") or "").strip()
        host = (urlsplit(href).hostname or "").lower()
        if any(host == h or host.endswith("." + h) for h in hosts):
            return href
    return None


def parse_page(
    html: str, url: str, card: Card | None, s: HansenSettings, timezone: str, today: date
) -> list[ScrapedEvent]:
    """One event page -> an event per day (up to ``max_days`` in a row), or an exhibition's open days."""
    tree = LexborHTMLParser(html)
    tz = zone(timezone)
    body = tree.css_first("body")
    post = _POST_ID.search((body.attributes.get("class") or "") if body is not None else "")
    post_id = post.group(1) if post else (card.post_id if card else None)
    if not post_id:
        return []
    slide = _slide(tree, post_id)
    title = clean_str(_text(slide.css_first("h2"))) if slide is not None else None
    title = title or (card.title if card else None)
    if not title:
        return []
    lines_node = slide.css_first(".slide-text-desktop") if slide is not None else None
    if lines_node is not None:
        for br in lines_node.css("br"):
            br.replace_with("\n")
    date_lines = clean_str(lines_node.text()) if lines_node is not None else None
    spans = date_spans(date_lines or "")
    if card and card.first and card.last:
        # The card's days are the site's own fields: a line's date outside them is another event's (a talk
        # named on an exhibition's slide); when the line names none of them, the card's run stands.
        spans = [(a, b) for a, b in spans if card.first <= a and b <= card.last] or [(card.first, card.last)]
    if not spans:
        return []
    start_clock, end_clock = clocks(date_lines or "")
    full = tree.css_first(".event-full-text")
    text = html_to_text(full.html) if full is not None and full.html else None
    description = "\n\n".join(t for t in (date_lines, text) if t) or None
    exhibition = bool(_EXHIBITION.search(" ".join(t for t in (title, date_lines) if t)))
    tiers = text_tickets(text)
    prices = [t.price for t in tiers if t.price is not None]
    og = tree.css_first('meta[property="og:image"]')
    image = (og.attributes.get("content") or "").strip() if og is not None else ""
    images = [image] if image.startswith("http") else ([card.image] if card and card.image else [])
    page_url = card.url if card else url
    purchase = _purchase(tree, s.ticket_hosts) or page_url
    week = opening_hours(text or "")
    events = []
    for first, last in spans:
        days = (last - first).days + 1
        if days > s.max_days:
            # An exhibition: a listing per open day in the next days, only with the page's own hours.
            window = [today + timedelta(days=n) for n in range(s.exhibition_days)]
            events += [
                ScrapedEvent(
                    source=HansenScraper.name,
                    source_event_id=f"x{post_id}:{day.isoformat()}",
                    url=page_url,
                    title=title,
                    description=description,
                    start_at=datetime.combine(day, week[day.weekday()][0], tzinfo=tz),
                    end_at=datetime.combine(day, week[day.weekday()][1], tzinfo=tz),
                    venue_name=s.venue_name,
                    address=s.address,
                    city=s.city,
                    latitude=s.latitude,
                    longitude=s.longitude,
                    source_genres=[EXHIBITION],
                    event_types=[EXHIBITION],
                    images=images,
                    tickets=tiers,
                    min_price=min(prices, default=None),
                    max_price=max(prices, default=None),
                    extra={PLACE_LISTING: True, "until": last.isoformat()},
                )
                for day in window
                if first <= day <= last and day.weekday() in week
            ]
            continue
        for n in range(days):
            day = first + timedelta(days=n)
            if day < today:
                continue
            start = datetime.combine(day, start_clock or time.min, tzinfo=tz)
            end = None
            if start_clock is not None and end_clock is not None:
                end = datetime.combine(day, end_clock, tzinfo=tz)
                if end <= start:
                    end += timedelta(days=1)
            events.append(
                ScrapedEvent(
                    source=HansenScraper.name,
                    source_event_id=f"{post_id}-{day:%Y%m%d}",
                    url=page_url,
                    title=title,
                    description=description,
                    start_at=start,
                    end_at=end,
                    time_known=start_clock is not None,
                    venue_name=s.venue_name,
                    address=s.address,
                    city=s.city,
                    latitude=s.latitude,
                    longitude=s.longitude,
                    source_genres=[EXHIBITION] if exhibition else [],
                    images=images,
                    tickets=tiers,
                    min_price=min(prices, default=None),
                    max_price=max(prices, default=None),
                    extra={"purchase_url": purchase},
                )
            )
    return events
