"""Rodeo Haifa (rodeohaifa.com, "רודיאו"), Haifa - "Haifa's oldest pub" (since 1977, Balfour 23, Hadar) with live music
every night: jazz and blues, rock and tribute bands, folk, jam sessions, Russian bard and rock nights, swing and blues
dance parties, open mic.

The site is the pub's own (no CMS): its pages read one JSON call, ``/api/events/``, which lists every coming night
(7 on 13.12.2026, about a week ahead; past nights live in the home page's archive, never read): id, start
(``begining``, with its offset) and doors (``opening``), the end when set (``closeing``, usually none), title, the
text (Hebrew, English or Russian; "##Free entry" / "#Book your seats!" written as markdown), the poster's file name
under ``/storage/``, the price (``cost``, shekels, or none), cancelled and sold-out flags and the site's genres.
Each night has its page (``/event/<id>``) and its booking page (``/order/<id>``: a seat booked with or without a
prepayment), which is the purchase link.

Every night is at the pub: venue, address and point come from the config. A price is the site's ``cost``; free only
when the text says so ("כניסה חופשית", "Free entry"); a night with neither (a hat for the musicians) has no price.
Cancelled and past nights are skipped. robots.txt: none (404), so nothing is disallowed.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, parse_iso, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.text_prices import says_free

# Markdown marks the site's text carries ("##Free entry", "#Book your seats!").
_MARKDOWN = re.compile(r"^#+\s*", re.MULTILINE)


class RodeoHaifaSettings(SourceSettings):
    site_url: str = "https://rodeohaifa.com"
    api_path: str = "/api/events/"
    event_path: str = "/event/{id}"
    order_path: str = "/order/{id}"
    image_path: str = "/storage/{name}"
    # The site's genre chips that name no genre of ours alone: the words that do (each chip is kept too).
    labels: dict[str, list[str]] = Field(default_factory=dict)
    venue_name: str
    address: str
    city: str
    latitude: float | None = None
    longitude: float | None = None


class RodeoHaifaScraper(BaseScraper[RodeoHaifaSettings]):
    name = "rodeohaifa"
    settings_model = RodeoHaifaSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        data = await self.get_json(s.site_url + s.api_path)
        rows = data.get("events") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise TypeError(f"no events list in {s.api_path}: {str(data)[:200]}")
        retention = RetentionSettings()
        events = []
        for row in rows:
            try:
                event = parse_event(row, s, self.timezone)
            except Exception as exc:  # noqa: BLE001 - one bad row must not cost the others
                self.record_failure(f"event {row.get('id') if isinstance(row, dict) else row!r}", exc)
                continue
            if event and is_current(event.start_at, event.end_at, retention, self.timezone):
                events.append(event)
        for event in sorted(events, key=lambda e: e.start_at or datetime.max.replace(tzinfo=zone(self.timezone))):
            yield event


def _text(value: Any) -> str | None:
    text = clean_str(_MARKDOWN.sub("", str(value or "").replace("\r\n", "\n")))
    return text or None


def parse_event(row: dict[str, Any], s: RodeoHaifaSettings, timezone: str) -> ScrapedEvent | None:
    """One row of ``/api/events/`` -> the night at the pub; None for a cancelled, past or undated row."""
    if row.get("is_cancel") or row.get("is_past"):
        return None
    event_id = str(row.get("id") or "").strip()
    tz = zone(timezone)
    start = parse_iso(row.get("begining") or row.get("opening"), timezone)
    title = clean_str(row.get("title"))
    if not event_id or start is None or not title:
        return None
    start = start.astimezone(tz)
    end = parse_iso(row.get("closeing"), timezone)
    end = end.astimezone(tz) if end is not None and end > start else None
    doors = parse_iso(row.get("opening"), timezone)
    doors = doors.astimezone(tz) if doors is not None else None
    description = _text(row.get("text"))
    cost = row.get("cost")
    price = Decimal(str(cost)) if isinstance(cost, int | float) and not isinstance(cost, bool) and cost > 0 else None
    if price is not None:
        tiers = [TicketTier(name="כרטיס", price=price, currency="ILS")]
    elif says_free(description):
        tiers = [TicketTier(name="כניסה חופשית", price=Decimal(0), currency="ILS", is_free=True)]
    else:
        tiers = []  # no cost and no free entry (a hat for the musicians): no price
    prices = [t.price for t in tiers if t.price is not None]
    image = clean_str(row.get("image"))
    chips = [g.strip().lower() for g in row.get("genres") or [] if isinstance(g, str) and g.strip()]
    genres = list(dict.fromkeys(w for chip in chips for w in [chip, *s.labels.get(chip, [])]))
    return ScrapedEvent(
        source=RodeoHaifaScraper.name,
        source_event_id=event_id,
        url=s.site_url + s.event_path.format(id=event_id),
        title=title,
        description=description,
        start_at=start,
        end_at=end,
        time_known=True,
        venue_name=s.venue_name,
        address=s.address,
        city=s.city,
        latitude=s.latitude,
        longitude=s.longitude,
        source_genres=genres,
        images=[s.site_url + s.image_path.format(name=image)] if image else [],
        tickets=tiers,
        min_price=min(prices) if prices else None,
        max_price=max(prices) if prices else None,
        is_sold_out=bool(row.get("is_sold_out")),
        extra={
            "purchase_url": s.site_url + s.order_path.format(id=event_id),
            "doors_open": doors.strftime("%H:%M") if doors and doors < start else None,
        },
    )
