"""JustLoveIt Productions (justloveit.co.il) - a youth-party producer's own site (Base44 app).

The pages are a JavaScript shell; the data comes from the app's public Base44 entities API
(``/api/apps/<app id>/entities/Event``), the one call the site's own pages make: every party with its date,
doors / end / last-entry times, venue name, audience (``age_range``), ticket price, Go-Out ticket link and poster.
One request a run. The site's event pages are ``/events/<slug>/`` for the slugs its bundle names (config
``page_slugs``), ``/events/night-<id>`` for any other row.

The descriptions are written before the details are known: "שעות: יפורסמו בקרוב" and a "[שמות הדיג׳ייז
יתווספו כאן]" lineup placeholder are dropped (the hours come from the row's own fields). The audience and the
entry policy lead the text. The Go-Out link is the seller: kept, without the producer's ``ref``, as the
purchase link, so dedup merges this listing with Go-Out's own.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import BaseModel, Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import ParseError, clean_str, to_float, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

# ponytail: retention's defaults (config/settings.yaml uses the same); pass Settings.retention in if they ever differ.
_RETENTION = RetentionSettings()
_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_CLOCK = re.compile(r"(\d{1,2}):(\d{2})")
_NAME_LINE = re.compile(r"^\s*שם האירוע\s*:\s*(.+?)\s*$", re.MULTILINE)
_SERIAL = re.compile(r"\s*#\s*\d+\s*$")
# Lines written before the details are known: a "[... יתווספו כאן]" placeholder, "יפורסמו / תפורסם בקרוב".
_PLACEHOLDER = re.compile(r"^\s*(\[[^\]]*\]|[^\n:]{1,20}:\s*(יפורסמו|יפורסם|תפורסם|תפורסמנה)\s+בקרוב)\s*$")


class Venue(BaseModel):
    venue_name: str | None = None
    address: str | None = None
    city: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class JustLoveItSettings(SourceSettings):
    site_url: str = "https://justloveit.co.il"
    app_id: str = "690ba496f4c8b4ecbf30ab00"
    entities_path: str = "/api/apps/{app_id}/entities/{entity}"
    # Row id -> the page slug the site's bundle maps it to; other rows are /events/night-<id>.
    page_slugs: dict[str, str] = Field(default_factory=dict)
    event_path: str = "/events/{slug}/"
    default_slug: str = "night-{id}"
    # Statuses of rows the site does not show as coming: skipped (anything else, "upcoming" today, is read).
    hidden_statuses: list[str] = Field(
        default_factory=lambda: ["cancelled", "canceled", "draft", "hidden", "past", "ended"]
    )
    page_limit: int = 500
    # The site's location field -> the venue's name, address and point (the rows carry only a name).
    venues: dict[str, Venue] = Field(default_factory=dict)
    default_city: str = "תל אביב-יפו"
    organizer: str = "JustLoveIt Productions"
    genres: list[str] = Field(default_factory=lambda: ["מסיבות נוער"])
    # Query parameters of the ticket link that only track the producer's referral.
    tracking_params: list[str] = Field(default_factory=lambda: ["ref"])


class JustLoveItScraper(BaseScraper[JustLoveItSettings]):
    name = "justloveit"
    settings_model = JustLoveItSettings

    def default_headers(self) -> dict[str, str]:
        return super().default_headers() | {"X-App-Id": self.settings.app_id}

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        url = s.site_url + s.entities_path.format(app_id=s.app_id, entity="Event")
        rows = await self.get_json(url, params={"limit": s.page_limit, "sort": "date"})
        if not isinstance(rows, list):
            raise ParseError(f"Event: expected a list, got {json.dumps(rows)[:120]}")
        self.log.debug("listed %d events", len(rows))
        for row in rows:
            if not isinstance(row, dict):
                continue
            try:
                event = parse_event(row, s, self.timezone)
            except Exception as exc:  # noqa: BLE001 - one bad row must not cost the others
                self.record_failure(f"event {row.get('id')}", exc)
                continue
            if event and is_current(
                event.start_at, event.end_at, _RETENTION, self.timezone, time_known=event.time_known
            ):
                yield event


def _when(day: str, clock: Any, timezone: str) -> datetime | None:
    d = _DATE.fullmatch(day)
    c = _CLOCK.fullmatch(str(clock or "").strip())
    if not d or not c:
        return None
    return datetime(int(d[1]), int(d[2]), int(d[3]), int(c[1]) % 24, int(c[2]), tzinfo=zone(timezone))


def _title(row: dict[str, Any], description: str, venue: str | None) -> str | None:
    named = _NAME_LINE.search(description)
    title = clean_str(named[1]) if named else clean_str(_SERIAL.sub("", str(row.get("name") or "")))
    if title and venue and venue not in title:
        title = f"{title} | {venue}"
    return title


def _description(row: dict[str, Any], text: str) -> str | None:
    kept = "\n".join(line for line in text.splitlines() if not _PLACEHOLDER.match(line))
    head = []
    if audience := clean_str(row.get("age_range")):
        head.append(f"קהל: {audience}")
    if last := clean_str(row.get("last_entry_time")):
        head.append(f"כניסה אחרונה: {last}")
    if policy := clean_str(row.get("entry_policy")):
        head.append(policy)
    return clean_str("\n".join(head) + "\n\n" + kept) if head else clean_str(kept)


def _purchase_url(link: Any, s: JustLoveItSettings) -> str | None:
    link = clean_str(link)
    if not link or not link.startswith("http"):
        return None
    parts = urlsplit(link)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in s.tracking_params]
    return urlunsplit(parts._replace(query=urlencode(query)))


def parse_event(row: dict[str, Any], s: JustLoveItSettings, timezone: str) -> ScrapedEvent | None:
    """One ``Event`` row -> event; None for a sample, a hidden row, or one without a date and hour."""
    status = clean_str(row.get("status"))
    if row.get("is_sample") or (status and status.lower() in s.hidden_statuses):
        return None
    event_id = clean_str(row.get("id"))
    day = str(row.get("date") or "").strip()[:10]
    start = _when(day, row.get("doors_open_time") or row.get("time"), timezone)
    if not event_id or not start:
        return None
    end = _when(day, row.get("end_time"), timezone)
    if end and end <= start:
        end += timedelta(days=1)
    location = clean_str(row.get("location"))
    place = s.venues.get(location or "") or Venue()
    venue = place.venue_name or location
    text = str(row.get("description") or "")
    title = _title(row, text, venue)
    if not title:
        return None
    price = to_float(row.get("ticket_cost"))
    # A bare 0 is no price, never "free" (the site has no free flag).
    tickets = [TicketTier(name="כרטיס", price=Decimal(str(price)))] if price and price > 0 else []
    image = clean_str(row.get("image_url"))
    slug = s.page_slugs.get(event_id) or s.default_slug.format(id=event_id)
    return ScrapedEvent(
        source=JustLoveItScraper.name,
        source_event_id=event_id,
        url=s.site_url + s.event_path.format(slug=slug),
        title=title,
        description=_description(row, text),
        tickets=tickets,
        start_at=start,
        end_at=end,
        venue_name=venue,
        address=place.address,
        city=place.city or clean_str(row.get("city")) or s.default_city,
        latitude=place.latitude,
        longitude=place.longitude,
        source_genres=list(s.genres),
        organizer=s.organizer,
        images=[image] if image and image.startswith("http") else [],
        extra={"purchase_url": _purchase_url(row.get("ticket_link"), s), "title_en": clean_str(row.get("name"))},
    )
