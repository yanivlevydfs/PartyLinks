"""Ramat Hanadiv (ramat-hanadiv.org.il): the activities listing, a category page and product pages, trimmed real
pages (12.12.2026)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.ramathanadiv import (
    RamatHanadivSettings,
    category_name,
    declared,
    event_links,
    parse_event,
    parse_page,
    resolve_days,
)

FIXTURES = Path(__file__).parent / "fixtures" / "ramathanadiv"
TZ = "Asia/Jerusalem"
TODAY = date(2026, 12, 12)
SITE = "https://www.ramat-hanadiv.org.il/event/"
SETTINGS = RamatHanadivSettings(
    cron="33 8,20 * * *",
    venue_name="רמת הנדיב",
    address="רמת הנדיב, זכרון יעקב",
    city="זכרון יעקב",
    latitude=32.5544052,
    longitude=34.946476,
    labels={"אדם, טבע, רוח -הרצאות, סרטים וקורסים": ["טבע"], "מתאים למשפחות": ["משפחות"], "בשבת הקרובה": []},
)


def _read(name: str) -> str:
    return (FIXTURES / f"{name}.html").read_text(encoding="utf-8")


def _events(name: str, slug: str, categories: list[str] | None = None, today: date = TODAY):
    return parse_event(_read(name), SITE + slug + "/", categories or [], SETTINGS, TZ, today)


def test_listing_and_category_pages_give_the_product_pages() -> None:
    links = event_links(_read("listing"))
    assert len(links) == 25 and SITE + "forest-shower/" in links and SITE + "hanukka2026/" in links
    category = _read("category")
    assert category_name(category, SETTINGS.title_suffix) == "אדם, טבע, רוח -הרצאות, סרטים וקורסים"
    assert SITE + "cultural-ways/" in event_links(category)


def test_two_sessions_on_a_dated_saturday_with_their_ends_and_prices_from_the_text() -> None:
    first, second = _events("hanukka2026", "hanukka2026", ["מתאים למשפחות", "חנוכה"])
    # Field "12.12, שבת" / "09:30; 12:00"; the text: "12.12.26", "סבב ראשון 09:30 –11:15 | סבב שני 12:00–13:45".
    assert first.start_at is not None and first.start_at.isoformat() == "2026-12-12T09:30:00+02:00"
    assert first.end_at is not None and first.end_at.isoformat() == "2026-12-12T11:15:00+02:00"
    assert second.end_at is not None and second.end_at.isoformat() == "2026-12-12T13:45:00+02:00"
    assert first.source_event_id == "81240-202612120930" and second.source_event_id == "81240-202612121200"
    # "65 ₪ לילד | 55 ₪ להורה" in the text, not the header's 60.
    assert [t.price for t in first.tickets] == [Decimal(55), Decimal(65)] and first.min_price == Decimal(55)
    assert first.extra["purchase_url"] == SITE + "hanukka2026/"
    assert first.images and first.images[0].endswith("RH26_HANUKKAH_V42-scaled.jpg")
    assert first.venue_name == "רמת הנדיב" and first.city == "זכרון יעקב" and first.latitude == 32.5544052
    assert "מדיניות ביטול" not in (first.description or "") and "סבב ראשון" in (first.description or "")
    enriched = Enricher(Settings().enrichment, TZ).enrich(first)
    assert enriched is not None and {"hanukkah", "kids"} <= set(enriched.genres)


def test_a_season_over_two_years_with_each_dates_hour_from_the_text() -> None:
    events = _events("cultural-ways", "cultural-ways")
    starts = [e.start_at.isoformat() for e in events if e.start_at]
    # "24.09, 23.10, 16.11, 18.12, 19.02, 15.03, 14.05" / "שעות משתנות"; "24.9 | 17:45", "15.3 | 18:30" in the text.
    assert starts[0] == "2026-09-24T17:45:00+03:00" and starts[3] == "2026-12-18T09:30:00+02:00"
    assert starts[4] == "2027-02-19T09:30:00+02:00" and starts[5] == "2027-03-15T18:30:00+02:00"
    assert starts[-1] == "2027-05-14T09:30:00+03:00"
    # "משך: כשעה וחצי"; the series pass (525 ₪) is no ticket.
    first = events[0]
    assert first.end_at is not None and first.start_at is not None and (first.end_at - first.start_at).seconds == 5400
    assert [t.price for t in first.tickets] == [Decimal(85)]


def test_a_date_without_its_hour_in_the_text_is_kept_as_a_day() -> None:
    events = _events("sciencewalks", "sciencewalks")
    assert len(events) == 7 and all(e.time_known for e in events)
    assert events[1].start_at is not None and events[1].start_at.isoformat() == "2026-12-25T10:00:00+02:00"


def test_range_in_the_time_field_and_categories_mapped() -> None:
    first, second = _events("forest-shower", "forest-shower", ["אדם, טבע, רוח -הרצאות, סרטים וקורסים", "בשבת הקרובה"])
    assert first.start_at is not None and first.start_at.isoformat() == "2026-12-18T09:00:00+02:00"
    assert first.end_at is not None and first.end_at.isoformat() == "2026-12-18T12:00:00+02:00"
    assert second.start_at is not None and second.start_at.date() == date(2027, 1, 29)
    # Its breadcrumb "חוגי WELLNESS" as it is; "טבע", not "סרטים" (cinema); the campaign page gives no word.
    assert first.source_genres == ["חוגי wellness", "טבע"]


def test_stated_length_gives_the_end() -> None:
    (event,) = _events("winterpreparations", "winterpreparations")
    assert event.start_at is not None and event.end_at is not None
    assert (event.start_at.hour, event.end_at.hour, event.end_at.minute) == (9, 11, 30)  # "משך הפעילות: כשעתיים"


def test_arabic_page_price_and_no_end_when_none_is_stated() -> None:
    (event,) = _events("skygazinga", "skygazinga")
    assert event.start_at is not None and event.start_at.isoformat() == "2026-12-18T14:00:00+02:00"
    assert event.end_at is None  # "من ساعة ونصف إلى ساعتين تقريبًا": no one length; enrichment's end rule
    assert [t.price for t in event.tickets] == [Decimal(55)]  # "تكلفة المشاركة 55: شيكل"; not the extra kite's 35


def test_weekly_class_ended_page_and_class_category_are_no_events() -> None:
    assert _events("yoganature", "yoganature") == []  # date field "חמישי"
    assert _events("ended", "ended") == []  # "הפעילות הסתיימה"
    assert _events("forest-shower", "forest-shower", ["חוגים לילדים"]) == []


def test_yearless_dates_follow_the_pages_last_change() -> None:
    modified = date(2026, 12, 1)
    assert resolve_days("18.12, 29.01", "", modified, 60) == [date(2026, 12, 18), date(2027, 1, 29)]
    # A season edited after its first dates still starts in its own year.
    assert resolve_days("24.09, 23.10, 14.05", "", date(2026, 12, 20), 60)[0] == date(2026, 9, 24)
    # A full date in the text wins; a weekday must match the day (12.12.2026 is a Saturday).
    assert resolve_days("12.12, שבת", "ביום שבת 12.12.26", modified, 60) == [date(2026, 12, 12)]
    assert resolve_days("13.12, שבת", "", modified, 60) == []


def test_zero_price_is_no_price_and_free_only_by_the_free_category() -> None:
    page = parse_page(_read("winterpreparations"), ["ללא עלות"], SETTINGS)
    assert page is not None and declared(page.categories, SETTINGS) == ["משפחות"]
    (event,) = _events("winterpreparations", "winterpreparations", ["ללא עלות"])
    assert event.tickets[0].is_free and event.tickets[0].price == Decimal(0)
    # A bare 0 (header and text) is no price, not free.
    html = _read("winterpreparations").replace(">60.00<", ">0.00<").replace("60 ₪ למשתתף", "0 ₪ למשתתף")
    (unpriced,) = parse_event(html, SITE + "winterpreparations/", [], SETTINGS, TZ, TODAY)
    assert unpriced.tickets == [] and unpriced.min_price is None
