"""Lewinsohn Winery (lewinsohnwinery.com): the Wix Events widgets and sitemap, then each event's page.

Fixtures (13.12.2026), cut to the Wix event data the scraper reads (the widget's ``"events"`` list, each page's
``"event"`` object and JSON-LD; Wix's calendar token blanked): the /events widget (the end-of-harvest party), the
event pages sitemap (112 pages), the end-of-harvest party on 18.12.2026 (₪210) and the Friday of 25.12.2026
(₪185).
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.scrapers import build_scraper
from partylinks.scrapers.lewinsohn import LewinsohnScraper, LewinsohnSettings, _coming, _tiers, parse_page

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "lewinsohn"
SITE = "https://www.lewinsohnwinery.com"
HARVEST = f"{SITE}/event-details/yrw-swp-bzyr-2026"
FRIDAY = f"{SITE}/event-details/sysy-bgrz-2026-12-25-11-00"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text("utf-8")


def _settings() -> LewinsohnSettings:
    return LewinsohnSettings.model_validate(Settings().sources["lewinsohn"])


def test_harvest_party_is_at_the_winery_with_its_price_and_hours() -> None:
    event = parse_page(_read("harvest.html"), HARVEST, _settings(), TZ)
    assert event is not None
    assert event.source == "lewinsohn" and event.source_event_id
    assert event.title == "אירוע סוף בציר 2026"
    assert event.start_at == datetime(2026, 12, 18, 10, 0, tzinfo=IL) and event.time_known
    assert event.end_at == datetime(2026, 12, 18, 16, 0, tzinfo=IL)
    assert (event.venue_name, event.address, event.city) == ("יקב לוינסון", "בזל 16", "פתח תקווה")
    assert (event.latitude, event.longitude) == (32.096766, 34.8675401)
    assert event.min_price == Decimal(210) and not event.tickets[0].is_free
    assert event.source_genres == ["טעימות יין"]
    assert "סוף בציר" in (event.description or "")
    assert event.images and event.images[0].startswith("https://static.wixstatic.com/media/")
    assert event.extra["purchase_url"] == HARVEST
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and "tastings" in enriched.genres


def test_a_friday_in_the_garage_is_its_own_dated_event() -> None:
    event = parse_page(_read("friday.html"), FRIDAY, _settings(), TZ)
    assert event is not None
    assert event.title == "שישי בגראז׳"
    assert event.start_at == datetime(2026, 12, 25, 11, 0, tzinfo=IL)
    assert event.min_price == Decimal(185)


def test_zero_tier_is_no_price_unless_named_free() -> None:
    paid, free = _tiers([TicketTier(name="כרטיס", price=Decimal(0)), TicketTier(name="כניסה חופשית", price=Decimal(0))])
    assert paid.price is None and not paid.is_free
    assert free.price == 0 and free.is_free


def test_sitemap_dated_slugs_past_are_never_fetched() -> None:
    today = date(2026, 12, 13)
    assert _coming("sysy-bgrz-2026-12-25-11-00", today, set())
    assert not _coming("sysy-bgrz-2026-12-11-11-00", today, set())
    assert not _coming("yrw-swp-bzyr-2024", today, set())  # undated and not changed lately
    assert _coming("yrw-swp-bzyr-2026", today, {"yrw-swp-bzyr-2026"})


def test_broken_page_is_skipped() -> None:
    assert parse_page("<html><body>nothing</body></html>", HARVEST, _settings(), TZ) is None


def test_run_reads_the_widgets_and_the_coming_sitemap_pages() -> None:
    scraper = build_scraper("lewinsohn", Settings())
    assert isinstance(scraper, LewinsohnScraper)
    scraper.http.request_delay_seconds = 0
    asked: list[str] = []
    pages = {HARVEST: "harvest.html", FRIDAY: "friday.html"}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        asked.append(path)
        if path in ("/events", "/friday-garage", "/masterclass"):
            return httpx.Response(200, text=_read("events.html"))
        if path == "/event-pages-sitemap.xml":
            return httpx.Response(200, text=_read("event_pages_sitemap.xml"))
        if (name := pages.get(str(request.url))) is not None:
            return httpx.Response(200, text=_read(name))
        return httpx.Response(404)

    async def go() -> list[ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.events()]

    events = asyncio.run(go())
    assert not scraper.failures  # the 404s are skipped quietly
    assert "/event-details/sysy-bgrz-2026-12-11-11-00" not in asked  # a past Friday: never fetched
    assert "/event-details/sysy-bgrz-2026-12-25-11-00" in asked or date.today() > date(2026, 12, 26)
    titles = [e.title for e in events]
    assert set(titles) <= {"אירוע סוף בציר 2026", "שישי בגראז׳"}
