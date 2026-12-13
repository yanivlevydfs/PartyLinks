"""Eilat+ (eilat.city): the events sitemap, a day page and event pages, real pages (12.12.2026; the Maps embed key
blanked)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.eilatcity import (
    Card,
    EilatCitySettings,
    city_of,
    parse_day,
    parse_event,
    price_tiers,
    split_place,
    upcoming_days,
)

FIXTURES = Path(__file__).parent / "fixtures" / "eilatcity"
TZ = "Asia/Jerusalem"
CONFIG = Settings()
SETTINGS = EilatCitySettings.model_validate(CONFIG.sources["eilatcity"])


def _read(name: str) -> str:
    return (FIXTURES / f"{name}.html").read_text(encoding="utf-8")


def _card(event_id: str, labels: list[str], free: bool, place: str = "") -> Card:
    return Card(event_id, f"https://eilat.city/event/{event_id}", "", "", place, labels, free)


def test_sitemap_days_from_israels_today_nearest_first() -> None:
    sitemap = (
        "<urlset><url><loc>https://eilat.city/events</loc></url>"
        "<url><loc>https://eilat.city/events/2027-12-15</loc></url>"
        "<url><loc>https://eilat.city/events/2026-12-11</loc></url>"
        "<url><loc>https://eilat.city/events/2026-12-12</loc></url></urlset>"
    )
    assert upcoming_days(sitemap, date(2026, 12, 12)) == [date(2026, 12, 12), date(2027, 12, 15)]
    assert upcoming_days("<urlset></urlset>", date(2026, 12, 12)) == []


def test_day_page_cards_skip_the_shabbat_times() -> None:
    cards = parse_day(_read("day_2026-12-25"), SETTINGS)
    assert len(cards) == 15  # 16 cards, one "כניסת שבת - ויחי" (/שבתות-וחגים/כניסת-שבת/803)
    first = cards[0]
    assert first.event_id == "58031" and first.url == "https://eilat.city/event/58031"
    assert first.title == "מתעוררים עם הציפורים - סיור מודרך בפארק הצפרות" and first.hour == "07:00"
    assert first.labels == ["טיול"] and first.free  # "הרשמה מראש" and "FREE" are flags, not categories
    paid = next(c for c in cards if c.event_id == "57592")  # Timna Park's morning walk: no FREE label
    assert not paid.free and paid.labels == ["טיול"]


def test_event_page_start_place_point_picture_and_free_label() -> None:
    event = parse_event(_read("event_59681"), _card("59681", ["ספורט"], True), SETTINGS, TZ)
    assert event is not None
    assert event.title == "אימון TRX - אימוני נעים באילת"
    assert event.start_at is not None and event.start_at.isoformat() == "2026-12-20T05:45:00+02:00"
    assert event.end_at is None  # the site gives no end: enrichment's end rule
    assert (event.venue_name, event.address, event.city) == ("פארק כושר כיכר העוגן", "דרך הרים, שחמון", "אילת")
    assert (event.latitude, event.longitude) == (29.5545546, 34.9294746)
    assert event.images == ["https://eilat.city/images/events/eventItem/אימון-טי-אר-אקס.jpg"]
    assert event.extra["purchase_url"] == "https://eilat.city/event/59681"  # the "link" is a Facebook profile
    assert [(t.price, t.is_free) for t in event.tickets] == [(Decimal(0), True)]
    assert event.description is not None and "יש להגיע עם נעלי ספורט" in event.description
    enriched = Enricher(CONFIG.enrichment, TZ).enrich(event)
    assert enriched is not None and "sport" in enriched.genres
    assert enriched.end_at is not None and enriched.end_at.isoformat() == "2026-12-20T08:45:00+02:00"


def test_free_label_wins_over_an_extras_price_and_the_organizers_link_is_kept() -> None:
    event = parse_event(_read("event_57772"), _card("57772", ["פסטיבל"], True), SETTINGS, TZ)
    assert event is not None and event.title == "יין, גלים ומוזיקה באינדיגו - שבוע תרבות ויין"
    assert event.start_at is not None and event.start_at.isoformat() == "2026-12-12T12:00:00+02:00"
    # "כוס יין ... במחיר מיוחד של 20 ₪" is a glass of wine, not the entry.
    assert [(t.price, t.is_free) for t in event.tickets] == [(Decimal(0), True)]
    assert event.extra["purchase_url"] == "https://wine-in-eilat.co.il/wine-week-2026/"
    assert event.source_genres == ["festival"]


def test_a_point_sent_to_registrants_is_no_place() -> None:
    event = parse_event(_read("event_59924"), _card("59924", ["טיול"], False), SETTINGS, TZ)
    assert event is not None and event.title == "קהילה מטיילת: הר גרופית"
    assert event.venue_name is None and event.latitude is None and event.city == "אילת"
    assert event.extra["purchase_url"] == "https://www.eilot.org.il/events/2826/"
    assert event.tickets == []  # no price, no free word


def test_parent_page_of_a_programme_has_no_event() -> None:
    assert parse_event(_read("event_57749"), _card("57749", [], False), SETTINGS, TZ) is None
    assert parse_event("<html><body>changed</body></html>", _card("1", [], False), SETTINGS, TZ) is None


def test_end_hour_when_the_calendar_line_has_one() -> None:
    html = _read("event_59681").replace("20/12/2026, 05:45</li>", "20/12/2026, 05:45 - 07:00</li>")
    event = parse_event(html, _card("59681", ["ספורט"], True), SETTINGS, TZ)
    assert event is not None and event.end_at is not None and event.end_at.isoformat() == "2026-12-20T07:00:00+02:00"


def test_zero_is_no_price_and_free_only_when_said() -> None:
    assert price_tiers("מחיר: 0 ₪", free=False) == []
    assert [(t.price, t.is_free) for t in price_tiers("הכניסה חופשית.", free=False)] == [(Decimal(0), True)]
    assert [t.price for t in price_tiers("עלות השתתפות: 60 ₪ למשתתף", free=False)] == [Decimal(60)]


def test_place_split_and_city_outside_eilat() -> None:
    assert split_place("נקודת מפגש: גן בנימין | מרכז העיר", SETTINGS) == ("גן בנימין", None)
    assert split_place("קישור מדוייק ישלח לנרשמים", SETTINGS) == (None, None)
    assert city_of(29.55, 34.95, "", SETTINGS) == "אילת"
    assert city_of(None, None, "", SETTINGS) == "אילת"
    assert city_of(29.86, 35.04, "חניון - יטבתה", SETTINGS) == "יטבתה"
    assert city_of(29.79, 34.99, "פארק תמנע - אילת", SETTINGS) == "אילת"  # the site says Eilat
    assert city_of(29.79, 34.99, "פארק תמנע", SETTINGS) == "מועצה אזורית חבל אילות"
    assert city_of(30.1, 35.1, "הר גרופית", SETTINGS) == "מועצה אזורית חבל אילות"


def test_cancelled_card_is_skipped() -> None:
    html = _read("day_2026-12-25").replace(">טיול</span>", ">האירוע בוטל</span>", 1)
    assert "58031" not in {c.event_id for c in parse_day(html, SETTINGS)}


def test_timna_park_without_a_waze_point_gets_its_pin_and_council() -> None:
    html = _read("event_59681").replace("פארק כושר כיכר העוגן - דרך הרים | שחמון", "פארק תמנע - אילת")
    html = html.replace("waze.com/ul?ll=29.5545546%2C34.9294746", "waze.com/ul?q=none")
    event = parse_event(html, _card("59681", ["ספורט"], True), SETTINGS, TZ)
    assert event is not None and event.venue_name == "פארק תמנע"
    assert (event.latitude, event.longitude) == (29.7804083, 34.9801308)
    assert event.city == "מועצה אזורית חבל אילות"  # the park is in the Eilot council, though the card says Eilat


def test_timna_park_with_its_own_waze_point_keeps_the_point_and_the_council() -> None:
    # The card's own point is in Timna; with the city left as Eilat the enrichment dropped it (13.12.2026).
    html = _read("event_59681").replace("פארק כושר כיכר העוגן - דרך הרים | שחמון", "פארק תמנע - אילת")
    html = html.replace("waze.com/ul?ll=29.5545546%2C34.9294746", "waze.com/ul?ll=29.787887%2C34.9883095")
    event = parse_event(html, _card("59681", ["ספורט"], True), SETTINGS, TZ)
    assert event is not None and (event.latitude, event.longitude) == (29.787887, 34.9883095)
    assert event.city == "מועצה אזורית חבל אילות"
