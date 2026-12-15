"""Smarticket: tenant /api/shows parsing on a trimmed real Tzavta payload (no network)."""

from __future__ import annotations

import asyncio
import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from partylinks.config import HttpSettings
from partylinks.models import ScrapedEvent, TierStatus
from partylinks.parsing import ParseError
from partylinks.scrapers.base import skipped_title
from partylinks.scrapers.smarticket import (
    SmarticketScraper,
    SmarticketSettings,
    SmarticketTenant,
    calendar_shows,
    iter_performances,
    parse_event,
    parse_shows_body,
    tenant_host,
)

FIXTURES = Path(__file__).parent / "fixtures" / "smarticket"
TZ = "Asia/Jerusalem"
SETTINGS = SmarticketSettings(
    cron="8 */4 * * *",
    tenant_domain="smarticket.co.il",
    shows_path="/api/shows",
    event_page_path="/event/{id}",
    uploads_path="/uploads/",
    calendar_path="/api/show_theater/get_events_calendar",
    tenants=[
        SmarticketTenant(host="tzavta", venue_name="צוותא", city="תל אביב"),
        SmarticketTenant(host="nosuch", venue_name="Nowhere"),
    ],
)
TZAVTA = SETTINGS.tenants[0]


def _body() -> str:
    return (FIXTURES / "tzavta_shows.json").read_text(encoding="utf-8")


def _events() -> dict[str, ScrapedEvent]:
    pairs = iter_performances(parse_shows_body(_body(), "tzavta.smarticket.co.il"))
    return {e.source_event_id: e for show, p in pairs if (e := parse_event(show, p, TZAVTA, SETTINGS, TZ))}


def test_rooms_tenant_keeps_its_own_venue_name() -> None:
    rooms = TZAVTA.model_copy(update={"rooms": True})
    show, performance = next((s, p) for s, p in iter_performances(parse_shows_body(_body(), "tzavta.smarticket.co.il"))
                             if p["id"] == 17950)  # fmt: skip
    event = parse_event(show, performance, rooms, SETTINGS, TZ)
    assert event is not None and event.venue_name == "צוותא" and event.extra["hall"] == "צוותא 1"


def test_rooms_tenant_road_show_in_another_town_takes_that_hall() -> None:
    haifa = SmarticketTenant(host="ht1", venue_name="תיאטרון חיפה", city="חיפה", rooms=True)
    show, performance = next((s, p) for s, p in iter_performances(parse_shows_body(_body(), "tzavta.smarticket.co.il"))
                             if p["id"] == 17950)  # fmt: skip
    away = parse_event(show, {**performance, "event_place": "היכל התרבות ראשון לציון"}, haifa, SETTINGS, TZ)
    assert away is not None and (away.venue_name, away.city) == ("היכל התרבות ראשון לציון", "ראשון לציון")
    home = parse_event(show, {**performance, "event_place": "אולם רפפורט"}, haifa, SETTINGS, TZ)
    assert home is not None and (home.venue_name, home.city) == ("תיאטרון חיפה", "חיפה")
    jaffa = SmarticketTenant(host="jaffatheatre", venue_name="תיאטרון יפו", city="תל אביב-יפו", rooms=True)
    hall = parse_event(show, {**performance, "event_place": "תיאטרון יפו - אולם המלכה"}, jaffa, SETTINGS, TZ)
    assert hall is not None and hall.venue_name == "תיאטרון יפו"  # Yafo is the tenant's own town
    museum = SmarticketTenant(host="m", venue_name="מוזיאון מורשת החשמונאים", city="מודיעין-מכבים-רעות", rooms=True)
    own = parse_event(show, {**performance, "event_place": "מוזיאון החשמונאים, דם המכבים 24"}, museum, SETTINGS, TZ)
    assert own is not None and own.venue_name == "מוזיאון מורשת החשמונאים"  # its own name, not the village


def test_unbookable_without_tickets_or_message_is_sold_out() -> None:
    """Seller page: "רכישה טלפונית בלבד"; Tickchak: sold out. A message (an external link) still means
    sold elsewhere."""
    show, performance = iter_performances(parse_shows_body(_body(), "tzavta"))[0]
    phone_only = {
        **performance,
        "availability": False,
        "tickets_available": False,
        "unavailability_msg": None,
        "pricelist": [],
    }
    event = parse_event(show, phone_only, TZAVTA, SETTINGS, TZ)
    assert event is not None and event.is_sold_out and event.min_price is None
    elsewhere = parse_event(show, {**phone_only, "unavailability_msg": "לרכישה באתר המופע"}, TZAVTA, SETTINGS, TZ)
    assert elsewhere is not None and not elsewhere.is_sold_out


