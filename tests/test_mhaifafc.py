"""Maccabi Haifa FC (mhaifafc.com): the coming games from the /matches page's flight state.

Fixture (13.12.2026): the page's ``self.__next_f`` scripts only (the rest of the page dropped; the accessibility
widget's site key blanked): 13 coming games, 4 with a final date, the State Cup game with Hapoel Ra'anana.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.clubfixtures import UnknownStadiumError
from partylinks.scrapers.mhaifafc import MHaifaSettings, build_event, parse_games

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "mhaifafc"


def _settings() -> MHaifaSettings:
    return MHaifaSettings.model_validate(Settings().sources["mhaifafc"])


def _games():
    return {g.id: g for g in parse_games((FIXTURES / "matches.html").read_text("utf-8"))}


def test_page_lists_every_coming_game_once() -> None:
    games = _games()
    assert len(games) == 13
    derby = games["10019"]
    assert (derby.host, derby.guest, derby.league, derby.location, derby.final) == (
        "מכבי חיפה",
        "מכבי תל אביב",
        "ליגת העל",
        "סמי עופר",
        True,
    )
    assert derby.ticket_link == "https://tickets.mhaifafc.com/"
    assert sum(g.final for g in games.values()) == 4
    assert games["10111"].stage == "גביע המדינה ווינר-סיבוב ח'"


def test_final_game_keeps_its_hour_in_israel_time() -> None:
    event = build_event(_games()["10111"], _settings(), TZ)
    assert event is not None
    assert event.title == "מכבי חיפה - הפועל רעננה"
    assert event.start_at == datetime(2026, 12, 26, 17, 30, tzinfo=IL)
    assert event.time_known is True
    assert (event.venue_name, event.city) == ("אצטדיון סמי עופר", "חיפה")
    assert (event.latitude, event.longitude) == (32.7830929, 34.9650803)
    assert str(event.url) == "https://www.mhaifafc.com/matches/10111"
    assert event.source_genres == ["כדורגל", "גביע המדינה"]
    assert event.min_price is None and not event.tickets  # the site gives no price
    assert "purchase_url" not in event.extra  # not on sale yet


def test_away_game_is_titled_host_first_and_placed_at_the_hosts_ground() -> None:
    event = build_event(_games()["10020"], _settings(), TZ)
    assert event is not None
    assert event.title == "הפועל פתח תקווה - מכבי חיפה"
    assert (event.venue_name, event.city) == ("אצטדיון המושבה", "פתח תקווה")


def test_a_date_not_final_is_a_date_without_an_hour() -> None:
    event = build_event(_games()["10022"], _settings(), TZ)
    assert event is not None
    assert event.start_at == datetime(2027, 1, 9, 0, 0, tzinfo=IL)
    assert event.time_known is False
    assert "אינו סופי" in (event.description or "")
    assert event.city == "נוף הגליל"


def test_game_on_sale_links_the_box_office() -> None:
    event = build_event(_games()["10019"], _settings(), TZ)
    assert event is not None
    assert event.extra["purchase_url"] == "https://tickets.mhaifafc.com/"


def test_arab_society_town_and_unknown_ground() -> None:
    games = _games()
    sakhnin = games["10021"]
    sakhnin.location = "דוחא"
    assert build_event(sakhnin, _settings(), TZ) is None
    other = games["10023"]
    other.location = "מגרש חדש"
    with pytest.raises(UnknownStadiumError):
        build_event(other, _settings(), TZ)


def test_empty_or_changed_page_gives_no_game() -> None:
    assert parse_games("<html><body>no flight</body></html>") == []
    assert parse_games('<script>self.__next_f.push([1,"5a:{\\"id\\":1}\\n"])</script>') == []


def test_enrichment_gives_sports_matches() -> None:
    event = build_event(_games()["10019"], _settings(), TZ)
    assert event is not None
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and "sports_matches" in enriched.genres
