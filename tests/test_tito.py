"""Tito: accounts and events from links, the account list, the event page, releases and the checkout ICS."""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from partylinks.config import get_settings
from partylinks.enrichment import Enricher
from partylinks.parsing import zone
from partylinks.scrapers.tito import TitoSettings, account_paths, build_events, discover, parse_page, split_link

FIXTURES = Path(__file__).parent / "fixtures" / "tito"
CFG = TitoSettings(cron="0 0 * * *", accounts=["hamakor"])
TZ = "Asia/Jerusalem"

CORE_ICS = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VTIMEZONE\r\nTZID:Asia/Jerusalem\r\nEND:VTIMEZONE\r\n"
    "BEGIN:VEVENT\r\nUID:fv1DLw\r\nDTSTART;TZID=Asia/Jerusalem:20261020T080000\r\n"
    "DTEND;TZID=Asia/Jerusalem:20261021T220000\r\nLOCATION:Tel Aviv\\, Israel\r\nSUMMARY:Core C++ 2026\r\n"
    "END:VEVENT\r\nEND:VCALENDAR\r\n"
)
CORE_PAGE = (
    '<html><head><meta property="og:image" content="https://do3z7e6uuakno.cloudfront.net/og.png"></head><body>'
    '<h1 class="event-title">Core C++ 2026</h1>'
    '<div class="tito-event-homepage--basic-info tito-event-homepage--basic-info-location">'
    '<a href="https://maps.google.com/maps?q=32.0706321947%2C34.7834819043+%28Tel+Aviv+Cinematheque%2C+HaArba'
    '%27a+St+5%2C+Tel+Aviv-Yafo%2C+Israel%29">Tel Aviv, Israel</a></div>'
    '<div class="tito-description markdown"><p>The C++ conference</p></div></body></html>'
)


def _release(title: str, price: str, **extra: Any) -> dict[str, Any]:
    return {"id": 1, "title": title, "price": price, "price_html": f"₪{price}", "state": "on_sale", **extra}


def _core(releases: list[dict[str, Any]]) -> dict[str, Any]:
    return {"test_mode": False, "event": {"title": "Core C++ 2026", "currency": "ILS", "releases": releases}}


def test_links() -> None:
    texts = [
        "Tickets: https://ti.to/reversim-summit/2026/#schedule and https://ti.to/home",
        "https://checkout.tito.io/Hamakor/core-cpp-2026.json, https://ti.to/hamakor/core-cpp-2026/with/abc",
        "https://ti.to/developers#tito-widget https://ti.to/pycon-israel",
    ]
    assert split_link("https://ti.to/hamakor/core-cpp-2026/with/x", CFG) == ("hamakor", "core-cpp-2026")
    assert split_link("https://ti.to/features/dashboard", CFG) == (None, None)
    accounts, paths = discover(texts, CFG)
    assert accounts == ["hamakor", "reversim-summit", "pycon-israel"]
    assert paths == ["reversim-summit/2026", "Hamakor/core-cpp-2026"]


def test_account_list() -> None:
    data = {
        "events": {
            "past": [{"url": "https://ti.to/hamakor/pycon2025"}],
            "unscheduled": [{"url": "https://ti.to/hamakor/hackeriot-2023"}],
            "upcoming": [{"url": "https://ti.to/hamakor/core-cpp-2027"}],
        }
    }
    assert account_paths(data, CFG) == ["hamakor/core-cpp-2027", "hamakor/hackeriot-2023"]
    assert account_paths({"status": 404}, CFG) == []


def test_reversim_one_event_per_schedule_day() -> None:
    page = parse_page((FIXTURES / "reversim-2026.html").read_text(encoding="utf-8"))
    data = json.loads((FIXTURES / "reversim-2026.json").read_text(encoding="utf-8"))
    ics = (FIXTURES / "reversim-2026.ics").read_text(encoding="utf-8")
    events = build_events("reversim-summit/2026", page, data, ics, CFG, TZ)
    assert [e.source_event_id for e in events] == ["reversim-summit/2026/2026-11-30", "reversim-summit/2026/2026-12-01"]
    day1, day2 = events
    assert day1.title == "Reversim Summit 2026"
    assert day1.start_at == datetime(2026, 11, 30, 9, 0, tzinfo=zone(TZ))
    assert day1.end_at == datetime(2026, 11, 30, 17, 0, tzinfo=zone(TZ))
    assert day2.start_at == datetime(2026, 12, 1, 9, 0, tzinfo=zone(TZ))
    assert day1.time_known
    assert day1.venue_name == "Expo Tel Aviv"
    assert day1.address == "Expo Tel Aviv, Hall 10, Rokach Blvd 101, Tel Aviv-Yafo, Israel"
    assert day1.city == "Tel Aviv-Yafo"
    assert (day1.latitude, day1.longitude) == (32.1064109, 34.8100852)
    assert day1.country is None
    # Each day sells its own release; both are on the waiting list.
    assert [(t.name, t.price) for t in day1.tickets] == [("Day 1", Decimal("410.00"))]
    assert [t.name for t in day2.tickets] == ["Day 2"]
    assert day1.min_price == Decimal("410.00") and day1.currency == "ILS"
    assert day1.is_sold_out
    assert day1.images[0].endswith("/690061d6119371fcf3d1a70930a42e34.png")  # the banner first
    assert all("/logo/" not in i for i in day1.images)
    assert str(day1.url) == "https://ti.to/reversim-summit/2026"
    assert day1.extra["purchase_url"] == "https://ti.to/reversim-summit/2026"


