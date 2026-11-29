"""Lehavim community centre (matnaslehavim.org.il) - the council's matnas: shows, parties, jazz nights, Hanukkah.

A custom server-rendered PHP site (not Bina: ``/events/`` is 404). Listing: ``/?page=events-activities``, one
page with every upcoming card ("13 אירועים קרובים נמצאו", 29.11.2026; no paging; the category and month
selects only filter the same cards). A card holds the category chip, a status badge ("פתוח להרשמה" /
"הכניסה חופשית"), "DD/MM/YYYY HH:MM", title, full text, place and artwork (``assets/uploads/``); most link
to the matnas' Tickchak white label (matnaslehavim.tickchak.co.il/<id>), some to a form or a partner page,
some to nothing. There is no event page of its own. Prices: the badge "הכניסה חופשית" is free; else the
Tickchak page's JSON-LD offers (``price_hosts``, one request each; a bare 0 is no price), else the amounts or
free entry the text writes. Some cards are services, not events (a lending storeroom, a library home
delivery, the playroom's opening): ``skip_title_words``. robots.txt: Crawl-delay 10.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import AsyncIterator
from datetime import datetime, time
from decimal import Decimal
from urllib.parse import urljoin, urlsplit

from pydantic import BaseModel, ConfigDict, Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.models import ScrapedEvent, TicketTier, TierStatus
from partylinks.parsing import clean_str, zone
from partylinks.retention import RetentionSettings, is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.seller_page import fetch_seller_page, seller_tiers
from partylinks.scrapers.text_prices import text_tickets

_WHEN = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})(?:\s+(\d{1,2}):(\d{2}))?")
_TICKCHAK_ID = re.compile(r"tickchak\.co\.il/(\d+)")


class Place(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class MatnasLehavimSettings(SourceSettings):
    site_url: str = "https://www.matnaslehavim.org.il"
    listing_path: str = "/?page=events-activities"
    city: str = "להבים"
    organizer: str = 'מתנ"ס להבים'
    # Card place -> its street and pin; a place not listed keeps its name only.
    venues: dict[str, Place] = Field(default_factory=dict)
    # The site's generic categories -> a label the declared genres know ("מפגש" is a concert or a talk).
    category_labels: dict[str, str] = Field(default_factory=dict)
    free_badges: list[str] = Field(default_factory=lambda: ["הכניסה חופשית", "כניסה חופשית"])
    sold_out_badges: list[str] = Field(default_factory=lambda: ["אזל", "מלא", "ההרשמה נסגרה"])
    cancelled_badges: list[str] = Field(default_factory=lambda: ["בוטל"])
    # Sellers whose event page has JSON-LD prices: read once per event.
    price_hosts: list[str] = Field(default_factory=lambda: ["tickchak.co.il"])


class MatnasLehavimScraper(BaseScraper[MatnasLehavimSettings]):
    name = "matnaslehavim"
    settings_model = MatnasLehavimSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        listing = urljoin(s.site_url, s.listing_path)
        events = parse_listing(await self.get_text(listing), s, self.timezone)
        events.sort(key=lambda e: e.start_at or datetime.max.replace(tzinfo=zone(self.timezone)))
        retention = RetentionSettings()
        for event in events:
            if not is_current(event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known):
                continue
            seller = event.extra.get("purchase_url")
            if seller and not event.tickets and _host_in(seller, s.price_hosts):
                page = await fetch_seller_page(self, seller)
                # The seller's own prices, else the amounts / free entry the text writes.
                set_tiers(event, (seller_tiers(page, seller) if page else []) or text_tickets(event.description))
                mark_sold_out(event)
            yield event


def _host_in(url: str, hosts: list[str]) -> bool:
    host = urlsplit(url).hostname or ""
    return any(host == h or host.endswith("." + h) for h in hosts)


def _text(node: LexborNode | None) -> str:
    return " ".join(node.text(separator=" ").split()) if node else ""


def set_tiers(event: ScrapedEvent, tiers: list[TicketTier]) -> None:
    priced = [t.price for t in tiers if t.price is not None]
    event.tickets = tiers
    event.min_price = min(priced) if priced else None
    event.max_price = max(priced) if priced else None


def parse_start(text: str, timezone: str) -> tuple[datetime | None, bool]:
    """The card's "DD/MM/YYYY HH:MM"; 00:00 / 00:01 is the site's "no hour" (a date-only entry)."""
    m = _WHEN.search(text)
    if not m:
        return None, False
    hour, minute = (int(m[4]), int(m[5])) if m[4] else (0, 0)
    known = bool(m[4]) and (hour, minute) not in ((0, 0), (0, 1))
    try:
        day = datetime(int(m[3]), int(m[2]), int(m[1])).date()
        clock = time(hour, minute) if known else time(0, 0)
    except ValueError:  # "31/02/2026": no date
        return None, False
    return datetime.combine(day, clock, tzinfo=zone(timezone)), known


def parse_card(card: LexborNode, s: MatnasLehavimSettings, timezone: str) -> ScrapedEvent | None:
    """One listing card; None when it has no title or date, or is cancelled."""
    title = clean_str(_text(card.css_first("h3")))
    calendar = card.css_first("i.fa-calendar")
    start, time_known = parse_start(_text(calendar.parent) if calendar else "", timezone)
    if not title or start is None:
        return None
    chips = [_text(span) for span in card.css("div.absolute span")]
    category = chips[0] if chips else None
    badge = chips[1] if len(chips) > 1 else ""
    if any(b in badge for b in s.cancelled_badges):
        return None
    link = card.css_first("a[href]")
    href = (link.attributes.get("href") or "").strip() if link else ""
    seller = href if href.startswith("http") and _host_in(href, ["tickchak.co.il", "cotarbut.com"]) else None
    body = card.css_first("p")
    description = clean_str(body.text(separator=" ")) if body else None
    place_icon = card.css_first("i.fa-location-dot")
    place = clean_str(_text(place_icon.parent)) if place_icon and place_icon.parent else None
    spot = s.venues.get(place or "")
    image = card.css_first("img[src]")
    image_src = (image.attributes.get("src") or "") if image else ""
    tickchak = _TICKCHAK_ID.search(href)
    key = f"tickchak-{tickchak[1]}" if tickchak else hashlib.sha1(f"{title}|{start.date()}".encode()).hexdigest()[:12]
    sold_out = any(b in badge for b in s.sold_out_badges)
    event = ScrapedEvent(
        source=MatnasLehavimScraper.name,
        source_event_id=key,
        url=seller or urljoin(s.site_url, s.listing_path),
        title=title,
        description=description,
        start_at=start,
        time_known=time_known,
        venue_name=place,
        address=f"{spot.address}, {s.city}" if spot and spot.address else None,
        city=s.city,
        latitude=spot.latitude if spot else None,
        longitude=spot.longitude if spot else None,
        source_genres=[g.lower() for g in (category, s.category_labels.get(category or "")) if g],
        organizer=s.organizer,
        images=[urljoin(s.site_url + "/", image_src)] if image_src else [],
        is_sold_out=sold_out,
        extra={"purchase_url": seller} if seller else {},
    )
    if any(b in badge for b in s.free_badges):  # the site's own free flag
        set_tiers(event, [TicketTier(name="כניסה חופשית", price=Decimal(0), is_free=True)])
    elif not (seller and _host_in(seller, s.price_hosts)):  # a priced seller's page is read in scrape()
        set_tiers(event, text_tickets(description))
    mark_sold_out(event)
    return event


def mark_sold_out(event: ScrapedEvent) -> None:
    if event.is_sold_out:
        for tier in event.tickets:
            tier.status = TierStatus.SOLD_OUT


def parse_listing(page_html: str, s: MatnasLehavimSettings, timezone: str) -> list[ScrapedEvent]:
    """Every card of the events page, in the site's order."""
    tree = LexborHTMLParser(page_html)
    grid = tree.css_first("div.grid.animate-fade-up")
    events = []
    for card in grid.iter() if grid else []:
        if event := parse_card(card, s, timezone):
            events.append(event)
    return events
