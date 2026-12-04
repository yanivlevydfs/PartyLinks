"""TikTik parser test against the JSON-LD of two real product pages (a ticket and a package)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from partylinks.scrapers import tiktik

FIXTURES = Path(__file__).parent / "fixtures" / "tiktik"
SITE = "https://www.tiktik-online.co.il/product/"


def _parse(name: str, slug: str) -> tiktik.ScrapedEvent:
    event = tiktik.parse_product(
        (FIXTURES / f"{name}.html").read_text(encoding="utf-8"), SITE + slug + "/", "Asia/Jerusalem"
    )
    assert event is not None
    return event


def test_tiktik_ticket() -> None:
    e = _parse("sting", "sting-las-vegas-23-10-2027")
    assert e.source_event_id == "116773" and e.title == "סטינג לאס וגאס 23.10.27"
    assert e.start_at == datetime(2027, 10, 23, 20, tzinfo=timezone(timedelta(hours=-7)))
    assert (e.venue_name, e.city, e.country) == ("The Colosseum at Caesars Palace", "Las Vegas", "US")
    assert (e.currency, e.min_price, e.max_price) == ("EUR", Decimal(288), Decimal(1134))
    assert e.artists == ["סטינג"] and not e.is_sold_out and e.extra["package"] is False


def test_tiktik_package_date_only() -> None:
    e = _parse("gracie", "gracieberlin")
    assert e.source_event_id == "84440" and e.extra["package"] is True
    assert e.start_at == datetime(2027, 5, 12, tzinfo=ZoneInfo("Asia/Jerusalem")) and e.end_at is None
    assert (e.venue_name, e.city, e.country) == ("Uber Arena", "ברלין", "DE")


def test_tiktik_page_without_event() -> None:
    assert tiktik.parse_product("<html></html>", SITE + "gift/", "Asia/Jerusalem") is None


def test_tiktik_page_without_country_is_still_abroad() -> None:
    """Some pages (Westlife Belfast) give only the city: still abroad, never in the Israeli feed."""
    page = (FIXTURES / "sting.html").read_text(encoding="utf-8").replace('"addressCountry": "US"', '"x": 0')
    e = tiktik.parse_product(page, SITE + "x/", "Asia/Jerusalem")
    assert e is not None and e.city == "Las Vegas" and e.country == "ZZ"


def test_tiktik_page_without_offers_uses_listing() -> None:
    """About one page in six has no Product/offers block: id, price and stock come from the Store API."""
    page = (FIXTURES / "sting.html").read_text(encoding="utf-8")
    page = page.replace('"@type":"Product"', '"@type":"Thing"').replace('"offers": {', '"x": {')
    listed = {"id": 116773, "is_in_stock": True, "prices": {"price": "28800", "currency_minor_unit": 2}}
    e = tiktik.parse_product(page, SITE + "sting-las-vegas-23-10-2027/", "Asia/Jerusalem", listed)
    assert e is not None and e.source_event_id == "116773"
    assert (e.currency, e.min_price, e.max_price) == ("EUR", Decimal(288), Decimal(288)) and not e.is_sold_out


def test_tiktik_match_is_sport() -> None:
    """Sport products carry a SportsEvent: tagged sport, the teams are not artists."""
    page = (FIXTURES / "sting.html").read_text(encoding="utf-8").replace('"MusicEvent"', '"SportsEvent"')
    e = tiktik.parse_product(page, SITE + "x/", "Asia/Jerusalem")
    assert e is not None and e.source_genres == ["ספורט"] and e.artists == []
    from partylinks.config import Settings
    from partylinks.enrichment import Enricher

    assert "sport" in Enricher(Settings().enrichment, "Asia/Jerusalem")._detect_genres(e)


def test_tiktik_lists_the_whole_catalogue() -> None:
    # 52 Bundesliga matches sit in that league's category alone, in neither music nor sport (Nov 2026).
    import asyncio

    import httpx

    from partylinks.config import Settings
    from partylinks.scrapers import build_scraper

    scraper = build_scraper("tiktik", Settings())
    assert isinstance(scraper, tiktik.TiktikScraper)
    scraper.http.request_delay_seconds = 0
    seen: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/wp-json/"):
            seen.append(dict(request.url.params))
            return httpx.Response(
                200, json=[{"id": 1, "permalink": "https://x.example/gift-card/"}], headers={"X-WP-Total": "1"}
            )
        return httpx.Response(200, text="<p>a gift card: no event</p>")

    async def go() -> list[tiktik.ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.scrape()]

    assert asyncio.run(go()) == []
    assert len(seen) == 1 and "category" not in seen[0]  # one listing, not one per category


def test_tiktik_reads_a_catalogue_past_forty_pages() -> None:
    # 4,114 products by Nov 2026, listed oldest first: a 40-page cap left the newest ~100 out.
    import asyncio

    import httpx

    from partylinks.config import Settings
    from partylinks.scrapers import build_scraper

    scraper = build_scraper("tiktik", Settings())
    assert isinstance(scraper, tiktik.TiktikScraper)
    scraper.http.request_delay_seconds = 0
    pages: list[int] = []
    read: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/wp-json/"):
            page = int(request.url.params["page"])
            pages.append(page)
            # Only the newest product (the last page's) links to a page: the rest are not fetched.
            items: list[dict[str, object]] = [{"id": page * 100 + i} for i in range(100 if page < 42 else 14)]
            if page == 42:
                items[-1]["permalink"] = "https://x.example/newest/"
            return httpx.Response(200, json=items, headers={"X-WP-Total": "4114"})
        read.append(str(request.url))
        return httpx.Response(200, text="<p>no event</p>")

    async def go() -> list[tiktik.ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.scrape()]

    assert asyncio.run(go()) == []
    assert sorted(pages) == list(range(1, 43))  # all 42 pages
    assert read == [tiktik_sitemap(), "https://x.example/newest/"]


def tiktik_sitemap() -> str:
    from partylinks.config import Settings

    source = Settings().sources["tiktik"]
    assert source is not None
    return source["site_url"] + source["sitemap_path"]


def test_tiktik_reads_the_products_the_store_api_hides() -> None:
    # 857 of the product sitemap's 4,957 Hebrew pages were missing from the Store API (Nov 23 2026).
    import asyncio

    import httpx

    from partylinks.config import Settings
    from partylinks.scrapers import build_scraper

    scraper = build_scraper("tiktik", Settings())
    assert isinstance(scraper, tiktik.TiktikScraper)
    scraper.http.request_delay_seconds = 0
    listed = SITE + "%d7%a1%d7%98%d7%99%d7%a0%d7%92/"  # percent-encoded in the listing
    sitemap = [SITE + "סטינג/", SITE + "sting-las-vegas-23-10-2027/", "https://www.tiktik-online.co.il/en/product/x/"]
    read: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/wp-json/"):
            return httpx.Response(200, json=[{"id": 1, "permalink": listed}], headers={"X-WP-Total": "1"})
        if request.url.path.endswith("sitemap.xml"):
            return httpx.Response(200, text="".join(f"<url><loc>{u}</loc></url>" for u in sitemap))
        read.append(str(request.url))
        return httpx.Response(200, text="<p>no event</p>")

    async def go() -> list[tiktik.ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.scrape()]

    asyncio.run(go())
    # The listed product once (not again from the sitemap), the hidden one added, the English copy left out.
    assert sorted(httpx.URL(u).path for u in read) == sorted(
        httpx.URL(u).path for u in [listed, SITE + "sting-las-vegas-23-10-2027/"]
    )


def test_header_notes_date_not_final_and_package_contents() -> None:
    """The page header's "התאריך עדיין לא סופי" and a package's contents join the JSON-LD's one line (4.12.2026);
    the hotel board ("לינה וארוחת בוקר") reads as no food genre."""
    from partylinks.config import Settings
    from partylinks.enrichment import Enricher

    enricher = Enricher(Settings().enrichment, "Asia/Jerusalem")
    package = _parse("package", "olivia-rodrigo-arena-milano-unipol-dome-28-04-2027-package")
    assert (package.description or "").endswith(
        "\n\nכולל: טיסה Wizz Air Malta · 3 לילות · לינה וארוחת בוקר · כרטיס להופעה"
    )
    assert "התאריך" not in (package.description or "")  # its date is final
    assert enricher._detect_genres(package) == ["live_show"]

    tickets = _parse("tentative", "pink-las-vegas-30-10-2027")
    assert (tickets.description or "").endswith(
        "\n\nהתאריך עדיין לא סופי: המועד הסופי נקבע על ידי מפיקי ההופעה. נעדכן אותך ברגע שייקבע."
    )
