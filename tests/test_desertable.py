"""Desert Table (desertable.co.il): the festival's programme page and two of its Tickchak pages, real answers
(12.12.2026; the Maps key on the Tickchak pages blanked)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.parsing import zone
from partylinks.scrapers.desertable import DesertableSettings, build_event, parse_program, session_date

FIXTURES = Path(__file__).parent / "fixtures" / "desertable"
TZ = "Asia/Jerusalem"
IL = zone(TZ)
CONFIG = Settings()
SETTINGS = DesertableSettings.model_validate(CONFIG.sources["desertable"])
TODAY = date(2026, 12, 12)
SESSIONS = parse_program((FIXTURES / "home.html").read_text(encoding="utf-8"))


def _session(title_part: str):
    return next(x for x in SESSIONS if title_part in x.title)


def _page(name: str) -> str:
    return (FIXTURES / f"tickchak_{name}.html").read_text(encoding="utf-8")


def test_programme_has_every_timed_session_of_the_three_days() -> None:
    assert len(SESSIONS) == 21  # the lounge and the food trucks carry no clock: no sessions
    assert {(x.day, x.month) for x in SESSIONS} == {(24, 12), (25, 12), (26, 12)}
    first = SESSIONS[0]
    assert (first.day_name, first.clock) == ("יום חמישי", "17:00")
    assert first.ticket == "https://tic.li/g9Pxrry"
    assert first.notes == ["לבני 18+ בלבד"]
    assert sum(1 for x in SESSIONS if x.ticket) == 20


def test_year_from_the_weekday_the_page_names() -> None:
    assert session_date(_session("שוק יצרנים"), TODAY) == date(2026, 12, 25)  # Friday 25.12 -> 2026
    wrong = _session("שוק יצרנים")
    wrong.day_name = "יום ראשון"  # 25.12 is no Sunday this year or next: no date
    assert session_date(wrong, TODAY) is None
    wrong.day_name = "יום שישי"


def test_ticket_page_gives_start_end_price_point_and_artwork() -> None:
    session = _session("מהשיח לפה")
    event = build_event(session, SETTINGS, IL, TODAY, _page("OEKxlBg"), "https://tickchak.co.il/118714?ref=r1")
    assert event is not None
    assert event.start_at == datetime(2026, 12, 25, 9, 0, tzinfo=IL)
    assert event.end_at == datetime(2026, 12, 25, 10, 0, tzinfo=IL)
    assert event.source_event_id == "118714"
    assert str(event.url) == event.extra["purchase_url"] == "https://tickchak.co.il/118714"
    assert event.min_price == Decimal("45.00")
    assert event.city == "מועצה אזורית רמת נגב"
    assert event.venue_name == "קדש ברנע"
    assert (event.latitude, event.longitude) == (30.903428, 34.396679)
    assert event.images and event.images[0].startswith("https://static.tickchak.co.il/")
    enriched = Enricher(CONFIG.enrichment, TZ).enrich(event)
    assert enriched is not None and "tours" in enriched.genres and "festival" in enriched.genres


def test_a_zero_price_without_a_free_word_is_no_price() -> None:
    session = _session("מוזיקה מדברית")
    event = build_event(session, SETTINGS, IL, TODAY, _page("OX6ERGg"), "https://tickchak.co.il/118842?ref=r1")
    assert event is not None
    assert event.tickets == [] and event.min_price is None
    assert event.start_at == datetime(2026, 12, 24, 20, 0, tzinfo=IL)
    enriched = Enricher(CONFIG.enrichment, TZ).enrich(event)
    assert enriched is not None and "live_show" in enriched.genres


def test_free_market_with_no_ticket_page_takes_its_clock_range_and_map_link() -> None:
    event = build_event(_session("שוק יצרנים"), SETTINGS, IL, TODAY)
    assert event is not None
    assert event.start_at == datetime(2026, 12, 25, 10, 0, tzinfo=IL)
    assert event.end_at == datetime(2026, 12, 25, 15, 0, tzinfo=IL)
    assert event.tickets and event.tickets[0].is_free
    assert event.latitude and event.longitude
    enriched = Enricher(CONFIG.enrichment, TZ).enrich(event)
    assert enriched is not None and "markets" in enriched.genres


def test_unknown_map_link_and_no_ticket_page_is_left_out() -> None:
    session = _session("שוק יצרנים")
    other = SETTINGS.model_copy(update={"map_links": {}})
    assert build_event(session, other, IL, TODAY) is None


def test_empty_or_changed_page_gives_no_sessions() -> None:
    assert parse_program("") == []
    assert parse_program('<article class="day" data-label="יום חמישי"><ol></ol></article>') == []
