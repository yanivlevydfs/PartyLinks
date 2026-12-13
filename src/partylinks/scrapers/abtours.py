"""Traveling with Ahav ("מטיילים עם אחאב", abtours.co.il): Ahav Bekker's guided hikes and day tours: Israel Trail
sections, desert canyons, Shvil Megiddo, evening walks in Jerusalem, lantern tours, seniors' bus tours, multi-day
"גיחות" (2-3 days with lodging).

WordPress + Modern Events Calendar (MEC). The REST type ``/wp-json/wp/v2/mec-events`` holds every trip post (195 on
13.12.2026, past ones too: 2 pages of 100) with its text, categories and picture, but no date; MEC's own REST route
(``/wp-json/mec/v1/events``) answers ``[]``. The date, the hour, the price ("עלות:") and the audience show only on each
trip's page, so every post's page is read (the events RSS feed, ``/events/feed/``, names the 10 nearest trips with
their dates: those pages are read first). Read from the page's text, never its JSON-LD: MEC's JSON-LD start is shifted
two hours (a 16:00 trip shows 18:00+02:00) and its ``price`` is always "0".

- Date: ".mec-single-event-date" ("15 ינו 2027", a stay "15 - 17 דצמ 2026"); hour: ".mec-single-event-time"
  ("8:00 - 18:00", or "כל היום" = all day: no hour, unless the text names a "שעת מפגש").
- Price: the "עלות:" block's text; every number with ₪ / ש"ח / שקלים is a tier (a "תוספת" supplement is not). No
  number is no price. Nothing on the site is free.
- Left out: trips abroad (the "חו"ל" category: week-long treks with flights); groups that register through another
  body (``other_body_words``: a Catedra course group, a senior citizens' house's group, by phone only); a day of a
  multi-day "גיחה" that has no price of its own ("כלול במחיר הגיחה") when the "גיחה" itself is listed (its own post
  covers that date). Two posts of one trip on one day (the site has duplicates) are kept once.
- Place: the site has no address or map. The text's start line ("נקודת ההתחלה / נקודת מפגש / נקודת המוצא"), then the
  title, then the text are matched to ``places`` (OSM points, measured; the official locality or regional council).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo
from decimal import Decimal
from html import unescape
from typing import Any

from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_MONTHS = {
    "ינו": 1, "פבר": 2, "מרץ": 3, "אפר": 4, "מאי": 5, "יונ": 6,
    "יול": 7, "אוג": 8, "ספט": 9, "אוק": 10, "נוב": 11, "דצמ": 12,
}  # fmt: skip
# "15 ינו 2027" / "15 - 17 דצמ 2026" / "30 ינו - 01 פבר 2027"
_DATE = re.compile(r"(\d{1,2})(?:\s+([א-ת]+))?(?:\s*-\s*(\d{1,2}))?\s+([א-ת]+)\s+(\d{4})")
_CLOCK = re.compile(r"(\d{1,2}):(\d{2})")
_MEET_CLOCK = re.compile(r"שעת\s+(?:ה)?מפגש\s*[–\-:]?\s*(\d{1,2}):(\d{2})")
_START_LINE = re.compile(r"נקודת\s+(?:ה+)?(?:התחלה|מפגש|מוצא)[^\n]*")
_NUMBER = r"(\d{1,3}(?:,\d{3})+|\d{2,5})"
# "180 ש"ח", "2,100 ₪", "₪3,820", "1,680 למטייל/ת" (the per-traveller price with no currency sign)
_PRICE = re.compile(rf"(?<!\d)(?<!\d,){_NUMBER}\s*(?:₪|ש[\"”״']?ח|שקלים|שקל|(?=למטייל))|₪\s*{_NUMBER}")
_SUPPLEMENT = re.compile(r"תוספת[^.\d]{0,30}$")
_POST_ID = re.compile(r"[?&]p=(\d+)")


class Place(BaseModel):
    """Words the trip's start line / title / text use for a place -> its venue, locality and OSM point."""

    match: list[str]
    venue_name: str | None = None
    city: str
    latitude: float | None = None
    longitude: float | None = None


class AbtoursSettings(SourceSettings):
    site_url: str = "https://www.abtours.co.il"
    posts_path: str = "/wp-json/wp/v2/mec-events"
    feed_path: str = "/events/feed/"
    per_page: int = 100
    organizer: str = "מטיילים עם אחאב"
    # The site's MEC categories -> the words our genres read.
    category_labels: dict[str, list[str]] = Field(default_factory=dict)
    # Categories that are no event here (treks abroad).
    skip_categories: list[str] = Field(default_factory=list)
    # Words of the price block that send registration to another body (a course group, a seniors' house).
    other_body_words: list[str] = Field(default_factory=list)
    # A day whose price block says it is part of a multi-day trip's price.
    included_words: list[str] = Field(default_factory=lambda: ["כלול"])
    places: list[Place] = Field(default_factory=list)


