"""Ramat Hanadiv (ramat-hanadiv.org.il, "רמת הנדיב"), the Rothschild memorial gardens and nature park by Zichron
Ya'akov: guided nature walks, foraging and photography tours, forest therapy, workshops, the "הליכות תרבות" /
"הליכות מדע" talk-walk series, family and holiday days (Hanukkah), all in the park.

The site is WordPress + WooCommerce: each activity is a product at ``/event/<slug>/``, booked through a HotelPlus
iframe (``activity.hotelplus.io``, whose robots.txt disallows everything: not read). The REST API is closed (401,
Kadence Security) and no sitemap lists the products, so the pages come from the "פעילויות ואירועים" listing and every
product-category page (``product_cat-sitemap.xml``, 27 categories, most of them past seasons and empty).

Each product page has a header with the site's own date and time fields (``.event_details__date`` /
``.event_details__time``): "18.12, 29.01" (several dates), "12.12, שבת" (with its weekday), "09:00 - 12:00" (a range),
"09:30; 12:00" (two sessions), "שעות משתנות" (each date's hour is in the text: "24.9 | 17:45 –"). A weekday ("רביעי"),
"כל השבוע" or "ימי חמישי החל מה-8.10" is a weekly class or an open-all-week activity: no dated event, skipped. The date
field has no year: the dates are in the order they come, the first one in the earliest year that keeps the last date
no more than ``year_back_days`` before the page's last change (Yoast ``dateModified``), each later one in the same
year or the next. A full date in the text ("12.12.26") wins, and a weekday in the field must match the day. A
session's end is the text's range from the same hour ("סבב ראשון 09:30 –11:15"), else the length the text states
("משך הסיור: כשעה וחצי"); otherwise none (enrichment's end rule). Prices: the ones the text writes ("65 ₪ לילד | 55
₪ להורה"; series and monthly passes left out; the Arabic page's "تكلفة المشاركة"), else the header's WooCommerce price; free only by the site's
"ללא עלות" category or a free word. Every event is in the park: venue, address and point from the config.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from html import unescape
from urllib.parse import unquote

from pydantic import Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, is_site_logo, og_image, to_decimal, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.text_prices import says_free, text_tickets

_DAY = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})(?:\.(\d{4}|\d{2}))?(?![\d.])")
_CLOCK = re.compile(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])")
_RANGE = re.compile(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)\s*[-–]\s*([01]?\d|2[0-3]):([0-5]\d)(?![\d:])")
# "24.9 | 17:45 –": one date's hour in the text of a series whose field says "שעות משתנות".
_DATE_HOUR = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})\s*\|\s*([01]?\d|2[0-3]):([0-5]\d)(?![\d:])")
# "משך הסיור: כשעה וחצי", "משך הפעילות: כשעתיים".
_LENGTH = re.compile(r"משך[^:\n]{0,20}:?\s*כ?(שעה וחצי|שעתיים וחצי|שעתיים|שלוש שעות|שעה|(\d(?:\.\d)?)\s*שעות)")
_LENGTH_HOURS = {"שעה": 1.0, "שעה וחצי": 1.5, "שעתיים": 2.0, "שעתיים וחצי": 2.5, "שלוש שעות": 3.0}
# The Arabic page's own price line: "تكلفة المشاركة 55: شيكل" (the participation fee; an extra kite is not one).
_ARABIC_PRICE = re.compile(r"تكلفة المشاركة\D{0,5}?(\d{1,4})\s*:?\s*شيكل")
_POST_ID = re.compile(r"\bpostid-(\d+)\b")
_MODIFIED = re.compile(r'"dateModified":"(\d{4}-\d{2}-\d{2})')
_EVENT_LINK = re.compile(r'href="(https://www\.ramat-hanadiv\.org\.il/event/[^"/#?]+/?)"')
_SITEMAP_LOC = re.compile(r"<loc>([^<]+)</loc>")
_TITLE = re.compile(r"<title>([^<]*)</title>")
_WEEKDAYS = {"שני": 0, "שלישי": 1, "רביעי": 2, "חמישי": 3, "שישי": 4, "שבת": 5, "ראשון": 6}


class RamatHanadivSettings(SourceSettings):
    site_url: str = "https://www.ramat-hanadiv.org.il"
    listing_path: str = "/לגלות-את-המקום/פעילויות-ואירועים/"
    categories_sitemap_path: str = "/product_cat-sitemap.xml"
    title_suffix: str = " - רמת הנדיב"
    # Category pages whose products are weekly classes (a meeting is no event of its own).
    skip_categories: list[str] = Field(default_factory=lambda: ["חוגים לילדים"])
    # The site's own "free" category.
    free_categories: list[str] = Field(default_factory=lambda: ["ללא עלות"])
    # Category -> the words our genres read for it ([]: a campaign page, no kind); others pass as they are.
    labels: dict[str, list[str]] = Field(default_factory=dict)
    # A date field naming these is a weekly class or an open-all-week activity.
    series_words: list[str] = Field(default_factory=lambda: ["ימי ", "החל מ", "כל השבוע"])
    # The page says the activity is over.
    ended_words: list[str] = Field(default_factory=lambda: ["הפעילות הסתיימה"])
    # A text block is cut where these start: the cancellation terms and the WhatsApp group's ad.
    boilerplate: list[str] = Field(default_factory=lambda: ["מדיניות ביטול", "הצטרפו לקבוצת הוואטאסאפ"])
    # A yearless series' last date may lie this many days before the page's last change.
    year_back_days: int = 60
    venue_name: str
    address: str
    city: str
    latitude: float | None = None
    longitude: float | None = None


@dataclass
class Page:
    post_id: str
    title: str
    date_field: str
    time_field: str
    text: str
    header_price: Decimal | None
    modified: date | None
    image: str | None
    categories: list[str]
    ended: bool


@dataclass(frozen=True)
class Occurrence:
    start: datetime
    end: datetime | None
    time_known: bool


class RamatHanadivScraper(BaseScraper[RamatHanadivSettings]):
    name = "ramathanadiv"
    settings_model = RamatHanadivSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        listing = await self.get_text(s.site_url + s.listing_path)
        pages: dict[str, list[str]] = {url: [] for url in event_links(listing)}
        sitemap = await self.optional("categories sitemap", self.get_text(s.site_url + s.categories_sitemap_path))
        for category_url in _SITEMAP_LOC.findall(sitemap or ""):
            html = await self.optional(f"category {unquote(category_url)}", self.get_text(category_url.strip()))
            if html is None:
                continue
            label = category_name(html, s.title_suffix)
            for url in event_links(html):
                labels = pages.setdefault(url, [])
                if label and label not in labels:
                    labels.append(label)
        today = datetime.now(zone(self.timezone)).date()
        retention = RetentionSettings()

        async def read(url: str) -> list[ScrapedEvent]:
            return parse_event(await self.get_text(url), url, pages[url], s, self.timezone, today)

        async for events in self.stream_isolated(list(pages), read, lambda u: f"event {unquote(u)}"):
            for event in events:
                if is_current(event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known):
                    yield event


def event_links(html: str) -> list[str]:
    """The product pages a listing or category page links, in its order, one spelling each."""
    return list(dict.fromkeys(canonical(u) for u in _EVENT_LINK.findall(html)))


def canonical(url: str) -> str:
    url = unescape(url).split("#")[0]
    return url if url.endswith("/") else url + "/"


def category_name(html: str, suffix: str) -> str | None:
    m = _TITLE.search(html)
    name = clean_str(unescape(m.group(1))) if m else None
    return clean_str(name.removesuffix(suffix)) if name else None


def _text(node: LexborNode | None) -> str:
    return " ".join(node.text().split()) if node is not None else ""


def parse_page(html: str, categories: list[str], s: RamatHanadivSettings) -> Page | None:
    """A product page's own fields; None for a page that is no product."""
    tree = LexborHTMLParser(html)
    post = _POST_ID.search(html)
    main = tree.css_first("main")
    if post is None or main is None:
        return None
    for node in main.css(".info-boxes, .interesting"):
        node.decompose()  # other activities' cards
    ended = any(w in main.text() for w in s.ended_words)
    head = main.css_first(".image-article")
    title = _text(main.css_first("h1"))
    if not title:
        return None
    details = main.css_first(".event_details")
    date_field = _text(details.css_first(".event_details__date span")) if details else ""
    time_field = _text(details.css_first(".event_details__time span")) if details else ""
    price_node = head.css_first(".price .amount bdi") if head else None
    header_price = to_decimal(re.sub(r"[^\d.]", "", price_node.text())) if price_node else None
    blocks = []
    for section in main.css(".page_content > .content_section"):
        classes = section.attributes.get("class") or ""
        if "image-article" not in classes and "regular_full_with_content" not in classes:
            continue  # the gallery, "more activities", contact and social blocks
        for node in section.css("h1, .ramat_price, .event_details, .image-article__buttons-wrap, img, script, style"):
            node.decompose()
        text = html_to_text(section.html) if section.html else None
        for cut in s.boilerplate:
            text = text.split(cut)[0] if text else text
        if text and (text := text.strip()):
            blocks.append(text)
    text = "\n\n".join(blocks)
    breadcrumb = [_text(a) for a in main.css("nav.woocommerce-breadcrumb a")][1:]
    modified = _MODIFIED.search(html)
    image = og_image(html)
    return Page(
        post_id=post.group(1),
        title=title,
        date_field=date_field,
        time_field=time_field,
        text=text,
        header_price=header_price if header_price and header_price > 0 else None,
        modified=date.fromisoformat(modified.group(1)) if modified else None,
        image=image if image and not is_site_logo(image) else None,
        categories=list(dict.fromkeys([*breadcrumb, *categories])),
        ended=ended,
    )