def test_venue_note_gives_free_entry_or_price() -> None:
    """No price list: the venue's note is the price ("כניסה חופשית" - htbeithaam, tcj, ramat-gan, Nov 2026)."""
    show, performance = iter_performances(parse_shows_body(_body(), "tzavta"))[0]
    bare = {**performance, "availability": False, "pricelist": []}
    for note in (
        "כניסה חופשית",
        "כניסה חופשית ללא תשלום!",
        "האירוע לא בתשלום, נדרש ליצור קשר עם המנחה טרם ההגעה לאירוע.",
    ):
        event = parse_event(show, {**bare, "unavailability_msg": note}, TZAVTA, SETTINGS, TZ)
        assert event is not None and event.min_price == 0 and event.tickets[0].is_free, note
    priced = parse_event(show, {**bare, "unavailability_msg": "כרטיסים בכניסה: 40 ₪"}, TZAVTA, SETTINGS, TZ)
    assert priced is not None and priced.min_price == 40
    unknown = parse_event(
        show, {**bare, "unavailability_msg": "כרטיסים בבוקר ההרצאה בכניסה לאולם."}, TZAVTA, SETTINGS, TZ
    )
    assert unknown is not None and unknown.min_price is None and unknown.tickets == []


def test_online_meeting_is_skipped() -> None:
    """ "מפגש ב-ZOOM" is a hall name, not a place: never stored, so never geocoded or pinned."""
    show, performance = iter_performances(parse_shows_body(_body(), "tzavta"))[0]
    assert parse_event(show, {**performance, "event_place": "מפגש ב-ZOOM"}, TZAVTA, SETTINGS, TZ) is None
    assert parse_event(show, {**performance, "event_place": "הרצאה בזום"}, TZAVTA, SETTINGS, TZ) is None
    assert parse_event(show, performance, TZAVTA, SETTINGS, TZ) is not None


def test_touring_hall_in_another_town_takes_that_town() -> None:
    """A Tel Aviv tenant's road show: the hall's town, not the tenant's city (they sat on Tel Aviv's hall)."""
    show, performance = iter_performances(parse_shows_body(_body(), "tzavta"))[0]

    def city(hall: str) -> str | None:
        event = parse_event(show, {**performance, "event_place": hall}, TZAVTA, SETTINGS, TZ)
        assert event is not None
        return event.city

    assert city("היכל התרבות יבנה") == "יבנה"
    assert city("אולם תרבות נתיבות (שד' ירושלים 6 נתיבות)") == "נתיבות"
    assert city("היכל התרבות בית העם, בצלאל 11, ירושלים (ז'ראר בכר)") == "ירושלים"
    assert city("צוותא 2") == TZAVTA.city


def test_a_street_named_after_a_town_is_not_the_halls_town() -> None:
    """ "אולם תרבות חריש - כתובת: רח' שוהם 73" was filed under Shoham: the last town named was a street's
    (21 events, Nov 2026). The tenant's own town, when named, wins too."""
    show, performance = iter_performances(parse_shows_body(_body(), "tzavta"))[0]
    harish = SmarticketTenant(host="harish", venue_name="אולם תרבות חריש", city="חריש")
    hall = "אולם תרבות חריש - כתובת: רח' שוהם 73 (מסומן)"
    event = parse_event(show, {**performance, "event_place": hall}, harish, SETTINGS, TZ)
    assert event is not None and event.city == "חריש" and event.venue_name == hall
    # Without the tenant's city the street still names no town.
    event = parse_event(show, {**performance, "event_place": hall}, TZAVTA, SETTINGS, TZ)
    assert event is not None and event.city == "חריש"
    # A town hall in Sderot keeps its town: "שדרות" with no name after it is no street.
    event = parse_event(show, {**performance, "event_place": "היכל התרבות שדרות"}, TZAVTA, SETTINGS, TZ)
    assert event is not None and event.city == "שדרות"


def test_a_one_town_tenants_hall_never_names_another_town() -> None:
    """Petah Tikva's community centre "הדר המושבות - חדרה" is at 22 Hadera St., not in Hadera (15.12.2026)."""
    show, performance = iter_performances(parse_shows_body(_body(), "tzavta"))[0]
    makefet = SmarticketTenant(host="makefet", venue_name="מקפת", city="פתח תקווה", one_town=True)
    event = parse_event(show, {**performance, "event_place": "הדר המושבות - חדרה"}, makefet, SETTINGS, TZ)
    assert event is not None and (event.city, event.venue_name) == ("פתח תקווה", "הדר המושבות - חדרה")


