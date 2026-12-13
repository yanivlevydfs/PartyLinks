"""Pub HaMiflezet (hamiflezet.org, "פאב המפלצת"), Jerusalem - a community pub in Kiryat HaYovel (Chile 8) with its
own nightly line-up: singer-songwriters and bands, jam nights, open mic, stand-up and improv, karaoke, pub quiz, a
neighbourhood cinema club, talks and literary evenings.

A Wix site whose events are Wix Events, read like Aspaklaria (``aspaklaria.py``) with Eventati's parsers
(``eventati.py``): 1) ``/אירועים``, the events widget, whose page carries every listed coming event as JSON (39 on
13.12.2026); 2) ``/event-pages-sitemap.xml`` (690 pages, past ones back to 2021), which also names the coming dates
the widget does not show yet (monthly karaoke and jam nights into July 2027: 42 coming in all on 13.12.2026). The
slugs carry no year, so a sitemap page is read when it changed within ``sitemap_days``. Each event's page
(``/event-details/<slug>``) holds the Wix event object: start with its time zone, the ticket tiers (₪40-85),
sold out, status, the summary and the long text.

Every event is at the pub: its venue, address and point come from the config (the pages' place is written three
ways: "פאב המפלצת - Hamiflezet pub", "ירושלים", English or Hebrew street). Most nights sell no ticket: free only
when the page says so ("כניסה חופשית", 17 of 49), else no price; a 0 tier is no price unless its name says free.
Wix's "soldOut" on a night that sells no ticket (registration type 4) is not sold out.
Cancelled and undated (TBD) pages are skipped. No categories: genres come from the text. robots.txt allows all
(``*?lightbox=`` aside).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from decimal import Decimal

from pydantic import Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.eventati import list_slugs, parse_event, sitemap_slugs

_FREE = re.compile(r"חינם|כניסה חופשית|ללא עלות|ללא תשלום|\bfree\b", re.IGNORECASE)


class HamiflezetSettings(SourceSettings):
    site_url: str = "https://www.hamiflezet.org"
    list_path: str = "/%D7%90%D7%99%D7%A8%D7%95%D7%A2%D7%99%D7%9D"  # /אירועים
    event_path: str = "/event-details/{slug}"
    event_sitemap: str = "/event-pages-sitemap.xml"
    # Sitemap pages are read when changed within this many days (their slugs carry no year).
    sitemap_days: int = 150
    # Words in a page's text that make the night free.
    free_words: list[str] = Field(default_factory=lambda: ["כניסה חופשית", "הכניסה חופשית", "הכניסה חינם"])
    venue_name: str
    address: str
    city: str
    latitude: float | None = None
    longitude: float | None = None


class HamiflezetScraper(BaseScraper[HamiflezetSettings]):
    name = "hamiflezet"
    settings_model = HamiflezetSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        listed = list_slugs(await self.get_text(s.site_url + s.list_path))
        sitemap = await self.optional("event sitemap", self.get_text(s.site_url + s.event_sitemap)) or ""
        today = datetime.now(zone(self.timezone)).date()  # Israel's day, never UTC's (00:00-02:00 differ)
        changed = sitemap_slugs(sitemap, (today - timedelta(days=s.sitemap_days)).isoformat())
        slugs = list(dict.fromkeys([*listed, *changed]))  # the widget's (soonest first), then the sitemap's
        self.log.debug("%d listed, %d changed in the sitemap: %d pages", len(listed), len(changed), len(slugs))
        retention = RetentionSettings()
        async for event in self.stream_isolated(slugs, self._event, label=lambda slug: f"event {slug}"):
            if event and is_current(
                event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known
            ):
                yield event

    async def _event(self, slug: str) -> ScrapedEvent | None:
        url = self.settings.site_url + self.settings.event_path.format(slug=slug)
        return parse_page(await self.get_text(url), url, self.settings, self.timezone)


def _tiers(tiers: list[TicketTier]) -> list[TicketTier]:
    """The page's tiers, each once (the page repeats its JSON-LD offers), a 0 free only when the tier's name says so
    (else no price)."""
    out = []
    for tier in {(t.name, t.price): t for t in tiers}.values():
        free = tier.price == 0 and bool(_FREE.search(tier.name or ""))
        price = None if tier.price == 0 and not free else tier.price
        out.append(tier.model_copy(update={"price": price, "is_free": free}))
    return out


def parse_page(page_html: str, url: str, s: HamiflezetSettings, timezone: str) -> ScrapedEvent | None:
    """One event's page -> the night at the pub; None for a cancelled or undated page."""
    event = parse_event(page_html, url, timezone)
    if event is None:
        return None
    tiers = _tiers(event.tickets)
    prices = [t.price for t in tiers if t.price is not None]
    # Wix says "soldOut" for a night that sells nothing (registration "4", no ticket on the page): sold out only
    # when the page sells tickets.
    sold_out = event.is_sold_out and bool(event.tickets)
    if not prices and any(w in (event.description or "") for w in s.free_words):
        tiers = [TicketTier(name="כניסה חופשית", price=Decimal(0), currency="ILS", is_free=True)]
        prices = [Decimal(0)]
    return event.model_copy(
        update={
            "source": HamiflezetScraper.name,
            "venue_name": s.venue_name,
            "address": s.address,
            "city": s.city,
            "latitude": s.latitude,
            "longitude": s.longitude,
            "tickets": tiers,
            "min_price": min(prices) if prices else None,
            "max_price": max(prices) if prices else None,
            "is_sold_out": sold_out,
        }
    )
