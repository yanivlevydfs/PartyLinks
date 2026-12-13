"""The Jerusalem Print Workshop (jerusalemprintworkshop.org): wp-json `events` posts, the date in the title, then
each coming event's page.

Fixtures (13.12.2026; the page's scripts, styles and links removed, the reCAPTCHA site key blanked): the `events`
listing (5 posts, the featured picture embedded, cut to the fields read) and the page of the gallery talk of 15.12.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent
from partylinks.scrapers import build_scraper
from partylinks.scrapers.jprint import JprintScraper, JprintSettings, parse_event, title_date

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "jprint"
CFG = JprintSettings.model_validate(
    {
        "cron": "0 0 * * *",
        "venue_name": "סדנת ההדפס ירושלים",
        "address": "שבטי ישראל 38, ירושלים",
        "city": "ירושלים",
        "latitude": 31.7842181,
        "longitude": 35.2248652,
    }
)


def _posts() -> list[dict[str, Any]]:
    return json.loads((FIXTURES / "events.json").read_text("utf-8"))


def _page() -> str:
    return (FIXTURES / "event.html").read_text("utf-8")


def test_date_hour_and_title_from_the_post_title() -> None:
    dates = [title_date(p) for p in _posts()]
    assert dates[0] == (date(2026, 12, 15), time(18, 0), 'סיור מודרך ושיח גלריה בתערוכה "יותר מסך איבריו"')
    assert dates[3] == (date(2026, 12, 3), time(20, 0), "ערב רכישת הדפסים")
    assert dates[4] is None  # "חדש! קורס הדפס רשת על בדים": no date, no event
    assert title_date({"title": {"rendered": "שישי | 31.2.26 | 11:00 | x"}}) is None  # no such day
    assert title_date({"title": {"rendered": "חמישי | 3/12/2026 | פתיחה"}}) == (date(2026, 12, 3), None, "פתיחה")


def test_event_from_post_and_page() -> None:
    event = parse_event(_posts()[0], _page(), CFG, TZ)
    assert event is not None
    assert event.title == 'סיור מודרך ושיח גלריה בתערוכה "יותר מסך איבריו"'
    assert event.start_at == datetime(2026, 12, 15, 18, 0, tzinfo=IL) and event.time_known
    assert event.end_at is None  # no end on the site: the end rule fills it
    assert event.description and "מירב סלומון" in event.description
    assert (event.venue_name, event.address, event.city) == ("סדנת ההדפס ירושלים", "שבטי ישראל 38, ירושלים", "ירושלים")
    assert (event.latitude, event.longitude) == (31.7842181, 35.2248652)
    assert event.images == ["https://jerusalemprintworkshop.org/wp-content/uploads/whatsapp-invitation-14.png"]
    assert event.source_event_id == "31284-20261215"
    assert str(event.url).startswith("https://jerusalemprintworkshop.org/events/")
    assert event.tickets == [] and event.min_price is None  # no price written: unknown, not free
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and enriched.genres


def test_no_bare_zero_is_free() -> None:
    marker = '<div class="ee-unfold__content">'
    assert marker in _page()
    zero = _page().replace(marker, marker + "<p>מחיר: 0 ₪</p>", 1)
    event = parse_event(_posts()[0], zero, CFG, TZ)
    assert event is not None and event.min_price is None and not any(t.is_free for t in event.tickets)
    free = _page().replace(marker, marker + "<p>הכניסה חופשית</p>", 1)
    event = parse_event(_posts()[0], free, CFG, TZ)
    assert event is not None and event.min_price == Decimal(0) and event.tickets[0].is_free


def test_run_reads_only_coming_dated_posts() -> None:
    scraper = build_scraper("jprint", Settings())
    assert isinstance(scraper, JprintScraper)
    scraper.http.request_delay_seconds = 0
    pages: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/wp-json/"):
            assert request.url.params["_embed"] == "wp:featuredmedia"
            return httpx.Response(200, json=_posts(), headers={"X-WP-TotalPages": "1"})
        pages.append(request.url.path)
        return httpx.Response(200, text=_page())

    async def go() -> list[ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.events()]

    events = asyncio.run(go())
    assert not scraper.failures
    assert len(pages) == len(events) <= 1  # past posts and the undated course note are never read
    assert all(e.start_at is not None and e.start_at >= datetime(2026, 12, 13, tzinfo=IL) for e in events)
