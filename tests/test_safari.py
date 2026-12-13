"""The Safari, Ramat Gan (safari.co.il): the activity board's months and days, the linked pages, the box office.

Fixtures (13.12.2026), the site's own answers cut to what the scraper reads: the December month answer (8 dates),
the board on 19.12.2026 (morning safari, the feeding talks, the Saturday programme) and 2.1.2027, the morning safari
product page (sessions 19.12 and 2.1, the second "לדוברי השפה הערבית", ₪119 / ₪107; old sessions' price rows cut),
the midnight safari (31.12 21:00, ₪129 / ₪116), the two information pages, and the home page's item links.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.safari import (
    SafariSettings,
    build_events,
    menu_products,
    month_dates,
    page_hours,
    parse_day,
    parse_page,
    tour_length,
)

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
SITE = "https://www.safari.co.il"
FIXTURES = Path(__file__).parent / "fixtures" / "safari"
CFG = SafariSettings.model_validate(
    {
        "cron": "0 0 * * *",
        "venue_name": "הספארי ברמת גן",
        "city": "רמת גן",
        "latitude": 32.0457279,
        "longitude": 34.8202787,
        "skip_title_words": ["קורס", "רכישת כרטיסים"],
        "title_labels": {"יום עיון": ["יום עיון", "כנס"]},
    }
)


def _read(name: str) -> str:
    return (FIXTURES / name).read_text("utf-8")


def _pages() -> dict:
    out = {}
    for name, path in [
        ("product_43.html", "/Product/item/43"),
        ("product_57.html", "/Product/item/57"),
        ("page_1178.html", "/GenericGrid/item/1178"),
        ("page_1174.html", "/GenericGrid/item/1174"),
    ]:
        page = parse_page(_read(name), SITE + path, TZ, CFG.hours_heading)
        assert page is not None
        out[page.url] = page
    return out


def test_month_answer_lists_its_dates_month_first() -> None:
    days = month_dates(_read("month_202612.html"))
    assert days[0] == date(2026, 12, 5) and date(2026, 12, 19) in days and date(2026, 12, 31) in days
    assert len(days) == 8 and days == sorted(days)


def test_day_cards_with_their_links() -> None:
    cards = parse_day(_read("day_20261219.html"), SITE)
    assert [c.title for c in cards] == ["ספארי על הבוקר", "מפגשים בספארי!", "שבתות חיות וחוויות"]
    assert all(c.day == date(2026, 12, 19) for c in cards)
    assert cards[0].link == SITE + "/Product/item/43" and cards[2].link == SITE + "/GenericGrid/item/1174"
    assert cards[2].blurb == "הפעילויות יתקיימו בין השעות 15:00-10:00"
    assert cards[0].image and cards[0].image.startswith(SITE + "/images/")


def test_product_sessions_and_their_own_prices() -> None:
    page = _pages()[SITE + "/Product/item/43"]
    assert page.kind == "product" and page.title == "ספארי על הבוקר"
    assert page.length == timedelta(hours=3)
    assert [s.start for s in page.sessions] == [
        datetime(2026, 12, 19, 7, 30, tzinfo=IL),
        datetime(2027, 1, 2, 7, 30, tzinfo=IL),
    ]
    assert page.sessions[1].note == "לדוברי השפה הערבית"
    assert sorted(t.price for t in page.sessions[0].tiers if t.price) == [Decimal(107), Decimal(119)]


def test_board_and_box_office_make_one_event_per_session_and_day() -> None:
    cards = parse_day(_read("day_20261219.html"), SITE) + parse_day(_read("day_20270102.html"), SITE)
    events = build_events(cards, _pages(), CFG, TZ)
    by_id = {e.source_event_id: e for e in events}
    morning = by_id["product-43-28580"]
    assert morning.title == "ספארי על הבוקר" and morning.start_at == datetime(2026, 12, 19, 7, 30, tzinfo=IL)
    assert morning.end_at == datetime(2026, 12, 19, 10, 30, tzinfo=IL)
    assert (morning.min_price, morning.max_price) == (Decimal(107), Decimal(119))
    assert morning.extra["purchase_url"] == SITE + "/Product/item/43"
    assert (morning.venue_name, morning.city, morning.latitude) == ("הספארי ברמת גן", "רמת גן", 32.0457279)
    # The Arabic-guided session: the note heads the text, the title stays the tour's.
    arabic = by_id["product-43-28593"]
    assert arabic.title == "ספארי על הבוקר" and (arabic.description or "").startswith("לדוברי השפה הערבית")
    # The midnight safari is on no board day read here: its product page's session is an event too.
    midnight = by_id["product-57-28479"]
    assert midnight.start_at == datetime(2026, 12, 31, 21, 0, tzinfo=IL) and midnight.min_price == Decimal(116)
    # The Saturday programme: the card's range, no price of its own, never free.
    saturday = by_id["page-1174-20261219"]
    assert saturday.start_at == datetime(2026, 12, 19, 10, 0, tzinfo=IL)
    assert saturday.end_at == datetime(2026, 12, 19, 15, 0, tzinfo=IL)
    assert saturday.min_price is None and not saturday.tickets and "purchase_url" not in saturday.extra
    # The feeding talks: the page's clock list under its hours heading, 10:00 to 14:45.
    talks = by_id["page-1178-20270102"]
    assert talks.start_at == datetime(2027, 1, 2, 10, 0, tzinfo=IL)
    assert talks.end_at == datetime(2027, 1, 2, 14, 45, tzinfo=IL)
    assert len([e for e in events if e.source_event_id.startswith("page-")]) == 4
    enricher = Enricher(Settings().enrichment, TZ)
    for event in (morning, saturday, talks, arabic):
        enriched = enricher.enrich(event)
        assert enriched is not None and enriched.genres
        assert "arabic" not in enriched.genres  # "גורילת שפלה מערבית" in the text is no music genre


def test_zero_price_row_is_no_price() -> None:
    html = _read("product_57.html").replace('data-price="116"', 'data-price="0"')
    page = parse_page(html, SITE + "/Product/item/57", TZ)
    assert page is not None
    tiers = page.sessions[0].tiers
    assert any(t.price is None for t in tiers) and not any(t.is_free for t in tiers)


def test_hours_and_length_readers() -> None:
    assert page_hours("הפעילויות יתקיימו בין השעות 15:00-10:00", "שעות הפעילות") == ((10, 0), (15, 0))
    assert page_hours("אין שעות", "שעות הפעילות") is None
    # A study day's programme, one RTL range per session: the day runs from the first to the last.
    programme = "09:30-08:30 | התכנסות\n11:15-09:30 | מושב בוקר\n16:00-14:45 | סיכום"
    assert page_hours(programme, "שעות הפעילות") == ((8, 30), (16, 0))
    assert tour_length("משך הסיור: כשעתיים ורבע") == timedelta(hours=2, minutes=15)
    assert tour_length("משך הסיור: 3 שעות") == timedelta(hours=3)
    assert tour_length("בלי משך") is None


def test_home_menus_name_every_product_once() -> None:
    urls = menu_products(_read("home_links.html"), SITE)
    assert SITE + "/Product/item/43" in urls and SITE + "/Product/item/57" in urls
    assert len(urls) == len(set(urls)) and all("/Product/item/" in u for u in urls)


def test_skipped_titles_and_empty_answers() -> None:
    assert parse_day("", SITE) == [] and month_dates("<html></html>") == []
    cards = parse_day(_read("day_20261219.html").replace("שבתות חיות וחוויות", "רכישת כרטיסים"), SITE)
    events = build_events(cards, _pages(), CFG, TZ)
    assert all("רכישת כרטיסים" not in e.title for e in events)
