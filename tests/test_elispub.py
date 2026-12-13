"""Eli's Pub (elispub.com): the pub's calendar page (a popup per night) and the posts API for the whole text.

Fixtures (13.12.2026): ``events.html``, the calendar's markup of /events/ (December 2026: 28 nights, the page's
scripts, head and footer cut, the ics links' nonce blanked); ``posts.json``, the posts API's answer for five of
its posts: "ALEX AIZENBERG" (16.12, "חינם"), "AMILAN7" (17.12), "🎸 אצבע דיגיטלית" (15.12, no tags), the closed
"Sunday" card (13.12) and "קיל דניס" (14.12).
"""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent
from partylinks.scrapers import build_scraper
from partylinks.scrapers.elispub import (
    ElisPubScraper,
    ElisPubSettings,
    Night,
    calendar_months,
    night_event,
    parse_calendar,
    post_texts,
)

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "elispub"
CFG = ElisPubSettings.model_validate(
    {
        "cron": "0 0 * * *",
        "venue_name": "אליס פאב",
        "address": "יפו 33, חיפה",
        "city": "חיפה",
        "latitude": 32.8194138,
        "longitude": 34.9973583,
        "labels": {"dj": ["dj party"], "accoustic": ["live music"]},
    }
)


def _page() -> str:
    return (FIXTURES / "events.html").read_text("utf-8")


def _posts() -> str:
    return (FIXTURES / "posts.json").read_text("utf-8")


def _night(post_id: str, day: date) -> Night:
    return next(n for n in parse_calendar(_page()) if n.post_id == post_id and n.day == day)


def test_calendar_popups_give_date_hour_price_tags_and_poster() -> None:
    nights = parse_calendar(_page())
    assert len(nights) == 28
    alex = _night("3454", date(2026, 12, 16))
    assert alex.title == "ALEX AIZENBERG" and alex.clock == time(21, 0)
    assert alex.price_line == "חינם" and alex.tags == ["Accoustic", "Israeli", "Live Music"]
    assert alex.image == "https://elispub.com/wp-content/uploads/2026/12/Elis-SQW-1024x1024.jpg"
    assert alex.link == "https://elispub.com/alex-aizenberg16-12/"
    assert alex.excerpt and not alex.excerpt.endswith("[…]")
    jam = _night("3389", date(2026, 12, 23))
    assert jam.price_line == '25 ש"ח'


def test_months_the_calendar_names() -> None:
    active, months = calendar_months(_page())
    assert active == "2026-12" and months[-1] == "2026-12" and "2026-06" in months


def test_free_night_at_the_pub_with_the_posts_whole_text() -> None:
    texts = post_texts(json.loads(_posts()))
    event = night_event(_night("3454", date(2026, 12, 16)), texts.get("3454"), CFG, TZ)
    assert event is not None
    assert event.source == "elispub" and event.source_event_id == "3454-2026-12-16"
    assert event.start_at == datetime(2026, 12, 16, 21, 0, tzinfo=IL) and event.time_known
    assert (event.venue_name, event.address, event.city) == ("אליס פאב", "יפו 33, חיפה", "חיפה")
    assert (event.latitude, event.longitude) == (32.8194138, 34.9973583)
    assert event.min_price == 0 and event.tickets[0].is_free
    assert event.description and "Gary Moore" in event.description  # the whole text, not the cut excerpt
    assert event.source_genres == ["accoustic", "live music", "israeli"]
    assert str(event.url) == "https://elispub.com/alex-aizenberg16-12/"
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and "live_show" in enriched.genres
    assert "classical_opera" not in enriched.genres  # "Neoclassical Rock" in its text (title_genres_only)


def test_shekel_price_line_is_that_price_and_a_bare_zero_is_none() -> None:
    jam = night_event(_night("3389", date(2026, 12, 23)), None, CFG, TZ)
    assert jam is not None and jam.min_price == Decimal(25) and not jam.tickets[0].is_free
    zero = night_event(_night("3389", date(2026, 12, 23)).model_copy(update={"price_line": "0"}), None, CFG, TZ)
    assert zero is not None and zero.min_price is None and not zero.tickets
    other = night_event(_night("3389", date(2026, 12, 23)).model_copy(update={"price_line": "בכניסה"}), None, CFG, TZ)
    assert other is not None and other.min_price is None


def test_closed_sunday_card_is_no_event() -> None:
    assert night_event(_night("3372", date(2026, 12, 13)), None, CFG, TZ) is None


def test_age_tag_is_the_entry_age_and_dj_tag_a_party() -> None:
    night = _night("2270", date(2026, 12, 18)).model_copy(update={"tags": ["DJ", "18+"]})
    event = night_event(night, None, CFG, TZ)
    assert event is not None and event.min_age == 18
    assert event.source_genres == ["dj", "dj party"]
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and "nightclubs" in enriched.genres


def test_untagged_band_night_still_has_a_genre() -> None:
    event = night_event(_night("2296", date(2026, 12, 15)), None, CFG, TZ)
    assert event is not None and event.source_genres == []
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and enriched.genres  # the source's default kind (live_show)


def test_run_reads_the_calendar_later_months_and_the_posts() -> None:
    scraper = build_scraper("elispub", Settings())
    assert isinstance(scraper, ElisPubScraper)
    scraper.http.request_delay_seconds = 0
    asked: list[str] = []
    page = _page().replace('data-months="2026-06,', 'data-months="2027-01,2026-06,')

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        if request.url.path == "/events/":
            return httpx.Response(200, text=page)
        if request.url.path == "/wp-json/wp/v2/posts":
            return httpx.Response(200, text=_posts(), headers={"content-type": "application/json"})
        return httpx.Response(404)

    async def go() -> list[ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.events()]

    events = asyncio.run(go())
    assert not scraper.failures
    assert any("month=2027-01" in u for u in asked)  # a later month the calendar names
    assert not any("month=2026-06" in u for u in asked)  # earlier months are past
    ids = [e.source_event_id for e in events]
    assert len(ids) == len(set(ids))  # the later month's copy of a night is kept once
    starts = [e.start_at for e in events if e.start_at]
    assert starts == sorted(starts)
