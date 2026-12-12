"""Museum on the Seam (mots.org.il, "מוזיאון על התפר"), Jerusalem - a socio-political contemporary art museum:
guided tours (evening, Friday, quick tours, in Russian), gallery talks, concerts, screenings, fairs.

A Wix site whose events are Wix Events, read like Eventati (``eventati.py``'s parsers): 1) ``/event-list``, the
events widget, whose page carries every listed coming event as JSON (``"events":[{...}]``, ``hasMore: false``:
the whole list, 8 on 12.12.2026); 2) ``/event-pages-sitemap.xml`` (74 event pages, past ones too), which also
names the coming dates of a series the widget shows once ("סיור ערב במוזיאון" every Thursday: one page per
date, ``...-2026-12-24-18-00``). A sitemap slug whose date suffix is past is never fetched; one without a date
is read when its page changed within ``sitemap_days``. Each event is read from its page (``/event-details/
<slug>``), which embeds the Wix event object: start and end with the time zone (exact, ``endDateHidden`` false on
every page read), the place with coordinates, the ticket price (the Wix checkout total: "₪51.25" for a 50 ILS
ticket plus Wix's fee, as the buyer pays), sold out, status, the summary and the "פרטי האירוע" rich text.
Cancelled, undated (TBD) and past events are skipped. The place: the museum (venue, address, point from the
config) unless the page names another place (a walking tour on the seam line starts elsewhere). No
categories: genres come from the text, museums by default. robots.txt allows all (``*?lightbox=`` aside).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta

from pydantic import Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent
from partylinks.parsing import zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.eventati import list_slugs, parse_event, sitemap_slugs

# A series date's page: "sywr-rb-bmwzywn-2026-12-24-18-00" (the slug, then year-month-day-hour-minute).
_DATED = re.compile(r"-(\d{4})-(\d{2})-(\d{2})-\d{2}-\d{2}(?:-\d+)?$")


class MotsSettings(SourceSettings):
    site_url: str = "https://www.mots.org.il"
    list_path: str = "/event-list"
    event_path: str = "/event-details/{slug}"
    event_sitemap: str = "/event-pages-sitemap.xml"
    # Sitemap pages without a date in the slug are read when changed within this many days (older: past events).
    sitemap_days: int = 120
    # The museum as the page's place names it (Hebrew or English), and its street ("חיל ההנדסה 4").
    house_words: list[str] = Field(default_factory=lambda: ["התפר", "seam", "חיל ההנדסה", "heil hahandassa"])
    venue_name: str
    address: str
    city: str
    latitude: float | None = None
    longitude: float | None = None


class MotsScraper(BaseScraper[MotsSettings]):
    name = "mots"
    settings_model = MotsSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        listed = list_slugs(await self.get_text(s.site_url + s.list_path))
        sitemap = await self.optional("event sitemap", self.get_text(s.site_url + s.event_sitemap)) or ""
        today = datetime.now(zone(self.timezone)).date()  # Israel's day, never UTC's (00:00-02:00 differ)
        since = (today - timedelta(days=s.sitemap_days)).isoformat()
        changed = set(sitemap_slugs(sitemap, since))
        recent = [slug for slug in sitemap_slugs(sitemap, "") if _coming(slug, today, changed)]
        slugs = list(dict.fromkeys([*listed, *recent]))
        self.log.debug("%d listed, %d coming in the sitemap: %d pages", len(listed), len(recent), len(slugs))
        retention = RetentionSettings()
        async for event in self.stream_isolated(slugs, self._event, label=lambda slug: f"event {slug}"):
            if event and is_current(
                event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known
            ):
                yield event

    async def _event(self, slug: str) -> ScrapedEvent | None:
        url = self.settings.site_url + self.settings.event_path.format(slug=slug)
        return parse_page(await self.get_text(url), url, self.settings, self.timezone)


def _coming(slug: str, today: date, changed: set[str]) -> bool:
    """A sitemap slug worth a request: a series date not yet past, or an undated page lately ``changed``."""
    if m := _DATED.search(slug):
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3))) >= today - timedelta(days=1)
    return slug in changed


def parse_page(page_html: str, url: str, s: MotsSettings, timezone: str) -> ScrapedEvent | None:
    """One event page -> its event (the Wix event object), placed at the museum unless it names another place."""
    event = parse_event(page_html, url, timezone)
    if event is None:
        return None
    place = f"{event.venue_name or ''} {event.address or ''}".casefold()
    at_house = not place.strip() or any(w.casefold() in place for w in s.house_words)
    update: dict[str, object] = {"source": MotsScraper.name, "city": s.city}
    if at_house:
        update |= {
            "venue_name": s.venue_name,
            "address": s.address,
            "latitude": s.latitude,
            "longitude": s.longitude,
        }
    return event.model_copy(update=update)
