"""The Israeli Choreographers Association (choreographers.org.il): real pages of 13.12.2026: December's calendar, the
catalogue's first page, a work with six dates (one sold out), a festival day with four ticket types, the INA practice
classes (sold as a performance), a date with no hour and an ended work."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.choreographers import (
    ChoreographersSettings,
    calendar_pages,
    catalogue_on_sale,
    parse_page,
    performance_url,
)

FIXTURES = Path(__file__).parent / "fixtures" / "choreographers"
TZ = "Asia/Jerusalem"
CONFIG = Settings()
SETTINGS = ChoreographersSettings.model_validate(CONFIG.sources["choreographers"])
TODAY = date(2026, 12, 13)
SITE = "https://www.choreographers.org.il"
PAGE = SITE + "/performance/%d7%97%d7%95%d7%9e%d7%a8-%d7%90%d7%a4%d7%95%d7%a8/"


def _page(name: str, url: str = PAGE, today: date = TODAY):
    return parse_page((FIXTURES / name).read_text(encoding="utf-8"), url, SETTINGS, TZ, today)


def test_calendar_names_the_performance_pages_not_the_workshops() -> None:
    data = json.loads((FIXTURES / "calendar_2026_12.json").read_text(encoding="utf-8"))
    pages = calendar_pages(data, SETTINGS)
    assert PAGE in pages and SITE + "/performance/bekirbenu/" in pages
    assert all("/performance/" in p for p in pages) and len(pages) == len(set(pages))
    assert calendar_pages({"days": []}, SETTINGS) == [] and calendar_pages([], SETTINGS) == []


def test_catalogue_keeps_the_works_on_sale() -> None:
    items = json.loads((FIXTURES / "catalogue_1.json").read_text(encoding="utf-8"))["items"]
    assert len(items) == 72
    assert catalogue_on_sale(items, SETTINGS) == [
        SITE + "/performance/%d7%91%d7%95%d7%90%d7%95-%d7%a1%d7%95%d7%9c%d7%95-%d7%9c%d7%9e%d7%95%d7%a8%d7%94/",
        SITE + "/performance/dog-black-a-had-i/",
    ]


def test_linked_urls_only_performance_pages() -> None:
    assert performance_url("https://choreographers.org.il/performance/pwf", SETTINGS) == SITE + "/performance/pwf/"
    assert performance_url(SITE + "/workshop/guf/", SETTINGS) is None
    assert performance_url("https://bonire.live/he/show/x", SETTINGS) is None
    assert performance_url(SITE + "/performance/", SETTINGS) is None


def test_one_event_per_date_with_price_and_sold_out() -> None:
    events = _page("chomer_afor.html")
    assert [e.source_event_id for e in events] == [
        "34559:202612152030", "34559:202612172030", "34559:202701142030",
        "34559:202701212030", "34559:202701221400", "34559:202701232030",
    ]  # fmt: skip
    first, sold = events[0], events[1]
    assert first.title == "חומר אפור" and first.start_at is not None
    assert first.start_at.isoformat() == "2026-12-15T20:30:00+02:00" and first.time_known and first.end_at is None
    assert (first.venue_name, first.address, first.city) == ("סטודיו אלפא", "בית אלפא 13", "תל אביב")
    assert (first.latitude, first.longitude) == (32.065572, 34.789141)
    assert first.min_price == Decimal(80) and [t.price for t in first.tickets] == [Decimal(80)]
    assert not first.is_sold_out and sold.is_sold_out and sold.tickets[0].is_sold_out
    assert first.extra == {"purchase_url": PAGE, "post_id": "34559"} and first.url.unicode_string() == PAGE
    assert first.description is not None and first.description.startswith("יצירה מאת סרגיו אנטונינו")
    assert len(first.images) == 1 and first.images[0].startswith(SITE + "/wp-content/uploads/2026/10/")
    enriched = Enricher(CONFIG.enrichment, TZ).enrich(first)
    assert enriched is not None and enriched.genres == ["dance"]
    # a past date of the page is left out
    assert len(_page("chomer_afor.html", today=date(2027, 1, 22))) == 2


def test_festival_day_ticket_types_are_tiers_of_one_event() -> None:
    (festival,) = _page("bodyways.html", SITE + "/performance/bodyways-festival/")
    assert festival.title == "פסטיבל דרך גוף" and festival.start_at is not None
    assert festival.start_at.isoformat() == "2027-04-10T09:00:00+03:00"
    assert (festival.venue_name, festival.city) == ("כפר המחול הבינלאומי", "געתון")
    assert festival.latitude is not None
    assert [(t.name, t.price) for t in festival.tickets][:2] == [
        ("כרטיס מבוגר - סנוניות", Decimal(250)),
        ("כרטיס ילד/נוער (גילאי 5-19)", Decimal(130)),
    ]
    assert (festival.min_price, festival.max_price) == (Decimal(130), Decimal(670))
    assert festival.source_genres == ["מחול", "פסטיבל"]


def test_classes_ended_pages_and_unknown_hours() -> None:
    assert _page("ina_class.html") == []  # every row is a class ("לפני השיעור")
    assert _page("ended.html") == []  # no dates on sale
    (home,) = _page("home_no_hour.html", SITE + "/performance/home-2026/")
    assert not home.time_known and home.start_at is not None and home.start_at.date() == date(2027, 5, 6)
    assert (home.venue_name, home.city) == ("אודיטוריום חיפה", "חיפה")


def test_bare_zero_is_no_price_and_free_needs_a_word() -> None:
    html = (FIXTURES / "chomer_afor.html").read_text(encoding="utf-8")
    zero = html.replace("</span>80</bdi>", "</span>0</bdi>")
    first = parse_page(zero, PAGE, SETTINGS, TZ, TODAY)[0]
    assert first.tickets == [] and first.min_price is None
    free = zero.replace("סטודיו אלפא-עמותת הכוריאוגרפים,", "כניסה חופשית - סטודיו אלפא,", 1)
    first = parse_page(free, PAGE, SETTINGS, TZ, TODAY)[0]
    assert [t.is_free for t in first.tickets] == [True] and first.min_price is None