def _year_of(value: str | None) -> int | None:
    if not value:
        return None
    return int(value) + 2000 if len(value) == 2 else int(value)


def resolve_days(field: str, text: str, anchor: date, back: int) -> list[date]:
    """The dates of the field in its order. Without a year: the first in the earliest year whose run still has a
    date no more than ``back`` days before ``anchor`` (the page's last change), each next one the same year or the
    next. A full date in the text for that day and month wins; a weekday in the field must match the day."""
    pairs = [(int(d), int(m), _year_of(y)) for d, m, y in _DAY.findall(field)]
    if not pairs:
        return []
    stated = {(int(d), int(m)): _year_of(y) for d, m, y in _DAY.findall(text) if y}

    def run(first_year: int) -> list[date] | None:
        out: list[date] = []
        year = first_year
        for day, month, written in pairs:
            year = written or stated.get((day, month)) or year
            try:
                found = date(year, month, day)
            except ValueError:
                return None
            if out and found < out[-1]:
                try:
                    found = date(year + 1, month, day)
                except ValueError:
                    return None
                year += 1
            out.append(found)
        return out

    days: list[date] = []
    for first_year in (anchor.year - 1, anchor.year, anchor.year + 1):
        candidate = run(first_year)
        if candidate and candidate[-1] >= anchor - timedelta(days=back):
            days = candidate
            break
    weekday = next((n for word, n in _WEEKDAYS.items() if re.search(rf"(?<![א-ת]){word}(?![א-ת])", field)), None)
    if weekday is not None:
        days = [d for d in days if d.weekday() == weekday]
    return days