@dataclass
class Post:
    post_id: str
    url: str
    title: str
    text: str | None
    image: str | None


@dataclass
class Page:
    first: date
    last: date
    clock: tuple[time, time | None] | None
    cost: str | None
    categories: list[str]
    audience: str | None


class AbtoursScraper(BaseScraper[AbtoursSettings]):
    name = "abtours"
    settings_model = AbtoursSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        tz = zone(self.timezone)
        rows = await self.wp_rows(s.site_url + s.posts_path, s.per_page)
        posts = {p.post_id: p for row in rows if (p := parse_post(row))}
        feed = await self.optional("events feed", self.get_text(s.site_url + s.feed_path))
        nearest = [i for i in feed_ids(feed or "") if i in posts]
        # The feed's nearest trips first, then the rest newest post first (newer posts are the coming trips).
        order = nearest + sorted((i for i in posts if i not in nearest), key=int, reverse=True)
        self.log.debug("%d posts, %d in the feed", len(posts), len(nearest))

        async def read(post_id: str) -> tuple[Post, Page] | None:
            page = parse_page(await self.get_text(posts[post_id].url))
            return (posts[post_id], page) if page else None

        today = datetime.now(tz).date()
        read_pages: list[tuple[Post, Page]] = []
        async for item in self.stream_isolated(order, read, lambda i: f"trip {i}"):
            if item is not None and item[1].last >= today:
                read_pages.append(item)
        for event in build_events(read_pages, s, tz):
            if is_current(
                event.start_at, event.end_at, RetentionSettings(), self.timezone, time_known=event.time_known
            ):
                yield event


def parse_post(row: Any) -> Post | None:
    """One REST row: id, link, title, text and picture (Yoast's og:image)."""
    if not isinstance(row, dict) or not row.get("id") or not row.get("link"):
        return None
    title = clean_str(unescape(str((row.get("title") or {}).get("rendered") or "")))
    if not title:
        return None
    content = (row.get("content") or {}).get("rendered") or ""
    images = (row.get("yoast_head_json") or {}).get("og_image") or []
    image = images[0].get("url") if images and isinstance(images[0], dict) else None
    return Post(
        post_id=str(row["id"]),
        url=str(row["link"]),
        title=title,
        text=html_to_text(content) if content else None,
        image=str(image) if image else None,
    )


def feed_ids(feed: str) -> list[str]:
    """The post ids of the events feed, in its order (nearest trip first)."""
    return list(dict.fromkeys(_POST_ID.findall(unescape(feed))))


def parse_page(page_html: str) -> Page | None:
    """A trip's page: its days, hour, price block, categories and audience. None without a date."""
    tree = LexborHTMLParser(page_html)
    when = tree.css_first(".mec-single-event-date dd")
    days = parse_days(when.text(separator=" ") if when else "")
    if days is None:
        return None
    hour = tree.css_first(".mec-single-event-time dd")
    clocks = _CLOCK.findall(hour.text() if hour else "")
    clock = None
    if clocks:
        start = time(int(clocks[0][0]), int(clocks[0][1]))
        end = time(int(clocks[1][0]), int(clocks[1][1])) if len(clocks) > 1 else None
        clock = (start, end)
    cost = None
    for heading in tree.css(".elementor-widget-heading"):
        if clean_str(heading.text()) == "עלות:":
            node = heading.next
            while node is not None and node.tag != "div":
                node = node.next
            if node is not None:
                cost = clean_str(html_to_text(node.html or ""))
            break
    audience = tree.css_first(".mec-single-event-label dd")
    return Page(
        first=days[0],
        last=days[1],
        clock=clock,
        cost=cost,
        categories=[c for a in tree.css(".mec-single-event-category a") if (c := clean_str(a.text()))],
        audience=clean_str(audience.text().strip(" ,")) if audience else None,
    )


def parse_days(text: str) -> tuple[date, date] | None:
    """A date line: "15 ינו 2027" -> that day twice; "15 - 17 דצמ 2026" / "30 ינו - 01 פבר 2027" -> first and last day."""
    m = _DATE.search(clean_str(text) or "")
    if not m:
        return None
    day1, month1, day2, month2, year = m.groups()
    last_month = _MONTHS.get(month2[:3])
    first_month = _MONTHS.get(month1[:3]) if month1 else last_month
    if not last_month or not first_month:
        return None
    last = date(int(year), last_month, int(day2 or day1))
    first = date(int(year) - (1 if first_month > last_month else 0), first_month, int(day1))
    return first, last


