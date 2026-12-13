"""DAVAI Theatre (davai-group.org, "תיאטרון דוואי"): an independent clown and physical theatre group with its own
studio in Jaffa (Franzos 12), selling its own seats (WooCommerce tickets) to its shows there and on tour (culture
halls, the Tel Aviv Museum, festivals), and hosting guest shows at the studio.

A WordPress site with The Events Calendar, read like ``tribe.py``: one call to ``/wp-json/tribe/events/v1/events``
from Israel's today (29 coming dates on 13.12.2026, one page) gives each date's start and end, price
(``cost_details``), artwork, HTML text and venue (name, address, town, the site's map point). Unlike the clubs of
``tribe.py`` the group tours, so the venue is each date's own: the site's venue id maps to a Hebrew name, the
official locality and a measured point in the config (``venues``); the site's own points are not trusted (its
Jerusalem festival hall sits in the West Bank). An unknown venue keeps the site's name, address and town and is
geocoded. A date with no venue whose title names a known one ("@ סטודיו דוואי") gets that one.

The site has no event categories (its only one is a past festival's): every date is theatre, and a show whose
title marks an age up to ``kids_max_age`` ("(3+)") is a children's show too. Titles carry the age and the place
("אור (16+) @ חיפה", "גוש (6+) | הצגה אורחת"): the title is the show's name, the age is ``min_age``. A date sold
elsewhere (a festival) links there (``website``); the rest are sold on the date's own page. A bare 0 is no price.
The site answers plain clients 403 (a firewall rule); Chrome's TLS passes. Its time zone is a fixed offset that is
often wrong ("UTC+3" in December): the wall clock is read in Israel's zone.
"""

from __future__ import annotations

import html
import re
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent
from partylinks.parsing import ParseError, clean_str, html_to_text, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.tribe import TribeSettings
from partylinks.scrapers.tribe import parse_event as parse_tribe_event

_AGE = re.compile(r"\((?:גיל\s*)?(\d{1,2})\s*\+\)")
# The title's tail: " @ <place>" and " | הצגה אורחת".
_TAIL = re.compile(r"\s*[@|].*$")
# Lines of a video embed's markup that the description's HTML carries as text.
_MARKUP = re.compile(r"<[a-z/!][^>]*>|\{[^}]*:[^}]*\}", re.IGNORECASE)


class DavaiVenue(BaseModel):
    venue_name: str
    address: str | None = None
    city: str
    latitude: float | None = None
    longitude: float | None = None
    # Names a title gives the place ("@ סטודיו דוואי"), for a date without a venue.
    names: list[str] = Field(default_factory=list)


class DavaiSettings(SourceSettings):
    site_url: str = "https://davai-group.org"
    api_path: str = "/wp-json/tribe/events/v1/events"
    per_page: int = Field(50, ge=1, le=50)
    max_pages: int = Field(20, ge=1)
    # The site's venue id -> our venue.
    venues: dict[str, DavaiVenue] = Field(default_factory=dict)
    # A show marked for this age or younger ("(3+)") is a children's show.
    kids_max_age: int = 6
    genres: list[str] = Field(default_factory=lambda: ["תיאטרון"])
    kids_genres: list[str] = Field(default_factory=lambda: ["ילדים"])
    # The text ends at the calendar box ("Details": empty date / time, "Add to calendar"); a leading trailer label goes.
    text_stops: list[str] = Field(default_factory=lambda: ["Details", "Add to calendar"])
    text_heads: list[str] = Field(default_factory=lambda: ["טריילר"])


class DavaiScraper(BaseScraper[DavaiSettings]):
    name = "davai"
    settings_model = DavaiSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        today = datetime.now(zone(self.timezone)).date().isoformat()  # Israel's day, never UTC's
        url: str | None = f"{s.site_url}{s.api_path}?per_page={s.per_page}&start_date={today}"
        items: list[dict[str, Any]] = []
        for _ in range(s.max_pages):
            if not url:
                break
            page = await self.get_json(url, expect=dict)
            items += [e for e in page.get("events") or [] if isinstance(e, dict)]
            url = page.get("next_rest_url") or None
        self.log.debug("listed %d dates", len(items))
        retention = RetentionSettings()
        for item in items:
            try:
                event = parse_event(item, s, self.timezone)
            except (ParseError, ValueError, KeyError) as exc:
                self.record_failure(str(item.get("url") or item.get("id")), exc)
                continue
            if event and is_current(event.start_at, event.end_at, retention, self.timezone):
                yield event


def _venue(item: dict[str, Any], s: DavaiSettings, title: str) -> DavaiVenue | None:
    raw = item.get("venue") if isinstance(item.get("venue"), dict) else {}
    if raw and (known := s.venues.get(str(raw.get("id")))):
        return known
    if raw and clean_str(str(raw.get("venue") or "")):
        return DavaiVenue(
            venue_name=html.unescape(clean_str(str(raw["venue"])) or ""),
            address=clean_str(str(raw.get("address") or "")),
            city=html.unescape(clean_str(str(raw.get("city") or "")) or ""),
        )
    place = title.split("@", 1)[1] if "@" in title else ""
    return next((v for v in s.venues.values() if any(n in place for n in v.names)), None)


def _text(description: str, s: DavaiSettings) -> str | None:
    """The date's text without the page furniture: the embed's markup, the leading "@" / trailer label, and the
    calendar box from "Details" on (empty date and time, "Add to calendar" links)."""
    lines = [line for line in (html_to_text(description) or "").splitlines() if not _MARKUP.search(line)]
    if cut := next((i for i, line in enumerate(lines) if line.strip() in s.text_stops), None):
        lines = lines[:cut]
    while lines and lines[0].strip() in ("", "@", *s.text_heads):
        lines.pop(0)
    return clean_str("\n".join(lines))


def parse_event(item: dict[str, Any], s: DavaiSettings, timezone: str) -> ScrapedEvent | None:
    """One date of the events API -> the show at its venue; None for a hidden or unpublished date."""
    full_title = html.unescape(clean_str(str(item.get("title") or "")) or "")
    venue = _venue(item, s, full_title)
    if venue is None:
        raise ParseError("date without a venue")
    base = TribeSettings(cron=s.cron, site_url=s.site_url, venue_name=venue.venue_name, price_hosts=[])
    # The site's zone is a fixed offset ("UTC+3" on December dates, "UTC+2" on others): its wall clock is Israel's
    # (the hours the box offices sell), so the dates are read in Israel's zone.
    event = parse_tribe_event({**item, "timezone": timezone}, base, DavaiScraper.name, timezone)
    if event is None:
        return None
    age = int(m.group(1)) if (m := _AGE.search(full_title)) else None
    title = clean_str(_AGE.sub("", _TAIL.sub("", full_title))) or full_title
    kids = age is not None and age <= s.kids_max_age
    return event.model_copy(
        update={
            "title": title,
            "description": _text(str(item.get("description") or ""), s),
            "venue_name": venue.venue_name,
            "address": venue.address,
            "city": venue.city,
            "latitude": venue.latitude if venue.longitude is not None else None,
            "longitude": venue.longitude if venue.latitude is not None else None,
            "min_age": age,
            "event_types": [],
            "source_genres": [*s.genres, *(s.kids_genres if kids else [])],
            "extra": {"purchase_url": event.extra.get("purchase_url") or str(event.url)},
        }
    )
