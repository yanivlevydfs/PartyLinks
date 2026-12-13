"""Ethos, Haifa (ethos.co.il): the site's listing call, then each card's page; the tenant's shows are left out.

Fixtures (13.12.2026): the first listing page (``/includes/events.php``, 16 cards, the classes' date ranges first),
and four event pages cut to the event block (the site's header, footer and inline styles removed): the Beat club's
free band marathon (18.12.2026, "הכניסה חופשית", no ticket), Labkovsky at the Krieger centre (14.12.2026, sold by
Showman), "רוח צפונית" (14.12.2026, the Smarticket tenant's iframe) and the adults' yoga class (a date range).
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
from partylinks.models import ScrapedEvent
from partylinks.scrapers import build_scraper
from partylinks.scrapers.ethos import Card, EthosScraper, EthosSettings, build_event, parse_listing, parse_page

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "ethos"
CFG = EthosSettings.model_validate(Settings().sources["ethos"])


def _read(name: str) -> str:
    return (FIXTURES / name).read_text("utf-8")


def _card(event_id: str) -> Card:
    return Card(event_id=event_id, url=f"https://www.ethos.co.il/Event/{event_id}/x", css=["cat-img"], image=None)


def test_listing_cards_carry_id_link_class_and_picture() -> None:
    cards = parse_listing(_read("listing_0.html"))
    assert len(cards) == 16
    first = cards[0]
    assert first.event_id == "8798" and first.url.startswith("https://www.ethos.co.il/Event/8798/")
    assert "cat-img" in first.css and any(c.startswith("cat-") and c != "cat-img" for c in first.css)
    assert first.image and first.image.startswith("https://www.ethos.co.il/prdPics/")


def test_free_band_night_at_the_beat_club_is_free_and_pinned() -> None:
    page = parse_page(_read("free_beat.html"))
    assert page is not None
    event = build_event(_card("17815"), page, CFG, IL)
    assert event is not None
    assert event.title == "מרתון ההרכבים של החצר"
    assert event.start_at == datetime(2026, 12, 18, 12, 0, tzinfo=IL) and event.time_known
    assert (event.venue_name, event.city) == ("מועדון הביט", "חיפה")
    assert (event.latitude, event.longitude) == (32.8047951, 34.9870953)
    assert event.min_price == 0 and event.tickets and event.tickets[0].is_free
    assert "purchase_url" not in event.extra
    assert event.source_genres == ["מוזיקה"]
    assert event.images and event.images[0].startswith("https://www.ethos.co.il/prdPics/980x420_17815")
    assert event.description and "הכניסה חופשית" in event.description and ".legoText" not in event.description
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and enriched.genres


def test_show_sold_elsewhere_keeps_the_sellers_link_and_no_price() -> None:
    page = parse_page(_read("external_seller.html"))
    assert page is not None
    event = build_event(_card("17829"), page, CFG, IL)
    assert event is not None
    assert event.start_at == datetime(2026, 12, 14, 20, 0, tzinfo=IL)
    assert event.venue_name == "מרכז קריגר" and event.address == "אליהו חכים 6, חיפה"
    assert event.extra["purchase_url"].startswith("https://showman.co.il/")
    assert event.min_price is None and not event.tickets  # the site prices nothing: no 0, no free


def test_the_tenants_show_is_left_to_smarticket() -> None:
    page = parse_page(_read("tenant.html"))
    assert page is not None and page.purchase_url and "ethos.smarticket.co.il" in page.purchase_url
    assert build_event(_card("17398"), page, CFG, IL) is None


def test_a_class_with_a_date_range_is_no_event() -> None:
    page = parse_page(_read("class_range.html"))
    assert page is not None and " - " in page.dates
    assert build_event(_card("12252"), page, CFG, IL) is None


def test_a_bare_zero_never_makes_free() -> None:
    page = parse_page(_read("external_seller.html"))
    assert page is not None
    page.description = "מחיר: 0"
    event = build_event(_card("17829"), page, CFG, IL)
    assert event is not None and event.min_price is None and not event.tickets


def test_closed_event_and_skipped_host_are_left_out() -> None:
    page = parse_page(_read("external_seller.html"))
    assert page is not None
    page.description = "אירוע סגור"
    assert build_event(_card("17829"), page, CFG, IL) is None
    page = parse_page(_read("external_seller.html"))
    assert page is not None
    page.purchase_url = "https://extra-academic.openu.ac.il/sites/ascolot/x"
    assert build_event(_card("17829"), page, CFG, IL) is None


def test_page_without_title_is_skipped() -> None:
    assert parse_page("<html><body>nothing</body></html>") is None


def test_run_reads_the_listing_to_its_end_and_skips_zoo_cards() -> None:
    scraper = build_scraper("ethos", Settings())
    assert isinstance(scraper, EthosScraper)
    scraper.http.request_delay_seconds = 0
    cards = "".join(
        f'<a href="https://www.ethos.co.il/Event/{i}/x" class="cat-img {cls}"><img src="https://www.ethos.co.il/p/{i}.jpg"></a>'
        for i, cls in (
            ("17815", "cat-music"),
            ("17829", "cat-entertainment"),
            ("17398", "cat-music"),
            ("1", "cat-monkey"),
        )
    )
    pages = {"17815": "free_beat.html", "17829": "external_seller.html", "17398": "tenant.html"}
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        asked.append(path)
        if path == "/includes/events.php":
            return httpx.Response(200, text=cards if request.url.params.get("start") == "0" else "")
        event_id = path.split("/")[2] if path.startswith("/Event/") else ""
        if event_id in pages:
            return httpx.Response(200, text=_read(pages[event_id]))
        return httpx.Response(404)

    async def go() -> list[ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.events()]

    events = asyncio.run(go())
    assert not scraper.failures
    assert "/Event/1/x" not in asked  # the zoo card is not read
    assert asked.count("/includes/events.php") == 2  # page 0, then the empty page 1
    titles = sorted(e.title for e in events)
    assert all(t in ("מרתון ההרכבים של החצר", "מיכאיל לבקובסקי | Михаил Лабковский") for t in titles)
    assert len(titles) <= 2  # the tenant's show never; past ones drop once their day is gone
    assert all(e.min_price in (None, Decimal(0)) for e in events)


def test_a_lecture_naming_k_pop_as_its_subject_is_a_lecture() -> None:
    """ "יפן, קוריאה, סין" (13.12.2026): its text's "מה-K-pop ועד מערכת החינוך" read kpop / pop."""
    settings = Settings()
    event = ScrapedEvent(
        source="ethos", source_event_id="x", url="https://ethos.co.il/x", title="יפן, קוריאה, סין – הכי מוזר, הכי שונה",
        description="תמר פול כהן בסדרת הרצאות מבית תרבותא. מפגש 2: דרום קוריאה. מה-K-pop ועד מערכת החינוך הקשוחה",
        start_at=datetime(2027, 1, 6, 20, tzinfo=ZoneInfo("Asia/Jerusalem")), city="חיפה",
    )  # fmt: skip
    enriched = Enricher(settings.enrichment, settings.timezone).enrich(event)
    assert enriched is not None and enriched.genres == ["lectures"]
