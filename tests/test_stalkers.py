"""Stalker's Social Club (stalkers.co.il): the site's own ``/api/events`` call, one row per coming night.

Fixture (13.12.2026): ``/api/events`` as served, the 5 coming nights (17.12.2026-1.1.2027): Story of the Blues,
Shadow Rebels, KaraROCKer (₪80, cash at the door), VR Band and the New Year's party; every one but KaraROCKer
without a price.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent
from partylinks.scrapers import build_scraper
from partylinks.scrapers.stalkers import StalkersScraper, StalkersSettings, parse_event

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURE = Path(__file__).parent / "fixtures" / "stalkers" / "events.json"
CFG = StalkersSettings.model_validate(
    {
        "cron": "0 0 * * *",
        "venue_name": "סטוקרס סושיאל קלאב",
        "address": "בית אשל 17, באר שבע",
        "city": "באר שבע",
        "latitude": 31.2375747,
        "longitude": 34.7918634,
    }
)


def _rows() -> list[dict[str, Any]]:
    return json.loads(FIXTURE.read_text("utf-8"))


def _row(event_id: str) -> dict[str, Any]:
    return next(r for r in _rows() if r["_id"] == event_id)


def test_priced_night_paid_at_the_door() -> None:
    event = parse_event(_row("6af1d9ba48276b0f6bc9e703"), CFG, TZ)
    assert event is not None
    assert event.source == "stalkers" and event.source_event_id == "6af1d9ba48276b0f6bc9e703"
    assert event.title == "KaraROCKer"
    assert event.start_at == datetime(2026, 12, 24, 21, 0, tzinfo=IL) and event.time_known
    assert event.end_at is None  # the site gives no end: enrichment's end rule
    assert event.extra["doors_open"] == "20:00"
    assert (event.venue_name, event.address, event.city) == ("סטוקרס סושיאל קלאב", "בית אשל 17, באר שבע", "באר שבע")
    assert (event.latitude, event.longitude) == (31.2375747, 34.7918634)
    assert event.min_price == Decimal(80) == event.max_price
    assert event.tickets[0].pay_at_door and not event.tickets[0].is_free
    assert event.images and event.images[0].startswith("https://res.cloudinary.com/")
    assert str(event.url) == "https://stalkers.co.il/events#6af1d9ba48276b0f6bc9e703"
    assert "purchase_url" not in event.extra  # seats are booked on WhatsApp
    assert event.description and "KaraROCKer" in event.description  # the Hebrew text
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and "karaoke" in enriched.genres


def test_no_price_and_a_zero_are_no_price() -> None:
    blank = parse_event(_row("6b0c205406899a71a142d270"), CFG, TZ)
    assert blank is not None and blank.min_price is None and not blank.tickets
    hat = parse_event({**_row("6b0c205406899a71a142d270"), "price": 0}, CFG, TZ)  # "entry for the hat"
    assert hat is not None and hat.min_price is None and not hat.tickets


def test_genres_from_the_text() -> None:
    event = parse_event(_row("6b0c205406899a71a142d270"), CFG, TZ)
    assert event is not None
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and "blues" in enriched.genres


def test_undated_untitled_or_timeless_rows() -> None:
    row = _row("6b0c207606899a71a142d273")
    assert parse_event({**row, "date": None}, CFG, TZ) is None
    assert parse_event({**row, "date": "soon"}, CFG, TZ) is None
    assert parse_event({**row, "title": ""}, CFG, TZ) is None
    english = parse_event({**row, "descHe": ""}, CFG, TZ)
    assert english is not None and english.description and english.description.startswith("Beyond Boundaries")
    doors_only = parse_event({**row, "start": ""}, CFG, TZ)
    assert doors_only is not None and doors_only.start_at == datetime(2026, 12, 18, 20, 0, tzinfo=IL)
    no_clock = parse_event({**row, "start": None, "open": None}, CFG, TZ)
    assert no_clock is not None and not no_clock.time_known


def test_run_reads_the_api_once() -> None:
    scraper = build_scraper("stalkers", Settings())
    assert isinstance(scraper, StalkersScraper)
    scraper.http.request_delay_seconds = 0
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        if request.url.path == "/api/events":
            return httpx.Response(200, text=FIXTURE.read_text("utf-8"), headers={"content-type": "application/json"})
        return httpx.Response(404)

    async def go() -> list[ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.events()]

    events = asyncio.run(go())
    assert asked == ["/api/events"] and not scraper.failures
    starts = [e.start_at for e in events if e.start_at]
    assert starts == sorted(starts)  # nearest first (the fixture's past nights drop out as the days pass)
    assert {e.source_event_id for e in events} <= {r["_id"] for r in _rows()}
