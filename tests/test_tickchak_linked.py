"""Tickchak seller pages other sources link to (tickchak_linked): read once, removed / past ones skipped quietly."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from partylinks.config import HttpSettings, get_settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.tickchak import ArenasScraper, TickchakScraper, TickchakSettings
from partylinks.scrapers.tickchak_linked import linked_pages, page_id, parse_linked_page

FIXTURES = Path(__file__).parent / "fixtures" / "tickchak_linked"
# Koom Koom theatre's children's show (tickchak.co.il/112819, recorded 13.12.2026): two priced tiers, no city.
KIDS = (FIXTURES / "t112819.html").read_text(encoding="utf-8")
# Yonatan Gruber at Beit Gavriel (tickchak.co.il/115111).
CONCERT = (FIXTURES / "t115111.html").read_text(encoding="utf-8")
# A lecture at Beit Aba Hushi, Haifa (tickchak.co.il/115593): the seller's map link, and a ₪0 "invitation" tier.
LECTURE = (FIXTURES / "t115593.html").read_text(encoding="utf-8")
# A removed page (tickchak.co.il/106523) redirects to Tickchak's home page: no event on it.
HOME = (FIXTURES / "t106523.html").read_text(encoding="utf-8")


def test_page_id_reads_seller_pages_and_white_labels_only() -> None:
    assert page_id("https://tickchak.co.il/115111") == "115111"
    assert page_id("https://www.tickchak.co.il/115111?ref=nwc") == "115111"
    assert page_id("https://hibba.tickchak.co.il/103143/form") == "103143"
    assert page_id("https://live.tickchak.co.il/event/12345") is None
    assert page_id("https://static.tickchak.co.il/caps/112819_x.jpeg") is None
    assert page_id("https://tickchak.co.il/") is None
    assert page_id("https://nottickchak.co.il/115111") is None
    assert page_id(None) is None


def test_linked_pages_once_per_id_known_ones_left_out() -> None:
    urls = [
        "https://tickchak.co.il/115111",
        "https://www.tickchak.co.il/115111/form",  # the same page again (a text's link)
        "https://gveret-rabia.tickchak.co.il/115325",
        "https://tickchak.co.il/100000",  # a LIVE item already sells it
        "https://live.tickchak.co.il/shows/event/eAbc",  # this source's own LIVE page
    ]
    assert linked_pages(urls, {"100000"}) == [
        ("115111", "https://tickchak.co.il/115111"),
        ("115325", "https://gveret-rabia.tickchak.co.il/115325"),
    ]


def test_a_linked_page_is_an_event_with_its_hours_place_and_tiers() -> None:
    url = "https://tickchak.co.il/112819"
    event = parse_linked_page(KIDS, url, "112819", "culture")
    assert event is not None
    assert event.source == "tickchak" and event.source_event_id == "page-112819"
    assert str(event.url) == url and event.extra["purchase_url"] == url
    assert event.title == "מיזאנפלס 26.12.26"
    assert event.start_at is not None and event.start_at.isoformat() == "2026-12-26T12:00:00+02:00"
    assert event.end_at is not None and event.end_at.isoformat() == "2026-12-26T13:00:00+02:00"
    assert event.time_known
    assert event.venue_name == "תיאטרון קומקום"
    assert event.city is None  # the page repeats the place as its locality: no town
    assert event.organizer == "עמותת תיאטרון קומקום"
    assert event.image_url == "https://static.tickchak.co.il/caps/112819_screenshot-1788340932020.jpeg"
    # Every offer of the page but the punch card for six shows (₪180): the early / full price and a ₪20 add-on.
    assert [t.price for t in event.tickets] == [Decimal("35.00"), Decimal("50.00"), Decimal("20.00")]
    assert event.description and "ליצנות" in event.description
    enriched = Enricher(get_settings().enrichment, "Asia/Jerusalem").enrich(event)
    assert enriched is not None
    assert enriched.min_price == Decimal("20.00") and enriched.max_price == Decimal("50.00")
    assert enriched.genres


def test_a_place_and_town_from_the_page() -> None:
    event = parse_linked_page(CONCERT, "https://tickchak.co.il/115111", "115111", "culture")
    assert event is not None
    assert event.venue_name == "בית גבריאל"
    assert event.start_at is not None and event.start_at.isoformat() == "2026-12-24T21:00:00+02:00"
    assert [t.price for t in event.tickets] == [Decimal("120.00"), Decimal("110.00")]


def test_the_sellers_map_link_gives_the_pin_address_and_town() -> None:
    event = parse_linked_page(LECTURE, "https://tickchak.co.il/115593", "115593", "culture")
    assert event is not None
    assert event.venue_name == "בית אבא חושי"
    assert (event.latitude, event.longitude) == (32.7908765, 35.0099918)
    assert event.address == "אבא הלל סילבר, 71, חיפה" and event.city == "חיפה"
    # The ₪0 "כרטיס הזמנה" tier names no free entry: no price, the ₪60 / ₪55 tiers stay.
    assert [t.price for t in event.tickets] == [Decimal("60.00"), Decimal("55.00")]
    # A region alone ("מחוז הצפון") is no town; its pin stays.
    concert = parse_linked_page(CONCERT, "https://tickchak.co.il/115111", "115111")
    assert concert is not None and concert.city is None and concert.address is None
    assert (concert.latitude, concert.longitude) == (32.7050597, 35.5894849)
    # No map link (the seller set no place): no pin.
    kids = parse_linked_page(KIDS, "https://tickchak.co.il/112819", "112819")
    assert kids is not None and kids.latitude is None


def test_a_bare_zero_is_no_price_a_free_tier_is_free() -> None:
    zero = re.sub(r'"price" : "\d+\.\d\d"', '"price" : "0.00"', KIDS)
    event = parse_linked_page(zero, "https://tickchak.co.il/112819", "112819")
    assert event is not None and event.tickets == []
    free = zero.replace('"name":"מיזאנפלס 26.12"', '"name":"כניסה חינם"', 1)
    event = parse_linked_page(free, "https://tickchak.co.il/112819", "112819")
    assert event is not None and [t.is_free for t in event.tickets] == [True]


def test_a_removed_page_a_cancelled_one_and_a_course_are_no_event() -> None:
    assert parse_linked_page(HOME, "https://tickchak.co.il/106523", "106523") is None
    cancelled = KIDS.replace('"EventScheduled"', '"EventCancelled"')
    assert cancelled != KIDS
    assert parse_linked_page(cancelled, "https://tickchak.co.il/112819", "112819") is None
    course = KIDS.replace('"name": "מיזאנפלס 26.12.26"', '"name": "קורס ליצנות 26.12.26"')
    assert course != KIDS
    assert parse_linked_page(course, "https://tickchak.co.il/112819", "112819", skip_words=["קורס"]) is None
    # A whole word only: "קורסיקה" is a place, not a course.
    corsica = KIDS.replace('"name": "מיזאנפלס 26.12.26"', '"name": "ערב קורסיקה"')
    assert parse_linked_page(corsica, "https://tickchak.co.il/112819", "112819", skip_words=["קורס"]) is not None


def _scraper() -> TickchakScraper:
    from partylinks.config import Settings

    return TickchakScraper(
        TickchakSettings.model_validate(Settings().sources["tickchak"]), HttpSettings(), "Asia/Jerusalem"
    )


def test_linked_events_read_each_page_once_and_skip_removed_and_past_quietly(monkeypatch: Any) -> None:
    soon = (datetime.now(ZoneInfo("Asia/Jerusalem")) + timedelta(days=30)).date().isoformat()
    future = KIDS.replace("2026-12-26", soon)
    past = CONCERT.replace("2026-12-24", "2020-12-24")
    pages = {
        "https://tickchak.co.il/112819": future,
        "https://tickchak.co.il/115111": past,
        "https://tickchak.co.il/106523": HOME,
    }
    fetched: list[str] = []

    async def get_text(url: str, *_: Any, **__: Any) -> str:
        fetched.append(url)
        if url not in pages:
            request = httpx.Request("GET", url)
            raise httpx.HTTPStatusError("gone", request=request, response=httpx.Response(404, request=request))
        return pages[url]

    scraper = _scraper()
    monkeypatch.setattr(scraper, "get_text", get_text)
    scraper.linked_urls = [
        "https://tickchak.co.il/112819",
        "https://www.tickchak.co.il/112819/form",
        "https://tickchak.co.il/115111",
        "https://tickchak.co.il/106523",
        "https://tickchak.co.il/999999",  # 404
        "https://tickchak.co.il/100000",  # known: a LIVE item's link
    ]

    async def run() -> list[Any]:
        return [e async for e in scraper.linked_events({"100000"})]

    events = asyncio.run(run())
    assert [e.source_event_id for e in events] == ["page-112819"]
    assert sorted(fetched) == sorted(set(fetched)) and "https://tickchak.co.il/100000" not in fetched
    assert scraper.failures == []


def test_the_config_reads_linked_pages_and_arenas_does_not_load_them() -> None:
    from partylinks.config import Settings

    settings = TickchakSettings.model_validate(Settings().sources["tickchak"])
    assert settings.linked_pages and "קורס" in settings.linked_skip_words
    assert TickchakScraper.reads_linked_urls and TickchakScraper.link_hosts == ("tickchak.co.il",)
    assert not ArenasScraper.reads_linked_urls and ArenasScraper.link_hosts == ()