def prices(cost: str | None) -> list[TicketTier]:
    """Each priced sentence of the price block, one tier per price; supplements ("תוספת ... 300 ₪") are none."""
    tiers: list[TicketTier] = []
    seen: set[Decimal] = set()
    for sentence in re.split(r"(?<=[.!])\s*|\n", cost or ""):
        for m in _PRICE.finditer(sentence):
            if _SUPPLEMENT.search(sentence[: m.start()]):
                continue
            value = Decimal((m.group(1) or m.group(2)).replace(",", ""))
            if value <= 0 or value in seen:
                continue
            seen.add(value)
            tiers.append(TicketTier(name=(clean_str(sentence) or "")[:120], price=value))
    return tiers


def start_line(text: str | None) -> str | None:
    m = _START_LINE.search(text or "")
    return m.group(0) if m else None


def find_place(post: Post, s: AbtoursSettings) -> Place | None:
    """The place the start line names first, else the title, else the text."""
    for text in (start_line(post.text), post.title, post.text):
        found = [(i, -len(w), n) for n, p in enumerate(s.places) for w in p.match if (i := (text or "").find(w)) >= 0]
        if found:
            return s.places[min(found)[2]]  # the place the text names first (the longest name at one spot)
    return None


def labels(page: Page, s: AbtoursSettings) -> list[str]:
    out = [w for c in page.categories for w in s.category_labels.get(c, [])]
    return [w.lower() for w in dict.fromkeys(out)]


def _has(text: str | None, words: list[str]) -> bool:
    return bool(text) and any(w in (text or "") for w in words)


def _key(title: str) -> str:
    return re.sub(r"\W+", " ", title).strip()


def build_events(items: list[tuple[Post, Page]], s: AbtoursSettings, tz: tzinfo) -> list[ScrapedEvent]:
    """The trips to list, nearest first: abroad, other bodies' groups, package days the package covers and
    duplicate posts left out."""
    kept = [
        (post, page)
        for post, page in items
        if not any(c in s.skip_categories for c in page.categories) and not _has(page.cost, s.other_body_words)
    ]
    packages = [(page.first, page.last) for _, page in kept if page.last > page.first]
    out: dict[tuple[str, date], ScrapedEvent] = {}
    for post, page in sorted(kept, key=lambda x: (x[1].first, -int(x[0].post_id))):
        tiers = prices(page.cost)
        covered = any(a <= page.first <= b for a, b in packages) and page.last == page.first
        if not tiers and covered and _has(page.cost, s.included_words):
            continue  # a day of a listed multi-day trip, not sold alone
        key = (_key(post.title), page.first)
        if key in out:
            continue  # the site's duplicate post of one trip (the newest post is kept)
        out[key] = build_event(post, page, tiers, s, tz)
    return list(out.values())


def build_event(post: Post, page: Page, tiers: list[TicketTier], s: AbtoursSettings, tz: tzinfo) -> ScrapedEvent:
    place = find_place(post, s)
    start = datetime.combine(page.first, time(), tz)
    end: datetime | None = None
    time_known = False
    clock = page.clock
    if clock is None and (meet := _MEET_CLOCK.search(post.text or "")):
        clock = (time(int(meet[1]), int(meet[2])), None)
    if clock is not None:
        time_known = True
        start = datetime.combine(page.first, clock[0], tz)
        if clock[1] is not None:
            end = datetime.combine(page.last, clock[1], tz)
            if end <= start:
                end = None
    if page.last > page.first and end is None:
        end = datetime.combine(page.last + timedelta(days=1), time(), tz)  # the midnight after the last day
    values = [t.price for t in tiers if t.price is not None]
    extra: dict[str, Any] = {}
    if line := start_line(post.text):
        extra["meeting_point"] = line
    if page.audience:
        extra["audience"] = page.audience
    return ScrapedEvent(
        source=AbtoursScraper.name,
        source_event_id=post.post_id,
        url=post.url,
        title=post.title,
        description=_description(post, page),
        start_at=start,
        end_at=end,
        time_known=time_known,
        venue_name=place.venue_name if place else None,
        city=place.city if place else None,
        latitude=place.latitude if place else None,
        longitude=place.longitude if place else None,
        source_genres=labels(page, s),
        images=[post.image] if post.image else [],
        tickets=tiers,
        min_price=min(values) if values else None,
        max_price=max(values) if values else None,
        organizer=s.organizer,
        extra=extra,
    )


def _description(post: Post, page: Page) -> str | None:
    parts = [p for p in (post.text,) if p]
    details = [f"{k}: {v}" for k, v in (("עלות", page.cost), ("קהל היעד", page.audience)) if v]
    if details:
        parts.append("\n".join(details))
    return "\n\n".join(parts) or None
