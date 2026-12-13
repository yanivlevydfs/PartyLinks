"""RealTiming (realtiming.co.il): the race calendar, each race page and its timetable.

Fixtures (13.12.2026, the CSRF token blanked): the calendar (12 coming races), Or Yehuda's
race (registration open: two priced tiers, a "פרטים מלאים" timetable page), Yoni's race in the Arava (gun time 07:00
= the site's placeholder; its timetable starts at 8:30), Kiryat Ata's race (gun 06:40, the gathering place on the
page) and Eyal's race in Ramat HaSharon (gun 07:00, no timetable: the date alone; a Waze ``ll=`` point).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.realtiming import (
    RealTimingSettings,
    decode_geohash,
    detail_link,
    first_start,
    list_slugs,
    parse_race,
    waze_point,
)

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "realtiming"
SITE = "https://www.realtiming.co.il"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text("utf-8")


def _settings() -> RealTimingSettings:
    block = Settings().sources["realtiming"]
    return RealTimingSettings.model_validate(block)


def test_calendar_lists_the_coming_races_nearest_first() -> None:
    slugs = list_slugs(_read("events.html"), SITE)
    assert len(slugs) == 12
    assert slugs[0] == "yoni-2027" and "ory-2027" in slugs and "מרוץ-אייל-ברמת-השרון-2027" in slugs
    assert not any("/" in s for s in slugs)  # no sub-pages (results, heats)


def test_open_race_reads_its_timetable_prices_and_gathering_place() -> None:
    s = _settings()
    page = _read("ory.html")
    assert detail_link(page, s) == f"{SITE}/events/ory-2027/page/details"
    url = f"{SITE}/events/ory-2027"
    event = parse_race(page, _read("ory_details.html"), url, "ory-2027", s, TZ)
    assert event is not None
    assert (event.source, event.source_event_id, event.title) == ("realtiming", "ory-2027", "מרוץ אור יהודה 2027")
    assert event.start_at == datetime(2027, 2, 12, 7, 0, tzinfo=IL) and event.time_known  # "7:00 זינוק מקצה 5 ק"מ"
    assert event.end_at is None  # no end on the site: the end rule applies
    assert (event.venue_name, event.address, event.city) == (
        "היכל הספורט אור יהודה",
        "שדרות אליהו סעדון 87",
        "אור יהודה",
    )
    assert event.min_price == Decimal("120.00") and all(not t.is_free for t in event.tickets)
    assert event.extra["purchase_url"] == f"{url}/heats"
    assert "מרוץ" in event.source_genres and "בקעת אונו" not in event.source_genres  # the region is no genre
    assert event.images and all(i.startswith(SITE) and "/images/brand/" not in i for i in event.images)
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and "running" in enriched.genres


def test_placeholder_gun_time_gives_way_to_the_timetable() -> None:
    s = _settings()
    event = parse_race(_read("yoni.html"), _read("yoni_details.html"), f"{SITE}/events/yoni-2027", "yoni-2027", s, TZ)
    assert event is not None
    assert event.start_at == datetime(2027, 1, 15, 8, 30, tzinfo=IL) and event.time_known  # gun says 07:00
    assert (event.city, event.latitude, event.longitude) == ("צופר", 30.5586234, 35.1801426)
    assert (event.min_price, event.max_price) == (Decimal("50.00"), Decimal("80.00"))


def test_set_gun_time_and_page_gathering_place() -> None:
    s = _settings()
    event = parse_race(_read("kiryat_ata.html"), None, f"{SITE}/events/kiryat-ata-2027", "kiryat-ata-2027", s, TZ)
    assert event is not None
    assert event.start_at == datetime(2027, 9, 17, 6, 40, tzinfo=IL) and event.time_known
    assert event.city == "קרית אתא" and event.address == "נתן שפריצר 10"
    assert event.min_price is None and event.tickets == []  # registration not open yet


def test_placeholder_gun_without_timetable_is_a_date_alone() -> None:
    s = _settings()
    slug = "מרוץ-אייל-ברמת-השרון-2027"
    event = parse_race(_read("eyal.html"), None, f"{SITE}/events/{slug}", slug, s, TZ)
    assert event is not None
    assert event.start_at is not None and event.start_at.date() == date(2027, 11, 13) and not event.time_known
    assert (event.city, event.latitude, event.longitude) == ("רמת השרון", 32.1335783, 34.8438849)


def test_waze_points_and_timetable_clock() -> None:
    lat, lon = decode_geohash("svbbsnecd")
    assert abs(lat - 32.46763) < 1e-4 and abs(lon - 34.98573) < 1e-4
    assert waze_point(
        '<a href="https://www.waze.com/ul?place=X&amp;ll=32.13365300%2C34.84360500&amp;navigate=yes">'
    ) == (
        32.133653,
        34.843605,
    )
    assert waze_point("<p>no map</p>", None) is None
    assert first_start("5:30-6:30 כינוס 7:20זינוק מקצה 10 7:00זינוק מקצה 5") is not None
    assert str(first_start("8:30- זינוק מקצה 10 9:00- זינוק מקצה 5")) == "08:30:00"
    assert first_start("כינוס בשעה 6:00") is None


def test_page_without_sports_event_is_skipped() -> None:
    assert parse_race("<html><body>מרוץ</body></html>", None, f"{SITE}/events/x", "x", _settings(), TZ) is None
