"""Mekirim Aheret (mekirimaheret.co.il, מכירים אחרת): weekend dating retreats for singles (Thursday to
Saturday, workshops, yoga, music) at the ALAYA Poleg holiday village in Netanya, one page per age group.

A Wix site; robots.txt allows everything but ``?lightbox=``. Listing: ``pages-sitemap.xml`` names every page
(8 on 1.12.2026); each one not in ``skip_paths`` is read (one request each). A retreat page carries a
schema.org ``Event`` JSON-LD (name, venue, town, age range) and, under "הריטריטים הקרובים", the coming
dates as written by hand ("25-27/02/27", "17-19/12"). The written dates are the truth: the 27-42 page's
JSON-LD still said 15.10.2026 while its text said 25-27.02.2027; the JSON-LD date is used only when the text
has none. Prices: the price rounds ("מחיר ל-10 ראשונים", "הרשמה מוקדמת", "רגע לפני", "מחיר רגיל"), each
a list of rooms "1. חדר משותף ל-3 אנשים (מיטת יחיד)- 2890 ש״ח"; a round marked SOLD OUT is skipped, the
first open round gives the tiers. Registration: a PayPlus card hold (charged only once the organisers
approve the applicant: an open, age-gated public sign-up).

What the site lacks: no hours (a weekend: ``time_known`` False, start and end days kept), no coordinates
(the venue's, from config). Not events: the bar and Zoom meetups (no date, a Google Form), the coaching page
(a service), the blog, the terms and privacy pages, ``zz-test-source`` (an empty test page).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from decimal import Decimal
from xml.etree import ElementTree

from pydantic import Field
from selectolax.lexbor import LexborHTMLParser

from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, jsonld_nodes, og_image, schema_types, zone
from partylinks.retention import RetentionSettings, is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

# "25-27/02/27", "17-19/12", "30/12-1/1/27": first day[/month]-last day/month[/year].
_RANGE = re.compile(r"(?<![\d/])(\d{1,2})(?:/(\d{1,2}))?\s*-\s*(\d{1,2})/(\d{1,2})(?:/(\d{2}|\d{4}))?(?![\d/])")
# A room line of a price round: "2. חדר משותף ל-2 אנשים (מיטת Queen) - 3290 ש״ח" ("שח" too).
_ROOM = re.compile(r"\d\.\s*([^\d.][^.]*?)\s*-\s*(\d{3,5})\s*ש[״\"']?ח")
_SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


class MekirimAheretSettings(SourceSettings):
    site_url: str = "https://www.mekirimaheret.co.il"
    sitemap_path: str = "/pages-sitemap.xml"
    # Pages that are no retreat (coaching, blog, terms, privacy, accessibility, home: its links go to the pages).
    skip_paths: list[str] = Field(default_factory=lambda: ["", "/coaching", "/blog", "/privacy", "/takanon"])
    dates_heading: str = "הריטריטים הקרובים"
    price_heading: str = "מחיר"
    register_words: list[str] = Field(default_factory=lambda: ["להרשמה", "לבדיקת התאמה"])
    payment_host: str = "payplus.co.il"
    sold_out_words: list[str] = Field(default_factory=lambda: ["SOLD OUT", "אזל", "נגמרו"])
    source_genres: list[str] = Field(default_factory=lambda: ["singles", "retreat"])
    venue_name: str = "ALAYA Poleg"
    address: str = "שולמית 3, נתניה"
    city: str = "נתניה"
    latitude: float | None = None
    longitude: float | None = None


class MekirimAheretScraper(BaseScraper[MekirimAheretSettings]):
    name = "mekirimaheret"
    settings_model = MekirimAheretSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        urls = page_urls(await self.get_text(s.site_url + s.sitemap_path), s)
        self.log.debug("%d pages to read", len(urls))
        retention = RetentionSettings()
        async for events in self.stream_isolated(urls, self._page, label=lambda u: u):
            for event in events:
                if is_current(event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known):
                    yield event

    async def _page(self, url: str) -> list[ScrapedEvent]:
        return parse_page(await self.get_text(url), url, self.settings, self.timezone)


def page_urls(sitemap_xml: str, s: MekirimAheretSettings) -> list[str]:
    """The sitemap's pages, once each, without the ones that hold no retreat."""
    root = ElementTree.fromstring(sitemap_xml.strip().encode())
    skip = {s.site_url.rstrip("/") + p for p in s.skip_paths}
    urls = [(loc.text or "").strip() for loc in root.iter(f"{_SITEMAP_NS}loc")]
    return list(dict.fromkeys(u for u in urls if u and u.rstrip("/") not in skip))


def page_text(page_html: str) -> str:
    """The page's visible text on one line (Wix's zero-width spaces dropped)."""
    tree = LexborHTMLParser(page_html)
    for node in tree.css("script, style, noscript"):
        node.decompose()
    text = tree.body.text(separator=" ") if tree.body else ""
    return re.sub(r"\s+", " ", text.replace("\u200b", " ")).strip()


