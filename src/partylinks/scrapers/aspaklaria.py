"""Aspaklaria Theatre (aspaklaria.org, "תיאטרון אספקלריא"), Jerusalem - a repertory theatre of Jewish and Israeli
drama in its hall by the Liberty Bell Park (Jabotinsky 1): plays, now and then a children's show.

A Wix site whose box office is Wix Events, read like the Museum on the Seam (``mots.py``) with Eventati's parsers
(``eventati.py``): 1) ``/event-list``, the events widget, whose page carries every listed coming date as JSON (18 on
13.12.2026); 2) ``/event-pages-sitemap.xml`` (74 pages, past ones too), which also names the dates the widget does
not show yet (42 coming in all on 13.12.2026). The slugs carry no year ("...-19-12-21-00"), so a sitemap page is
read when it changed within ``sitemap_days``. Each date is one event page (``/event-details/<slug>``) with the Wix
event object: start with its time zone, place and the theatre's own point, the ticket tiers (₪60), sold out,
status, summary and the long text.

The title is the play's name: the page's title adds the weekday, the Hebrew date, the date and the hour
("יהודי ביער | מוצ"ש | ט' בטבת | 19.12 | 21:00"), cut at the first " | ". A date that sells no ticket and says
"בהזמנה מראש בלבד" (booked in advance only: 22 of 42 dates on 13.12.2026, with no ticket on their page) is a
group booking of the hall, not a public show, and is left out; so are cancelled and undated (TBD) pages. A 0
tier is no price unless its name says free (Eventati's tiers take 0 as free). No categories: the plays are
theatre (``source_genres``). robots.txt allows all (``*?lightbox=`` aside).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import datetime, timedelta

from pydantic import Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.eventati import list_slugs, parse_event, sitemap_slugs

_FREE = re.compile(r"חינם|כניסה חופשית|ללא עלות|ללא תשלום|\bfree\b", re.IGNORECASE)


class AspaklariaSettings(SourceSettings):
    site_url: str = "https://www.aspaklaria.org"
    list_path: str = "/event-list"
    event_path: str = "/event-details/{slug}"
    event_sitemap: str = "/event-pages-sitemap.xml"
    # Sitemap pages are read when changed within this many days (their slugs carry no year).
    sitemap_days: int = 120
    # A date with no ticket whose title says this is a group booking, not a public show.
    booked_words: list[str] = Field(default_factory=lambda: ["בהזמנה מראש"])
    source_genres: list[str] = Field(default_factory=lambda: ["תיאטרון"])
    venue_name: str
    address: str
    city: str
    latitude: float | None = None
    longitude: float | None = None


class AspaklariaScraper(BaseScraper[AspaklariaSettings]):
    name = "aspaklaria"
    settings_model = AspaklariaSettings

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
    """The page's tiers, a 0 free only when the tier's name says so (else no price)."""
    out = []
    for tier in tiers:
        free = tier.price == 0 and bool(_FREE.search(tier.name or ""))
        price = None if tier.price == 0 and not free else tier.price
        out.append(tier.model_copy(update={"price": price, "is_free": free}))
    return out


def parse_page(page_html: str, url: str, s: AspaklariaSettings, timezone: str) -> ScrapedEvent | None:
    """One date's page -> its event at the theatre; None for a group booking, a cancelled or undated page."""
    event = parse_event(page_html, url, timezone)
    if event is None:
        return None
    tiers = _tiers(event.tickets)
    if not tiers and any(w in event.title for w in s.booked_words):
        return None
    prices = [t.price for t in tiers if t.price is not None]
    title = event.title.split(" | ")[0].strip() or event.title
    return event.model_copy(
        update={
            "source": AspaklariaScraper.name,
            "title": title,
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
