"""Haifa municipality events (haifa.muni.il/culture/city-events/) - culture, sport, community.

WordPress; robots.txt allows everything, the REST API answers 401. Listing: the city-events page
holds current events as ``div.place-archive-item`` cards (some repeated across category rails;
``data-id`` is the post id) with title, link, image and a "חינם" badge, but not all of them: each
category page (``/event_cat/<slug>/``, 21 named by ``event_cat-sitemap.xml``) lists its own cards in
the same markup, and on 2.12.2026 they held 91 events the city-events page lacked (76 there, 167 in
all: music 36, stand-up 25, family 10). Every category page is read and the cards merged by post id.
Each event page (``/event/<slug>/``) gives, inside ``#top_content``: one line per performance ("יום א' 25/10/2026,
שעה 20:30") or a season ("בין תאריכים: 01/09/2026 - 31/10/2026", kept as its first day, no time),
the price ("55 ₪", "₪130", "חברי ההסתדרות 59 ₪ | מחיר רגיל 89 ₪", "הכניסה חופשית"), venue and street
address, categories, description and the seller's button (Haifa Theatre, Smarticket, Eventer...),
kept as ``extra["purchase_url"]`` so dedup ties it to that seller's own listing. Without a price
line, a description that names a price ("מחיר כרטיס: 45 ₪") gives it; about half the events have
neither (only the seller's button: Haifa Theatre, Zappa, PRES, did.li...), so they stay unpriced.
Many events are free and sold nowhere else. One event per performance.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import date, datetime, time
from decimal import Decimal
from urllib.parse import unquote, urljoin

from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import ParseError, clean_str, html_to_text, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_SHOW = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})(?:,?\s*שעה\s*(\d{1,2}):(\d{2}))?")
_PRICE = re.compile(r"₪\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?:₪|ש[\"״]ח)")  # "55 ₪", "₪130", "60 ש"ח"
_FREE = ("חופשית", "ללא עלות", "חינם")


class HaifaMuniSettings(SourceSettings):
    site_url: str
    listing_path: str  # /culture/city-events/
    category_sitemap: str = "/event_cat-sitemap.xml"  # every /event_cat/<slug>/ page, each read for its cards
    city: str


class HaifaMuniScraper(BaseScraper[HaifaMuniSettings]):
    name = "haifamuni"
    settings_model = HaifaMuniSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        listing = await self.get_text(s.site_url + s.listing_path)
        merged = dict(parse_listing(listing))
        sitemap = await self.optional("category sitemap", self.get_text(s.site_url + s.category_sitemap))
        for url in category_pages(listing, sitemap or "", s.site_url):
            if page := await self.optional(f"category {url}", self.get_text(url)):
                for post_id, link in parse_listing(page):
                    merged.setdefault(post_id, link)
        cards = list(merged.items())
        self.log.debug("listed %d events", len(cards))

        async def fetch(card: tuple[str, str]) -> list[ScrapedEvent]:
            post_id, url = card
            return parse_event(await self.get_text(url), post_id, url, s.city, self.timezone)

        async for events in self.stream_isolated(cards, fetch, label=lambda c: c[1]):
            for event in events:  # past performances and started seasons are on the page too
                if is_current(
                    event.start_at, event.end_at, RetentionSettings(), self.timezone, time_known=event.time_known
                ):
                    yield event


def _text(node: LexborNode | None) -> str:
    return " ".join((node.text() if node else "").split())


def parse_listing(page_html: str) -> list[tuple[str, str]]:
    """(post id, page URL) of every card, each once."""
    cards: dict[str, str] = {}
    for item in LexborHTMLParser(page_html).css("div.place-archive-item[data-id]"):
        link = item.css_first("a[href]")
        if link and (url := clean_str(link.attributes.get("href"))):
            cards.setdefault(item.attributes.get("data-id") or url, url)
    return list(cards.items())


def category_pages(listing_html: str, sitemap_xml: str, site_url: str) -> list[str]:
    """Every /event_cat/<slug>/ page: the category sitemap's, then any the listing's menu adds, each once."""
    found = re.findall(r"<loc>\s*(https?://[^<\s]+/event_cat/[^<\s]+)\s*</loc>", sitemap_xml)
    found += re.findall(r'href="((?:https?://[^"/]+)?/event_cat/[^"?#]+)"', listing_html)
    pages: dict[str, str] = {}
    for href in found:
        url = urljoin(site_url + "/", href)
        pages.setdefault(unquote(url).rstrip("/").lower(), url)
    return list(pages.values())


def parse_event(page_html: str, post_id: str, url: str, city: str, timezone: str) -> list[ScrapedEvent]:
    """One event per performance of the page; [] when it gives no date."""
    top = LexborHTMLParser(page_html).css_first("#top_content")
    title = _text(top.css_first("h1")) if top else ""
    if top is None or not title:
        raise ParseError(f"{url}: no event block")
    tz = zone(timezone)
    shows, known = [], []
    for line in top.css(".dates-wrapper .date-description"):
        for d, m, y, hh, mm in _SHOW.findall(_text(line))[:1]:  # a season line: its first day
            clock = time(int(hh) % 24, int(mm)) if hh else time()
            shows.append(datetime.combine(date(int(y), int(m), int(d)), clock, tz))
            known.append(bool(hh))
    if not shows:  # undated (date-wrapper left empty)
        return []
    price_text = _text(top.css_first(".price-description"))
    description = top.css_first(".event-short-desc")
    # No price line: some pages give it in the text ("מחיר כרטיס: 45 ₪ - במכירה מוקדמת. 55 ₪ ביום המופע").
    desc_text = _text(description) if not price_text else ""
    found = _PRICE.findall(price_text or (desc_text if "מחיר" in desc_text else ""))
    prices = sorted({Decimal(a or b) for a, b in found})
    free = not prices and any(word in price_text for word in _FREE)
    if free:
        tiers = [TicketTier(name="כניסה חופשית", price=0, is_free=True)]
    else:
        tiers = [TicketTier(name="כרטיס", price=p) for p in prices]
    places = [_text(p) for p in top.css(".location-description")]
    address = places[1].removesuffix(", ישראל") if len(places) > 1 else None
    if address and address.endswith(", " + city):  # "פבזנר 50, חיפה"
        address = address.removesuffix(", " + city)
    button = top.css_first("a.event-order-button")
    purchase = clean_str(button.attributes.get("href")) if button else None
    img = top.css_first(".wrap_img img")
    first = ScrapedEvent(
        source=HaifaMuniScraper.name,
        source_event_id=f"{post_id}:{shows[0]:%Y%m%d%H%M}",
        url=url,
        title=title,
        description=html_to_text(description.html) if description else None,
        start_at=shows[0],
        time_known=known[0],
        venue_name=clean_str(places[0]) if places else None,
        address=clean_str(address),
        city=city,
        source_genres=[g for g in (_text(c) for c in top.css(".category_name span")) if g],
        organizer=f"עיריית {city}",
        image_url=img.attributes.get("src") if img else None,
        min_price=Decimal(0) if free else (prices[0] if prices else None),
        max_price=Decimal(0) if free else (prices[-1] if prices else None),
        tickets=tiers,
        extra={"purchase_url": purchase} if purchase and purchase.startswith("http") else {},
    )
    return [
        first.model_copy(update={"source_event_id": f"{post_id}:{start:%Y%m%d%H%M}", "start_at": start}, deep=True)
        for start in dict.fromkeys(shows)
    ]
