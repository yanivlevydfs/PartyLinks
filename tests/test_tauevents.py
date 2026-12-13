"""Tel Aviv University's events board (tau.ac.il/main-event): two listing pages and an event page, real responses
(13.12.2026; the Drupal form and theme tokens and the analytics ids blanked)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.parsing import zone
from partylinks.scrapers.tauevents import TauEventsSettings, add_page, parse_listing, parse_row

FIXTURES = Path(__file__).parent / "fixtures" / "tauevents"
TZ = "Asia/Jerusalem"
IL = zone(TZ)
TODAY = date(2026, 12, 13)
CONFIG = Settings()
SETTINGS = TauEventsSettings.model_validate(CONFIG.sources["tauevents"])


def _rows(name: str) -> dict[str, LexborNode]:
    return dict(parse_listing((FIXTURES / name).read_text(encoding="utf-8")))


def _row_from(html: str, key: str) -> LexborNode:
    return dict(parse_listing(html))[key]


def test_listing_rows_by_node_id() -> None:
    rows = _rows("main-event_page0.html")
    assert list(rows) == ["35901", "35902", "35899", "35900", "36011", "36024"]


def test_public_lecture_row() -> None:
    row = _rows("main-event_page0.html")["36011"]
    event = parse_row("36011", row, SETTINGS, IL, TODAY)
    assert event is not None
    assert event.title.startswith("הרצאות המכון ללימודים מתקדמים: איך משחזרים את ההיסטוריה האבולוציונית")
    # The row writes "13:00-12:00"; the event is 12:00-13:00 (its calendar file says so).
    assert event.start_at == datetime(2026, 12, 14, 12, 0, tzinfo=IL)
    assert event.end_at == datetime(2026, 12, 14, 13, 0, tzinfo=IL)
    assert str(event.url) == "https://www.tau.ac.il/events_joanna_masel_14_12_26"
    assert event.source_genres == ["הרצאה"]
    assert [(t.price, t.is_free) for t in event.tickets] == [(Decimal(0), True)]  # "ללא תשלום"
    assert event.images[0].startswith("https://www.tau.ac.il/sites/default/files/")
    assert event.city == "תל אביב"
    enriched = Enricher(CONFIG.enrichment, TZ).enrich(event)
    assert enriched is not None and "lectures" in enriched.genres


def test_running_exhibition_and_skipped_types_are_left_out() -> None:
    rows = _rows("main-event_page0.html")
    # The library's exhibition runs 04/10/2026-31/12/2026: not an event of the day it is listed on.
    assert parse_row("35901", rows["35901"], SETTINGS, IL, TODAY) is None
    html = (FIXTURES / "main-event_page0.html").read_text(encoding="utf-8")
    open_day = html.replace('<span class="field-content">הרצאה</span>', '<span class="field-content">יום פתוח</span>')
    assert parse_row("36011", _row_from(open_day, "36011"), SETTINGS, IL, TODAY) is None


def test_a_row_without_the_free_line_has_no_price() -> None:
    html = (FIXTURES / "main-event_page0.html").read_text(encoding="utf-8").replace("ללא תשלום", "")
    event = parse_row("36011", _row_from(html, "36011"), SETTINGS, IL, TODAY)
    assert event is not None and event.tickets == []  # no "0 = free"


def test_event_page_start_end_building_and_text() -> None:
    row = _rows("main-event_page1.html")["36017"]
    event = parse_row("36017", row, SETTINGS, IL, TODAY)
    assert event is not None
    page = (FIXTURES / "event_36035.html").read_text(encoding="utf-8")
    assert add_page(event, page, SETTINGS, IL)
    assert event.start_at == datetime(2026, 12, 21, 12, 0, tzinfo=IL)
    assert event.end_at == datetime(2026, 12, 21, 13, 10, tzinfo=IL)
    assert event.venue_name == "בניין גילמן, אוניברסיטת תל אביב"
    assert (event.latitude, event.longitude) == (32.112398, 34.8046989)
    assert event.address is not None and "בניין גילמן" in event.address
    assert event.description is not None and "Institute of Advanced Studies" in event.description


def test_online_event_page_is_left_out() -> None:
    row = _rows("main-event_page1.html")["36017"]
    event = parse_row("36017", row, SETTINGS, IL, TODAY)
    assert event is not None
    page = (FIXTURES / "event_36035.html").read_text(encoding="utf-8")
    online = page.replace('אולם האירועים של בית הספר הבינלאומי ע"ש לאוי, קומת הקרקע, בניין גילמן', "YouTube")
    assert LexborHTMLParser(online).css_first('[itemprop="address"]') is not None
    assert not add_page(event, online, SETTINGS, IL)
