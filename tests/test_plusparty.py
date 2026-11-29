import asyncio
import json
from decimal import Decimal

import httpx
import pytest

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent
from partylinks.parsing import ParseError
from partylinks.scrapers import build_scraper
from partylinks.scrapers.plusparty import (
    PlusPartyScraper,
    PlusPartySettings,
    event_row,
    full_rows,
    listing_rows,
    parse_event,
)

TZ = "Asia/Jerusalem"
S = PlusPartySettings(cron="0 0 * * *")
SLUG = "thursday-moon-mainstream-moonchild-tlv-05-11"
ID = "c376f12a-2e5a-4164-a717-7f1eba728ee6"
OTHER_ID = "0c01ca52-f049-42ba-b111-caca6cbe4832"
ROW: dict[str, object] = {
    "id": "c376f12a-2e5a-4164-a717-7f1eba728ee6",
    "slug": "thursday-moon-mainstream-moonchild-tlv-05-11",
    "title": "THURSDAY MOON – מיינסטרים והיפ הופ במונצ׳יילד נמל תל אביב – 5.11",
    "description": "ליין המיינסטרים של ימי חמישי במונצ׳יילד בנמל תל אביב. כרטיסים ב-Zygo.",
    "region": "merkaz",
    "kind": "party",
    "event_date": "2026-11-05T20:30:00+00:00",
    "end_at": "2026-11-06T03:30:00+00:00",
    "location": "מונצ׳יילד, נמל תל אביב",
    "image_url": "https://cdysewodfwwobjeennns.supabase.co/storage/v1/object/sign/media/events/7fc069f4.jpg?token=x",
    "og_image": None,
    "external_link": None,
    "price": None,
    "price_min": 0,
    "price_max": 87,
    "currency": "ILS",
    "venue_name": "Moonchild – נמל תל אביב",
    "street_address": "האנגר 23, נמל תל אביב",
    "city": "תל אביב",
    "latitude": 32.096203,
    "longitude": 34.773158,
    "organizer_name": "Waves",
    "performers": ["Danino", "Ron Levy", "Arivva", "Max David"],
    "ticket_status": "in_stock",
    "event_status": "scheduled",
    "age_limit": 18,
    "published": True,
}


def _page(rows: list[dict], key: list | None = None, extra: tuple[tuple[list, object], ...] = ()) -> str:
    queries = [{"queryKey": key or ["events", {}], "state": {"data": rows}}]
    queries += [{"queryKey": k, "state": {"data": d}} for k, d in extra]
    state = json.dumps({"mutations": [], "queries": queries})
    return f"<script>$R={{dehydratedData:$R[1]={{queryClientState:{json.dumps(state)}}}}}</script>"


CARD_KEYS = ("id", "slug", "title", "kind", "event_date", "end_at", "venue_name", "city", "location", "image_url")


def _card(row: dict) -> dict:
    """The /events card shape (Nov 2026): no price, street, coordinates, age, organizer or description."""
    return {k: row[k] for k in CARD_KEYS} | {"price": None, "description": None, "genres": []}


def test_listing_state_row_parses_to_a_mapped_party() -> None:
    rows = listing_rows(_page([ROW]), S)
    assert rows == [ROW]
    event = parse_event(rows[0], S, TZ)
    assert event is not None
    assert str(event.url) == "https://plusparty.co.il/events/thursday-moon-mainstream-moonchild-tlv-05-11"
    assert event.source_event_id == ROW["id"] and event.title == ROW["title"]
    assert event.start_at is not None
    assert event.start_at.isoformat() == "2026-11-05T22:30:00+02:00" and event.time_known
    assert event.end_at and event.end_at.isoformat() == "2026-11-06T05:30:00+02:00"
    assert (event.venue_name, event.address, event.city) == (
        "Moonchild – נמל תל אביב",
        "האנגר 23, נמל תל אביב",  # the street line already names the city
        "תל אביב",
    )
    assert (event.latitude, event.longitude) == (32.096203, 34.773158)
    assert event.source_genres == ["מסיבה"] and event.min_age == 18 and event.organizer == "Waves"
    assert event.artists == ["Danino", "Ron Levy", "Arivva", "Max David"]
    # 0 with no "free" in the description: the paid price is the lowest one (a 0 is not free).
    assert (event.min_price, event.max_price) == (Decimal(87), Decimal(87)) and len(event.images) == 1
    assert "purchase_url" not in event.extra  # the seller link sits behind the site's sign-up
    settings = Settings()
    enriched = Enricher(settings.enrichment, settings.timezone).enrich(event)
    assert enriched is not None and {"nightclubs", "mainstream", "hip_hop"} <= set(enriched.genres)


def test_show_kind_gets_a_live_show_genre() -> None:
    event = parse_event(ROW | {"kind": "show", "title": "עוזי נבון והחוויות בבארבי", "description": None}, S, TZ)
    assert event is not None and event.source_genres == ["הופעה"]
    settings = Settings()
    enriched = Enricher(settings.enrichment, settings.timezone).enrich(event)
    assert enriched is not None and "live_show" in enriched.genres


