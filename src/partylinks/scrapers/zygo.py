"""ZYGO (zygo.co.il).

Listing: ``GET api.zygo.co.il/v1/event?limit&skip`` (all of Israel; ``/v1/event/<city>``
narrows it to one city when ``city_slug`` is set). The API caps pages
at 10 items and returns them in a shuffled order, so ``skip`` alone can miss
events. The list is therefore walked repeatedly until a full pass yields no new
ids (bounded by ``max_passes``).
Details: the event page's ``__NEXT_DATA__`` holds the event incl. ticket tiers.
Private events are not in the list; the ones another site links to (Popit sells through
Zygo) are read from those linked pages, so dedup can merge them and they get prices.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from pydantic import Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import (
    ParseError,
    clean_str,
    has_time,
    html_to_text,
    next_data,
    parse_iso,
    to_decimal,
    to_float,
    to_int,
)
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

CENTS = Decimal("0.01")


class ZygoSettings(SourceSettings):
    site_url: str
    api_url: str
    city_slug: str = ""  # empty = every city
    list_path: str
    event_page_path: str
    page_size: int = Field(10, ge=1)
    max_pages: int = Field(50, ge=1)
    max_passes: int = Field(4, ge=1)


class ZygoScraper(BaseScraper[ZygoSettings]):
    reads_linked_urls = True
    name = "zygo"
    settings_model = ZygoSettings
    link_hosts = ("zygo.co.il",)

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        ids = await self._list_event_ids()
        if not ids:
            raise ParseError("the event listing is empty")
        prefix = self.settings.site_url + "/event/"
        linked = [url for url in self.linked_urls if url.startswith(prefix)]
        self.log.debug("listed %d events, %d more linked from other sites", len(ids), len(linked))
        seen: set[str] = set()  # a linked page can be a listed event under its other id
        retention = RetentionSettings()
        async for event in self.stream_isolated([*ids, *linked], self._fetch_event, label=lambda i: i):
            # A weeks-long "every Friday" promo that began earlier, or a placeholder date years ahead.
            if not is_current(event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known):
                continue
            if event.source_event_id not in seen:
                seen.add(event.source_event_id)
                yield event

    async def _list_event_ids(self) -> list[str]:
        s = self.settings
        url = s.api_url + s.list_path.format(city_slug=s.city_slug).rstrip("/")

        async def page(index: int) -> tuple[list[dict[str, Any]], None]:
            batch = await self.get_json(url, params={"limit": s.page_size, "skip": index * s.page_size}, expect=list)
            return [item for item in batch if isinstance(item, dict)], None

        seen: dict[str, dict[str, Any]] = {}
        for pass_no in range(1, s.max_passes + 1):
            before = len(seen)
            items = await self.paginate(page, s.page_size, s.max_pages)
            for item in items:
                if item.get("id"):
                    seen.setdefault(str(item["id"]), item)
            self.log.debug("pass %d: %d new ids", pass_no, len(seen) - before)
            if len(seen) == before:
                break
        # The API shuffles its pages (Nov 2026): soonest first, a run a deploy cuts holds the nearest events.
        return [str(item["id"]) for item in soonest_first(list(seen.values()))]

    async def _fetch_event(self, event_id: str) -> ScrapedEvent:
        """``event_id`` is a listed id, or a linked page's full URL."""
        if event_id.startswith("http"):
            page_url = event_id
        else:
            page_url = self.settings.site_url + self.settings.event_page_path.format(event_id=event_id)
        return parse_event(next_data(await self.get_text(page_url)), page_url)


