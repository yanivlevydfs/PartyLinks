"""Ben-Gurion University (bgu.ac.il): the events API's answers and an event page, real responses (12.12.2026; the
share widgets dropped, the analytics and Maps keys blanked)."""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.parsing import ParseError, zone
from partylinks.scrapers.bgu import BguSettings, add_page, parse_row, wall_clock

FIXTURES = Path(__file__).parent / "fixtures" / "bgu"
TZ = "Asia/Jerusalem"
IL = zone(TZ)
CONFIG = Settings()
SETTINGS = BguSettings.model_validate(CONFIG.sources["bgu"])


def _api(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _types(data: dict[str, Any]) -> dict[str, str]:
    return {str(t["id"]): t["name"] for t in data["eventsTypes"]}


def _row(data: dict[str, Any], path: str) -> dict[str, Any]:
    return next(r for r in data["eventsList"] if r["url"] == path)


def test_the_z_is_israels_wall_clock() -> None:
    # The page's own calendar button: event-start-date="12.16.2026 18:00" for "2026-12-16T18:00:00Z".
    assert wall_clock("2026-12-16T18:00:00Z", IL) == datetime(2026, 12, 16, 18, 0, tzinfo=IL)
    assert wall_clock(None, IL) is None


def test_lecture_row_start_end_place_free_and_registration_link() -> None:
    data = _api("events_he_p1.json")
    row = _row(data, "/events/science-on-tap-16-12-26/")
    event = parse_row(str(row["nodeId"]), row, _types(data), SETTINGS, IL)
    assert event is not None
    assert event.title == "מדע על הבר – מכונות מולקולריות עתיקות והדרך אל התא האנושי"
    assert event.start_at == datetime(2026, 12, 16, 18, 0, tzinfo=IL)
    assert event.end_at == datetime(2026, 12, 16, 19, 30, tzinfo=IL)
    assert event.venue_name == "פאב LUGER" and event.city == "באר שבע"
    assert str(event.url) == "https://www.bgu.ac.il/events/science-on-tap-16-12-26/"
    assert event.source_genres == ["הרצאה"]
    assert event.extra["purchase_url"] == "http://lu.ma/science-on-tap"
    assert [(t.price, t.is_free) for t in event.tickets] == [(Decimal(0), True)]
    assert str(event.images[0]).startswith("https://www.bgu.ac.il/media/")
    enriched = Enricher(CONFIG.enrichment, TZ).enrich(event)
    assert enriched is not None and "lectures" in enriched.genres


def test_campus_hall_gets_its_point_and_a_multi_day_end() -> None:
    data = _api("events_he_p1.json")
    hall = _row(data, "/events/climate-conference-2027/")
    event = parse_row(str(hall["nodeId"]), hall, _types(data), SETTINGS, IL)
    assert event is not None and event.venue_name == "אולם זוננפלד"
    assert (event.latitude, event.longitude) == (31.2624724, 34.8004598)
    hackathon = _row(data, "/events/climate-challenge-2026-7/")
    event = parse_row(str(hackathon["nodeId"]), hackathon, _types(data), SETTINGS, IL)
    assert event is not None
    assert event.end_at == datetime(2026, 12, 28, 17, 0, tzinfo=IL)


def test_a_row_with_no_campus_takes_the_town_its_place_names() -> None:
    data = _api("events_he_p1.json")
    row = _row(data, "/events/trumpeldor/")
    assert row["campusesList"] == []
    event = parse_row(str(row["nodeId"]), row, _types(data), SETTINGS, IL)
    assert event is not None and event.city == "באר שבע"


def test_open_days_registration_and_online_rows_are_no_events() -> None:
    data = _api("events_he_p1.json")
    types = _types(data)
    for path in ("/events/registrastion2027/", "/events/online-open-day-ba/"):
        row = _row(data, path)
        assert parse_row(str(row["nodeId"]), row, types, SETTINGS, IL) is None
    page2 = _api("events_he_p2.json")
    kept = [r for r in page2["eventsList"] if parse_row(str(r["nodeId"]), r, _types(page2), SETTINGS, IL)]
    assert [r["url"] for r in kept] == ["/events/cybertech/"]


def test_zero_is_no_price_free_only_by_the_sites_flag() -> None:
    data = _api("events_he_p1.json")
    row = dict(_row(data, "/events/campus-comedy/"))
    assert row["freeEvent"] is False
    event = parse_row(str(row["nodeId"]), row, _types(data), SETTINGS, IL)
    assert event is not None and event.tickets == [] and event.min_price is None


def test_english_only_event() -> None:
    data = _api("events_en.json")
    row = data["eventsList"][0]
    event = parse_row(str(row["nodeId"]), row, _types(data), SETTINGS, IL)
    assert event is not None and event.title == "Turning the Image Around"
    assert event.latitude == 31.2627918  # "BGU, The W.A. Minkoff Senate Hall, Building 71"


def test_end_not_after_start_is_dropped_and_midnight_is_no_hour() -> None:
    data = _api("events_he_p1.json")
    row = dict(_row(data, "/events/societychange/"), endDate="2026-12-23T11:00:00Z")
    event = parse_row(str(row["nodeId"]), row, _types(data), SETTINGS, IL)
    assert event is not None and event.end_at is None
    row = dict(row, startDate="2026-12-23T00:00:00Z", endDate="2026-12-23T23:59:00Z")
    event = parse_row(str(row["nodeId"]), row, _types(data), SETTINGS, IL)
    assert event is not None and not event.time_known and event.end_at is None


def test_changed_schema_row_fails_alone() -> None:
    data = _api("events_he_p1.json")
    row = dict(_row(data, "/events/societychange/"), startDate=None, nodeId=188000)
    with pytest.raises(ParseError):
        parse_row("188000", row, _types(data), SETTINGS, IL)
    assert parse_row("1", {"eventTypes": ["7888"]}, {}, SETTINGS, IL) is None


def test_event_page_gives_the_whole_text() -> None:
    data = _api("events_he_p1.json")
    row = _row(data, "/events/science-on-tap-16-12-26/")
    event = parse_row(str(row["nodeId"]), row, _types(data), SETTINGS, IL)
    assert event is not None
    page = (FIXTURES / "event_science-on-tap-16-12-26.html").read_text(encoding="utf-8")
    add_page(event, page, SETTINGS)
    assert event.description is not None
    assert "פרופ' נטלי אליה" in event.description and "הוספה ליומן" not in event.description