def test_reversim_genre() -> None:
    page = parse_page((FIXTURES / "reversim-2026.html").read_text(encoding="utf-8"))
    data = json.loads((FIXTURES / "reversim-2026.json").read_text(encoding="utf-8"))
    ics = (FIXTURES / "reversim-2026.ics").read_text(encoding="utf-8")
    event = build_events("reversim-summit/2026", page, data, ics, CFG, TZ)[0]
    settings = get_settings()
    enriched = Enricher(settings.enrichment, settings.timezone).enrich(event)
    assert enriched is not None
    assert "conference" in enriched.genres


def test_no_schedule_is_one_span_and_place_from_map_link() -> None:
    events = build_events("hamakor/core-cpp-2026", parse_page(CORE_PAGE), _core([]), CORE_ICS, CFG, TZ)
    assert len(events) == 1
    event = events[0]
    assert event.source_event_id == "hamakor/core-cpp-2026"
    assert event.start_at == datetime(2026, 10, 20, 8, 0, tzinfo=zone(TZ))
    assert event.end_at == datetime(2026, 10, 21, 22, 0, tzinfo=zone(TZ))
    assert event.venue_name == "Tel Aviv Cinematheque"
    assert event.city == "Tel Aviv-Yafo"
    assert event.latitude == 32.0706321947
    assert event.images == ["https://do3z7e6uuakno.cloudfront.net/og.png"]
    assert event.min_price is None and not event.is_sold_out


def test_zero_is_free_only_when_tito_says_so() -> None:
    releases = [
        _release("Student", "0.0"),
        _release("Community", "0.0", pricing_type="free", price_html="Free"),
        _release("Early bird", "300.0", state="expired"),
        _release("Regular", "750.0"),
    ]
    event = build_events("hamakor/core-cpp-2026", parse_page(CORE_PAGE), _core(releases), CORE_ICS, CFG, TZ)[0]
    tiers = {t.name: t for t in event.tickets}
    assert set(tiers) == {"Student", "Community", "Regular"}  # an ended release is no tier
    assert tiers["Student"].price is None and not tiers["Student"].is_free
    assert tiers["Community"].price == 0 and tiers["Community"].is_free
    assert event.min_price == Decimal(0) and event.max_price == Decimal("750.00")


def test_online_and_abroad_left_out() -> None:
    online_page = '<html><body><h1 class="event-title">Workshops</h1><div class="tito-event-homepage--basic-info-location"><a href="#">Online</a></div></body></html>'
    online_ics = CORE_ICS.replace("LOCATION:Tel Aviv\\, Israel", "LOCATION:Online")
    assert build_events("hamakor/ws", parse_page(online_page), _core([]), online_ics, CFG, TZ) == []
    abroad_ics = CORE_ICS.replace("Asia/Jerusalem", "Europe/Berlin").replace("Tel Aviv\\, Israel", "Berlin\\, Germany")
    abroad_page = CORE_PAGE.replace("Tel+Aviv-Yafo%2C+Israel", "Berlin%2C+Germany").replace(
        "Tel Aviv, Israel", "Berlin"
    )
    abroad = {"event": {"title": "X", "currency": "EUR", "releases": []}}
    assert build_events("meetingcpp/2026", parse_page(abroad_page), abroad, abroad_ics, CFG, TZ) == []


def test_test_mode_left_out() -> None:
    data = {**_core([]), "test_mode": True}
    assert build_events("hamakor/core-cpp-2026", parse_page(CORE_PAGE), data, CORE_ICS, CFG, TZ) == []
