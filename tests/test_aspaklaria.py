"""Aspaklaria Theatre (aspaklaria.org): the Wix Events widget and sitemap, then each date's page.

Fixtures (13.12.2026), cut to the Wix event data the scraper reads (the widget's ``"events"`` list, each page's
``"event"`` object and JSON-LD; Wix's calendar token blanked): the event list (18 coming dates), the event pages
sitemap (74 pages), "יהודי ביער" on 19.12.2026 (₪60 tickets) and "לבד בניו יורק" on 21.12.2026 (booked in
advance only: no ticket on the page).
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.scrapers import build_scraper
from partylinks.scrapers.aspaklaria import AspaklariaScraper, AspaklariaSettings, _tiers, parse_page

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "aspaklaria"
PLAY = "https://www.aspaklaria.org/event-details/yhwdy-byr-mwzs-t-btbt-19-12-21-00"
BOOKED = "https://www.aspaklaria.org/event-details/lbd-bnyw-ywrq-ywm-sny-y-btbt-21-12-bhzmnh-mrs-blbd"
CFG = AspaklariaSettings.model_validate(
    {
        "cron": "0 0 * * *",
        "venue_name": "תיאטרון אספקלריא",
        "address": "זאב ז'בוטינסקי 1",
        "city": "ירושלים",
        "latitude": 31.7685569,
        "longitude": 35.2227054,
    }
)


def _read(name: str) -> str:
    return (FIXTURES / name).read_text("utf-8")


def test_play_date_is_the_play_at_the_theatre_with_its_price() -> None:
    event = parse_page(_read("play.html"), PLAY, CFG, TZ)
    assert event is not None
    assert event.source == "aspaklaria" and event.source_event_id
    assert event.title == "יהודי ביער"  # not "יהודי ביער | מוצ"ש | ט' בטבת | 19.12 | 21:00"
    assert event.start_at == datetime(2026, 12, 19, 21, 0, tzinfo=IL) and event.time_known
    assert (event.venue_name, event.address, event.city) == ("תיאטרון אספקלריא", "זאב ז'בוטינסקי 1", "ירושלים")
    assert (event.latitude, event.longitude) == (31.7685569, 35.2227054)
    assert event.min_price == Decimal(60) and not event.tickets[0].is_free
    assert event.source_genres == ["תיאטרון"]
    assert event.description
    assert event.images and event.images[0].startswith("https://static.wixstatic.com/media/")
    assert event.extra["purchase_url"] == PLAY
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and "theatre" in enriched.genres


def test_booked_in_advance_date_without_tickets_is_left_out() -> None:
    assert parse_page(_read("booked.html"), BOOKED, CFG, TZ) is None


def test_zero_tier_is_no_price_unless_named_free() -> None:
    paid, free = _tiers([TicketTier(name="כרטיס", price=Decimal(0)), TicketTier(name="כניסה חופשית", price=Decimal(0))])
    assert paid.price is None and not paid.is_free
    assert free.price == 0 and free.is_free


def test_cancelled_or_dateless_page_is_skipped() -> None:
    assert parse_page("<html><body>nothing</body></html>", PLAY, CFG, TZ) is None


def test_run_reads_the_list_and_the_changed_sitemap_pages() -> None:
    scraper = build_scraper("aspaklaria", Settings())
    assert isinstance(scraper, AspaklariaScraper)
    scraper.http.request_delay_seconds = 0
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        asked.append(path)
        if path == "/event-list":
            return httpx.Response(200, text=_read("event_list.html"))
        if path == "/event-pages-sitemap.xml":
            return httpx.Response(200, text=_read("event_pages_sitemap.xml"))
        if str(request.url) == PLAY:
            return httpx.Response(200, text=_read("play.html"))
        if str(request.url) == BOOKED:
            return httpx.Response(200, text=_read("booked.html"))
        return httpx.Response(404)

    async def go() -> list[ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.events()]

    events = asyncio.run(go())
    assert not scraper.failures  # the 404s are skipped quietly
    assert "/event-details/yhwdy-byr-mwzs-t-btbt-19-12-21-00" in asked
    assert [e.title for e in events] in (["יהודי ביער"], [])  # [] once 19.12.2026 is past
