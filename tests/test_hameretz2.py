"""HaMeretz2: the public programme API's rows to ScrapedEvent, tiers, free entry, cancelled rows."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from partylinks.config import get_settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.hameretz2 import Hameretz2Settings, parse_event, parse_tickets, parse_time

ROWS = json.loads((Path(__file__).parent / "fixtures/hameretz2/events.json").read_text("utf-8"))
S = Hameretz2Settings.model_validate(get_settings().sources["hameretz2"])
TZ = "Asia/Jerusalem"
BY_SLUG = {r["event_slug"]: r for r in ROWS}


def _event(slug: str):
    event = parse_event(BY_SLUG[slug], S, TZ)
    assert event is not None
    return event


def _genres(event) -> list[str]:
    settings = get_settings()
    return Enricher(settings.enrichment, settings.timezone)._detect_genres(event)


def test_live_show() -> None:
    e = _event("shlomilakau")
    assert e.source == "hameretz2" and e.source_event_id == "ev_0227_008" and e.title == "שלומי לקאו"
    assert e.url.unicode_string() == "https://hameretz2.org/e/shlomilakau/"
    assert e.extra["purchase_url"] == "https://hameretz2.org/e/shlomilakau/"
    assert e.start_at is not None and e.start_at.isoformat() == "2027-02-13T21:45:00+02:00"
    assert e.end_at is not None and e.end_at.isoformat() == "2027-02-13T23:30:00+02:00"
    assert (e.venue_name, e.address, e.city) == ("המרץ2", "שביל המרץ 2, תל אביב-יפו", "תל אביב-יפו")
    assert (e.latitude, e.longitude) == (32.0519218, 34.7728843)
    assert e.images == ["https://hameretz2.org/wp-content/uploads/2026/11/hm2-m-15570-r1.jpg"]
    assert "הופעה" in e.source_genres and "לייב (הופעות)" in e.source_genres
    assert [(t.name, t.price, t.pay_at_door) for t in e.tickets] == [
        ("ראשונים", Decimal(69), False),
        ("מוקדמת", Decimal(79), False),
        ("בדלת", Decimal(94), True),
    ]
    assert (e.min_price, e.max_price) == (Decimal(69), Decimal(94)) and not e.is_sold_out
    assert e.description and "הדלת נפתחת" in e.description
    assert "live_show" in _genres(e)


def test_page_slug_differs_from_code_slug() -> None:
    e = _event("boaolakolaoti12")
    assert e.url.unicode_string() == "https://hameretz2.org/e/bvvlkvlvti-dec/"
    assert "תיאטרון" in e.source_genres and "theatre" in _genres(e)


def test_closed_tier_and_night() -> None:
    e = _event("120")
    assert "מסיבה" in e.source_genres and "פסטיבל" in e.source_genres
    closed = [t for t in e.tickets if t.name == "כניסה"]
    assert closed and closed[0].is_sold_out and not e.is_sold_out
    assert e.end_at is not None and e.end_at.isoformat() == "2026-12-12T05:00:00+02:00"


def test_free_entry_flag_is_free() -> None:
    e = _event("sdnat")
    assert len(e.tickets) == 1 and e.tickets[0].is_free and e.min_price == Decimal(0)


def test_a_bare_zero_is_no_price() -> None:
    row = {**BY_SLUG["sdnat"], "free_entry": "", "ticket_types": [{"id": 1, "name": "כרטיס", "price": 0}]}
    tiers = parse_tickets(row, S)
    assert len(tiers) == 1 and tiers[0].price is None and not tiers[0].is_free
    assert parse_tickets({**row, "ticket_types": []}, S) == []


def test_kids_tag() -> None:
    e = _event("hachug")
    assert "ילדים" in e.source_genres and "kids" in _genres(e)


def test_cancelled_private_row_is_left_out() -> None:
    assert parse_event(BY_SLUG["aoftziasodka"], S, TZ) is None


def test_times() -> None:
    t = parse_time("2026-12-02T21:45", TZ)
    assert t is not None and t.isoformat() == "2026-12-02T21:45:00+02:00"
    assert parse_time("", TZ) is None and parse_time("soon", TZ) is None
