"""DAVAI Theatre (davai-group.org): The Events Calendar's events API, each date at its own venue.

Fixture (13.12.2026), 5 of the API's 29 coming dates (author / custom fields dropped, the page's Google Maps key
blanked): "אור" at Beit HaGefen, Haifa (15.12.2026, ₪85), "רם – 2" at the studio (17.12, a trailer and the calendar
box in its text), "Under Construction" at the Jerusalem festival (19.12, sold on the festival's site, no price),
"גוש" a guest show for 6+ at the studio (2.1.2027), "עומאר טריו" with no venue whose title names the studio (9.4.2027).
The site writes a fixed "UTC+3" / "UTC+2" zone; its wall clock is Israel's.
"""

from __future__ import annotations

import asyncio
import copy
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
from partylinks.scrapers.davai import DavaiScraper, DavaiSettings, parse_event

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "davai"
STUDIO = {
    "venue_name": "תיאטרון דוואי",
    "address": "פרנצויז 12, תל אביב-יפו",
    "city": "תל אביב-יפו",
    "latitude": 32.055606,
    "longitude": 34.763629,
    "names": ["סטודיו דוואי"],
}
CFG = DavaiSettings.model_validate(
    {
        "cron": "0 0 * * *",
        "venues": {
            "4244": STUDIO,
            "5538": {
                "venue_name": "בית הגפן",
                "address": "הגפן 2, חיפה",
                "city": "חיפה",
                "latitude": 32.815928,
                "longitude": 34.992626,
            },
        },
    }
)


def _events() -> list[dict[str, Any]]:
    return json.loads((FIXTURES / "events.json").read_text("utf-8"))["events"]


def _by_title(word: str) -> dict[str, Any]:
    return next(e for e in _events() if word in e["title"])


def test_date_at_its_own_venue_with_the_groups_price() -> None:
    event = parse_event(_by_title("אור"), CFG, TZ)
    assert event is not None and event.source == "davai"
    assert event.title == "אור" and event.min_age == 16
    assert event.start_at == datetime(2026, 12, 15, 20, 30, tzinfo=IL)  # the site's "UTC+3" is not Israel's zone
    assert event.end_at == datetime(2026, 12, 15, 21, 30, tzinfo=IL)
    assert (event.venue_name, event.city) == ("בית הגפן", "חיפה")
    assert (event.latitude, event.longitude) == (32.815928, 34.992626)
    assert event.min_price == Decimal(85) and not event.tickets[0].is_free
    assert event.extra["purchase_url"] == "https://davai-group.org/event/light-15-12-haifa-gefen/"
    assert event.images and event.source_genres == ["תיאטרון"]
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and enriched.genres == ["theatre"]


def test_text_without_the_trailer_label_and_calendar_box() -> None:
    event = parse_event(_by_title("רם"), CFG, TZ)
    assert event is not None and event.title == "רם – 2"
    assert event.venue_name == "תיאטרון דוואי"
    text = event.description or ""
    assert "מופע מוזיקלי קומי" in text
    assert "Add to calendar" not in text and "Details" not in text and "<style" not in text
    assert not text.startswith("טריילר") and not text.startswith("@")


def test_unknown_venue_keeps_the_sites_place_and_a_festival_date_links_there() -> None:
    event = parse_event(_by_title("Under Construction"), CFG, TZ)
    assert event is not None and event.venue_name == "סטודיו למשחק ניסן נתיב"
    assert event.latitude is None  # the site's point is not trusted: geocoded from the address
    assert event.min_price is None
    assert event.extra["purchase_url"] == "https://nissan-nativ-festival.com/shows/under-construction/"


def test_young_age_mark_is_a_childrens_show() -> None:
    event = parse_event(_by_title("גוש"), CFG, TZ)
    assert event is not None and event.title == "גוש" and event.min_age == 6
    assert event.source_genres == ["תיאטרון", "ילדים"]
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and set(enriched.genres) == {"theatre", "kids"}


def test_date_without_a_venue_takes_the_one_its_title_names() -> None:
    event = parse_event(_by_title("עומאר"), CFG, TZ)
    assert event is not None and event.title == "עומאר טריו"
    assert (event.venue_name, event.latitude) == ("תיאטרון דוואי", 32.055606)


def test_bare_zero_is_no_price() -> None:
    item = copy.deepcopy(_by_title("אור"))
    item["cost"], item["cost_details"]["values"] = "0", ["0"]
    event = parse_event(item, CFG, TZ)
    assert event is not None and event.min_price is None and not event.tickets


def test_hidden_date_is_skipped() -> None:
    item = copy.deepcopy(_by_title("אור"))
    item["hide_from_listings"] = True
    assert parse_event(item, CFG, TZ) is None


def test_run_reads_the_api_from_israels_today() -> None:
    scraper = build_scraper("davai", Settings())
    assert isinstance(scraper, DavaiScraper)
    scraper.http.request_delay_seconds = 0
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        if request.url.path == "/wp-json/tribe/events/v1/events":
            return httpx.Response(200, text=(FIXTURES / "events.json").read_text("utf-8"))
        return httpx.Response(404)

    async def go() -> list[ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.events()]

    events = asyncio.run(go())
    assert not scraper.failures
    assert "start_date=" in asked[0]
    assert {e.title for e in events} <= {"אור", "רם – 2", "Under Construction", "גוש", "עומאר טריו"}


def test_an_english_title_names_the_studio_too() -> None:
    """40170 (20.12.2026): no venue, title "Under Construction (12+) @ Studio Davai"; the configured names hold it."""
    from partylinks.config import Settings
    from partylinks.scrapers import source_settings

    cfg = source_settings("davai", Settings())
    assert isinstance(cfg, DavaiSettings)
    item = {**_by_title("עומאר"), "title": "Under Construction (12+) @ Studio Davai", "venue": []}
    event = parse_event(item, cfg, TZ)
    assert event is not None and event.venue_name == "תיאטרון דוואי"
