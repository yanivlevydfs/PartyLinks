"""Pub HaMiflezet (hamiflezet.org): the Wix Events widget and sitemap, then each event's page.

Fixtures (13.12.2026), cut to the Wix event data the scraper reads (the widget's ``"events"`` list as id / slug /
title, each page's ``"event"`` object without its calendar links and form, and JSON-LD): the events page (39
coming events), five sitemap entries, "שי גבסו - החידה הגדולה" on 22.12.2026 (₪85), "קריוקי מפלצתי" on 2.1.2027
("כניסה חופשית"), "דוד טוקטלי" on 19.12.2026 (no ticket, Wix's "soldOut" set).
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
from partylinks.scrapers.hamiflezet import HamiflezetScraper, HamiflezetSettings, _tiers, parse_page

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "hamiflezet"
BASE = "https://www.hamiflezet.org/event-details/"
CFG = HamiflezetSettings.model_validate(
    {
        "cron": "0 0 * * *",
        "venue_name": "פאב המפלצת",
        "address": "צ'ילה 8, ירושלים",
        "city": "ירושלים",
        "latitude": 31.7601302,
        "longitude": 35.1698762,
    }
)


def _read(name: str) -> str:
    return (FIXTURES / name).read_text("utf-8")


def test_paid_night_at_the_pub_with_its_price() -> None:
    event = parse_page(_read("paid.html"), BASE + "sy-gbsw-hhydh-hgdwlh", CFG, TZ)
    assert event is not None
    assert event.source == "hamiflezet" and event.source_event_id
    assert event.title == "שי גבסו - החידה הגדולה"
    assert event.start_at == datetime(2026, 12, 22, 21, 0, tzinfo=IL) and event.time_known
    assert (event.venue_name, event.address, event.city) == ("פאב המפלצת", "צ'ילה 8, ירושלים", "ירושלים")
    assert (event.latitude, event.longitude) == (31.7601302, 35.1698762)
    assert event.min_price == Decimal(85) and len(event.tickets) == 1  # the page's offer repeated, kept once
    assert not event.tickets[0].is_free and not event.is_sold_out
    assert event.images and event.images[0].startswith("https://static.wixstatic.com/media/")
    assert event.extra["purchase_url"] == BASE + "sy-gbsw-hhydh-hgdwlh"
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and enriched.genres


def test_free_entry_only_when_the_page_says_so() -> None:
    free = parse_page(_read("free.html"), BASE + "qrywqy-mplzty-10", CFG, TZ)
    assert free is not None and free.title == "קריוקי מפלצתי"
    assert free.min_price == 0 and free.tickets[0].is_free
    other = parse_page(_read("no_ticket.html"), BASE + "dwd-twqtly", CFG, TZ)
    assert other is not None and other.min_price is None and not other.tickets


def test_night_selling_nothing_is_not_sold_out() -> None:
    event = parse_page(_read("no_ticket.html"), BASE + "dwd-twqtly", CFG, TZ)
    assert event is not None and event.title == "דוד טוקטלי"
    assert not event.is_sold_out  # Wix's "soldOut" with no ticket on sale
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and enriched.genres  # a name alone: the source's default kind


def test_zero_tier_is_no_price_unless_named_free() -> None:
    paid, free = _tiers([TicketTier(name="כרטיס", price=Decimal(0)), TicketTier(name="כניסה חופשית", price=Decimal(0))])
    assert paid.price is None and not paid.is_free
    assert free.price == 0 and free.is_free


def test_page_without_the_event_is_skipped() -> None:
    assert parse_page("<html><body>nothing</body></html>", BASE + "x", CFG, TZ) is None


def test_run_reads_the_list_and_the_changed_sitemap_pages() -> None:
    scraper = build_scraper("hamiflezet", Settings())
    assert isinstance(scraper, HamiflezetScraper)
    scraper.http.request_delay_seconds = 0
    asked: list[str] = []
    pages = {"sy-gbsw-hhydh-hgdwlh": "paid.html", "qrywqy-mplzty-10": "free.html", "dwd-twqtly": "no_ticket.html"}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        asked.append(path)
        if path == "/אירועים":
            return httpx.Response(200, text=_read("event_list.html"))
        if path == "/event-pages-sitemap.xml":
            return httpx.Response(200, text=_read("event_pages_sitemap.xml"))
        slug = path.rsplit("/", 1)[-1]
        if path.startswith("/event-details/") and slug in pages:
            return httpx.Response(200, text=_read(pages[slug]))
        return httpx.Response(404)

    async def go() -> list[ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.events()]

    events = asyncio.run(go())
    assert not scraper.failures  # the other pages' 404s are skipped quietly
    assert "/event-details/sy-gbsw-hhydh-hgdwlh" in asked
    assert {e.title for e in events} <= {"שי גבסו - החידה הגדולה", "קריוקי מפלצתי", "דוד טוקטלי"}