def _clock(h: str, m: str) -> time:
    return time(int(h), int(m))


def sessions(time_field: str) -> list[tuple[time, time | None]]:
    """(start, end) per session the time field gives: "09:00 - 12:00", "09:30; 12:00", "16:30"."""
    found: list[tuple[time, time | None]] = []
    taken: list[tuple[int, int]] = []
    for m in _RANGE.finditer(time_field):
        found.append((_clock(m.group(1), m.group(2)), _clock(m.group(3), m.group(4))))
        taken.append(m.span())
    for m in _CLOCK.finditer(time_field):
        if not any(a <= m.start() < b for a, b in taken):
            found.append((_clock(m.group(1), m.group(2)), None))
    return sorted(found, key=lambda pair: pair[0])


def text_end(text: str, start: time) -> time | None:
    """The end of a range in the text that starts at ``start`` ("סבב ראשון 09:30 –11:15")."""
    for m in _RANGE.finditer(text):
        if _clock(m.group(1), m.group(2)) == start:
            end = _clock(m.group(3), m.group(4))
            return end if end > start else None
    return None


def text_length(text: str) -> timedelta | None:
    """The length the text states ("משך הסיור: כשעה וחצי")."""
    m = _LENGTH.search(text)
    if not m:
        return None
    hours = float(m.group(2)) if m.group(2) else _LENGTH_HOURS[m.group(1)]
    return timedelta(hours=hours)


