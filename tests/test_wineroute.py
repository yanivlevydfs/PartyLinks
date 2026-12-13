"""Wine Route (wineroute.co.il): the tastings category, then each tasting's product page.

Fixtures (13.12.2026), trimmed to what the scraper reads (the Product JSON-LD, the body's ``postid``, the title, the
short text, the attribute table and the long text): the "ארועים" category's product links (14 tastings), "טעימת יינות
חדשים 21.12 דיזינגוף" (₪200, club ₪150), the Whisky Trail's first round on 24.12 at Derech HaShalom (17:30-19:30,
₪120, club ₪95) and the sold-out blind tasting at Ramat HaSharon on 15.12 (₪300, club ₪250).
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
import pytest

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent
from partylinks.scrapers import build_scraper, source_settings
from partylinks.scrapers.wineroute import (
    WineRouteScraper,
    WineRouteSettings,
    _is_event_slug,
    _prices,
    list_products,
    parse_product,
)

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "wineroute"
TASTING = "https://www.wineroute.co.il/product/" + quote("טעימת-יינות-חדשים-21-12-דיזינגוף") + "/"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text("utf-8")


def _cfg() -> WineRouteSettings:
    cfg = source_settings("wineroute", Settings())
    assert isinstance(cfg, WineRouteSettings)
    return cfg


def test_category_lists_every_tasting() -> None:
    products = list_products(_read("category.html"))
    assert len(products) == 14
    assert all("/product/" in p for p in products)


def test_tasting_is_dated_placed_and_priced() -> None:
    event = parse_product(_read("tasting.html"), TASTING, _cfg(), TZ)
    assert event is not None
    assert event.source == "wineroute" and event.source_event_id == "257018"
    assert event.title == "טעימת יינות חדשים 21.12 דיזינגוף"
    assert event.start_at == datetime(2026, 12, 21, 20, 0, tzinfo=IL) and event.time_known
    assert event.end_at == datetime(2026, 12, 21, 22, 0, tzinfo=IL)
    assert (event.venue_name, event.address, event.city) == ("דרך היין דיזנגוף", "דיזנגוף 73", "תל אביב")
    assert (event.latitude, event.longitude) == (32.07477, 34.77503)
    assert [(t.name, t.price) for t in event.tickets] == [
        ("כרטיס", Decimal(200)),
        ("חברי מועדון דרך היין", Decimal(150)),
    ]
    assert event.min_price == Decimal(200) and not event.is_sold_out
    assert not any(t.is_free for t in event.tickets)
    assert event.source_genres == ["קולינריה", "tastings", "ערב טעימות"]
    assert event.images and event.images[0].startswith("https://www.wineroute.co.il/wp-content/uploads/")
    assert event.description and "נאור תמים" in event.description
    assert event.extra["purchase_url"] == TASTING
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and {"food", "tastings"} <= set(enriched.genres) and "culture" not in enriched.genres


def test_whisky_round_takes_its_hours_not_the_title_clock_as_a_date() -> None:
    event = parse_product(_read("whisky.html"), "https://www.wineroute.co.il/product/x/", _cfg(), TZ)
    assert event is not None
    assert event.start_at == datetime(2026, 12, 24, 17, 30, tzinfo=IL)
    assert event.end_at == datetime(2026, 12, 24, 19, 30, tzinfo=IL)
    assert event.venue_name == "דרך היין דרך השלום"
    assert event.min_price == Decimal(120)
    assert event.source_genres[-1] == "טעימות וויסקי"  # not "אירוע טעימות וויסקי": a bare "אירוע" reads as culture


def test_sold_out_tasting_keeps_its_price_and_is_sold_out() -> None:
    event = parse_product(_read("sold_out.html"), "https://www.wineroute.co.il/product/y/", _cfg(), TZ)
    assert event is not None
    assert event.is_sold_out and all(t.is_sold_out for t in event.tickets)
    assert event.venue_name == "דרך היין רמת השרון"
    assert event.start_at == datetime(2026, 12, 15, 20, 0, tzinfo=IL)


def test_zero_price_is_no_price_never_free() -> None:
    offer = {"offers": [{"priceSpecification": [{"price": "0.00"}], "availability": "https://schema.org/InStock"}]}
    assert _prices(offer) == (None, None, False)


def test_page_without_full_date_is_skipped_and_unknown_shop_is_a_failure() -> None:
    page = _read("tasting.html").replace("21.12.26", "21.12")
    assert parse_product(page, TASTING, _cfg(), TZ) is None  # undated: skipped, no year guessed
    no_shops = _cfg().model_copy(update={"branches": []})
    with pytest.raises(ValueError, match="no known shop"):
        parse_product(_read("tasting.html"), TASTING, no_shops, TZ)


def test_page_that_is_no_product_is_skipped() -> None:
    assert parse_product("<html><body>nothing</body></html>", TASTING, _cfg(), TZ) is None


def test_sitemap_slug_is_a_tasting_only_when_it_names_one() -> None:
    words = _cfg().event_words
    assert _is_event_slug("https://www.wineroute.co.il/product/" + quote("טעימת-בורדו-11-1-סביון") + "/", words)
    assert not _is_event_slug("https://www.wineroute.co.il/product/" + quote("וויסקי-גלנליווט-12") + "/", words)


def test_run_reads_the_category_then_each_product() -> None:
    scraper = build_scraper("wineroute", Settings())
    assert isinstance(scraper, WineRouteScraper)
    scraper.http.request_delay_seconds = 0
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        asked.append(url)
        if "/product-category/" in url and "/page/" not in url:
            return httpx.Response(200, text=_read("category.html"))
        if url == TASTING:
            return httpx.Response(200, text=_read("tasting.html"))
        return httpx.Response(404)

    async def go() -> list[ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.events()]

    events = asyncio.run(go())
    assert not scraper.failures  # the other 13 products answer 404 here: skipped quietly
    assert TASTING in asked
    assert [e.title for e in events] in (["טעימת יינות חדשים 21.12 דיזינגוף"], [])  # [] once 21.12.2026 is past


def test_host_check_page_stops_the_run_as_blocked() -> None:
    scraper = build_scraper("wineroute", Settings())
    page = httpx.Response(403, text="<title>בדיקת אבטחה</title>")
    assert scraper.is_blocked(page)
    assert not scraper.is_blocked(httpx.Response(404, text="not found"))