def test_a_celebration_is_not_a_class() -> None:
    """ "חוגגים" holds "חוג": Makefet's family day and New Year's show were dropped as classes (15.12.2026)."""
    words = ["קורס", "חוג"]
    assert not skipped_title("חוגגים את יום המשפחה עם הצלילים של אלון", words)
    assert not skipped_title("בואו לחוגג איתנו", words)
    assert skipped_title("חוג קרמיקה", words) and skipped_title("הרשמה לחוגים", words)
    assert skipped_title("חוגגים 10 שנים לחוג המחול", words) and skipped_title("קורסי שחייה", words)


def test_a_placeholder_hall_is_no_hall() -> None:
    """visitashdod's "אולם לא מסומן - הושבה במקום" (unmarked hall, seating on site) was BOSSAVITA's venue (Nov
    2026): no hall named, so the tenant's venue."""
    show, performance = iter_performances(parse_shows_body(_body(), "tzavta"))[0]
    for hall in ("אולם לא מסומן - הושבה במקום", "אולם לא מסומן", "מקום לא מסומן"):
        event = parse_event(show, {**performance, "event_place": hall}, TZAVTA, SETTINGS, TZ)
        assert event is not None and event.venue_name == "צוותא" and event.city == "תל אביב", hall
        assert event.extra["hall"] == hall
    # A real hall with a seating note stays.
    event = parse_event(show, {**performance, "event_place": "צוותא 2 - הושבה במקום"}, TZAVTA, SETTINGS, TZ)
    assert event is not None and event.venue_name == "צוותא 2 - הושבה במקום"


def test_tenant_host() -> None:
    assert tenant_host("tzavta", "smarticket.co.il") == "tzavta.smarticket.co.il"
    assert tenant_host("tickets.raanana.muni.il", "smarticket.co.il") == "tickets.raanana.muni.il"


def test_parse_event() -> None:
    events = _events()
    # The performance marked "ההצגה לא תתקיים" is dropped as cancelled.
    assert "tzavta:18147" not in events and len(events) == 4

    event = events["tzavta:17950"]
    assert event.source == "smarticket"
    assert str(event.url) == "https://tzavta.smarticket.co.il/event/17950"
    assert event.title == "חנוך דאום"
    assert event.start_at is not None
    assert event.start_at.isoformat() == "2026-12-31T21:00:00+02:00"
    assert event.end_at is not None
    assert event.end_at.isoformat() == "2026-12-31T22:15:00+02:00"
    assert (event.venue_name, event.city) == ("צוותא 1", "תל אביב")
    assert event.source_genres == ["בידור"]
    assert event.image_url == "https://tzavta.smarticket.co.il/uploads/upld6a2a85828d46f143136352.png"
    assert [(t.name, t.price, t.status) for t in event.tickets] == [("רגיל", Decimal(149), TierStatus.ON_SALE)]
    assert (event.min_price, event.max_price, event.is_sold_out) == (
        Decimal(149),
        Decimal(149),
        False,
    )

    sold_out = events["tzavta:18126"]  # unavailability_msg "הכרטיסים אזלו"
    assert sold_out.is_sold_out and sold_out.tickets[0].status is TierStatus.SOLD_OUT
    assert sold_out.extra["unavailability_msg"] == "הכרטיסים אזלו"

    no_tickets = events["tzavta:18241"]  # tickets_available false, four tiers, no category
    assert no_tickets.is_sold_out and len(no_tickets.tickets) == 4 and no_tickets.source_genres == []
    assert (no_tickets.min_price, no_tickets.max_price) == (Decimal(85), Decimal(100))


def test_ends_after_midnight_and_fallback_venue() -> None:
    show, performance = iter_performances(parse_shows_body(_body(), "tzavta"))[0]
    performance = {
        **performance,
        "show_time": "23:00",
        "end_time": "01:30",
        "event_place": "",
    }
    event = parse_event(show, performance, TZAVTA, SETTINGS, TZ)
    assert event is not None and event.end_at is not None
    assert event.end_at.isoformat() == "2027-01-01T01:30:00+02:00"
    assert event.venue_name == "צוותא"


