"""EventPro community-centre box offices: listing cards and event pages, on real (utf-8 saved) pages."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from partylinks.scrapers import eventpro
from partylinks.scrapers.eventpro import EventProSite, add_details, listing_url, parse_listing, soonest_first

FIX = Path(__file__).parent / "fixtures" / "eventpro"
TZ = "Asia/Jerusalem"
HEFER = EventProSite(
    url="https://www.mk-hefer.org.il",
    did=4547,
    listing_id=13396,
    name="מרכז קהילתי עמק חפר",
    city="עמק חפר",
    localities=["כפר ויתקין", "גבעת חיים איחוד"],
)
DN = EventProSite(url="https://www.matnasdn.co.il", did=4451, name='מתנ"ס דרום נתניה', city="נתניה")
SKIP = ["קורס", "קתדרה", "דרוש", "חוגים"]


def _read(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def test_listing_cards_become_events_courses_dropped() -> None:
    events = parse_listing(_read("hefer_listing.html"), HEFER, TZ, SKIP)
    assert len(events) == 15  # 16 cards, the "קתדרה" course dropped
    show = next(e for e in events if e.source_event_id == "4547:46711")
    assert show.title.startswith("תעלול")
    assert show.start_at is not None
    assert show.start_at.date().isoformat() == "2026-11-05"
    assert show.min_price == Decimal(30)
    assert str(show.images[0]).startswith("https://www.mk-hefer.org.il/html5/web/4547/46711")
    assert str(show.url).endswith("_ID=46711&did=4547")


def test_home_page_listing_skips_job_ads() -> None:
    events = parse_listing(_read("dn_home.html"), DN, TZ, SKIP)
    titles = [e.title for e in events]
    assert any("Elton John" in t for t in titles)
    assert not any("דרוש" in t or "חוגים" in t for t in titles)
    sigd = next(e for e in events if e.source_event_id == "4451:46142")
    assert sigd.start_at is not None
    assert sigd.start_at.isoformat() == "2026-11-08T17:00:00+02:00" and sigd.time_known
    assert sigd.venue_name == "קפה לנוער קריית נורדאו" and sigd.city == "נתניה"


def test_event_page_gives_place_locality_and_description() -> None:
    (event,) = [
        e for e in parse_listing(_read("hefer_listing.html"), HEFER, TZ, []) if e.source_event_id == "4547:46444"
    ]
    event.title = "x"
    event = add_details(event, _read("hefer_show.html"), HEFER)
    assert event.venue_name == "בית העם, כפר ויתקין" and event.city == "כפר ויתקין"
    assert event.description
    assert not event.is_sold_out


def test_listing_url_pages_and_home() -> None:
    assert listing_url(HEFER, 17).endswith("sbs.taf?_id=13396&sm=&g=13396&did=4547&_startPRO4=17")
    assert listing_url(DN, 1) == "https://www.matnasdn.co.il/"


SIFRIANET = EventProSite(
    url="https://www.sifrianet.org.il",
    did=1124,
    listing_id=10953,
    name="רשת הספריות העירוניות נתניה",
    city="נתניה",
    hall_is_venue=True,
)


def test_library_hall_is_the_venue_and_place_its_street() -> None:
    (event,) = [
        e
        for e in parse_listing(_read("sifrianet_listing.html"), SIFRIANET, TZ, [])
        if e.source_event_id == "1124:46584"
    ]
    assert event.start_at is not None and event.start_at.isoformat() == "2026-11-12T20:00:00+02:00"
    assert event.min_price == Decimal(45)
    event = add_details(event, _read("sifrianet_show.html"), SIFRIANET)
    assert event.venue_name == "מדיה-טק העיר"
    assert event.address == "שד' בנימין 60 נתניה" and event.city == "נתניה"
    # A community centre's hall is a room of the place: the place stays the venue.
    other = add_details(event.model_copy(update={"address": None}), _read("sifrianet_show.html"), DN)
    assert other.venue_name == "שד' בנימין 60 נתניה" and other.address is None


def test_event_pages_of_all_sites_soonest_first() -> None:
    hefer = [(HEFER, e) for e in parse_listing(_read("hefer_listing.html"), HEFER, TZ, SKIP)]
    dn = [(DN, e) for e in parse_listing(_read("hefer_listing.html"), DN, TZ, SKIP)]
    ordered = soonest_first(list(reversed(hefer)) + dn)
    starts = [e.start_at for _, e in ordered if e.start_at]
    assert len(starts) == len(ordered)
    assert starts == sorted(starts)
    assert {s.did for s, _ in ordered[:2]} == {HEFER.did, DN.did}  # each site's nearest card up front


def test_a_site_that_is_down_costs_only_its_own_events() -> None:
    import asyncio

    import httpx

    from partylinks.config import Settings
    from partylinks.scrapers import build_scraper

    scraper = build_scraper("eventpro", Settings())
    scraper.http.request_delay_seconds = 0
    scraper.http.backoff_seconds = 0
    down = EventProSite(url="https://www.evenyehuda.org.il", did=4467, listing_id=10359, name="אבן יהודה", city="אבן יהודה")
    scraper.settings.sites = [down, HEFER]
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.host)
        if request.url.host == "www.evenyehuda.org.il":
            return httpx.Response(503, text="Service Unavailable")
        return httpx.Response(200, text="<html></html>")  # Hefer's listing: no card

    async def go() -> int:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return len([e async for e in scraper.scrape()])

    assert asyncio.run(go()) == 0  # no exception: the run went on
    assert "www.mk-hefer.org.il" in asked  # to the next site
    assert any("evenyehuda" in f for f in scraper.failures)  # and is partial, not failed


def test_extra_listing_adds_the_events_the_all_events_listing_lacks(monkeypatch: pytest.MonkeyPatch) -> None:
    # sifrianet's Hanukkah 2026 page (15126) held 1 event of 10 on neither of its two listings (2.12.2026).
    import asyncio

    import httpx

    from partylinks.config import Settings
    from partylinks.scrapers import build_scraper

    monkeypatch.setattr(eventpro, "is_current", lambda *a, **k: True)  # the fixtures' dates are past by now
    scraper = build_scraper("eventpro", Settings())
    assert isinstance(scraper, eventpro.EventProScraper)
    reader: eventpro.EventProScraper = scraper
    scraper.http.request_delay_seconds = 0
    scraper.http.backoff_seconds = 0
    skip = scraper.settings.skip_title_words
    site = HEFER.model_copy(update={"listings": [15126]})

    def handler(request: httpx.Request) -> httpx.Response:
        first = request.url.params.get("_startPRO4") == "1"
        if request.url.params.get("_id") == "15126":
            return httpx.Response(200, text=_read("sifrianet_listing.html") if first else "<html></html>")
        return httpx.Response(200, text=_read("hefer_listing.html") if first else "<html></html>")

    async def go() -> list[str]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e.source_event_id for e in await reader._listed(site)]

    main = {e.source_event_id for e in parse_listing(_read("hefer_listing.html"), HEFER, TZ, skip)}
    extra = {e.source_event_id for e in parse_listing(_read("sifrianet_listing.html"), HEFER, TZ, skip)}
    assert extra - main  # the fixture pages hold different events
    got = asyncio.run(go())
    assert len(got) == len(set(got))
    assert main | extra == set(got)  # both listings' events, each once
