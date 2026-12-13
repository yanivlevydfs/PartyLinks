"""Rodeo Haifa (rodeohaifa.com): the site's own ``/api/events/`` call, one row per coming night.

Fixture (13.12.2026): ``/api/events/`` as served, the 7 coming nights (13-19.12.2026): a free double feature
("כניסה חופשית!"), a jam ("##Free entry"), a ₪70 trio, two ₪95 Russian rock tributes and a blues dance party with a
hat for the musicians (no price).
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
from partylinks.scrapers.rodeohaifa import RodeoHaifaScraper, RodeoHaifaSettings, parse_event

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURE = Path(__file__).parent / "fixtures" / "rodeohaifa" / "events.json"
CFG = RodeoHaifaSettings.model_validate(
    {
        "cron": "0 0 * * *",
        "venue_name": "רודיאו",
        "address": "בלפור 23, חיפה",
        "city": "חיפה",
        "latitude": 32.8081649,
        "longitude": 34.9955343,
        "labels": {"jam": ["live music"]},
    }
)


def _rows() -> list[dict[str, Any]]:
    return json.loads(FIXTURE.read_text("utf-8"))["events"]


def _row(event_id: str) -> dict[str, Any]:
    return next(r for r in _rows() if r["id"] == event_id)


def test_paid_night_with_its_price_doors_and_poster() -> None:
    event = parse_event(_row("2_4wrq1t"), CFG, TZ)
    assert event is not None
    assert event.source == "rodeohaifa" and event.source_event_id == "2_4wrq1t"
    assert event.title == "Shady Grove Trio — Beatles, Pink Floyd, Rolling Stones and more"
    assert event.start_at == datetime(2026, 12, 16, 21, 0, tzinfo=IL) and event.time_known
    assert event.end_at is None  # the site gives no end: enrichment's end rule
    assert event.extra["doors_open"] == "20:30"
    assert (event.venue_name, event.address, event.city) == ("רודיאו", "בלפור 23, חיפה", "חיפה")
    assert (event.latitude, event.longitude) == (32.8081649, 34.9955343)
    assert event.min_price == Decimal(70) == event.max_price and not event.tickets[0].is_free
    assert event.images == ["https://rodeohaifa.com/storage/0810a6b89b684001a01aa4a955f322b4.jpg"]
    assert str(event.url) == "https://rodeohaifa.com/event/2_4wrq1t"
    assert event.extra["purchase_url"] == "https://rodeohaifa.com/order/2_4wrq1t"
    assert event.source_genres == ["rock", "country"]
    assert event.description and "#" not in event.description and "\r" not in event.description
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and {"rock_indie", "country"} <= set(enriched.genres)


def test_free_entry_only_when_the_text_says_so() -> None:
    hebrew = parse_event(_row("2YRetwcJ"), CFG, TZ)  # "כניסה חופשית!"
    assert hebrew is not None and hebrew.min_price == 0 and hebrew.tickets[0].is_free
    english = parse_event(_row("caNAOzBG"), CFG, TZ)  # "##Free entry"
    assert english is not None and english.min_price == 0 and english.tickets[0].is_free
    hat = parse_event(_row("f9y9ZYwM"), CFG, TZ)  # no cost, a hat for the musicians
    assert hat is not None and hat.min_price is None and not hat.tickets


def test_a_zero_cost_is_no_price() -> None:
    row = {**_row("f9y9ZYwM"), "cost": 0}
    event = parse_event(row, CFG, TZ)
    assert event is not None and event.min_price is None and not event.tickets


def test_labels_name_a_genre_for_the_sites_chips() -> None:
    event = parse_event(_row("caNAOzBG"), CFG, TZ)
    assert event is not None and event.source_genres == ["jam", "live music"]
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and "live_show" in enriched.genres


def test_cancelled_past_or_undated_rows_are_skipped() -> None:
    row = _row("2_4wrq1t")
    assert parse_event({**row, "is_cancel": True}, CFG, TZ) is None
    assert parse_event({**row, "is_past": True}, CFG, TZ) is None
    assert parse_event({**row, "begining": None, "opening": None}, CFG, TZ) is None
    assert parse_event({**row, "title": ""}, CFG, TZ) is None


def test_sold_out_and_an_end_before_the_start() -> None:
    row = {**_row("2_4wrq1t"), "is_sold_out": True, "closeing": "2026-12-16T20:00:00+02:00"}
    event = parse_event(row, CFG, TZ)
    assert event is not None and event.is_sold_out and event.end_at is None
    row = {**row, "closeing": "2026-12-16T23:30:00+02:00"}
    event = parse_event(row, CFG, TZ)
    assert event is not None and event.end_at == datetime(2026, 12, 16, 23, 30, tzinfo=IL)


def test_run_reads_the_api_once() -> None:
    scraper = build_scraper("rodeohaifa", Settings())
    assert isinstance(scraper, RodeoHaifaScraper)
    scraper.http.request_delay_seconds = 0
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        if request.url.path == "/api/events/":
            return httpx.Response(200, text=FIXTURE.read_text("utf-8"), headers={"content-type": "application/json"})
        return httpx.Response(404)

    async def go() -> list[ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.events()]

    events = asyncio.run(go())
    assert asked == ["/api/events/"] and not scraper.failures
    starts = [e.start_at for e in events if e.start_at]
    assert starts == sorted(starts)  # nearest first (the fixture's past nights drop out as the days pass)
    assert {e.source_event_id for e in events} <= {r["id"] for r in _rows()}
