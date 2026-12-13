"""Hansen House (hansen.co.il): the events page's cards, the event sitemap, then each event page's own slide.

Fixtures (13.12.2026; scripts, styles and links removed): the events page cut to its first 40 cards (now, coming,
archive), the event sitemap cut to 17 entries, and four event pages: "הזמנת רוחות" (an exhibition with the
gallery's opening hours), "עור פנימי" (an exhibition without hours), LevelUp 2 (8-10.12, a "title only" card:
the sitemap finds it; hours typed right to left) and the "בתים מבפנים" tours (two Fridays, 11:00).
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent
from partylinks.scrapers import build_scraper
from partylinks.scrapers.hansen import (
    HansenScraper,
    HansenSettings,
    date_spans,
    opening_hours,
    parse_listing,
    parse_page,
    sitemap_pages,
)
from partylinks.venues import PLACE_LISTING

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "hansen"
CFG = HansenSettings.model_validate(
    {
        "cron": "0 0 * * *",
        "venue_name": "בית הנסן",
        "address": "גדליהו אלון 14, ירושלים",
        "city": "ירושלים",
        "latitude": 31.7676812,
        "longitude": 35.2168014,
    }
)
TODAY = date(2026, 12, 13)  # a Sunday: the gallery is closed


def _html(name: str) -> str:
    return (FIXTURES / f"{name}.html").read_text("utf-8")


def _card(title: str):
    return next(c for c in parse_listing(_html("events")) if c.title == title)


def test_listing_cards_and_their_days() -> None:
    cards = parse_listing(_html("events"))
    assert len(cards) == 35  # cards that link a page; "title only" cards link none
    ruhot = _card("הזמנת רוחות")
    assert (ruhot.post_id, ruhot.first, ruhot.last) == ("23432", date(2026, 12, 3), date(2027, 4, 1))
    assert ruhot.image and ruhot.image.startswith("https://hansen.co.il/wp-content/uploads/")
    cafe = _card("בית קפה וחנות משק עפאים")
    assert cafe.first is None and cafe.last is None  # an undated card is no event
    coming = [c.title for c in cards if c.last and c.last >= TODAY]
    assert coming == ["הזמנת רוחות", "עור פנימי"]


def test_sitemap_gives_recent_hebrew_pages() -> None:
    xml = (FIXTURES / "event-sitemap.xml").read_text("utf-8")
    pages = sitemap_pages(xml, TODAY, 90)
    assert "https://hansen.co.il/event/levelup2/" in pages
    assert not any("/en/" in p for p in pages)  # the English mirror is the same events
    assert all("/event/" in p for p in pages)
    assert len(sitemap_pages(xml, TODAY, 2)) < len(pages)


def test_date_lines() -> None:
    assert date_spans("1.4.2027-3.12.2026") == [(date(2026, 12, 3), date(2027, 4, 1))]  # typed right to left
    assert date_spans("שלישי-חמישי, 8-10.12.26") == [(date(2026, 12, 8), date(2026, 12, 10))]
    assert date_spans("יום שישי, 16.10.26, 11:00 יום שישי, 23.10.26, 11:00") == [
        (date(2026, 10, 16), date(2026, 10, 16)),
        (date(2026, 10, 23), date(2026, 10, 23)),
    ]
    assert date_spans("אוצרות: דביר שקד") == []


def test_opening_hours() -> None:
    week = opening_hours("ראשון: סגור\nשני-חמישי: 18:00-10:00\nשישי-שבת: 16:00-10:00")
    assert 6 not in week  # Sunday closed
    assert week[0] == (time(10, 0), time(18, 0)) and week[3] == (time(10, 0), time(18, 0))
    assert week[4] == (time(10, 0), time(16, 0)) and week[5] == (time(10, 0), time(16, 0))
    assert opening_hours("13:00–16:00 כיתת אמן") == {}


def test_exhibition_is_a_place_listing_per_open_day() -> None:
    events = parse_page(_html("ruhot"), "u", _card("הזמנת רוחות"), CFG, TZ, TODAY)
    assert [e.start_at.date() for e in events if e.start_at] == [
        date(2026, 12, 14 + n) for n in range(6)
    ]  # not Sunday 13 / 20
    first = events[0]
    assert first.title == "הזמנת רוחות"
    assert (first.start_at, first.end_at) == (
        datetime(2026, 12, 14, 10, 0, tzinfo=IL),
        datetime(2026, 12, 14, 18, 0, tzinfo=IL),
    )
    assert events[4].end_at == datetime(2026, 12, 18, 16, 0, tzinfo=IL)  # Friday: 10:00-16:00
    assert first.extra[PLACE_LISTING] and first.extra["until"] == "2027-04-01"
    assert "purchase_url" not in first.extra  # one shared admission would merge every exhibition
    assert first.source_event_id == "x23432:2026-12-14"
    assert (first.venue_name, first.city, first.latitude) == ("בית הנסן", "ירושלים", 31.7676812)
    assert first.images == ["https://hansen.co.il/wp-content/uploads/2026/11/CS-FB-cover-1920_1005-no-txt-scaled.jpg"]
    enriched = Enricher(Settings().enrichment, TZ).enrich(first)
    assert enriched is not None and enriched.genres == ["exhibitions"]  # not the opening night's "הופעה חיה"


def test_exhibition_without_hours_is_not_listed() -> None:
    assert parse_page(_html("or_pnimi"), "u", _card("עור פנימי"), CFG, TZ, TODAY) == []


def test_title_only_page_found_by_the_sitemap() -> None:
    url = "https://hansen.co.il/event/levelup2/"
    events = parse_page(_html("levelup2"), url, None, CFG, TZ, date(2026, 12, 8))
    assert [e.start_at for e in events] == [datetime(2026, 12, 8 + n, 12, 0, tzinfo=IL) for n in range(3)]
    assert events[0].end_at == datetime(2026, 12, 8, 19, 0, tzinfo=IL)  # "19:00-12:00" typed right to left
    assert events[0].title == "LevelUp 2 - סלון הגיימינג חוזר לבית הנסן"
    assert events[0].source_event_id == "23489-20261208"
    assert events[0].extra["purchase_url"] == url  # Google forms are registration, not a box office
    assert events[0].tickets == [] and events[0].min_price is None
    later = parse_page(_html("levelup2"), url, None, CFG, TZ, date(2026, 12, 9))
    assert [e.start_at.day for e in later if e.start_at] == [9, 10]


def test_two_dates_of_one_card() -> None:
    card = _card('סיורים במסגרת "בתים מבפנים"')
    events = parse_page(_html("tours"), card.url, card, CFG, TZ, date(2026, 10, 1))
    assert [e.start_at for e in events] == [
        datetime(2026, 10, 16, 11, 0, tzinfo=IL),
        datetime(2026, 10, 23, 11, 0, tzinfo=IL),
    ]  # the card's 16-23.10 is two Fridays, not eight days
    assert all(e.end_at is None for e in events)  # no end on the page: the end rule fills it


def test_no_bare_zero_is_free() -> None:
    card = _card('סיורים במסגרת "בתים מבפנים"')
    html = _html("tours")
    marker = '<div class="right-column col col-4 right">'
    assert marker in html
    zero = html.replace(marker, marker + "<p>מחיר: 0 ₪</p>", 1)
    [event, *_] = parse_page(zero, card.url, card, CFG, TZ, date(2026, 10, 1))
    assert event.min_price is None and not any(t.is_free for t in event.tickets)
    free = html.replace(marker, marker + "<p>הכניסה חופשית</p>", 1)
    [event, *_] = parse_page(free, card.url, card, CFG, TZ, date(2026, 10, 1))
    assert event.min_price == Decimal(0) and event.tickets[0].is_free


def test_run_reads_coming_cards_and_sitemap_pages() -> None:
    scraper = build_scraper("hansen", Settings())
    assert isinstance(scraper, HansenScraper)
    scraper.http.request_delay_seconds = 0
    read: list[str] = []
    pages = {"הזמנת-רוחות": "ruhot", "עור-פנימי": "or_pnimi", "levelup2": "levelup2"}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("event-sitemap.xml"):
            return httpx.Response(200, text=(FIXTURES / "event-sitemap.xml").read_text("utf-8"))
        if path.startswith("/event/"):
            slug = path.strip("/").rsplit("/", 1)[-1]
            read.append(slug)
            return httpx.Response(200, text=_html(pages[slug])) if slug in pages else httpx.Response(404)
        return httpx.Response(200, text=_html("events"))

    async def go() -> list[ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.events()]

    events = asyncio.run(go())
    assert "are-you-twins" not in read  # a past card's page is never read
    assert not scraper.failures  # sitemap pages that 404 are skipped quietly
    assert all(e.start_at is not None and e.start_at.year >= 2026 for e in events)