def _year(day: int, month: int, written: str | None, today: date) -> int:
    if written:
        return 2000 + int(written) if len(written) == 2 else int(written)
    # No year: the first one on or after two months ago (December's dates read in January are last December's,
    # a past retreat the page still shows; read in June they are this December's).
    recent = today - timedelta(days=60)
    return next(y for y in (today.year - 1, today.year, today.year + 1) if date(y, month, day) >= recent)


def retreat_dates(text: str, today: date) -> list[tuple[date, date]]:
    """Every (first day, last day) written under the dates heading, in order, once each."""
    found: list[tuple[date, date]] = []
    for m in _RANGE.finditer(text):
        d1, m1, d2, m2, y = m.groups()
        try:
            end_year = _year(int(d2), int(m2), y, today)
            start_month = int(m1 or m2)
            start_year = end_year - 1 if start_month > int(m2) else end_year
            span = (date(start_year, start_month, int(d1)), date(end_year, int(m2), int(d2)))
        except ValueError:  # 31/02: not a date
            continue
        if span[0] <= span[1] <= span[0] + timedelta(days=7) and span not in found:
            found.append(span)
    return found


def price_tiers(text: str, s: MekirimAheretSettings) -> tuple[list[TicketTier], list[Decimal]]:
    """The first open price round's rooms, and every open round's prices (for the range)."""
    tiers: list[TicketTier] = []
    prices: list[Decimal] = []
    for chunk in text.split(s.price_heading)[1:]:
        rooms = [(clean_str(name), Decimal(price)) for name, price in _ROOM.findall(chunk)]
        if not rooms or any(w.casefold() in chunk.casefold() for w in s.sold_out_words):
            continue
        prices += [p for _, p in rooms]
        if not tiers:
            tiers = [TicketTier(name=name or "חדר", price=price) for name, price in rooms]
    return tiers, prices


def register_url(page_html: str, s: MekirimAheretSettings) -> str | None:
    """The PayPlus sign-up link, the "להרשמה" button before the "לבדיקת התאמה" one."""
    links = [
        (clean_str(a.text(separator=" ")) or "", href)
        for a in LexborHTMLParser(page_html).css("a[href]")
        if s.payment_host in (href := a.attributes.get("href") or "")
    ]
    for word in s.register_words:
        for label, href in links:
            if word in label:
                return href
    return links[0][1] if links else None


def parse_page(
    page_html: str, url: str, s: MekirimAheretSettings, timezone: str, today: date | None = None
) -> list[ScrapedEvent]:
    """One event per coming retreat date on the page; [] for a page that is no retreat."""
    node = next((n for n in jsonld_nodes(page_html) if "event" in schema_types(n)), None)
    text = page_text(page_html)
    head, has_heading, after = text.partition(s.dates_heading)
    today = today or datetime.now(zone(timezone)).date()
    spans = retreat_dates(after, today) if has_heading else []
    if not spans and node:
        start, end = (_ld_date(node.get("startDate")), _ld_date(node.get("endDate")))
        if start:
            spans = [(start, end or start)]
    if not spans:
        return []
    node = node or {}
    place = node.get("location") if isinstance(node.get("location"), dict) else {}
    address = place.get("address") if isinstance(place.get("address"), dict) else {}
    title_tag = LexborHTMLParser(page_html).css_first("title")
    title = clean_str(node.get("name")) or (clean_str(title_tag.text()) if title_tag else None)
    tiers, prices = price_tiers(after or head, s)
    purchase = register_url(page_html, s)
    image = og_image(page_html)
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    tz = zone(timezone)
    extra = {
        k: v for k, v in {"purchase_url": purchase, "age_range": clean_str(node.get("typicalAgeRange"))}.items() if v
    }
    events = []
    for first, last in spans:
        events.append(
            ScrapedEvent(
                source=MekirimAheretScraper.name,
                source_event_id=f"{slug}-{first.isoformat()}",
                url=url,
                title=title or slug,
                description=clean_str(node.get("description")),
                start_at=datetime(first.year, first.month, first.day, tzinfo=tz),
                end_at=datetime.combine(last + timedelta(days=1), datetime.min.time(), tzinfo=tz),  # days only
                time_known=False,
                venue_name=clean_str(place.get("name")) or s.venue_name,
                address=s.address,
                city=clean_str(address.get("addressLocality")) or s.city,
                latitude=s.latitude,
                longitude=s.longitude,
                organizer="מכירים אחרת",
                source_genres=list(s.source_genres),
                images=[image] if image else [],
                tickets=tiers,
                min_price=min(prices) if prices else None,
                max_price=max(prices) if prices else None,
                extra=extra,
            )
        )
    return events


def _ld_date(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None