def occurrences(page: Page, s: RamatHanadivSettings, timezone: str, today: date) -> list[Occurrence]:
    if not page.date_field or any(w in page.date_field for w in s.series_words):
        return []
    days = resolve_days(page.date_field, page.text, page.modified or today, s.year_back_days)
    per_day = {(int(d), int(mo)): _clock(h, mi) for d, mo, h, mi in _DATE_HOUR.findall(page.text)}
    field_sessions = sessions(page.time_field)
    length = text_length(page.text)
    tz = zone(timezone)
    out: list[Occurrence] = []
    for day in days:
        clocks = field_sessions or ([(per_day[(day.day, day.month)], None)] if (day.day, day.month) in per_day else [])
        if not clocks:
            out.append(Occurrence(datetime.combine(day, time.min, tz), None, False))
            continue
        for start_clock, end_clock in clocks:
            start = datetime.combine(day, start_clock, tz)
            end_clock = end_clock or text_end(page.text, start_clock)
            if end_clock is not None:
                end: datetime | None = datetime.combine(day, end_clock, tz)
            else:
                end = start + length if length else None
            out.append(Occurrence(start, end, True))
    return out


def declared(categories: list[str], s: RamatHanadivSettings) -> list[str]:
    """The words our genres read for the page's categories (the free category is a price, not a kind)."""
    words: list[str] = []
    for category in categories:
        if category not in s.free_categories:
            words += s.labels.get(category, [category])
    return list(dict.fromkeys(w.lower() for w in words))


def price_tiers(page: Page, s: RamatHanadivSettings) -> list[TicketTier]:
    tiers = [t for t in text_tickets(page.text) if not t.is_free]
    if not tiers and (arabic := _ARABIC_PRICE.search(page.text)) and int(arabic.group(1)) > 0:
        tiers = [TicketTier(name="כרטיס", price=Decimal(arabic.group(1)))]
    if not tiers and page.header_price:
        tiers = [TicketTier(name="כרטיס", price=page.header_price)]
    if any(c in s.free_categories for c in page.categories) or (not tiers and says_free(page.text)):
        tiers = [TicketTier(name="כניסה חופשית", price=Decimal(0), is_free=True), *tiers]
    return tiers


def parse_event(
    html: str, url: str, categories: list[str], s: RamatHanadivSettings, timezone: str, today: date
) -> list[ScrapedEvent]:
    """One product page -> one event per date (and per session); [] for a class, an undated or an ended page."""
    if any(c in s.skip_categories for c in categories):
        return []
    page = parse_page(html, categories, s)
    if page is None or page.ended:
        return []
    found = occurrences(page, s, timezone, today)
    if not found:
        return []
    tiers = price_tiers(page, s)
    prices = [t.price for t in tiers if t.price is not None and not t.is_free]
    events = []
    for occurrence in found:
        events.append(
            ScrapedEvent(
                source=RamatHanadivScraper.name,
                source_event_id=f"{page.post_id}-{occurrence.start:%Y%m%d%H%M}",
                url=url,
                title=page.title,
                description=page.text or None,
                start_at=occurrence.start,
                end_at=occurrence.end,
                time_known=occurrence.time_known,
                venue_name=s.venue_name,
                address=s.address,
                city=s.city,
                latitude=s.latitude,
                longitude=s.longitude,
                source_genres=declared(page.categories, s),
                organizer=s.venue_name,
                images=[page.image] if page.image else [],
                tickets=tiers,
                min_price=min(prices, default=None),
                max_price=max(prices, default=None),
                extra={"purchase_url": url},
            )
        )
    return events