def test_unknown_tenant_is_a_config_error() -> None:
    with pytest.raises(ParseError, match="no such Smarticket tenant"):
        parse_shows_body(
            (FIXTURES / "unknown_tenant.html").read_text(encoding="utf-8"),
            "nosuch.smarticket.co.il",
        )


def test_scrape_skips_past_and_isolates_bad_tenant() -> None:
    shows = json.loads(_body())
    future, past = (
        (date.today() + timedelta(days=30)).isoformat(),
        (date.today() - timedelta(days=2)).isoformat(),
    )
    for show in shows:
        for performance in show["events"]:
            performance["show_date"] = past if performance["id"] == 17950 else future
    bodies = {
        "https://tzavta.smarticket.co.il/api/shows": json.dumps(shows, ensure_ascii=False),
        "https://nosuch.smarticket.co.il/api/shows": (FIXTURES / "unknown_tenant.html").read_text(encoding="utf-8"),
    }
    scraper = SmarticketScraper(SETTINGS, HttpSettings(), TZ)

    async def fake_get_text(url: str, **_: object) -> str:
        return bodies[url]

    async def collect() -> list[str]:
        return [e.source_event_id async for e in scraper.scrape()]

    scraper.get_text = fake_get_text  # type: ignore[method-assign]
    assert sorted(asyncio.run(collect())) == [
        "tzavta:18126",
        "tzavta:18241",
        "tzavta:18307",
    ]
    assert len(scraper.failures) == 1 and "no such Smarticket tenant" in scraper.failures[0]


def test_calendar_fallback() -> None:
    """Petah Tikva's /api/shows is []: the calendar feed is read in windows instead."""
    calendar = (FIXTURES / "petah_tikva_calendar.json").read_text(encoding="utf-8")
    shows = calendar_shows(json.loads(calendar)["result"])
    ptk = SmarticketTenant(host="petah-tikva", venue_name="היכל התרבות פתח תקווה", city="פתח תקווה")
    events = [parse_event(show, p, ptk, SETTINGS, TZ) for show, p in iter_performances(shows)]

    first, sold_out = events
    assert first is not None and first.start_at is not None
    assert str(first.url) == "https://petah-tikva.smarticket.co.il/event/10398"
    assert first.title == "מצחיקונת" and first.venue_name == "היכל התרבות פתח תקווה"
    assert first.start_at.isoformat() == "2026-10-20T20:30:00+03:00"
    # Code-only and member-only price rows are dropped.
    assert [t.price for t in first.tickets] == [Decimal(249), Decimal(299)] and not first.is_sold_out
    assert sold_out is not None
    assert sold_out.is_sold_out  # website_left_tickets_count 0

    scraper = SmarticketScraper(SETTINGS.model_copy(update={"tenants": [ptk]}), HttpSettings(), TZ)
    calls: list[dict[str, str]] = []

    async def fake_get_json(url: str, *, params: dict[str, str], **_: object) -> object:
        assert url == "https://petah-tikva.smarticket.co.il/api/show_theater/get_events_calendar"
        calls.append(params)
        return json.loads(calendar)

    scraper.get_json = fake_get_json  # type: ignore[method-assign]
    shows = asyncio.run(scraper._calendar_shows("petah-tikva.smarticket.co.il"))
    assert len(calls) == 2 and calls[1]["start"] > calls[0]["end"]
    assert len(shows) == 2  # same rows in both windows are deduplicated


def test_keep_categories_and_skip_title_words() -> None:
    """Classes and rentals sit beside the shows: keep_categories keeps only the listed categories,
    skip_title_words drops a course or the online copy of a lecture by a word in its title."""
    shows = json.loads(_body())
    future = (date.today() + timedelta(days=30)).isoformat()
    for show in shows:
        for performance in show["events"]:
            performance["show_date"] = future
    scraper = SmarticketScraper(SETTINGS, HttpSettings(), TZ)

    async def fake_get_text(url: str, **_: object) -> str:
        return json.dumps(shows, ensure_ascii=False)

    scraper.get_text = fake_get_text  # type: ignore[method-assign]

    def ids(**update: object) -> set[str]:
        events = asyncio.run(scraper._scrape_tenant(TZAVTA.model_copy(update=update)))
        return {e.source_event_id for e in events}

    everything = ids()
    assert "tzavta:18241" in everything and "tzavta:17950" in everything
    assert "tzavta:18241" not in ids(keep_categories=["בידור"])  # no category: not kept
    assert "tzavta:17950" in ids(keep_categories=["בידור"])
    assert "tzavta:17950" not in ids(skip_title_words=["חנוך"])
