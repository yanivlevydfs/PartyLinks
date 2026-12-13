"""Maccabi Tel Aviv FC (maccabi-tlv.co.il): the senior team's fixtures page.

Fixture (13.12.2026): the page's fixtures list only (the menus, side bar and scripts dropped): 13 coming games,
4 with a kick-off, 9 "מועד לא סופי", the State Cup derby, Sakhnin's game at Doha.
"""

from __future__ import annotations

from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.maccabitlvfc import MaccabiTlvSettings, build_event, parse_fixtures

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "maccabitlvfc"


def _settings() -> MaccabiTlvSettings:
    return MaccabiTlvSettings.model_validate(Settings().sources["maccabitlvfc"])


def _fixtures():
    return parse_fixtures((FIXTURES / "fixtures.html").read_text("utf-8"))


def _by_day(day: date):
    return next(f for f in _fixtures() if f.day == day)


def test_page_lists_every_coming_game() -> None:
    fixtures = _fixtures()
    assert len(fixtures) == 13
    assert sum(f.clock is not None for f in fixtures) == 4
    first = fixtures[0]
    assert (first.competition, first.round, first.home, first.opponent, first.clock, first.ground) == (
        "ליגת WINNER",
        "מחזור 15",
        False,
        "מכבי חיפה",
        time(20, 30),
        "סמי עופר",
    )
    assert first.id == "2026-12-מכבי-תל-אביב-4"


def test_away_derby_in_the_cup_is_titled_host_first() -> None:
    event = build_event(_by_day(date(2026, 12, 26)), _settings(), TZ)
    assert event is not None
    assert event.title == "הפועל תל אביב - מכבי תל אביב"
    assert event.start_at == datetime(2026, 12, 26, 20, 0, tzinfo=IL)
    assert event.time_known is True
    assert (event.venue_name, event.city) == ("אצטדיון בלומפילד", "תל אביב")
    assert (event.latitude, event.longitude) == (32.0518369, 34.7615771)
    assert event.source_genres == ["כדורגל", "גביע המדינה"]
    assert event.min_price is None and not event.tickets  # the page gives no price


def test_home_game_with_a_date_not_final_has_no_hour() -> None:
    event = build_event(_by_day(date(2027, 1, 9)), _settings(), TZ)
    assert event is not None
    assert event.title == "מכבי תל אביב - מכבי נתניה"
    assert event.start_at == datetime(2027, 1, 9, 0, 0, tzinfo=IL)
    assert event.time_known is False
    assert "אינו סופי" in (event.description or "")


def test_game_at_sakhnin_is_left_out() -> None:
    assert build_event(_by_day(date(2027, 1, 16)), _settings(), TZ) is None


def test_empty_or_changed_page_gives_no_game() -> None:
    assert parse_fixtures("<html><body><div class='fixtures-holder'><a href='/x'>x</a></div></body></html>") == []
    assert parse_fixtures("") == []


def test_enrichment_gives_sports_matches() -> None:
    event = build_event(_by_day(date(2026, 12, 30)), _settings(), TZ)
    assert event is not None
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and "sports_matches" in enriched.genres
