"""Traveling with Ahav (abtours.co.il): ten REST rows, the events feed and the ten matching trip pages, real (13.12.2026;
scripts, styles, header and footer trimmed)."""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.parsing import zone
from partylinks.scrapers.abtours import (
    AbtoursSettings,
    Page,
    Post,
    build_events,
    feed_ids,
    find_place,
    parse_days,
    parse_page,
    parse_post,
    prices,
)

FIXTURES = Path(__file__).parent / "fixtures" / "abtours"
IL = zone("Asia/Jerusalem")
CONFIG = Settings()
SETTINGS = AbtoursSettings.model_validate(CONFIG.sources["abtours"])
ROWS = json.loads((FIXTURES / "posts.json").read_text(encoding="utf-8"))
POSTS = {p.post_id: p for row in ROWS if (p := parse_post(row))}


def _page(post_id: str) -> Page:
    page = parse_page((FIXTURES / f"{post_id}.html").read_text(encoding="utf-8"))
    assert page is not None
    return page


def _items() -> list[tuple[Post, Page]]:
    return [(POSTS[i], _page(i)) for i in POSTS]


def _events():
    return {e.source_event_id: e for e in build_events(_items(), SETTINGS, IL)}


def test_rest_rows_and_feed_order() -> None:
    assert len(POSTS) == 10
    post = POSTS["6199"]
    assert post.title == "נחל משמר"
    assert post.url.startswith("https://www.abtours.co.il/events/")
    assert post.image and post.image.startswith("https://www.abtours.co.il/wp-content/uploads/")
    assert "נקודת מפגש – חניון נחל משמר" in (post.text or "")
    ids = feed_ids((FIXTURES / "feed.xml").read_text(encoding="utf-8"))
    assert ids[:2] == ["5287", "5994"]  # the nearest trips first


def test_page_date_hour_price_and_categories_from_the_text_not_the_jsonld() -> None:
    page = _page("5739")  # the JSON-LD says 18:00+02:00 and price 0; the page 16:00 - 18:15 and 60 ש"ח
    assert page.first == page.last == date(2027, 1, 9)
    assert page.clock is not None and page.clock[0].hour == 16 and page.clock[1] is not None
    assert (page.cost or "").startswith("מחיר – 60 ש”ח לאדם")
    assert "גיבוש קבוצות" in page.categories
    event = _events()["5739"]
    assert event.start_at == datetime(2027, 1, 9, 16, 0, tzinfo=IL)
    assert event.end_at == datetime(2027, 1, 9, 18, 15, tzinfo=IL)
    assert event.min_price == Decimal(60)
    assert event.venue_name == "גבעות הכורכר" and event.city == "נס ציונה"


def test_all_day_trip_has_no_hour_and_a_bare_zero_is_no_free() -> None:
    event = _events()["6199"]
    assert event.time_known is False
    assert event.start_at == datetime(2027, 1, 15, tzinfo=IL)
    assert event.min_price == Decimal(180)
    assert not any(t.is_free for t in event.tickets)
    assert event.venue_name == "חניון לילה נחל משמר" and event.latitude is not None
    no_price = _events()["5362"]  # "כלולה במחיר הגיחה לדרום": no package listed, so kept, but no price and not free
    assert no_price.min_price is None and no_price.tickets == []


def test_meeting_hour_in_the_text_when_the_page_says_all_day() -> None:
    event = _events()["5275"]
    assert event.time_known is True
    assert event.start_at == datetime(2027, 4, 16, 8, 0, tzinfo=IL)


def test_multi_day_trip_spans_its_days_and_covers_its_unpriced_days() -> None:
    assert parse_days("15 - 17 דצמ 2026") == (date(2026, 12, 15), date(2026, 12, 17))
    assert parse_days("30 דצמ - 01 ינו 2027") == (date(2026, 12, 30), date(2027, 1, 1))
    events = _events()
    package = events["5994"]
    assert package.start_at == datetime(2026, 12, 15, tzinfo=IL)
    assert package.end_at == datetime(2026, 12, 18, tzinfo=IL)
    assert [t.price for t in package.tickets] == [Decimal(2100), Decimal(2500)]
    assert "5287" not in events  # a day of that "גיחה" with no price of its own


def test_abroad_other_bodies_and_duplicates_left_out() -> None:
    events = _events()
    assert "6110" not in events  # חו"ל
    assert "4247" not in events  # registered through Catedra Rehovot
    assert ("6199" in events) != ("5503" in events)  # one trip, two posts, one day
    assert ("5275" in events) != ("5271" in events)


def test_prices_skip_supplements_and_read_per_traveller_lines() -> None:
    tiers = prices("מחיר הטיול לאדם בחדר זוגי – 1,660 שקלים.\nתוספת לאדם בחדר יחיד – 300₪. כלומר 1,960.")
    assert [t.price for t in tiers] == [Decimal(1660)]
    tiers = prices("1,680 למטייל/ת בחדר זוגי. 1,580 ₪ למטייל/ת בחדר לשלושה ,1,960 ₪ לאדם בחדר ליחיד!")
    assert [t.price for t in tiers] == [Decimal(1680), Decimal(1580), Decimal(1960)]
    assert prices("פרטים בטלפון") == []
    assert prices("0") == []


def test_place_named_first_wins_and_longest_name_at_one_spot() -> None:
    post = Post("1", "https://x", "שביל מגידו", "נקודת התחלה – נחל משמר העמק.\nנקודת סיום – תחנת דלק מגידו.", None)
    place = find_place(post, SETTINGS)
    assert place is not None and place.venue_name == "נחל משמר העמק"
    post = Post("2", "https://x", "מעין שביב לחניון נחל חווה", None, None)
    place = find_place(post, SETTINGS)
    assert place is not None and place.venue_name == "עין שביב"


def test_enrichment_gives_tours() -> None:
    enriched = Enricher(CONFIG.enrichment, "Asia/Jerusalem").enrich(_events()["6199"])
    assert enriched is not None and "tours" in enriched.genres
