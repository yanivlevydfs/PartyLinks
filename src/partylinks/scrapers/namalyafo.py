"""Jaffa Port (namalyafo.co.il, "נמל יפו") - the port's own what's-on, run by Atarim: holiday parties and fairs at
Beit HaMechulot (the container house), "ג'אז בעוגן" and concerts in the port's halls, exhibitions, talks, tours.

A WordPress site (Yoast, WPML, ACF) behind Cloudflare that answers Israeli IPs only. Its events page
(/אירועים-בנמל/, filters by category and month) draws from the ``events`` post type, which the REST API gives whole:

- ``/wp-json/wp/v2/events?per_page=100`` (paged to the end): title, page, the ACF fields (``start_date`` /
  ``end_date`` "20261212", ``time`` "20:00:00", ``body`` text, ``type`` basic / tickets / register,
  ``tickets_link``: GoShow mostly, ``image``: a media id, ``recurring_event``), categories and location ids.
- ``/wp-json/wp/v2/event-categories`` and ``/wp-json/wp/v2/namal-location``: their names (one call each).
- ``/wp-json/wp/v2/media?include=...``: the pictures' files (one call).

Each post becomes one event per day of its span (up to ``max_span_days``; a season's umbrella post, a month-long
exhibition or "הבארבי בנמל יפו" (2024-2029) is no one event). The time is ``acf.time``, else the text's clocks
(per weekday "רביעי 10:00-21:30", a range, "בשעה 20:00"); days the text calls off are dropped. A post with a
ticket link keeps it as the purchase link (GoShow's listing of the same show merges with it). Free only when the
text says so. Venue: the post's location, else a hall its title names ("בעוגן"), else the port.
"""

from __future__ import annotations

import html
from collections.abc import AsyncIterator
from datetime import date, datetime
from typing import Any
from urllib.parse import urljoin

from pydantic import BaseModel, Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent
from partylinks.parsing import clean_str, html_to_text, read_clock, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.namaltlv import Post, build_events, clean_title, media_ids, media_urls


class Place(BaseModel):
    """A hall of the port: its name, address and point."""

    venue_name: str
    address: str
    latitude: float
    longitude: float


class NamalYafoSettings(SourceSettings):
    site_url: str = "https://www.namalyafo.co.il"
    events_api: str = "/wp-json/wp/v2/events"
    categories_api: str = "/wp-json/wp/v2/event-categories"
    locations_api: str = "/wp-json/wp/v2/namal-location"
    media_api: str = "/wp-json/wp/v2/media"
    per_page: int = 100
    city: str = "תל אביב-יפו"
    organizer: str = "נמל יפו"
    # The port itself, for a post that names no hall.
    port: Place = Place(venue_name="נמל יפו", address="נמל יפו", latitude=32.0517, longitude=34.7487)
    # Location names (the site's taxonomy) and title words ("בעוגן") -> a hall.
    places: dict[str, Place] = Field(default_factory=dict)
    title_places: dict[str, str] = Field(default_factory=dict)
    max_span_days: int = 14
    free_phrases: list[str] = Field(default_factory=lambda: ["וההשתתפות חופשיות"])
    # Category names -> a label the genres know.
    category_labels: dict[str, str] = Field(default_factory=dict)


class NamalYafoScraper(BaseScraper[NamalYafoSettings]):
    name = "namalyafo"
    settings_model = NamalYafoSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        rows: list[dict[str, Any]] = []
        page = 1
        while True:
            batch = await self.get_json(
                urljoin(s.site_url, s.events_api), params={"per_page": s.per_page, "page": page}, expect=list
            )
            rows += [r for r in batch if isinstance(r, dict)]
            if len(batch) < s.per_page:
                break
            page += 1
        categories = await self.optional("categories", self._names(s.categories_api)) or {}
        locations = await self.optional("locations", self._names(s.locations_api)) or {}
        media = (
            await self.optional("artwork", media_urls(self, urljoin(s.site_url, s.media_api), media_ids(rows))) or {}
        )
        today = datetime.now(zone(self.timezone)).date()
        events: list[ScrapedEvent] = []
        for row in rows:
            try:
                events += parse_row(row, categories, locations, media, s, self.timezone, today)
            except Exception as exc:  # noqa: BLE001 - one bad post must not cost the others
                self.record_failure(f"event {row.get('id')}", exc)
        far = datetime.max.replace(tzinfo=zone(self.timezone))
        events.sort(key=lambda e: e.start_at or far)  # nearest first
        retention = RetentionSettings()
        for event in events:
            if is_current(event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known):
                yield event

    async def _names(self, path: str) -> dict[int, str]:
        rows = await self.get_json(urljoin(self.settings.site_url, path), params={"per_page": 100}, expect=list)
        return {r["id"]: html.unescape(r["name"]) for r in rows if isinstance(r, dict) and "id" in r and r.get("name")}


def acf_day(value: Any) -> date | None:
    """ACF's "20261212"."""
    text = (clean_str(value) or "").strip()
    try:
        return date(int(text[:4]), int(text[4:6]), int(text[6:8])) if len(text) == 8 and text.isdigit() else None
    except ValueError:
        return None


def place_of(title: str, location_names: list[str], s: NamalYafoSettings) -> Place:
    for name in location_names:
        if name in s.places:
            return s.places[name]
    for word, name in s.title_places.items():
        if word in title and name in s.places:
            return s.places[name]
    return s.port


def parse_row(
    row: dict[str, Any],
    categories: dict[int, str],
    locations: dict[int, str],
    media: dict[int, str],
    s: NamalYafoSettings,
    timezone: str,
    today: date,
) -> list[ScrapedEvent]:
    """One REST post -> one event per day of its span (none for a long span, an undated or unpublished post)."""
    url = clean_str(row.get("link"))
    title = clean_title((row.get("title") or {}).get("rendered"))
    if not url or not title or row.get("status") not in (None, "publish"):
        return []
    acf = row.get("acf") if isinstance(row.get("acf"), dict) else {}
    first = acf_day(acf.get("start_date"))
    if first is None:
        return []
    last = max(acf_day(acf.get("end_date")) or first, first)
    text = html_to_text(clean_str(acf.get("body"))) or html_to_text((row.get("excerpt") or {}).get("rendered")) or ""
    post = Post(
        id=str(row.get("id")),
        url=url,
        title=title,
        text=text,
        first=first,
        last=last,
        clock=read_clock(acf.get("time")) if clean_str(acf.get("time")) else None,
    )
    names = [categories[i] for i in row.get("event-categories") or [] if isinstance(i, int) and i in categories]
    place = place_of(title, [locations[i] for i in row.get("namal-location") or [] if i in locations], s)
    tickets_link = clean_str(acf.get("tickets_link"))
    purchase = tickets_link if tickets_link and tickets_link.startswith(("http://", "https://")) else url
    image = media.get(acf.get("image") or 0) or media.get(acf.get("header_image") or 0)
    base: dict[str, Any] = {
        "source": NamalYafoScraper.name,
        "description": text or None,
        "venue_name": place.venue_name,
        "address": place.address,
        "city": s.city,
        "latitude": place.latitude,
        "longitude": place.longitude,
        "source_genres": [g.lower() for g in dict.fromkeys(s.category_labels.get(n, n) for n in names) if g],
        "organizer": s.organizer,
        "images": [image] if image else [],
        "extra": {"purchase_url": purchase},
    }
    return build_events(post, base, s, timezone, today)
