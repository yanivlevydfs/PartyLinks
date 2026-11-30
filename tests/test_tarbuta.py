"""Tarbuta (tarbuta.com): store API products + each product page's day, hour, hall and address; a series sold
whole as one event per meeting, a meeting also sold alone left to its own product. Fixtures saved 1.12.2026: the
store API rows of a single lecture (74094, Woody Allen), the Hollywood series it opens (74093, 3 meetings), a
variable workshop (72082, a price range) and the gift card (2953); the two product pages trimmed to their meta and
details section."""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent
from partylinks.scrapers import build_scraper
from partylinks.scrapers.tarbuta import (
    PageFacts,
    TarbutaScraper,
    TarbutaSettings,
    amounts,
    api_prices,
    build_event,
    is_series,
    keep_product,
    parse_page,
    place_of,
    product_links,
    product_slug,
    series_events,
)

FIXTURES = Path(__file__).parent / "fixtures" / "tarbuta"
TZ = "Asia/Jerusalem"
WOODY = "https://tarbuta.com/product/yonatangat-woody/"
SERIES = "https://tarbuta.com/product/yonatangat/"


def _settings() -> TarbutaSettings:
    scraper = build_scraper("tarbuta", Settings())
    assert isinstance(scraper, TarbutaScraper)
    return scraper.settings


def _products() -> dict[int, dict]:
    return {p["id"]: p for p in json.loads((FIXTURES / "products.json").read_text("utf-8"))}


def _page(product_id: int, url: str) -> PageFacts:
    return parse_page((FIXTURES / f"product_{product_id}.html").read_text("utf-8"), url)


def test_page_gives_day_hour_hall_address_and_lecturer() -> None:
    facts = _page(74094, WOODY)
    assert facts.day == date(2027, 2, 22) and facts.hour == (20, 0)
    assert facts.venue == "בית ציוני אמריקה, אולם מרתה" and facts.address == 'דניאל פריש 1, ת"א'
    assert facts.prices == [Decimal("98.00")]
    assert facts.title == "וודי אלן – נוירוטי לנצח" and facts.lecturer == "יונתן גת"
    assert facts.product_id == "74094" and not facts.sold_out
    assert facts.image and facts.image.startswith("https://tarbuta.com/wp-content/uploads/")


def test_single_lecture_event() -> None:
    event = build_event(_products()[74094], _page(74094, WOODY), "תל אביב", _settings(), TZ)
    assert event is not None
    assert event.title == "וודי אלן – נוירוטי לנצח" and event.source_event_id == "74094"
    assert event.start_at == datetime(2027, 2, 22, 20, 0, tzinfo=ZoneInfo(TZ)) and event.time_known
    assert (event.venue_name, event.city) == ("בית ציוני אמריקה", "תל אביב")  # the hall cut off
    assert (event.latitude, event.longitude) == (32.0746, 34.7822)
    assert event.min_price == Decimal(98) and [t.price for t in event.tickets] == [Decimal(98)]
    assert event.extra["purchase_url"] == WOODY and event.artists == ["יונתן גת"]
    assert event.source_genres == ["הרצאה"] and event.organizer == "תרבותא"
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and enriched.genres == ["lectures"]  # not cinema: the text names films


def test_series_becomes_its_meetings_without_a_price() -> None:
    product = _products()[74093]
    assert is_series(product) and not is_series(_products()[74094])
    meetings = series_events(product, _page(74093, SERIES), "תל אביב", _settings(), TZ)
    assert [m.start_at for m in meetings] == [
        datetime(2027, 2, 22, 20, 0, tzinfo=ZoneInfo(TZ)),
        datetime(2027, 3, 15, 20, 0, tzinfo=ZoneInfo(TZ)),
        datetime(2027, 4, 5, 20, 0, tzinfo=ZoneInfo(TZ)),
    ]
    assert meetings[1].title == "צ'רלי צ'פלין – האיש שהצחיק את העולם"
    assert meetings[1].source_event_id == "74093-m2" and str(meetings[1].url) == SERIES + "#meeting-2"
    assert meetings[1].min_price is None and not meetings[1].tickets
    assert meetings[1].extra["purchase_url"] == SERIES and meetings[1].extra["series_price"] == "255"
    assert meetings[1].description and "255" in meetings[1].description
    assert {m.venue_name for m in meetings} == {"בית ציוני אמריקה"}


