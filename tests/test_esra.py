"""ESRA (esra.org.il): the events page's calendar script (`eventsData`), then each coming event's page.

Fixtures (13.12.2026; the analytics ids and the pixel's nonce blanked): the /events/ page (150 calendar entries) and
four event pages: a lecture in Modiin (a pinned place), a documentary film club night at the Herzliya Cinematheque
(the place "Herzliya Cinematheque/Zoom", two registration forms), a concert sold in pairs, a day trip with pick-ups.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent
from partylinks.scrapers import build_scraper
from partylinks.scrapers.esra import (
    CalendarEntry,
    EsraScraper,
    EsraSettings,
    NoPlaceError,
    coming_dates,
    find_place,
    fold,
    online,
    parse_calendar,
    parse_event,
    place_text,
    tickets,
)

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "esra"


def _cfg() -> EsraSettings:
    settings = build_scraper("esra", Settings()).settings
    assert isinstance(settings, EsraSettings)
    return settings


def _page(name: str) -> str:
    return (FIXTURES / name).read_text("utf-8")


def _entries() -> list[CalendarEntry]:
    return parse_calendar(_page("events.html"), TZ)


def _entry(slug: str) -> CalendarEntry:
    return next(e for e in _entries() if e.url.rstrip("/").endswith(slug))


def test_calendar_entries() -> None:
    entries = _entries()
    assert len(entries) == 150
    alw = _entry("the-musical-magic-of-andrew-lloyd-webber")
    assert alw.start == datetime(2027, 2, 17, 19, 0, tzinfo=IL) and alw.time_known and alw.end is None
    # "2026-12-28 17:30" ending "2026-12-06 21:00": an end before the start is dropped.
    assert _entry("stay-ahead-with-ai").end is None
    assert _entry("the-uri-geller-experience").end == datetime(2026, 12, 29, 12, 30, tzinfo=IL)
    # A series' last date is no end of its first night.
    assert _entry("cinema-club-operation-monaco").end is None
    assert not _entry("classicameri-a-world-class-music-festival-2").time_known  # "00:00": a date only
    coming = coming_dates(entries, date(2026, 12, 13))
    assert coming[0].start.date() >= date(2026, 12, 13)
    assert [e.start for e in coming] == sorted(e.start for e in coming)
    with pytest.raises(ValueError, match="eventsData"):
        parse_calendar("<html></html>", TZ)


def test_place_text_and_online() -> None:
    cfg = _cfg()
    alw = _entry("the-musical-magic-of-andrew-lloyd-webber")
    assert place_text(alw.label, "The Musical Magic of Andrew Lloyd Webber") == (
        "Tsivoni Community Centre, Emek HaHula 15 (Corner of Nahal Faran Street, 2)"
    )
    shop = _entry("bethlehem-road-stories-of-immigration-and-exile")
    assert place_text(shop.label, None) == "ESRA Raanana Book Shop, 124 Achuza Raanana"
    offices = _entry("stay-ahead-with-ai")  # "ESRA Offices | 52 Yehuda HaNasi, Herzliya - Stay Ahead with AI - "
    assert place_text(offices.label, "Stay Ahead with AI") == "ESRA Offices | 52 Yehuda HaNasi, Herzliya"
    assert place_text("ESRA Camera Club: Principles of Successful Photography", None) is None
    assert online("Zoom", cfg) and online("zoom", cfg)
    assert not online("Herzliya Cinematheque/Zoom", cfg)
    assert fold("Ra’anana") == "raanana" and fold("Ma'agan-Michael") == "maagan michael"


def test_places() -> None:
    cfg = _cfg()
    cinema = find_place("Herzliya Cinematheque/Zoom", cfg)
    assert cinema is not None and cinema.venue_name == "סינמטק הרצליה" and cinema.latitude == 32.1626981
    shop = find_place("ESRA Book shop 124 Achuza Street, Raanana First floor", cfg)
    assert shop is not None and (shop.venue_name, shop.city) == ("חנות הספרים של ESRA רעננה", "רעננה")
    # Pick-ups: the first one's town, no venue, no pin.
    trip = find_place("Pick Ups: Ra’anana, Mercaz Klita car park, Herzliya Train Station, Netanya", cfg)
    assert trip is not None and trip.city == "רעננה" and trip.venue_name is None and trip.latitude is None
    home = find_place("Private home in Zichron Ya’akov (Details provided after registration)", cfg)
    assert home is not None and home.city == "זכרון יעקב" and home.venue_name is None and home.latitude is None
    walk = find_place("Bnei Brak (meeting point provided upon registration)", cfg)
    assert walk is not None and walk.city == "בני ברק" and walk.venue_name is None and walk.latitude is None
    assert find_place("Zoom", cfg) is None
    assert find_place("Community hall, Nazareth", cfg) is None  # an Arab-society town: not stored
    assert find_place("Village square, Kafr Qasim", cfg) is None  # the same, by the full list of localities
    # Every Israeli locality is known, not only the config's ``towns``; a place naming none is kept, without a town.
    assert (shmona := find_place("Meeting at Kiryat Shmona", cfg)) is not None and shmona.city == "קרית שמונה"
    lost = find_place("Somewhere Unknown", cfg)
    assert lost is not None and lost.city is None and lost.note == "Somewhere Unknown"
    with pytest.raises(NoPlaceError):
        find_place("Place TBC", cfg)


def test_lecture_page() -> None:
    cfg = _cfg()
    event = parse_event(_entry("the-musical-magic-of-andrew-lloyd-webber"), _page("event_lloyd_webber.html"), cfg, TZ)
    assert event is not None
    assert event.title == "The Musical Magic of Andrew Lloyd Webber"
    assert event.start_at == datetime(2027, 2, 17, 19, 0, tzinfo=IL) and event.time_known and event.end_at is None
    assert (event.venue_name, event.address, event.city) == (
        "מרכז קהילתי צבעוני",
        "עמק החולה 15, מודיעין",
        "מודיעין",
    )
    assert (event.latitude, event.longitude) == (31.894016, 35.0221966)
    assert event.description and event.description.startswith("The Evolution of Musical Theatre")
    assert "Paul Salter" in event.description
    assert [(t.name, t.price) for t in event.tickets] == [("כרטיס", Decimal(65)), ("חברי ESRA", Decimal(45))]
    assert event.min_price == event.max_price == Decimal(65)  # the non-members' price is the public one
    assert event.source_event_id == "5891-20270217"
    assert event.images == [
        "https://www.esra.org.il/wp-content/uploads/2026/12/The-Musical-Magic-of-Andrew-Lloyd-Webber.png"
    ]
    assert str(event.extra["purchase_url"]).startswith("https://esrail.formtitan.com/")
    assert "english speakers" in event.source_genres and "גמלאים" in event.source_genres
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and "english" in enriched.genres


def test_cinema_club_page() -> None:
    event = parse_event(_entry("cinema-club-operation-monaco"), _page("event_cinema_club.html"), _cfg(), TZ)
    assert event is not None
    assert event.venue_name == "סינמטק הרצליה" and event.city == "הרצליה"
    assert event.min_price == Decimal(85)
    purchase = str(event.extra["purchase_url"])
    assert "formtitan.com" in purchase and "facebook" not in purchase  # the live screening's form, no share link
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and "cinema" in enriched.genres


def test_pairs_and_pickups() -> None:
    cfg = _cfg()
    pair = parse_event(_entry("tonight-a-musical"), _page("event_pairs.html"), cfg, TZ)
    assert pair is not None and pair.venue_name == "היכל בעיר"
    assert all(t.admits == 2 for t in pair.tickets) and pair.min_price == Decimal(298)
    trip = parse_event(_entry("loop-of-the-carmel"), _page("event_pickups.html"), cfg, TZ)
    assert trip is not None and trip.city == "רעננה" and trip.venue_name is None and trip.latitude is None
    assert trip.min_price == Decimal(450)


def test_prices() -> None:
    cfg = _cfg()
    assert tickets("ESRA members: ₪0 | Non-members: ₪0", cfg) == []  # a bare 0 is no price
    assert tickets("Special Price for New Olim ₪30", cfg) == []  # a group's price only
    free = tickets("Complimentary", cfg)
    assert len(free) == 1 and free[0].is_free and free[0].price == Decimal(0)
    nis = tickets("ESRA Members: NIS 45 | Non-Members: NIS 85", cfg)
    assert [(t.name, t.price) for t in nis] == [("כרטיס", Decimal(85)), ("חברי ESRA", Decimal(45))]


def test_packages_and_members_only_are_not_events() -> None:
    cfg = _cfg()
    page = _page("event_lloyd_webber.html")
    entry = _entry("the-musical-magic-of-andrew-lloyd-webber")
    line = "ESRA members: ₪45 | Non-members: ₪65"
    assert line in page
    assert (
        parse_event(entry, page.replace(line, "FULL SERIES Only ₪185 ESRA Members | ₪250 Non-Members"), cfg, TZ) is None
    )
    assert parse_event(entry, page.replace(line, "Double occupancy Weekend 3487nis"), cfg, TZ) is None
    marker = '<div class="event-more-text mt-3">'
    assert marker in page
    assert parse_event(entry, page.replace(marker, marker + "<p>ESRA Members Only Hike!</p>"), cfg, TZ) is None


def test_run_reads_only_coming_in_person_events() -> None:
    scraper = build_scraper("esra", Settings())
    assert isinstance(scraper, EsraScraper)
    scraper.http.request_delay_seconds = 0
    pages: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/events/":
            return httpx.Response(200, text=_page("events.html"))
        pages.append(request.url.path)
        return httpx.Response(200, text=_page("event_lloyd_webber.html"))

    async def go() -> list[ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.events()]

    events = asyncio.run(go())
    assert not scraper.failures
    assert not any("/we-voted-what-now/" in p for p in pages)  # Zoom only: never read
    today = datetime.now(IL).date()
    assert all(e.start_at is not None and e.start_at.date() >= today for e in events)