def soonest_first(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Listing rows by ``startDate``, ascending; rows without one keep their order, last."""
    far = datetime.max.replace(tzinfo=UTC)
    return sorted(items, key=lambda e: parse_iso(e.get("startDate")) or far)


def parse_event(data: dict[str, Any], page_url: str) -> ScrapedEvent:
    props = data.get("props", {}).get("pageProps") or {}
    event = props.get("event")
    if not event or not event.get("id"):
        raise ParseError("event missing from pageProps")

    location = event.get("location") or {}
    address = clean_str(location.get("address"))
    currency = event.get("currency") or "ILS"
    price_range = event.get("priceRange") or {}
    fee_rate = None if event.get("producerAbsorbsFee") else to_decimal(event.get("feeRate"))
    tickets = [_parse_ticket(t, currency, fee_rate) for t in event.get("tickets") or [] if isinstance(t, dict)]

    return ScrapedEvent(
        source=ZygoScraper.name,
        source_event_id=str(event["id"]),
        url=page_url,
        title=clean_str(event.get("title")) or "",
        description=html_to_text(event.get("description")) or clean_str(props.get("shortDescription")),
        start_at=parse_iso(event.get("startDate")),
        time_known=has_time(event.get("startDate")),
        end_at=parse_iso(event.get("endDate")),
        address=address,
        city=_city_from_address(address),
        latitude=to_float(location.get("lat")),
        longitude=to_float(location.get("lng")),
        source_genres=[g for t in [*(event.get("tags") or []), *(event.get("eventTags") or [])] if (g := _label(t))],
        artists=[name for a in event.get("artists") or [] if (name := _label(a))],
        min_age=to_int(event.get("minAge")),
        organizer=clean_str((event.get("produced_by") or {}).get("name"))
        or clean_str((event.get("creator") or {}).get("username")),
        images=[
            img
            for img in [event.get("image"), event.get("whatsappImage"), *(event.get("images") or []), *(event.get("gallery") or [])]
            if isinstance(img, str) and img.startswith("http")
        ],
        currency=currency,
        min_price=to_decimal(price_range.get("min")),
        max_price=to_decimal(price_range.get("max")),
        is_sold_out=bool(tickets) and all(t.is_sold_out or not t.is_active for t in tickets),
        tickets=tickets,
        extra={
            "visibility": event.get("visibility"),
            "identifier": event.get("identifier"),
            "fee_percent": event.get("feeRate"),
            "producer_absorbs_fee": event.get("producerAbsorbsFee"),
            "hot_message": (event.get("initalMessage") or {}).get("message"),
        },
    )


def _parse_ticket(ticket: dict[str, Any], currency: str, fee_rate: Decimal | None) -> TicketTier:
    price = to_decimal(ticket.get("price"))
    return TicketTier(
        source_ticket_id=clean_str(ticket.get("id") or ticket.get("_id")),
        name=clean_str(ticket.get("title")) or "Ticket",
        description=clean_str(ticket.get("description")),
        price=price,
        original_price=to_decimal(ticket.get("fullPrice")),
        service_fee=(price * fee_rate / 100).quantize(CENTS) if price and fee_rate else None,
        currency=ticket.get("currency") or currency,
        is_free=bool(ticket.get("freeTicket")) or price == 0,
        is_active=bool(ticket.get("active", True)),
        is_sold_out=ticket.get("isHaveTickets") is False,
        sale_start=parse_iso(ticket.get("startSaleDate")),
        sale_end=parse_iso(ticket.get("endSaleDate")),
    )


_REGION = re.compile(r"district|^hasharon$|^the sharon$|מחוז|^השרון$|^מרכז", re.IGNORECASE)

def _city_from_address(address: str | None) -> str | None:
    """Google-formatted addresses end with "..., <city> [<zip>], <country>"."""
    parts = [p.strip(" 0123456789") for p in (address or "").split(",")]
    parts = [p for p in parts if p]
    city = parts[-2] if len(parts) >= 2 else None
    return None if city is None or _REGION.search(city) else city  # "Center District", "HaSharon"


def _label(value: Any) -> str | None:
    if isinstance(value, dict):
        value = value.get("name") or value.get("title")
    return clean_str(value)