def _run(rows: list[dict]) -> tuple[TarbutaScraper, list[ScrapedEvent], list[str]]:
    scraper = build_scraper("tarbuta", Settings())
    assert isinstance(scraper, TarbutaScraper) and scraper.settings.skip_title_words
    scraper.http.request_delay_seconds = 0
    pages = {WOODY: (FIXTURES / "product_74094.html").read_text("utf-8"),
             SERIES: (FIXTURES / "product_74093.html").read_text("utf-8")}  # fmt: skip
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        asked.append(url)
        if "/wc/store/v1/products" in url:
            return httpx.Response(200, json=rows if request.url.params.get("page") == "1" else [])
        if url.endswith("/wp/v2/city?per_page=100&_fields=id%2Cname"):
            return httpx.Response(200, json=[{"id": 443, "name": "תל אביב"}])
        if "/wp/v2/product" in url:
            return httpx.Response(200, json=[{"id": 74094, "city": [443]}, {"id": 74093, "city": [443]}])
        if url.endswith("/page-sitemap.xml"):
            return httpx.Response(200, text="<urlset><url><loc>https://tarbuta.com/lecturer/</loc></url></urlset>")
        if url == "https://tarbuta.com/lecturer/":
            return httpx.Response(200, text=f'<a href="{WOODY}">a</a><a href="{SERIES}">b</a>')
        return httpx.Response(200, text=pages[url])

    async def go() -> list[ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.events()]

    return scraper, asyncio.run(go()), asked


def test_run_keeps_a_meeting_sold_alone_as_its_own_product() -> None:
    rows = [p for i, p in _products().items() if i != 72082]  # the two pages saved, and the gift card
    scraper, events, asked = _run(rows)
    assert not scraper.failures
    assert sum(u in (WOODY, SERIES) for u in asked) == 2  # each page once; the gift card's never
    starts = [e.start_at.timestamp() for e in events if e.start_at]
    assert starts == sorted(starts)  # nearest first (past ones, once the fixture's days pass, are left out)
    ids = {e.source_event_id for e in events}
    assert "74093-m1" not in ids  # Woody Allen is sold alone: 74094 is that meeting
    assert ids <= {"74094", "74093-m2", "74093-m3"}


def test_a_course_sold_whole_gives_no_meetings() -> None:
    """The ikebana course's meetings ("שיעור 1: ...") do not carry the word "קורס": its own name does."""
    course = {**_products()[74093], "name": "קורס " + _products()[74093]["name"]}
    scraper, events, _ = _run([_products()[74094], course])
    assert not scraper.failures
    assert not [e for e in events if e.source_event_id.startswith("74093")]


def test_a_zero_is_no_price_and_a_range_is_the_range() -> None:
    assert amounts("מחיר ₪0.00") == []
    assert amounts("מחיר₪330.00–₪590.00טווח מחירים: ₪330.00 עד ₪590.00") == [Decimal(330), Decimal(590)]
    workshop = _products()[72082]
    assert api_prices(workshop) == [Decimal(330), Decimal(590)]
    free_looking = {**_products()[74094], "prices": {**_products()[74094]["prices"], "price": "0"}}
    assert api_prices(free_looking) == []
    event = build_event(free_looking, _page(74094, WOODY), "תל אביב", _settings(), TZ)
    assert event is not None and event.min_price is None and not any(t.is_free for t in event.tickets)


def test_gift_card_halls_cities_and_links() -> None:
    s = _settings()
    assert not keep_product(_products()[2953], s) and keep_product(_products()[74094], s)
    assert place_of("מוזיאון תל אביב לאמנות (קאופמן)", None, None, s).venue_name == "מוזיאון תל אביב לאמנות"
    assert place_of("זאפה ת״א", None, None, s).venue_name == "זאפה תל אביב"
    assert place_of("סטודיו חדש", "רחוב 1", "תל איב", s).city == "תל אביב"  # the shop's misspelt city
    assert place_of("סטודיו חדש", "רחוב 1", None, s).venue_name == "סטודיו חדש"
    assert product_slug("https://tarbuta.com/product/tamar-7/?ref=x") == "tamar-7"
    assert product_slug("https://example.com/product/tamar-7/") is None
    assert product_links('<a href="https://tarbuta.com/product/a/">x</a> https://tarbuta.com/product/a/') == ["a"]


def test_no_day_or_an_online_city_is_no_event() -> None:
    s = _settings()
    facts = _page(74094, WOODY)
    assert build_event(_products()[74094], PageFacts(url=WOODY), "תל אביב", s, TZ) is None
    assert build_event(_products()[74094], facts, "זום", s, TZ) is None