def test_secret_place_town_venue_no_city_and_skips() -> None:
    secret = ROW | {
        "venue_name": "לוקיישן בטבע",
        "street_address": None,
        "city": None,
        "location": "לוקיישן בטבע (יפורסם לרוכשים)",
        "latitude": None,
        "longitude": None,
    }
    event = parse_event(secret, S, TZ)
    assert event is not None and (event.venue_name, event.address, event.city) == (None, None, None)
    town = parse_event(ROW | {"venue_name": "כפר שיטים", "city": "כפר שיטים", "street_address": None}, S, TZ)
    assert town is not None and town.venue_name is None
    area = ROW | {"venue_name": "עמק יזרעאל", "city": None, "street_address": None, "location": "עמק יזרעאל"}
    in_area = parse_event(area, S, TZ)
    assert in_area is not None and in_area.venue_name is None
    no_city = ROW | {
        "venue_name": None,
        "city": None,
        "street_address": "אלטלנה 8",
        "location": "אלטלנה 8, ראשון לציון",
    }
    cityless = parse_event(no_city, S, TZ)
    assert cityless is not None and cityless.address == "אלטלנה 8, ראשון לציון"
    hall = ROW | {"venue_name": "מרכז הקונגרסים חיפה", "city": "חיפה", "location": "מרכז הקונגרסים חיפה"}
    in_hall = parse_event(hall, S, TZ)
    assert in_hall is not None and in_hall.venue_name == "מרכז הקונגרסים חיפה"
    sold = parse_event(ROW | {"ticket_status": "sold_out", "end_at": None}, S, TZ)
    assert sold is not None and sold.is_sold_out and sold.end_at is None
    assert parse_event(ROW | {"event_date": None}, S, TZ) is None
    assert parse_event(ROW | {"slug": None}, S, TZ) is None
    assert parse_event(ROW | {"event_status": "cancelled"}, S, TZ) is None
    with pytest.raises(ParseError):
        listing_rows("<html></html>", S)


def test_a_zero_minimum_is_free_entry_only_when_the_description_says_free() -> None:
    free = ROW | {"description": "הרשמה חינם בהגעה עד 23:30, וכרטיס כניסה לכל הלילה ב-80 ש״ח."}
    event = parse_event(free, S, TZ)
    assert event is not None and (event.min_price, event.max_price) == (Decimal(0), Decimal(87))
    only_zero = parse_event(ROW | {"price_min": 0, "price_max": 0}, S, TZ)
    assert only_zero is not None and (only_zero.min_price, only_zero.max_price) == (None, None)


def test_the_sites_genres_are_kept() -> None:
    event = parse_event(ROW | {"genres": ["trance", "Techno"]}, S, TZ)
    assert event is not None and event.source_genres == ["מסיבה", "trance", "techno"]


def test_an_event_page_holds_every_full_row_and_its_own() -> None:
    page = _page([ROW], extra=((["event", SLUG], ROW), (["events", "related", SLUG], [_card(ROW)])))
    assert full_rows(page, S) == [ROW]
    assert event_row(page, SLUG) == ROW
    assert event_row(page, "other") is None
    assert full_rows(_page([_card(ROW)], key=["events", {"shape": "card"}]), S) == []
    assert full_rows("", S) == [] and event_row("", "x") is None


def test_run_fills_the_cards_from_an_event_pages_full_rows() -> None:
    """/events gives cards without price, street or performers (DARWISH at Moonchild, 29.11.2026): a run
    reads one event page for every event's full row, and an event's own page when the full rows lack it."""
    row = ROW | {"event_date": "2027-01-05T20:30:00+00:00", "end_at": "2027-01-06T03:30:00+00:00"}
    other = row | {
        "id": OTHER_ID,
        "slug": "off-script",
        "price_min": 120,
        "price_max": 150,
    }
    listing = _page([_card(row), _card(other)], key=["events", {"shape": "card"}])
    first = _page([row], extra=((["event", SLUG], row),))  # its full rows lack "off-script"
    own = _page([], extra=((["event", "off-script"], other),))
    scraper = build_scraper("plusparty", Settings())
    assert isinstance(scraper, PlusPartyScraper)
    scraper.http.request_delay_seconds = 0
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        if request.url.path == "/events":
            return httpx.Response(200, text=listing)
        return httpx.Response(200, text=first if SLUG in request.url.path else own)

    async def go() -> list[ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.events()]

    events = {e.source_event_id: e for e in asyncio.run(go())}
    assert asked == ["/events", f"/events/{SLUG}", "/events/off-script"]
    assert not scraper.failures
    moon = events[ID]
    assert moon.address == "האנגר 23, נמל תל אביב" and moon.latitude == 32.096203
    assert moon.artists == ["Danino", "Ron Levy", "Arivva", "Max David"] and moon.min_age == 18
    assert moon.organizer == "Waves" and moon.description and moon.max_price == Decimal(87)
    assert (events[OTHER_ID].min_price, events[OTHER_ID].max_price) == (Decimal(120), Decimal(150))
