"""Coing (coing.co and its white labels): event cards of the listing XHR, child communities, an event's own
page, places, prices (a bare 0 is no price) and the /stores rows."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from partylinks.box_offices import box_offices
from partylinks.config import get_settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.coing import (
    CoingCommunity,
    CoingScraper,
    CoingSettings,
    Community,
    card_tiers,
    community_key,
    parse_card,
    parse_children,
    parse_community_page,
    parse_event_page,
    split_place,
    store_prefix,
    weekly_classes,
)

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "coing"
# Cards of the regular lists of Kehila-NorthEast, Gantik and Kehilatayim (29.11.2026), as the XHR served them.
CARDS: dict[str, str] = json.loads((FIXTURES / "cards.json").read_text(encoding="utf-8"))
NE = CoingCommunity(url="https://www.coing.co/Kehila-NorthEast", cid=1310, name="מרחב קהילתי צפון-מזרח", city="תל אביב-יפו")  # fmt: skip
GANTIK = CoingCommunity(url="https://community.ganeytikva.org.il/Gantik", cid=8978, name="אירועים ופעילויות בגני תקווה", city="גני תקווה")  # fmt: skip
KT = CoingCommunity(url="https://events.kehilatayim.org.il/Kehilatayim_events", cid=8690, name="קהילתיים", city="גבעתיים")  # fmt: skip
SHAFIR = CoingCommunity(url="https://www.coing.co/Shaffir_events", cid=9027, name='מתנ"ס שפיר', city="מועצה אזורית שפיר", regional=True)  # fmt: skip
SETTINGS = CoingSettings(tenants=[NE, GANTIK, KT, SHAFIR], cron="0 0 * * *")


def _card(key: str, tenant: CoingCommunity = NE) -> Any:
    return parse_card(CARDS[key], Community(url=tenant.url, tenant=tenant, title=tenant.name), SETTINGS, TZ)


def test_card_times_come_from_the_unix_stamps_not_the_utc_text() -> None:
    event = _card("ne_paid")
    assert event.source_event_id == "294077"
    assert str(event.url) == "https://www.coing.co/Kehila-NorthEast/294077"
    assert event.title == "אימונים פונקציונליים יום ראשון - 17:00"
    # The card's own text says "15:00 - 15:45" (UTC); the event is at 17:00 Israel time.
    assert event.start_at == datetime(2026, 11, 29, 17, 0, tzinfo=IL)
    assert event.end_at == datetime(2026, 11, 29, 17, 45, tzinfo=IL)
    assert event.time_known
    # A street address: the centre that lists it is the venue.
    assert (event.venue_name, event.address, event.city) == ("מרכז קהילתי קוסאר", "הגולן 34", "תל אביב-יפו")
    assert [(t.price, t.is_free) for t in event.tickets] == [(Decimal(25), False)]
    assert event.extra["purchase_url"] == str(event.url)
    assert event.organizer == "מרחב קהילתי צפון-מזרח"
    assert event.image_url and event.image_url.startswith("https://org-images.coing.co/")


def test_card_tags_and_badges_are_its_categories() -> None:
    event = _card("ne_kids")
    # "today" / "week" / "month" / "_regular" are the site's own filters; the badge names the audience.
    assert event.source_genres == ["ילדים", "ספורט ובריאות", "חדש בצהלה לילדות ולילדים"]
    assert event.tickets == []  # no price field: unknown, not free


def test_a_card_that_runs_for_months_is_an_ongoing_activity() -> None:
    assert _card("ne_playroom") is None  # the playroom, 06/01/2026 - 31/12/2026


def test_google_place_gives_the_pin_and_the_venue() -> None:
    event = _card("gantik_place", GANTIK)
    assert (event.latitude, event.longitude) == (32.0629348, 34.8711242)
    assert event.venue_name == "מרכז פלאים"
    assert event.address == "דרך האגמים, גני תקווה"
    assert event.city == "גני תקווה"
    assert event.is_sold_out  # "הפעילות מלאה"
    assert "הפעילות מלאה" not in event.source_genres
    oops = CARDS["gantik_place"].replace("הפעילות מלאה", "אופס! לא נשאר מקום")
    event = parse_card(oops, Community(url=GANTIK.url, tenant=GANTIK, title=GANTIK.name), SETTINGS, TZ)
    assert event is not None and event.is_sold_out and "אופס! לא נשאר מקום" not in event.source_genres


def test_sold_out_badge_and_two_prices() -> None:
    event = _card("kt_full", KT)
    assert event.is_sold_out
    assert sorted(t.price for t in event.tickets) == [Decimal(120), Decimal(145)]
    assert event.address == "גורדון 24, גבעתיים" and event.venue_name is None


def test_free_only_when_the_site_says_so() -> None:
    free = _card("kt_free", KT)
    assert [(t.price, t.is_free) for t in free.tickets] == [(Decimal(0), True)]  # "כניסה חופשית"
    assert free.venue_name == "מכון המים הגלריה העירונית"
    assert _card("ne_paid_text").tickets == []  # "אירוע בתשלום": paid, the amount unknown
    assert card_tiers("0", [], SETTINGS.free_tags) == []  # a bare 0 is no price
    assert card_tiers('0 ש"ח', [], SETTINGS.free_tags) == []
    assert [t.is_free for t in card_tiers("ללא עלות, בהרשמה מראש", [], SETTINGS.free_tags)] == [True]
    assert [t.is_free for t in card_tiers(None, ["חינם"], SETTINGS.free_tags)] == [True]  # the site's free tag
    assert [t.price for t in card_tiers("10-20", [], SETTINGS.free_tags)] == [Decimal(10), Decimal(20)]
    assert [t.price for t in card_tiers('190 ש"ח(תושב 165 ש"ח)', [], SETTINGS.free_tags)] == [Decimal(165), Decimal(190)]  # fmt: skip


def test_places_and_regional_council_towns() -> None:
    assert split_place("רחוב אבנר, 1", NE) == (None, "אבנר 1")
    assert split_place("מרכז קהילתי שדה בוקר", KT) == ("מרכז קהילתי שדה בוקר", None)
    assert split_place("הכרמל 20, גני תקווה, ישראל", GANTIK) == (None, "הכרמל 20, גני תקווה")
    youth = NE.model_copy(update={"venue": "הגג"})
    assert split_place(None, youth) == ("הגג", None)
    card = CARDS["ne_paid"].replace("רחוב הגולן, 34", "בית העם, זבדיאל")
    event = parse_card(card, Community(url=SHAFIR.url, tenant=SHAFIR, title=SHAFIR.name), SETTINGS, TZ)
    assert event is not None and event.city == "זבדיאל"  # a regional council: the locality its address names
    event = parse_card(CARDS["ne_paid"], Community(url=SHAFIR.url, tenant=SHAFIR, title=SHAFIR.name), SETTINGS, TZ)
    assert event is not None and event.city == "מועצה אזורית שפיר"  # none named: the council


def test_a_card_without_an_id_or_start_is_skipped() -> None:
    assert _card("ne_paid") is not None
    community = Community(url=NE.url, tenant=NE, title=NE.name)
    assert parse_card(CARDS["ne_paid"].replace('data-key="294077"', 'data-key=""'), community, SETTINGS, TZ) is None
    assert (
        parse_card(CARDS["ne_paid"].replace('data-date="1795964400"', 'data-date=""'), community, SETTINGS, TZ) is None
    )


def test_child_communities_and_the_community_page() -> None:
    item = (
        '<li data-key="56711"><article class="community-item"><a class="community-resource-link" '
        'href="https://www.coing.co/Kehila-NorthEast_Holidays"><div class="h3" id="resource_56711">'
        "חנוכה 2026 בצפון מזרח</div></a></article></li>"
    )
    assert parse_children([item]) == [("https://www.coing.co/Kehila-NorthEast_Holidays", "חנוכה 2026 בצפון מזרח")]
    page = (FIXTURES / "event_287530.html").read_text(encoding="utf-8")
    assert parse_community_page(page) == (8690, "קהילתיים - תרבות, פנאי וקהילה בגבעתיים")
    assert community_key("https://events.kehilatayim.org.il/Kehilatayim_events/287530") == "kehilatayim_events"


def test_event_page_of_a_linked_event() -> None:
    page = (FIXTURES / "event_287530.html").read_text(encoding="utf-8")
    url = "https://events.kehilatayim.org.il/Kehilatayim_events/287530"
    event = parse_event_page(page, url, Community(url=KT.url, tenant=KT, title=KT.name), SETTINGS, TZ)
    assert event is not None
    assert (event.source_event_id, event.title) == ("287530", "תמנונים לפגים")
    assert event.start_at == datetime(2026, 11, 11, 16, 30, tzinfo=IL)
    assert event.end_at == datetime(2026, 11, 11, 18, 30, tzinfo=IL)
    assert (event.venue_name, event.city) == ("מרכז קהילתי שדה בוקר", "גבעתיים")
    assert event.source_genres == ["פעילות קהילתית", "שדה בוקר", "מבוגרים"]
    assert [(t.price, t.is_free) for t in event.tickets] == [(Decimal(0), True)]  # "ללא עלות, בהרשמה מראש"
    assert event.description and "סריגת בובות" in event.description
    assert event.image_url and event.image_url.endswith(".png")


def test_linked_targets() -> None:
    scraper = CoingScraper(SETTINGS, get_settings().http, TZ)
    seen = {"294077"}
    assert not scraper._linked_target("https://www.coing.co/Kehila-NorthEast/294077", seen)  # read from a list
    assert scraper._linked_target("https://www.coing.co/TLV_Magid/123456", seen)
    assert scraper._linked_target("https://coing.co/u/c53092bb25", seen)  # a short link
    assert not scraper._linked_target("https://www.coing.co/Kehila-NorthEast", seen)  # a community, no event
    assert not scraper._linked_target("https://www.eventer.co.il/abc/123456", seen)


def test_a_short_link_and_an_ended_event_follow_coings_x_redirect() -> None:
    # To the XHR header Coing answers 302 with "x-redirect" and no Location (30.11.2026).
    page = (FIXTURES / "event_287530.html").read_text(encoding="utf-8")
    target = "https://events.kehilatayim.org.il/Kehilatayim_events/287530"
    moved = {
        "https://www.coing.co/u/232d907883": target,
        "https://www.coing.co/TLV_BetReka/288141": "https://www.coing.co/TLV_BetReka",
        # A short link to an ended event: two hops, the second to the community (1.12.2026).
        "https://www.coing.co/u/4e2b9dd736": "https://www.coing.co/TLV_TarbutToranit/294346",
        "https://www.coing.co/TLV_TarbutToranit/294346": "https://www.coing.co/TLV_TarbutToranit",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) in moved:
            return httpx.Response(302, headers={"x-redirect": moved[str(request.url)]})
        assert str(request.url) == target
        return httpx.Response(200, text=page)

    scraper = CoingScraper(SETTINGS, get_settings().http, TZ)
    scraper.http.request_delay_seconds = 0
    by_key = {"kehilatayim_events": Community(url=KT.url, tenant=KT, title=KT.name)}

    async def go() -> list:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            links = ["https://www.coing.co/u/232d907883", "https://www.coing.co/TLV_BetReka/288141",
                     "https://www.coing.co/u/4e2b9dd736"]  # fmt: skip
            return [await scraper._linked(u, by_key, set()) for u in links]

    short, ended, short_ended = asyncio.run(go())
    assert short is not None and short.source_event_id == "287530"
    assert ended is None  # the event is gone: its community's page
    assert short_ended is None  # both hops followed, no failure


def test_enrich_gives_site_genres() -> None:
    settings = get_settings()
    enricher = Enricher(settings.enrichment, settings.timezone)
    for key, tenant in (("ne_kids", NE), ("kt_full", KT), ("kt_free", KT), ("gantik_place", GANTIK)):
        enriched = enricher.enrich(_card(key, tenant))
        assert enriched is not None and enriched.genres, key


class _Session:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.rows = rows

    def execute(self, _: Any) -> _Session:
        return self

    def all(self) -> list[Any]:
        return self.rows


def test_every_community_is_a_store() -> None:
    rows: list[tuple[Any, ...]] = [
        ("coing", f"k{i}", f"https://events.kehilatayim.org.il/Kehilatayim_events/{i}", "גבעתיים", "קהילתיים")
        for i in range(12)
    ]
    rows += [("coing", "n1", "https://www.coing.co/Kehila-NorthEast/1", "תל אביב-יפו", "מרחב קהילתי צפון-מזרח")]
    offices = {o.url: o for o in box_offices(_Session(rows), {"coing": SETTINGS})}  # type: ignore[arg-type]
    assert offices["https://events.kehilatayim.org.il/Kehilatayim_events"].events == 12
    assert offices["https://www.coing.co/Kehila-NorthEast"].events == 1
    assert offices["https://www.coing.co/Shaffir_events"].events == 0  # configured: listed with no event yet
    assert "https://events.kehilatayim.org.il" not in offices  # the white label's host is no extra store


def test_hub_communities_and_their_store() -> None:
    # Bat Yam's communities sit in a hub: their event pages are /batya/<id>, the hub's.
    assert community_key("https://www.coing.co/batya/BatYam_Main") == "batyam_main"
    assert community_key("https://www.coing.co/batya/7712") == "batya"
    assert store_prefix("https://www.coing.co/batya/plusi_all") == "https://www.coing.co/batya/"
    assert store_prefix("https://www.coing.co/TLV_BetFrankfurt") == "https://www.coing.co/TLV_BetFrankfurt/"


def test_weekly_classes_are_left_out_but_a_show_run_stays() -> None:
    community = Community(url=NE.url, tenant=NE, title=NE.name)
    base = _card("ne_paid")
    week = 7 * 24 * 3600

    def copy(title: str, shift: int) -> Any:
        return base.model_copy(
            update={"title": title, "start_at": datetime.fromtimestamp(base.start_at.timestamp() + shift, IL)}
        )

    events = [copy("אגרוף תאילנדי", i * week) for i in range(5)]
    events += [copy("ערב קהל במצפה הכוכבים", i * week) for i in range(5)]  # a public evening: kept
    events += [copy("הצגה: הדרקון", i * 24 * 3600) for i in range(3)]
    assert weekly_classes(events, SETTINGS) == {"אגרוף תאילנדי"}
    studio = [copy("סטודיו המטאטא", i * 24 * 3600) for i in range(9)]  # every day: open hours
    assert weekly_classes(studio, SETTINGS) == {"סטודיו המטאטא"}
    assert community.key == "kehila-northeast"
