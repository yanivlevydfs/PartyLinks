"""The Israel Football Association (football.org.il): competition pages and their rounds' game lists.

Fixtures (13.12.2026): the stage selectors of the WINNER league (this season, and last season's with its play-offs),
the State Cup and the Toto Cup pages; the raw ``.asmx`` answers of WINNER rounds 15 (scheduled) and 18 (no ground
yet), the women's league round 9, the State Cup's round ח (Sakhnin's game, a lower-league ground) and the women's
cup round א (byes, no ground); the men's national team's games and one game page's head.
"""

from __future__ import annotations

from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.clubfixtures import UnknownStadiumError
from partylinks.scrapers.ifa import (
    Game,
    IfaSettings,
    build_event,
    full_name,
    menu_seasons,
    national_kickoff,
    parse_national_games,
    parse_round,
    round_html,
    rounds,
)

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "ifa"
PAGE = "https://www.football.org.il/leagues/league/?league_id=40&season_id=28"


def _settings() -> IfaSettings:
    return IfaSettings.model_validate(Settings().sources["ifa"])


def _read(name: str) -> str:
    return (FIXTURES / name).read_text("utf-8")


def _games(name: str, stage: str = "מחזור 15") -> list[Game]:
    return parse_round(round_html(_read(name)), "league40-28-10-15", PAGE, stage)


def test_season_comes_from_the_menu_link() -> None:
    menu = '<a href="/leagues/league/?league_id=40&amp;season_id=28">ליגת WINNER</a>'
    menu += '<a href="/national-cup/?national_cup_id=618&season_id=26">old</a>'
    menu += '<a href="/national-cup/?national_cup_id=618&season_id=28">גביע המדינה</a>'
    menu += '<a href="/totocup/priemerleague/?league_id=625&season_id=28">גביע הטוטו</a>'
    assert menu_seasons(menu) == {("league", 40): 28, ("cup", 618): 28, ("toto", 625): 28}


def test_league_page_offers_every_round_of_every_stage() -> None:
    pairs = rounds(_read("league_40.html"), "league")
    assert len(pairs) == 26  # rounds 1-26: a postponed game keeps its round
    assert {stage.box for stage, _ in pairs} == {"10"}
    assert sorted(r for _, r in pairs) == list(range(1, 27))


def test_play_off_tables_take_their_own_box() -> None:
    pairs = rounds(_read("league_40_2025.html"), "league")
    by_box: dict[str, set[int]] = {}
    for stage, rnd in pairs:
        by_box.setdefault(stage.box, set()).add(rnd)
    assert by_box == {"40": set(range(27, 37)), "30": set(range(27, 34)), "10": set(range(1, 27))}


def test_cup_and_toto_stages_stop_at_the_last_drawn_round() -> None:
    cup = rounds(_read("cup_618.html"), "cup")
    assert [(s.box, r) for s, r in cup][-1] == ("60", 6)
    assert ("10", 4) in [(s.box, r) for s, r in cup]
    toto = rounds(_read("toto_625.html"), "toto")
    assert ("40_50", 1) in [(s.box, r) for s, r in toto] and ("130", 13) in [(s.box, r) for s, r in toto]


def test_round_lists_each_game_with_ground_and_kick_off() -> None:
    games = _games("round_40_15.xml")
    assert len(games) == 7
    derby = next(g for g in games if g.day == date(2026, 12, 21))
    assert (derby.host, derby.guest, derby.ground, derby.clock) == (
        "מכבי חיפה",
        'מכבי ת"א',
        "חיפה אצטדיון סמי עופר",
        time(20, 30),
    )
    assert derby.id == "league40-28-10-15-1005-1061" and not derby.played


def test_game_with_a_ground_becomes_an_event() -> None:
    game = next(g for g in _games("round_40_15.xml") if g.day == date(2026, 12, 18))
    event = build_event(game, "ליגת WINNER", "", _settings(), TZ)
    assert event is not None
    assert event.title == "הפועל ירושלים - הפועל פתח תקווה"
    assert event.start_at == datetime(2026, 12, 18, 14, 0, tzinfo=IL) and event.time_known
    assert (event.venue_name, event.city) == ("אצטדיון טדי", "ירושלים")
    assert (event.latitude, event.longitude) == (31.7511198, 35.1908328)
    assert event.source_genres == ["כדורגל", "ליגת WINNER"]
    assert event.min_price is None and not event.tickets  # the site gives no price
    assert str(event.url) == PAGE


def test_team_named_as_the_clubs_name_it() -> None:
    s = _settings()
    assert full_name('הפועל ק"ש', s.abbreviations, s.team_names) == "עירוני קריית שמונה"
    assert full_name('מכבי  פ"ת', s.abbreviations, s.team_names) == "מכבי פתח תקווה"
    assert full_name("הפ' קטמון ים", s.abbreviations, s.team_names) == "הפועל קטמון ים"
    # The official name with its sponsor or town as OGO, Leaan and the clubs write it (prod, 13.12.2026).
    assert full_name("עירוני דורות טבריה", s.abbreviations, s.team_names) == "עירוני טבריה"
    assert full_name("מכבי הרצליה דיוויד יחזקאל", s.abbreviations, s.team_names) == "מכבי הרצליה"
    assert full_name("מ.ס. כפר קאסם סוהיב", s.abbreviations, s.team_names) == "מ.ס. כפר קאסם"
    # Matched spelled out as well: the site's 'ת"א' is "תל אביב" first.
    assert full_name('בני יהודה ת"א', s.abbreviations, s.team_names) == "בני יהודה"


