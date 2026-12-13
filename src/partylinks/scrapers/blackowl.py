"""Black Owl House (blackowlhouse.com, "ДОМ чёрной СОВЫ", "בית הינשוף השחור"), Ra'anana: an independent
Russian-language theatre for children and adults in its own hall (Zarhin 3) that tours its plays to culture halls
and clubs (Haifa, Ashdod, Rishon LeZion, Petah Tikva, Netanya, Jaffa) and sells its own seats.

A Wix site whose box office is Wix Events, read like Pub HaMiflezet (``hamiflezet.py``) with Eventati's parsers
(``eventati.py``): 1) the home page, whose events widget carries every listed coming date as JSON (18 on 13.12.2026);
2) ``/event-pages-sitemap.xml`` (666 pages back to 2021), which also names the dates the widget does not show (a
Hebrew-language show: 19 coming in all on 13.12.2026). The slugs carry no year, so a sitemap page is read when it
changed within ``sitemap_days``. Each date is one page (``/afisha/<slug>``) with the Wix event object: start with its
time zone, the place (name, address, the site's map point), the ticket tiers (child / adult; their prices carry the
site's 2.5% booking fee: ₪87.13 for an ₪85 seat), sold out, status and the text.

Places: the site's place name maps to our venue (Hebrew name, locality, measured point) in the config (``halls``):
the site's own points are Google's, one is a culture hall under another name ("Бейт Йоханан" is the Netanya culture
hall, as the hall's own box office lists it), one lies ~300 m off (Hanut 31); an unmapped place keeps the site's name
and address, the town of its point, and is geocoded. Titles are Russian (the Hebrew pages are the same text). No
categories: every date is a play (``source_genres``), the title's words add more (``title_words``), a text for
children ("для детей") adds kids; genres from the title only (``title_genres_only``). A 0 tier is no price unless its
name says free. Cancelled and undated pages are skipped. robots.txt allows all (``*?lightbox=`` aside).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import datetime, timedelta

from pydantic import BaseModel, Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.eventati import list_slugs, parse_event

_FREE = re.compile(r"бесплатн|свободный вход|חינם|כניסה חופשית|\bfree\b", re.IGNORECASE)
_LOC = re.compile(r"<loc>([^<]+)</loc>\s*(?:<lastmod>([^<]+)</lastmod>)?")


class BlackOwlHall(BaseModel):
    venue_name: str
    city: str
    address: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class BlackOwlSettings(SourceSettings):
    site_url: str = "https://www.blackowlhouse.com"
    list_path: str = "/"
    event_path: str = "/afisha/{slug}"
    event_sitemap: str = "/event-pages-sitemap.xml"
    # Sitemap pages are read when changed within this many days (their slugs carry no year).
    sitemap_days: int = 120
    # The site's place name -> our venue.
    halls: dict[str, BlackOwlHall] = Field(default_factory=dict)
    source_genres: list[str] = Field(default_factory=lambda: ["תיאטרון"])
    # A word of the title (lower case) -> more words our genres read.
    title_words: dict[str, list[str]] = Field(default_factory=dict)
    # Words of the text that make the date a children's show.
    kids_words: list[str] = Field(default_factory=lambda: ["для детей", "לילדים"])
    kids_genres: list[str] = Field(default_factory=lambda: ["ילדים"])


class BlackOwlScraper(BaseScraper[BlackOwlSettings]):
    name = "blackowl"
    settings_model = BlackOwlSettings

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


def sitemap_slugs(sitemap_xml: str, since: str) -> list[str]:
    """Slugs of the sitemap's ``/afisha/<slug>`` pages changed on or after ``since`` (YYYY-MM-DD)."""
    out = []
    for loc, lastmod in _LOC.findall(sitemap_xml):
        if (m := re.search(r"/afisha/([^/?#]+)$", loc.strip())) and (not lastmod or lastmod[:10] >= since):
            out.append(m.group(1))
    return out


def _tiers(tiers: list[TicketTier]) -> list[TicketTier]:
    """The page's tiers, each once (the page repeats its JSON-LD offers), a 0 free only when the tier's name says so
    (else no price)."""
    out = []
    for tier in {(t.name, t.price): t for t in tiers}.values():
        free = tier.price == 0 and bool(_FREE.search(tier.name or ""))
        price = None if tier.price == 0 and not free else tier.price
        out.append(tier.model_copy(update={"price": price, "is_free": free}))
    return out


def parse_page(page_html: str, url: str, s: BlackOwlSettings, timezone: str) -> ScrapedEvent | None:
    """One date's page -> the play at its venue; None for a cancelled or undated page."""
    event = parse_event(page_html, url, timezone)
    if event is None:
        return None
    hall = s.halls.get(event.venue_name or "")
    tiers = _tiers(event.tickets)
    prices = [t.price for t in tiers if t.price is not None]
    title = (event.title or "").lower()
    genres = list(s.source_genres)
    for word, more in s.title_words.items():
        if word in title:
            genres += more
    if any(w in (event.description or "").lower() for w in s.kids_words):
        genres += s.kids_genres
    place = (
        {
            "venue_name": hall.venue_name,
            "address": hall.address,
            "city": hall.city,
            "latitude": hall.latitude if hall.longitude is not None else None,
            "longitude": hall.longitude if hall.latitude is not None else None,
        }
        if hall
        else {"latitude": None, "longitude": None}  # the site's point is Google's: geocoded from the address
    )
    return event.model_copy(
        update={
            "source": BlackOwlScraper.name,
            **place,
            "tickets": tiers,
            "min_price": min(prices) if prices else None,
            "max_price": max(prices) if prices else None,
            "is_sold_out": event.is_sold_out and bool(tiers),
            "source_genres": list(dict.fromkeys(genres)),
        }
    )
