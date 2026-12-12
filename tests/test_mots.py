"""Museum on the Seam (mots.org.il): the Wix Events widget and sitemap, then each event's page.

Fixtures (12.12.2026), cut to the Wix event data the scraper reads (the widget's ``"events"`` list, each page's
``"event"`` object and JSON-LD; Wix's media tokens blanked): the event list (8 coming events), the event pages
sitemap (74 pages), the Friday guided tour of 25.12.2026 and the English concert of 9.12.2026.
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
from partylinks.models import ScrapedEvent
from partylinks.scrapers import build_scraper
from partylinks.scrapers.mots import MotsScraper, MotsSettings, _coming, parse_page

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "mots"
TOUR = "https://www.mots.org.il/event-details/sywr-mwdrk-ywm-sysy-2026-12-25-10-00"
CONCERT = "https://www.mots.org.il/event-details/invisible-maps-a-concert-by-classical-guitarist-gian-marco-ciampa"
CFG = MotsSettings.model_validate(
    {
        "cron": "0 0 * * *",
        "venue_name": "מוזיאון על התפר",
        "address": "חיל ההנדסה 4",
        "city": "ירושלים",
        "latitude": 31.7861835,
        "longitude": 35.2267831,
    }
)


def _read(name: str) -> str:
    return (FIXTURES / name).read_text("utf-8")


def test_friday_tour_has_its_exact_hours_and_the_museum() -> None:
    event = parse_page(_read("friday_tour.html"), TOUR, CFG, TZ)
    assert event is not None
    assert (event.source, event.source_event_id) == ("mots", "972215fd-fd43-42b0-aff8-c86a7bd3b079")
    assert event.title == "סיור מודרך יום שישי"
    assert event.start_at == datetime(2026, 12, 25, 10, 0, tzinfo=IL) and event.time_known
    assert event.end_at == datetime(2026, 12, 25, 11, 0, tzinfo=IL)  # the page's own end
    assert (event.venue_name, event.address, event.city) == ("מוזיאון על התפר", "חיל ההנדסה 4", "ירושלים")
    assert (event.latitude, event.longitude) == (31.7861835, 35.2267831)
    assert event.min_price == Decimal("51.25") and event.tickets[0].is_free is False  # Wix's checkout total
    assert event.description and event.description.startswith("סיור בתערוכות במוזיאון על התפר")
    assert event.images and event.images[0].startswith("https://static.wixstatic.com/media/")
    assert event.extra["purchase_url"] == TOUR
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and enriched.genres


def test_english_place_name_is_the_museum() -> None:
    event = parse_page(_read("concert.html"), CONCERT, CFG, TZ)
    assert event is not None
    assert event.venue_name == "מוזיאון על התפר"  # the page says "Museum on the Seam"
    assert event.end_at == datetime(2026, 12, 9, 20, 30, tzinfo=IL)


def test_another_place_keeps_its_own_name() -> None:
    html = _read("friday_tour.html").replace("Museum on the Seam", "שער שכם").replace("Heil HaHandassa St. 4", "")
    event = parse_page(html, TOUR, CFG, TZ)
    assert event is not None
    assert event.venue_name == "שער שכם" and event.city == "ירושלים"
    assert event.address != "חיל ההנדסה 4"


def test_cancelled_or_dateless_page_is_skipped() -> None:
    html = _read("friday_tour.html")
    assert parse_page(html.replace('"status":0', '"status":3', 1), TOUR, CFG, TZ) is None
    assert parse_page("<html><body>nothing</body></html>", TOUR, CFG, TZ) is None


def test_sitemap_series_dates_in_the_past_are_not_fetched() -> None:
    today = date(2026, 12, 12)
    assert _coming("sywr-rb-bmwzywn-2026-12-24-18-00", today, set())
    assert not _coming("sywr-rb-bmwzywn-2026-09-10-18-00", today, set())
    assert not _coming("sywr-ywm-sysy", today, set())  # undated and not lately changed
    assert _coming("sywr-ywm-sysy", today, {"sywr-ywm-sysy"})


def test_run_reads_the_list_and_coming_sitemap_pages() -> None:
    scraper = build_scraper("mots", Settings())
    assert isinstance(scraper, MotsScraper)
    scraper.http.request_delay_seconds = 0
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        asked.append(path)
        if path == "/event-list":
            return httpx.Response(200, text=_read("event_list.html"))
        if path == "/event-pages-sitemap.xml":
            return httpx.Response(200, text=_read("event_pages_sitemap.xml"))
        if str(request.url) == TOUR:
            return httpx.Response(200, text=_read("friday_tour.html"))
        return httpx.Response(404)

    async def go() -> list[ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.events()]

    events = asyncio.run(go())
    assert not scraper.failures  # the 404s are skipped quietly
    assert "/event-details/sywr-rb-bmwzywn-2026-09-10-18-00" not in asked  # a past series date
    assert [e.source_event_id for e in events] in (["972215fd-fd43-42b0-aff8-c86a7bd3b079"], [])  # [] after 25.12
