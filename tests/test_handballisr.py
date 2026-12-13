"""The Israel Handball Association (handballisr.co.il): the boards page and a competition's round pages.

Fixtures (13.12.2026): ``/boards.asp`` (the season's competitions by level, men's and women's columns), the WINNER
league's round 14 (coming games with their hours), the National League's round 7 (three games played on 13.12 with
a score, a coming one in Savyon), the WINNER State Cup's quarter-final (every tie still has a team not drawn), the
National State Cup's semi-final (teams and hall not set) and the women's league's round 11.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.clubfixtures import Stadium, UnknownStadiumError
from partylinks.scrapers.handballisr import (
    Competition,
    HandballSettings,
    build_event,
    parse_boards,
    parse_round,
    rounds,
    stage_label,
)

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "handballisr"
WINNER = Competition(id=11554, name="WINNER", level="על")
LEUMIT = Competition(id=11584, name="לאומית גברים", level="לאומית")
CUP = Competition(id=11636, name="גביע המדינה WINNER", level="על")
CUP_LEUMIT = Competition(id=11635, name='גביע המדינה ע"ש ישראל ברנר', level="לאומית")
WOMEN = Competition(id=11558, name="ליגת על אתנה נשים", level="על", women=True)
URL = "https://handballisr.co.il/League.asp?LeagueId=1&cYear=2027&SelectedGN=1"


def _settings() -> HandballSettings:
    return HandballSettings.model_validate(Settings().sources["handballisr"])


def _page(name: str) -> str:
    return (FIXTURES / name).read_text("utf-8")


def _games(name: str, comp: Competition, value: str = "1", label: str = "1"):
    return parse_round(_page(name), comp, value, stage_label(label), URL)


def test_boards_give_the_season_and_the_senior_competitions_by_column() -> None:
    season, comps = parse_boards(_page("boards.html"), ["על", "לאומית", "ארצית", "גביע הליגה"])
    assert season == 2027
    by_id = {c.id: c for c in comps}
    assert by_id[11554].name == "WINNER" and not by_id[11554].women
    assert by_id[11558].women and by_id[11555].women  # the women's column: the league and the league cup
    assert by_id[11637].level == "ארצית"
    assert 11573 not in by_id  # a youth league (נוער) is not read
    assert {11628, 11629, 11630, 11631} <= set(by_id)  # the league cup's groups


def test_rounds_and_stage_names() -> None:
    assert rounds(_page("winner_r14.html"))[0] == ("1", "1")
    assert len(rounds(_page("winner_r14.html"))) == 26
    assert stage_label("14") == "מחזור 14"
    assert stage_label("רבע גמר") == "רבע גמר"
    assert ("19", "רבע גמר") in rounds(_page("state_cup_winner_r19.html"))


def test_coming_game_with_its_hour() -> None:
    games = _games("winner_r14.html", WINNER, "14", "14")
    game = games[0]
    assert (game.host, game.guest) == ("מכבי אבישי קרית מוצקין", "מכבי עירוני רחובות")
    assert game.hall == "גושן- קרית מוצקין" and not game.played and game.stage == "מחזור 14"
    hall = Stadium(match=game.hall, venue_name="אולם גושן", city="קריית מוצקין", latitude=32.8, longitude=35.08)
    s = _settings().model_copy(update={"venues": [hall]})
    event = build_event(game, WINNER, s, TZ)
    assert event is not None
    assert event.title == "מכבי אבישי קרית מוצקין - מכבי עירוני רחובות"
    assert event.start_at == datetime(2027, 1, 15, 14, 30, tzinfo=IL) and event.time_known
    assert event.venue_name == "אולם גושן" and event.city == "קריית מוצקין"
    assert event.source_genres == ["כדוריד", "WINNER"]
    assert event.min_price is None and not event.tickets
    assert len({g.id for g in games}) == len(games)


def test_played_games_are_marked() -> None:
    games = _games("leumit_r7.html", LEUMIT, "7", "7")
    played = [g for g in games if g.played]
    assert played and all(g.day.year == 2026 for g in played)
    assert any(not g.played and g.hall == "סביון" for g in games)


def test_undrawn_ties_are_left_out_and_no_hour_is_dated_only() -> None:
    # The quarter-final's four rows each still have a "-" team (not drawn): no game yet.
    assert _games("state_cup_winner_r19.html", CUP, "19", "רבע גמר") == []
    game = replace(_games("winner_r14.html", WINNER)[0], clock=None)
    event = build_event(game, WINNER, _settings(), TZ)
    assert event is not None and not event.time_known
    assert event.start_at == datetime(2027, 1, 15, tzinfo=IL) and "טרם נקבעה" in (event.description or "")


def test_semi_final_not_set_gives_no_game() -> None:
    assert _games("state_cup_leumit_r20.html", CUP_LEUMIT, "20", "חצי גמר") == []


def test_women_game_title_and_no_women_only_genre() -> None:
    game = next(g for g in _games("women_r11.html", WOMEN, "11", "11") if not g.played)
    event = build_event(game, WOMEN, _settings(), TZ)
    assert event is not None and event.title.endswith(" (נשים)")
    assert event.source_genres == ["כדוריד"]
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and "women_only" not in enriched.genres
    assert "sports_matches" in enriched.genres


def test_every_hall_of_the_fixtures_is_in_the_table() -> None:
    s = _settings()
    for name, comp in (
        ("winner_r14.html", WINNER),
        ("leumit_r7.html", LEUMIT),
        ("state_cup_winner_r19.html", CUP),
        ("women_r11.html", WOMEN),
    ):
        for game in _games(name, comp):
            if game.hall not in ("", "-", "טרם נקבע"):
                assert build_event(game, comp, s, TZ) is not None


def test_unknown_hall_fails_that_game_and_arab_town_is_skipped() -> None:
    game = _games("winner_r14.html", WINNER)[0]
    with pytest.raises(UnknownStadiumError):
        build_event(game, WINNER, _settings().model_copy(update={"venues": []}), TZ)
    skip = _settings().model_copy(update={"venues": [Stadium(match=game.hall, skip=True)]})
    assert build_event(game, WINNER, skip, TZ) is None


def test_changed_page_gives_no_games() -> None:
    assert parse_round("<html><body>שגיאה</body></html>", WINNER, "1", None, URL) == []
    assert parse_boards("<html></html>", ["על"]) == (None, [])
