"""The Israel Basketball Association (ibasketball.co.il): the SportsPress REST listing of a competition's coming games.

Fixtures (13.12.2026): the National League's first page of ``/sportspress/v2/events?by=post_date`` (two games played
on 11.12 with their score, the coming rounds 11-24: edited rows with a set hour, unedited rows at their round's
nominal slot), the women's State Cup's two games, and four halls of ``/sportspress/v2/venues`` (one in Iblin).
"""

from __future__ import annotations

import html
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.clubfixtures import UnknownStadiumError
from partylinks.scrapers.ibba import Competition, IbbaSettings, build_event, current_season, parse_game

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "ibba"
LEUMIT = Competition(number=2, name="הליגה הלאומית")
WOMEN_CUP = Competition(number=901, name="גביע המדינה לנשים", title_suffix="(נשים)", rounds=False)


def _settings() -> IbbaSettings:
    return IbbaSettings.model_validate(Settings().sources["ibba"])


def _rows(name: str) -> list[dict]:
    return json.loads((FIXTURES / name).read_text("utf-8"))


def _venues() -> dict[int, str]:
    return {row["id"]: html.unescape(row["name"]) for row in _rows("venues.json")}


def _game(name: str, game_id: int, comp: Competition = LEUMIT):
    row = next(r for r in _rows(name) if r["id"] == game_id)
    return parse_game(row, comp, TZ)


def test_season_is_the_highest_year_the_menu_links() -> None:
    menu = '<a href="https://ibasketball.co.il/league/2025-2/">x</a><a href="https://ibasketball.co.il/league/2026-51/">y</a>'
    assert current_season(menu) == 2026
    assert current_season("<html></html>") is None


def test_played_game_is_left_out() -> None:
    game = _game("events_leumit_p1.json", 1502139)
    assert game is not None and game.played


def test_edited_game_keeps_its_hour() -> None:
    game = _game("events_leumit_p1.json", 1502151)
    assert game is not None and not game.played
    assert game.time_known
    assert game.start == datetime(2026, 12, 15, 18, 0, tzinfo=IL)
    assert (game.host, game.guest) == ("עירוני נהריה", "מ.כ עוטף דרום")
    assert game.stage == "מחזור 11"
    assert game.url == "https://ibasketball.co.il/match/779176/"


def test_unedited_game_is_dated_only() -> None:
    rows = _rows("events_leumit_p1.json")
    row = next(r for r in rows if r["modified"] == r["date"] and r["date"].startswith("2027-01-05"))
    game = parse_game(row, LEUMIT, TZ)
    assert game is not None and not game.time_known
    assert (game.start.hour, game.start.minute) == (0, 0)
    assert game.start.date().isoformat() == "2027-01-05"


def test_event_has_hall_pin_and_basketball_genre() -> None:
    s = _settings()
    game = _game("events_leumit_p1.json", 1502151)
    assert game is not None
    event = build_event(game, LEUMIT, _venues()[6241], s)
    assert event is not None
    assert event.title == "עירוני נהריה - מ.כ עוטף דרום"
    assert event.city == "נהריה"
    # No measured pin for the hall (not in OSM): the town only, no street for the geocoder, no guessed point.
    assert event.address is None and event.latitude is None and event.longitude is None
    assert event.time_known
    assert event.min_price is None and not event.has_free_entry  # no price on the site: never free
    assert "מחזור 11" in (event.description or "")
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and "sports_matches" in enriched.genres


def test_womens_game_is_not_a_women_only_event() -> None:
    game = _game("events_cup_women.json", 1588146, WOMEN_CUP)
    assert game is not None
    event = build_event(game, WOMEN_CUP, _venues()[6241], _settings())
    assert event is not None
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and "women_only" not in enriched.genres


def test_pinned_hall_gives_its_osm_point() -> None:
    game = _game("events_leumit_p1.json", 1502151)
    assert game is not None
    event = build_event(game, LEUMIT, "היכל הספורט רוממה, חיפה", _settings())
    assert event is not None
    assert (event.venue_name, event.city) == ("היכל הספורט רוממה", "חיפה")
    assert (event.latitude, event.longitude) == (32.7876615, 34.9970586)


def test_womens_cup_game_carries_the_suffix_once() -> None:
    s = _settings()
    rows = _rows("events_cup_women.json")
    games = [parse_game(r, WOMEN_CUP, TZ) for r in rows]
    names = _venues()
    for game in games:
        assert game is not None and game.stage is None
    plain = next(g for g in games if g and "נשים" not in g.host + g.guest)
    plain.venue_id = 6241
    event = build_event(plain, WOMEN_CUP, names[6241], s)
    assert event is not None and event.title.endswith(" (נשים)")
    named = next(g for g in games if g and "נשים" in g.host + g.guest)
    named.venue_id = 6241
    event = build_event(named, WOMEN_CUP, names[6241], s)
    assert event is not None and "(נשים)" not in event.title


def test_hall_in_arab_society_town_is_skipped() -> None:
    game = _game("events_leumit_p1.json", 1502151)
    assert game is not None
    assert build_event(game, LEUMIT, _venues()[17725], _settings()) is None


def test_unknown_hall_fails_that_game() -> None:
    game = _game("events_leumit_p1.json", 1502151)
    assert game is not None
    with pytest.raises(UnknownStadiumError):
        build_event(game, LEUMIT, "אולם שאינו בטבלה, רח' כלשהו 1, עיר", _settings())


def test_row_without_two_teams_is_no_game() -> None:
    row = {"id": 1, "date": "2027-01-05T19:00:00", "title": {"rendered": "הודעה"}, "venues": [6241]}
    assert parse_game(row, LEUMIT, TZ) is None


def test_every_configured_hall_has_a_city() -> None:
    for hall in _settings().venues:
        assert hall.skip or hall.city, hall.match
