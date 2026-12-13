"""The Jerusalem Botanical Garden (botanic.co.il): Store API rows, product pages and event posts, real pages saved
13.12.2026 (script / style bodies blanked)."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import yaml

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.botanic import (
    BotanicSettings,
    Card,
    card_days,
    clean_title,
    event_cards,
    parse_product,
    post_events,
    product_events,
    product_fields,
    words,
)

FIXTURES = Path(__file__).parent / "fixtures" / "botanic"
TZ = "Asia/Jerusalem"
TODAY = date(2026, 12, 13)
_BLOCK = yaml.safe_load((Path(__file__).parents[1] / "config" / "settings.yaml").read_text(encoding="utf-8"))
SETTINGS = BotanicSettings(**_BLOCK["sources"]["botanic"])


def _read(name: str) -> str:
    return (FIXTURES / f"{name}.html").read_text(encoding="utf-8")


def _rows() -> dict[int, dict]:
    return {row["id"]: row for row in json.loads((FIXTURES / "store.json").read_text(encoding="utf-8"))}


def _product(pid: int):
    product = parse_product(_rows()[pid], SETTINGS, TODAY)
    assert product is not None
    return product


def test_names_lose_their_date_and_blank() -> None:
    assert clean_title("סדנת 生け花 איקבנה29.01.27⠀") == "סדנת 生け花 איקבנה"
    assert clean_title("יום יפן בגן 03.11.26⠀文化の日 BUNKA NO HI") == "יום יפן בגן 文化の日 BUNKA NO HI"


def test_instalments_courses_trainings_and_past_products_are_left_out() -> None:
    rows = _rows()
    assert parse_product(rows[17564], SETTINGS, TODAY) is None  # "תשלום | קורס שזירת פרחים"
    assert parse_product(rows[17560], SETTINGS, TODAY) is None  # "קורס שזירת פרחים למתחילים"
    assert parse_product(rows[14934], SETTINGS, TODAY) is None  # "השתלמות": licensed guides only
    assert parse_product(rows[16605], SETTINGS, TODAY) is None  # 3.11.2026, past
    assert parse_product(rows[17376], SETTINGS, TODAY) is not None


def test_off_site_tour_reversed_hours_price_and_no_pin() -> None:
    product = _product(17376)
    fields = product_fields(_read("product_tour"))
    assert fields.day == date(2027, 2, 15) and fields.place == "עין גדי וצפון ים המלח"
    (event,) = product_events(product, _read("product_tour"), SETTINGS, TZ)
    # "יום שני 16:00-09:00": written right to left, 09:00 to 16:00.
    assert event.start_at is not None and event.start_at.isoformat() == "2027-02-15T09:00:00+02:00"
    assert event.end_at is not None and event.end_at.isoformat() == "2027-02-15T16:00:00+02:00"
    assert event.title == "סיור בעין גדי וצפון ים המלח: מסע בעקבות החיים שבמדבר"
    assert event.city == "עין גדי" and event.latitude is None  # the meeting point is sent on WhatsApp
    assert event.min_price == Decimal(250) and event.source_genres == ["guided tour"]
    assert event.images and event.images[0].startswith("https://www.botanic.co.il/wp-content/uploads/")
    assert "מרצה: נוגן צברי" in (event.description or "")


def test_workshop_in_the_garden_gets_the_garden_point() -> None:
    (event,) = product_events(_product(16705), _read("product_kintsugi"), SETTINGS, TZ)
    assert event.start_at is not None and event.start_at.isoformat() == "2026-12-18T10:00:00+02:00"
    assert event.end_at is not None and event.end_at.isoformat() == "2026-12-18T13:00:00+02:00"
    assert event.venue_name == SETTINGS.venue_name and event.city == "ירושלים"
    assert (event.latitude, event.longitude) == (SETTINGS.latitude, SETTINGS.longitude)
    assert event.source_genres == ["סדנה"]


def test_tour_named_by_its_text_at_a_configured_place() -> None:
    (event,) = product_events(_product(16106), _read("product_ramat_hanadiv"), SETTINGS, TZ)
    assert event.title == "חורף נדיב" and event.source_genres == ["guided tour"]  # "סיורים בוטנים ברחבי הארץ"
    assert event.venue_name == "רמת הנדיב" and event.city == "זכרון יעקב" and event.latitude == 32.5544052


def test_zoom_lecture_is_left_out() -> None:
    assert product_events(_product(16852), _read("product_zoom"), SETTINGS, TZ) == []


def test_bare_zero_is_no_price_and_free_only_in_words() -> None:
    row = dict(_rows()[17376])
    row["prices"] = {**row["prices"], "price": "0"}
    product = parse_product(row, SETTINGS, TODAY)
    assert product is not None and product.price is None
    page = _read("product_tour").replace("250 ₪", "")
    (event,) = product_events(product, page, SETTINGS, TZ)
    assert event.min_price is None and not any(t.is_free for t in event.tickets)


def test_event_cards_of_the_whats_on_grid() -> None:
    cards = {c.post_id: c for c in event_cards(_read("events"))}
    assert cards["14715"].dates == "22/12/2026" and cards["14269"].dates == "23-27/4/2027"
    assert cards["16760"].hours == "22:00-17:00" and cards["11772"].dates == ""
    assert all("/events/" in c.url for c in cards.values())


def test_card_days_spans_and_long_runs() -> None:
    assert card_days("23-27/4/2027", TODAY, 14) == [date(2027, 4, d) for d in range(23, 28)]
    assert card_days("22/12/2026", TODAY, 14) == [date(2026, 12, 22)]
    assert card_days("17/11/26 - 31/1/27", TODAY, 14) == []  # a season-long show
    assert card_days("כל השנה", TODAY, 14) == []


def _card(post_id: str) -> Card:
    return {c.post_id: c for c in event_cards(_read("events"))}[post_id]


def test_study_day_takes_its_programme_hours_and_place() -> None:
    (event,) = post_events(_card("14715"), _read("post_study_day"), SETTINGS, TZ, TODAY, [])
    assert event.start_at is not None and event.start_at.isoformat() == "2026-12-22T08:00:00+02:00"
    assert event.end_at is not None and event.end_at.isoformat() == "2026-12-22T16:30:00+02:00"
    assert event.city == "חצבה" and event.latitude == 30.7677164 and event.source_genres == ["הרצאה"]


def test_bloom_tours_are_one_event_per_session() -> None:
    events = post_events(_card("11772"), _read("post_bloom_tours"), SETTINGS, TZ, TODAY, [])
    starts = [e.start_at.isoformat() for e in events if e.start_at]
    assert starts == [
        "2026-12-14T14:30:00+02:00",
        "2027-01-10T14:30:00+02:00",
        "2027-01-26T14:30:00+02:00",
        "2027-02-16T14:30:00+02:00",
    ]
    first = events[0]
    assert first.title == "סיורי פריחה חודשיים: עצים מיוחדים בגן"
    assert first.end_at is not None and first.end_at.isoformat() == "2026-12-14T16:00:00+02:00"  # "כשעה וחצי"
    assert (first.description or "").startswith("בהדרכת אלי בקר")


def test_exhibition_span_is_a_day_each_and_a_product_twin_is_skipped() -> None:
    events = post_events(_card("14269"), _read("post_bonsai_exhibition"), SETTINGS, TZ, TODAY, [])
    assert [e.start_at.date() for e in events if e.start_at] == [date(2027, 4, d) for d in range(23, 28)]
    assert not events[0].time_known
    conference = _card("16372")
    product = _product(16474)
    (twin,) = product_events(product, _read("product_bonsai"), SETTINGS, TZ)
    assert twin.start_at is not None
    seen = [(twin.start_at.date(), words(twin.title))]
    assert post_events(conference, "<html><body></body></html>", SETTINGS, TZ, TODAY, seen) == []


def test_genres_through_the_enricher() -> None:
    enricher = Enricher(Settings().enrichment, TZ)
    (tour,) = product_events(_product(17376), _read("product_tour"), SETTINGS, TZ)
    (workshop,) = product_events(_product(16705), _read("product_kintsugi"), SETTINGS, TZ)
    tour_e, workshop_e = enricher.enrich(tour), enricher.enrich(workshop)
    assert tour_e is not None and "tours" in tour_e.genres
    assert workshop_e is not None and "workshops" in workshop_e.genres
    # The Carmel tour's text names "חורש ים תיכוני" (Mediterranean woodland): not mizrahi music (title only).
    (carmel,) = product_events(_product(16106), _read("product_ramat_hanadiv"), SETTINGS, TZ)
    carmel_e = enricher.enrich(carmel)
    assert carmel_e is not None and carmel_e.genres == ["tours"]


def test_empty_and_changed_pages() -> None:
    assert event_cards("<html><body></body></html>") == []
    assert parse_product({"id": 1, "name": 5}, SETTINGS, TODAY) is None
    assert parse_product("not a row", SETTINGS, TODAY) is None
    (event,) = product_events(_product(16705), "<html><body><p>אין שדות</p></body></html>", SETTINGS, TZ)
    assert not event.time_known and event.start_at is not None and event.start_at.date() == date(2026, 12, 18)
