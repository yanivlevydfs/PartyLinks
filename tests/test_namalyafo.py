"""Jaffa Port: the REST posts' ACF days, time, halls, ticket links and called-off spans."""

from __future__ import annotations

import json
from datetime import date, time
from decimal import Decimal
from pathlib import Path

from partylinks.config import get_settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.namalyafo import NamalYafoSettings, acf_day, parse_row

FIX = Path(__file__).parent / "fixtures/namalyafo"
ROWS = {r["id"]: r for r in json.loads((FIX / "events.json").read_text("utf-8"))}
CATS = {t["id"]: t["name"] for t in json.loads((FIX / "event-categories.json").read_text("utf-8"))}
LOCS = {t["id"]: t["name"] for t in json.loads((FIX / "namal-location.json").read_text("utf-8"))}
S = NamalYafoSettings.model_validate(get_settings().sources["namalyafo"])
TZ = "Asia/Jerusalem"
TODAY = date(2026, 11, 30)
MEDIA = {4961: "https://www.namalyafo.co.il/wp-content/uploads/2026/11/hanuka.jpg"}


def _events(post_id: int):
    return parse_row(ROWS[post_id], CATS, LOCS, MEDIA, S, TZ, TODAY)


def _genres(event) -> list[str]:
    settings = get_settings()
    return Enricher(settings.enrichment, settings.timezone)._detect_genres(event)


def test_hanukkah_party_at_the_container_house() -> None:
    [e] = _events(4960)
    assert e.source == "namalyafo" and e.source_event_id == "4960-2026-12-12"
    assert e.title == "מדליקים את הנמל – מסיבת חנוכה בבית המכולות!"
    assert e.start_at is not None and e.start_at.isoformat() == "2026-12-12T11:00:00+02:00"
    assert e.end_at is not None and e.end_at.isoformat() == "2026-12-12T15:00:00+02:00"
    assert e.venue_name == "בית המכולות, נמל יפו" and e.city == "תל אביב-יפו"
    assert (e.latitude, e.longitude) == (32.053985, 34.750271)
    assert e.images == [MEDIA[4961]]
    assert e.tickets[0].is_free and e.min_price == Decimal(0)  # "הכניסה חופשית!"
    assert e.extra["purchase_url"] == "https://www.namalyafo.co.il/events/4960/"
    assert {"פסטיבלים", "ילדים"} <= set(e.source_genres)
    genres = _genres(e)
    assert "hanukkah" in genres and "kids" in genres


def test_jazz_night_in_the_hall_its_title_names() -> None:
    [e] = _events(4936)
    assert e.start_at is not None and e.start_at.isoformat() == "2026-12-09T20:00:00+02:00"  # acf.time
    assert e.venue_name == "אולם העוגן, נמל יפו" and (e.latitude, e.longitude) == (32.05123, 34.749317)
    assert e.extra["purchase_url"].startswith("https://www.goshow.co.il/show/22141/57565/")
    assert not any(t.is_free for t in e.tickets) and e.max_price == Decimal(65)
    genres = _genres(e)
    assert "jazz" in genres and "live_show" in genres


def test_concert_time_from_text() -> None:
    [e] = _events(4923)  # no acf.time: "בשעה 20:00", not the doors' "| 19:30"
    assert e.start_at is not None and e.start_at.time() == time(20, 0)
    assert e.venue_name == "נמל יפו"


def test_three_day_convention_per_weekday_hours() -> None:
    events = _events(4901)
    assert [(e.start_at.date(), e.start_at.time(), e.end_at.time()) for e in events if e.start_at and e.end_at] == [
        (date(2026, 12, 9), time(10), time(21, 30)),
        (date(2026, 12, 10), time(10), time(21, 30)),
        (date(2026, 12, 11), time(10), time(16)),  # Friday: "שישי 10:00-16:00"
    ]


def test_long_spans_and_past_posts_left_out() -> None:
    assert _events(4918) == []  # the jazz season's umbrella (2-30.12)
    assert _events(4862) == []  # Paskolim, 3.11-1.12 (GoShow sells its dates)
    assert _events(4785) == []  # an exhibition 16.10-30.11
    assert _events(2007) == []  # "הבארבי בנמל יפו", 2024-2029
    assert _events(1866) == []  # 2024


def test_acf_day() -> None:
    assert acf_day("20261212") == date(2026, 12, 12)
    assert acf_day("") is None and acf_day("2026-12-12") is None and acf_day("20261340") is None
