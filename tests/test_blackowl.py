"""Black Owl House (blackowlhouse.com): the home page's Wix Events widget and the sitemap, then each date's page.

Fixtures (13.12.2026), cut to the Wix event data the scraper reads (the widget's ``"events"`` list as id / slug /
title, each page's ``"event"`` object without its calendar links and form, and JSON-LD): the home page (18 coming
dates), three sitemap entries (one from 2021), "Подарок Деда Мороза" in Ra'anana on 29.12.2026 (child ₪123 / adult
₪92.25), "Абажур" at Hanut 31, Jaffa on 21.1.2027, "Петсон & Финдус" at Lama Lo space, Netanya on 9.1.2027, and the
Hebrew show "הדובה הגדולה" on 23.1.2027.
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
from partylinks.scrapers.blackowl import BlackOwlScraper, BlackOwlSettings, _tiers, parse_page, sitemap_slugs

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "blackowl"
BASE = "https://www.blackowlhouse.com/afisha/"
OWL = {
    "venue_name": "בית הינשוף השחור",
    "address": "זרחין 3, רעננה",
    "city": "רעננה",
    "latitude": 32.195313,
    "longitude": 34.8824324,
}
CFG = BlackOwlSettings.model_validate(
    {
        "cron": "0 0 * * *",
        "title_words": {"бэби": ["ילדים"]},
        "halls": {
            "ДОМ чёрной СОВЫ": OWL,
            "תיאטרון בית הינשוף השחור": OWL,
            "Hanut31": {
                "venue_name": "תיאטרון החנות",
                "address": "תל גיבורים 5, תל אביב-יפו",
                "city": "תל אביב-יפו",
                "latitude": 32.038633,
                "longitude": 34.769539,
            },
        },
    }
)


def _read(name: str) -> str:
    return (FIXTURES / name).read_text("utf-8")


def test_date_at_the_theatres_hall_with_its_tiers() -> None:
    url = BASE + "novogodniy-spektakl-podarok-deda-moroza-v-raanane-5"
    event = parse_page(_read("paid.html"), url, CFG, TZ)
    assert event is not None and event.source == "blackowl" and event.source_event_id
    assert event.title.startswith("Новогодний спектакль «Подарок Деда Мороза»")
    assert event.start_at == datetime(2026, 12, 29, 18, 0, tzinfo=IL) and event.time_known
    assert (event.venue_name, event.city, event.latitude) == ("בית הינשוף השחור", "רעננה", 32.195313)
    assert sorted(t.price for t in event.tickets if t.price is not None) == [Decimal("92.25"), Decimal(123)]
    assert event.min_price == Decimal("92.25") and event.max_price == Decimal(123)
    assert event.images and event.images[0].startswith("https://static.wixstatic.com/media/")
    assert event.extra["purchase_url"] == url
    assert event.source_genres == ["תיאטרון", "ילדים"]  # "для детей и взрослых" in its text
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and {"theatre", "kids"} <= set(enriched.genres)


def test_touring_date_at_its_mapped_venue() -> None:
    event = parse_page(
        _read("hanut.html"), BASE + "spektakl-abazhur-kabare-legkogo-nedorazumeniya-v-tel-avive-16", CFG, TZ
    )
    assert event is not None
    assert event.start_at == datetime(2027, 1, 21, 20, 0, tzinfo=IL)
    assert (event.venue_name, event.city) == ("תיאטרון החנות", "תל אביב-יפו")
    assert (event.latitude, event.longitude) == (32.038633, 34.769539)  # OSM, not the site's point
    assert event.source_genres == ["תיאטרון"]  # a 16+ cabaret: no kids


def test_unmapped_place_keeps_its_name_and_address_without_the_sites_point() -> None:
    event = parse_page(_read("unmapped.html"), BASE + "cpektakl-pet-son-findus-v-netanii", CFG, TZ)
    assert event is not None and event.venue_name == "Lama Lo space"
    assert event.address and "גיבורי ישראל" in event.address
    assert event.latitude is None and event.longitude is None


def test_hebrew_show_in_its_hall() -> None:
    event = parse_page(_read("hebrew.html"), BASE + "hzgh-hdwbh-hgdwlh", CFG, TZ)
    assert event is not None and "הדובה הגדולה" in event.title
    assert event.venue_name == "בית הינשוף השחור"


def test_zero_tier_is_no_price_unless_named_free() -> None:
    paid, free = _tiers([TicketTier(name="Билет", price=Decimal(0)), TicketTier(name="Бесплатно", price=Decimal(0))])
    assert paid.price is None and not paid.is_free
    assert free.price == 0 and free.is_free


def test_page_without_the_event_is_skipped() -> None:
    assert parse_page("<html><body>nothing</body></html>", BASE + "x", CFG, TZ) is None


def test_sitemap_pages_changed_since_the_cutoff() -> None:
    slugs = sitemap_slugs(_read("event_pages_sitemap.xml"), "2026-08-15")
    assert slugs == ["novogodniy-spektakl-podarok-deda-moroza-v-raanane-5", "hzgh-hdwbh-hgdwlh"]


def test_run_reads_the_widget_and_the_changed_sitemap_pages() -> None:
    scraper = build_scraper("blackowl", Settings())
    assert isinstance(scraper, BlackOwlScraper)
    scraper.http.request_delay_seconds = 0
    asked: list[str] = []
    pages = {
        "novogodniy-spektakl-podarok-deda-moroza-v-raanane-5": "paid.html",
        "spektakl-abazhur-kabare-legkogo-nedorazumeniya-v-tel-avive-16": "hanut.html",
        "hzgh-hdwbh-hgdwlh": "hebrew.html",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        asked.append(path)
        if path == "/":
            return httpx.Response(200, text=_read("home.html"))
        if path == "/event-pages-sitemap.xml":
            return httpx.Response(200, text=_read("event_pages_sitemap.xml"))
        slug = path.rsplit("/", 1)[-1]
        if path.startswith("/afisha/") and slug in pages:
            return httpx.Response(200, text=_read(pages[slug]))
        return httpx.Response(404)

    async def go() -> list[ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.events()]

    events = asyncio.run(go())
    assert not scraper.failures  # the other pages' 404s are skipped quietly
    assert "/afisha/hzgh-hdwbh-hgdwlh" in asked  # a sitemap page the widget does not list
    assert "/afisha/spektakl-ochen-golodnaya-gusenitsa-dlya-detey-ot-2-do-6-let-1" not in asked  # unchanged since 2021
    assert {e.venue_name for e in events} <= {"בית הינשוף השחור", "תיאטרון החנות"}
    assert len(events) == 3
