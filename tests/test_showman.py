"""Showman (showman.co.il): real pages of 13.12.2026: the front page, a show's page (BETSY: a sold-out performance
and one on sale), a one-off lecture (a simple product with its ticket type), a performance's seat-map page, a
Ukrainian film night (Ukrainian month names), the product tags and the Store API's one-off events."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.showman import (
    ShowmanSettings,
    back_link,
    parse_day,
    parse_page,
    parse_tags,
    shop_page,
    show_links,
    single_links,
)

FIXTURES = Path(__file__).parent / "fixtures" / "showman"
TZ = "Asia/Jerusalem"
CONFIG = Settings()
SETTINGS = ShowmanSettings.model_validate(CONFIG.sources["showman"])
TAGS = parse_tags(json.loads((FIXTURES / "tags.json").read_text(encoding="utf-8")))
TODAY = date(2026, 12, 13)
BETSY = "https://showman.co.il/e/betsy-v-izraile-sigma-boj-lyubimye-hity-i-novogodnjaja-diskoteka/"


def _page(name: str, url: str = BETSY, today: date = TODAY):
    return parse_page((FIXTURES / name).read_text(encoding="utf-8"), url, TAGS, SETTINGS, TZ, today)


def test_front_page_lists_every_show_once() -> None:
    links = show_links((FIXTURES / "home.html").read_text(encoding="utf-8"))
    assert len(links) == 45 and BETSY in links
    assert all(u.startswith("https://showman.co.il/e/") and u.endswith("/") for u in links)
    assert TAGS["10128"] == "Концерт" and len(TAGS) == 50


def test_one_off_events_from_the_store_api() -> None:
    rows = json.loads((FIXTURES / "singles.json").read_text(encoding="utf-8"))
    links = single_links(rows)
    assert links[0] == "https://showman.co.il/e/lekcija-borisa-brestovickogo-smeshnye-nazvanija-ulic/"
    assert single_links([{"permalink": "https://showman.co.il/e/x/", "parent": 5}]) == []  # a show's performance
    assert single_links({}) == []


def test_show_page_one_event_per_performance() -> None:
    sold, netanya = _page("show_betsy.html")
    assert sold.title == netanya.title == "BETSY в Израиле: «Сигма Бой», любимые хиты и новогодняя дискотека!"
    assert sold.start_at is not None and sold.start_at.isoformat() == "2026-12-14T17:30:00+02:00"
    assert sold.is_sold_out and sold.tickets == [] and sold.min_price is None
    assert (sold.city, sold.venue_name) == ("אשקלון", "מרכז הקונגרסים אשקלון")
    assert sold.address == "בן צבי פינת אלי כהן, אשקלון" and sold.latitude is None  # geocoded from its street
    assert sold.url.unicode_string() == BETSY  # a sold-out row links no seat map
    assert netanya.source_event_id == "503885" and not netanya.is_sold_out
    assert (netanya.venue_name, netanya.city) == ("היכל התרבות נתניה", "נתניה")
    assert (netanya.latitude, netanya.longitude) == (32.3281532, 34.8624359)
    assert (netanya.min_price, netanya.max_price) == (Decimal(115), Decimal(165))
    assert netanya.extra["purchase_url"].endswith("-netanija-503885/") and netanya.extra["show_id"] == "458645"
    assert netanya.images == ["https://showman.co.il/wp-content/uploads/2026/10/750x750-1.jpg"]
    assert netanya.description is not None and "BETSY приедет в Израиль" in netanya.description
    assert netanya.end_at is None  # no end on the site: enrichment's end rule
    enriched = Enricher(CONFIG.enrichment, TZ).enrich(netanya)
    assert enriched is not None and "kids" in enriched.genres and "live_show" in enriched.genres


def test_past_performances_are_left_out() -> None:
    assert [e.source_event_id for e in _page("show_betsy.html", today=date(2026, 12, 15))] == ["503885"]


def test_one_off_lecture_with_its_ticket_type() -> None:
    (event,) = _page(
        "event_lecture.html", "https://showman.co.il/e/lekcija-borisa-brestovickogo-smeshnye-nazvanija-ulic/"
    )
    assert event.source_event_id == "508481" and event.start_at is not None
    assert event.start_at.isoformat() == "2026-12-15T19:00:00+02:00"
    assert (event.venue_name, event.city, event.address) == ("סטודיו שנקין 40", "תל אביב", "שינקין 40, תל אביב")
    assert [(t.name, t.price, t.is_free) for t in event.tickets] == [("Входной билет", Decimal(86), False)]
    assert event.source_genres == ["הרצאה"]


def test_ukrainian_month_names_and_town() -> None:
    events = _page("show_ukrainian.html", "https://showman.co.il/e/x/")
    assert events and events[0].start_at is not None and events[0].start_at.date() == date(2026, 12, 23)
    assert {e.city for e in events} <= {"חיפה", "תל אביב"}
    assert parse_day("23 грудня 2026", "Середа, 19:00") is not None and parse_day("23 foo 2026", "") is None


def test_seat_map_page_leads_to_its_show() -> None:
    html = (FIXTURES / "seatmap.html").read_text(encoding="utf-8")
    assert back_link(html) == BETSY
    assert _page("seatmap.html") == []  # no performance table on the seat map itself
    assert back_link((FIXTURES / "show_betsy.html").read_text(encoding="utf-8")) is None


def test_shop_links_from_other_sources() -> None:
    assert shop_page("https://showman.co.il/e/lekcija-x/?sm=14507") == "https://showman.co.il/e/lekcija-x/"
    assert shop_page("https://showman.co.il/e/ma%D1%8Dstro-na-bis/") == shop_page(
        "https://showman.co.il/e/ma%d1%8dstro-na-bis"
    )
    assert shop_page("https://showman.co.il/about/") is None and shop_page("https://ogo.co.il/e/x/") is None


def test_a_zero_or_placeholder_price_is_no_price() -> None:
    html = (FIXTURES / "show_betsy.html").read_text(encoding="utf-8").replace("115&nbsp;", "0&nbsp;", 1)
    netanya = parse_page(html, BETSY, TAGS, SETTINGS, TZ, TODAY)[1]
    assert netanya.min_price == Decimal(165) and all(not t.is_free for t in netanya.tickets)


def test_changed_schema_page_without_product() -> None:
    assert parse_page("<html><body>nothing</body></html>", BETSY, TAGS, SETTINGS, TZ, TODAY) == []
    assert parse_tags({"x": 1}) == {} and show_links("") == []
