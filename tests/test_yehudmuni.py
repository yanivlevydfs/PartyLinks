"""Yehud-Monosson municipality (yehud-monosson.muni.il): real answers of its REST API, 13.12.2026 (11 posts of the
events listing with the run's ``_fields``; the ecat categories as served, with the server's unescaped nonce)."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent
from partylinks.scrapers.yehudmuni import (
    YehudMuniSettings,
    event_day,
    parse_categories,
    parse_event,
    parse_rows,
    place_of,
    price_tiers,
    purchase_link,
)

FIXTURES = Path(__file__).parent / "fixtures" / "yehudmuni"
TZ = "Asia/Jerusalem"
CONFIG = Settings()
SETTINGS = YehudMuniSettings.model_validate(CONFIG.sources["yehudmuni"])
CATEGORIES = parse_categories((FIXTURES / "ecat.json").read_text(encoding="utf-8"))
ROWS = {r["id"]: r for r in parse_rows((FIXTURES / "events_page.json").read_text(encoding="utf-8"))}


def _event(post_id: int, row: dict[str, Any] | None = None) -> ScrapedEvent | None:
    return parse_event(row or ROWS[post_id], CATEGORIES, SETTINGS, TZ)


def test_categories_parse_through_the_unescaped_nonce() -> None:
    assert 'nonce="' in (FIXTURES / "ecat.json").read_text(encoding="utf-8")  # json.loads alone fails on it
    assert CATEGORIES[117] == "מייקלאב" and CATEGORIES[7] == "הורים ותינוקות" and len(CATEGORIES) == 20
    assert parse_rows('[{"id": 1, "x": "<script nonce="abc">"}]') == [{"id": 1, "x": "<script>"}]
    assert parse_rows("{}") == [] and parse_categories("[]") == {}


def test_concert_at_the_culture_hall_with_its_paykal_link() -> None:
    event = _event(22767)
    assert event is not None and event.title == "ליין חורף- מירי מסיקה"
    assert event.start_at is not None and event.start_at.isoformat() == "2026-12-29T19:30:00+02:00"
    assert event.time_known
    assert event.end_at is None  # the site gives no end: enrichment's end rule
    assert (event.venue_name, event.city) == ("היכל התרבות יהוד", "יהוד")
    assert (event.latitude, event.longitude) == (32.03051, 34.8881499)
    assert event.extra["purchase_url"].startswith("https://yehud.paykal.co.il/product/")
    assert [(t.price, t.is_free) for t in event.tickets] == [(Decimal(49), False)]
    assert event.description is not None and "מחכה לכם ערב" in event.description
    assert "האירוע עשוי להיות מצולם" not in event.description  # the municipality's boilerplate is cut
    enriched = Enricher(CONFIG.enrichment, TZ).enrich(event)
    assert enriched is not None and enriched.genres
    assert enriched.end_at is not None and enriched.end_at.isoformat() == "2026-12-29T22:30:00+02:00"


def test_kids_show_price_picture_and_the_mail_filters_wrapped_link() -> None:
    event = _event(23574)
    assert event is not None and event.title == "קרקס הבועות של יו-יו"
    assert event.source_event_id == "23574" and event.source_genres == ["משפחה"]
    assert event.venue_name == 'מתנ"ס יהוד-מונוסון' and event.latitude == 32.0405624
    assert event.extra["purchase_url"] == "https://tr.ee/TFuev9"  # protect.checkpoint.com/...___<url>___ unwrapped
    assert event.images and event.images[0].startswith("https://yehud-monosson.muni.il/wp-content/uploads/")
    assert event.min_price == Decimal(40) == event.max_price


def test_a_gift_coupon_is_not_free_and_makelab_keeps_its_venue() -> None:
    event = _event(23170)  # "קופון לשעת הדפסה חינם": a gift, no price written
    assert event is not None and event.tickets == [] and event.min_price is None
    assert (event.venue_name, event.latitude, event.longitude) == ("MakeLab", 32.0272196, 34.8950077)
    assert event.extra["purchase_url"] == "https://link.makelab.org.il/TinkerCad-kids"


def test_makelabs_logo_is_no_artwork() -> None:
    event = _event(23617)
    assert event is not None and event.title == "המייקלאב פתוח לקהל" and event.images == []


def test_courses_volunteers_only_and_school_events_are_skipped() -> None:
    assert _event(23323) is None  # "עלות הקורס: 500 ₪" (five meetings)
    assert _event(23564) is None  # "מיועדת למתנדבי יהוד-מונוסון בלבד"
    assert _event(23205) is None  # "חינוך": a schools' Bible quiz
    weekly = _event(22778)  # a weekly parent-and-baby group: skipped by the run's skip_title_words
    assert weekly is not None and "גן עם הורה" in weekly.title and "גן עם הורה" in SETTINGS.skip_title_words


def test_a_trip_takes_its_destinations_town_and_a_library_show_its_street() -> None:
    trip = _event(22730)
    assert trip is not None and (trip.venue_name, trip.city) == ("אירוח כפרי קיבוץ כרמים", "כרמים")
    show = _event(23319)
    assert show is not None and show.venue_name == "הספרייה העירונית יהוד"
    assert show.address == "יוסף טלבי, יהוד-מונוסון" and show.latitude is None  # geocoded from the street


def test_past_post_day_and_online_meeting() -> None:
    assert event_day(ROWS[23296]) == date(2026, 12, 2)  # the run keeps days from Israel's today on
    row = dict(ROWS[23574], acf=dict(ROWS[23574]["acf"], location="\tזום", event_hours=""))
    event = _event(0, row)
    assert event is not None and event.venue_name is None and event.latitude is None and not event.time_known
    assert "online" in event.source_genres and event.city == "יהוד"
    assert place_of("", SETTINGS) is None
    other = place_of("גינת הכלבים בפארק תל יהוד", SETTINGS)
    assert other is not None and other.address == "גינת הכלבים בפארק תל יהוד" and other.latitude is None


def test_a_bare_zero_is_no_price_free_only_in_the_sites_words() -> None:
    assert price_tiers("עלות: 0", SETTINGS) == []
    assert price_tiers("משתתפי הסדנה יקבלו קופון לשעת הדפסה חינם", SETTINGS) == []
    free = price_tiers("ללא עלות, בהרשמה מראש בקישור!", SETTINGS)
    assert [(t.price, t.is_free) for t in free] == [(Decimal(0), True)]
    assert purchase_link('<a href="https://www.facebook.com/x">f</a>', SETTINGS) is None


def test_changed_schema_missing_fields() -> None:
    assert _event(0, {"id": 5, "title": {"rendered": "x"}, "acf": False}) is None  # no date
    assert _event(0, {"id": 5, "title": "", "acf": {"event_date": "20271301"}}) is None  # a broken date
    row = {"id": "7", "title": {"rendered": "ערב"}, "acf": {"event_date": "20270101", "event_hours": "20:00:00"}}
    event = _event(0, row)
    assert event is not None and event.source_event_id == "7" and event.venue_name is None
    assert json.dumps(event.source_genres) == "[]"