def test_round_not_scheduled_has_no_ground() -> None:
    games = _games("round_40_18.xml", "מחזור 18")
    assert len(games) == 7
    assert all(g.ground == "" and g.clock is None for g in games)  # "טרם נקבע": the scraper stores none of them


def test_ground_with_hour_not_set_is_dated_only() -> None:
    game = next(g for g in _games("round_40_15.xml") if g.day == date(2026, 12, 18))
    game.clock = None
    event = build_event(game, "ליגת WINNER", "", _settings(), TZ)
    assert event is not None
    assert event.start_at == datetime(2026, 12, 18, 0, 0, tzinfo=IL) and event.time_known is False
    assert "טרם נקבעה" in (event.description or "")


def test_game_at_sakhnin_is_left_out_and_unknown_ground_fails() -> None:
    games = parse_round(round_html(_read("cup_618_60_6.xml")), "cup618-28-60-6", PAGE, "סיבוב ח")
    assert len(games) == 16
    sakhnin = next(g for g in games if g.ground == "סכנין אצטדיון דוחא")
    assert build_event(sakhnin, "גביע המדינה", "", _settings(), TZ) is None
    malachi = next(g for g in games if g.ground == "קרית מלאכי")
    event = build_event(malachi, "גביע המדינה", "", _settings(), TZ)
    assert event is not None and event.city == "קריית מלאכי"
    malachi.ground = "מגרש שלא נמדד"
    with pytest.raises(UnknownStadiumError):
        build_event(malachi, "גביע המדינה", "", _settings(), TZ)


def test_a_ground_named_by_its_town_only_has_the_city_and_no_venue() -> None:
    # Hapoel Ra'anana's women: the site's ground column says "רעננה" for every home game (19.12.2026).
    game = next(g for g in parse_round(round_html(_read("round_637_9.xml")), "league637-28-10-9", PAGE, "מחזור 9"))
    game.ground = "רעננה"
    event = build_event(game, "ליגת העל לנשים", "(נשים)", _settings(), TZ)
    assert event is not None
    assert event.city == "רעננה" and event.venue_name is None
    assert event.latitude is None and event.longitude is None
    game.ground = "ערד"  # a cup game at Arad (20.12.2026): the town only, too
    event = build_event(game, "גביע המדינה", "", _settings(), TZ)
    assert event is not None and event.city == "ערד" and event.venue_name is None
    game.ground = "תל אביב ספורטק צפון מגרש מזרחי"  # a cup game (22.12.2026): a pitch with no measured pin
    event = build_event(game, "גביע המדינה", "", _settings(), TZ)
    assert event is not None and event.city == "תל אביב" and event.venue_name == "ספורטק צפון - המגרש המזרחי"
    assert event.latitude is None and event.longitude is None


def test_byes_are_no_games() -> None:
    games = parse_round(round_html(_read("cup_617_10_1.xml")), "cup617-28-10-1", PAGE, "סיבוב א")
    assert games and all("חופשית" not in (g.host, g.guest) for g in games)
    assert all(g.ground == "" for g in games)


def test_womens_game_is_marked_and_off_map_ground_has_a_city() -> None:
    games = parse_round(round_html(_read("round_637_9.xml")), "league637-28-10-9", PAGE, "מחזור 9")
    assert len(games) == 4
    katamon = next(g for g in games if g.ground == "ירושלים עמק הארזים 2")
    event = build_event(katamon, "ליגת העל לנשים", "(נשים)", _settings(), TZ)
    assert event is not None
    assert event.title == "הפועל קטמון ים - הפועל רעננה (נשים)"
    assert event.city == "ירושלים" and event.latitude is None  # not in OSM: no pin, never the city's centre
    assert event.source_genres == ["כדורגל"]  # "ליגת העל לנשים" is no women-only event


def test_national_team_games_and_kick_off() -> None:
    games = parse_national_games(_read("national_team_3.html"), "https://www.football.org.il")
    home = next(g for g in games if g.id == "national-9389")
    assert (home.host, home.guest, home.day, home.ground, home.played) == (
        "ישראל",
        "בלארוס",
        date(2027, 3, 28),
        "",
        False,
    )
    assert home.url == "https://www.football.org.il/national-team-game/?game_id=9389&national_team_id=3"
    assert any(g.played for g in games)
    assert national_kickoff(_read("national_game_9389.html"), date(2027, 3, 28)) == time(21, 45)
    assert national_kickoff(_read("national_game_9389.html"), date(2027, 3, 29)) is None


def test_empty_or_changed_answer_gives_no_game() -> None:
    assert round_html("<ResponseData></ResponseData>") == ""
    assert parse_round("", "x", PAGE) == []
    assert parse_round("<div class='table_row'><div class='table_col'>x</div></div>", "x", PAGE) == []
    assert rounds("<html></html>", "league") == []
    assert parse_national_games("", "https://www.football.org.il") == []


def test_enrichment_gives_sports_matches() -> None:
    game = next(g for g in _games("round_40_15.xml") if g.day == date(2026, 12, 21))
    event = build_event(game, "ליגת WINNER", "", _settings(), TZ)
    assert event is not None
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and "sports_matches" in enriched.genres
