"""Stalker's Social Club (stalkers.co.il, "סטוקרס סושיאל קלאב"), Be'er Sheva - a bar with live music Wednesday to
Friday (Beit Eshel 17): rock, blues and cover bands, tribute nights, KaraROCKer (karaoke with a live band), Russian
stand-up, New Year's parties.

The site is a React app with its own backend (``stalkers-bar.onrender.com``); its events page reads one JSON call,
``/api/events``, which lists the coming nights (4-5 on 13.12.2026, about two weeks ahead): id, title, the poster
(Cloudinary), the text in English, Russian and Hebrew (``descEn`` / ``descRu`` / ``descHe``), the date, doors
(``open``), the show's start (``start``) and the price (``price``). The page prints a price as "₪N, payment in cash
at the entrance" and a 0 as "entry for the hat" (a hat for the musicians): so a price is paid at the door, a 0 or
no price is no price. Seats are booked on WhatsApp only, so there is no purchase link. The site has one events page
(``/events``) and no page per night: an event's URL is that page with the night's id as its anchor.

Every night is at the bar: venue, address and point come from the config. No end on the site (the end rule).
robots.txt disallows nothing.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, read_clock, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings


class StalkersSettings(SourceSettings):
    site_url: str = "https://stalkers.co.il"
    api_url: str = "https://stalkers-bar.onrender.com/api/events"
    event_path: str = "/events#{id}"
    venue_name: str
    address: str
    city: str
    latitude: float | None = None
    longitude: float | None = None


class StalkersScraper(BaseScraper[StalkersSettings]):
    name = "stalkers"
    settings_model = StalkersSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        rows = await self.get_json(s.api_url)
        if not isinstance(rows, list):
            raise TypeError(f"no events list in {s.api_url}: {str(rows)[:200]}")
        retention = RetentionSettings()
        events = []
        for row in rows:
            try:
                event = parse_event(row, s, self.timezone)
            except Exception as exc:  # noqa: BLE001 - one bad row must not cost the others
                self.record_failure(f"event {row.get('_id') if isinstance(row, dict) else row!r}", exc)
                continue
            if event and is_current(event.start_at, event.end_at, retention, self.timezone):
                events.append(event)
        for event in sorted(events, key=lambda e: e.start_at or datetime.max.replace(tzinfo=zone(self.timezone))):
            yield event


def _clock(value: Any) -> time | None:
    return read_clock(value) if isinstance(value, str) and value.strip() else None


def parse_event(row: dict[str, Any], s: StalkersSettings, timezone: str) -> ScrapedEvent | None:
    """One row of ``/api/events`` -> the night at the bar; None for an undated or untitled row."""
    event_id = str(row.get("_id") or "").strip()
    title = clean_str(row.get("title"))
    raw_date = str(row.get("date") or "")[:10]
    try:
        day = date.fromisoformat(raw_date)
    except ValueError:
        return None
    if not event_id or not title:
        return None
    tz = zone(timezone)
    start_clock = _clock(row.get("start")) or _clock(row.get("open"))
    doors_clock = _clock(row.get("open"))
    start = datetime.combine(day, start_clock or time(0), tzinfo=tz)
    doors = datetime.combine(day, doors_clock, tzinfo=tz) if doors_clock else None
    price_value = row.get("price")
    price = (
        Decimal(str(price_value))
        if isinstance(price_value, int | float) and not isinstance(price_value, bool) and price_value > 0
        else None
    )
    # A 0 is the site's "entry for the hat" and no price is nothing at all: neither is free.
    tiers = [TicketTier(name="כניסה", price=price, currency="ILS", pay_at_door=True)] if price is not None else []
    description = clean_str(row.get("descHe")) or clean_str(row.get("descEn")) or None
    image = clean_str(row.get("image"))
    return ScrapedEvent(
        source=StalkersScraper.name,
        source_event_id=event_id,
        url=s.site_url + s.event_path.format(id=event_id),
        title=title,
        description=description,
        start_at=start,
        time_known=start_clock is not None,
        venue_name=s.venue_name,
        address=s.address,
        city=s.city,
        latitude=s.latitude,
        longitude=s.longitude,
        source_genres=[],
        images=[image] if image and image.startswith("http") else [],
        tickets=tiers,
        min_price=price,
        max_price=price,
        extra={"doors_open": doors.strftime("%H:%M") if doors and doors < start else None},
    )
