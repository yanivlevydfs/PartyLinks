"""Lewinsohn Winery (lewinsohnwinery.com, "יקב לוינסון"), Petah Tikva - Ido Lewinsohn's garage winery (Basel 16):
its ticketed events in the winery's yard: "שישי בגראז׳" (an open wine bar every Friday, 11:00-16:00), the yearly
end-of-harvest party, tasting evenings among the barrels and masterclasses.

A Wix site whose box office is Wix Events, read like the Museum on the Seam (``mots.py``) with Eventati's parsers
(``eventati.py``): 1) the events widgets of ``/events``, ``/friday-garage`` and ``/masterclass`` (each page carries
its listed coming events as JSON; one each on 13.12.2026); 2) ``/event-pages-sitemap.xml`` (112 pages, past ones
too), which names every Friday's own page (``sysy-bgrz-2026-12-25-11-00``): a slug whose date suffix is past is
never fetched, one without a date is read when its page changed within ``sitemap_days``. Each event page
(``/event-details/<slug>``) embeds the Wix event object: start and end with the time zone, the winery's own point,
the ticket tier and price, sold out, status, the summary and the long text. Cancelled, undated and past events are
skipped. A 0 tier is no price unless its name says free (Eventati's tiers take 0 as free). No categories: the
events are wine tastings (``source_genres``). robots.txt allows all (``*?lightbox=`` aside).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta

from pydantic import Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.eventati import list_slugs, parse_event, sitemap_slugs

# A series date's page: "sysy-bgrz-2026-12-25-11-00" (the slug, then year-month-day-hour-minute).
_DATED = re.compile(r"-(\d{4})-(\d{2})-(\d{2})-\d{2}-\d{2}(?:-\d+)?$")
_FREE = re.compile(r"חינם|כניסה חופשית|ללא עלות|ללא תשלום|\bfree\b", re.IGNORECASE)


class LewinsohnSettings(SourceSettings):
    site_url: str = "https://www.lewinsohnwinery.com"
    # The pages that carry a Wix Events widget.
    list_paths: list[str] = Field(default_factory=lambda: ["/events", "/friday-garage", "/masterclass"])
    event_path: str = "/event-details/{slug}"
    event_sitemap: str = "/event-pages-sitemap.xml"
    # Sitemap pages without a date in the slug are read when changed within this many days (older: past events).
    sitemap_days: int = 120
    source_genres: list[str] = Field(default_factory=lambda: ["טעימות יין"])
    venue_name: str
    address: str
    city: str
    latitude: float | None = None
    longitude: float | None = None


class LewinsohnScraper(BaseScraper[LewinsohnSettings]):
    name = "lewinsohn"
    settings_model = LewinsohnSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        listed: list[str] = []
        for path in s.list_paths:
            page = await self.optional(f"widget {path}", self.get_text(s.site_url + path))
            listed += list_slugs(page) if page else []
        sitemap = await self.optional("event sitemap", self.get_text(s.site_url + s.event_sitemap)) or ""
        today = datetime.now(zone(self.timezone)).date()  # Israel's day, never UTC's (00:00-02:00 differ)
        changed = set(sitemap_slugs(sitemap, (today - timedelta(days=s.sitemap_days)).isoformat()))
        coming = sorted(
            (slug for slug in dict.fromkeys(sitemap_slugs(sitemap, "")) if _coming(slug, today, changed)),
            key=lambda slug: _slug_day(slug) or date.max,
        )
        slugs = list(dict.fromkeys([*listed, *coming]))
        self.log.debug("%d listed, %d coming in the sitemap: %d pages", len(listed), len(coming), len(slugs))
        retention = RetentionSettings()
        async for event in self.stream_isolated(slugs, self._event, label=lambda slug: f"event {slug}"):
            if event and is_current(
                event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known
            ):
                yield event

    async def _event(self, slug: str) -> ScrapedEvent | None:
        url = self.settings.site_url + self.settings.event_path.format(slug=slug)
        return parse_page(await self.get_text(url), url, self.settings, self.timezone)


def _slug_day(slug: str) -> date | None:
    if m := _DATED.search(slug):
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return None


def _coming(slug: str, today: date, changed: set[str]) -> bool:
    """A sitemap slug worth a request: a series date not yet past, or an undated page lately ``changed``."""
    if (day := _slug_day(slug)) is not None:
        return day >= today - timedelta(days=1)
    return slug in changed


def _tiers(tiers: list[TicketTier]) -> list[TicketTier]:
    """The page's tiers, a 0 free only when the tier's name says so (else no price)."""
    out = []
    for tier in tiers:
        free = tier.price == 0 and bool(_FREE.search(tier.name or ""))
        price = None if tier.price == 0 and not free else tier.price
        out.append(tier.model_copy(update={"price": price, "is_free": free}))
    return out


def parse_page(page_html: str, url: str, s: LewinsohnSettings, timezone: str) -> ScrapedEvent | None:
    """One event page -> its event at the winery; None for a cancelled, undated or broken page."""
    event = parse_event(page_html, url, timezone)
    if event is None:
        return None
    tiers = _tiers(event.tickets)
    prices = [t.price for t in tiers if t.price is not None]
    return event.model_copy(
        update={
            "source": LewinsohnScraper.name,
            "venue_name": s.venue_name,
            "address": s.address,
            "city": s.city,
            "latitude": s.latitude,
            "longitude": s.longitude,
            "tickets": tiers,
            "min_price": min(prices) if prices else None,
            "max_price": max(prices) if prices else None,
            "source_genres": list(s.source_genres),
        }
    )
