"""partylinks.films.seret: Seret's new-films list and film pages (fixtures saved on 30.11.2026, windows-1255)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import httpx

from partylinks.films.config import FilmsSettings
from partylinks.films.seret import Listed, dated, decode, fetch, parse_list, parse_movie, release_week

FIXTURES = Path(__file__).parent / "fixtures" / "seret"
TODAY = date(2026, 11, 30)  # a Monday: the cinema week started on Thursday 26.11


def page(name: str) -> str:
    return decode((FIXTURES / name).read_bytes())


def test_parse_list() -> None:
    cards = parse_list(page("newmovies.html"))
    assert len(cards) == 29
    assert cards[0] == Listed(8652, "לראות את הכל", "You Can See Everything", 1, ("תיעודי",))
    by_title = {c.title: c for c in cards}
    assert by_title["סודות פארק הדינוזאורים"].week == 2 and by_title["סודות פארק הדינוזאורים"].genres == ("ילדים",)
    assert by_title["שרק - חגיגות 25 שנה"].mid == 505 and by_title["שרק - חגיגות 25 שנה"].week == 4
    assert (
        by_title["משחקי הרעב: זריחה על האסיף"].english == "The Hunger Games Sunrise on the Reaping"
    )  # whole in the title attribute
    assert {c.week for c in cards} == {1, 2, 3, 4}


def test_parse_movie() -> None:
    # Shrek's 2001 page, dated for its 25th-anniversary release
    assert parse_movie(page("movie_505.html")) == (date(2026, 11, 5), ["ילדים", "אנימציה", "קומדיה"], "Shrek")
    premiere, genres, english = parse_movie(page("movie_8660.html"))
    assert (premiere, genres, english) == (date(2026, 11, 19), ["ילדים", "הרפתקאות"], "Jurassic Pet The Lost Secret")
    assert parse_movie("<html></html>") == (None, [], None)


def test_dates() -> None:
    assert release_week(TODAY) == date(2026, 11, 26)
    assert release_week(date(2026, 11, 26)) == date(2026, 11, 26)  # a Thursday is its own week's
    assert release_week(date(2026, 11, 25)) == date(2026, 11, 19)
    card = Listed(1, "x", None, 3)
    assert dated(card, TODAY, None) == date(2026, 11, 12)  # week 3: two Thursdays back
    assert dated(card, TODAY, date(2026, 11, 13)) == date(2026, 11, 13)  # the page's premiere when it is this one
    assert dated(card, TODAY, date(2001, 6, 28)) == date(2026, 11, 12)  # an old release's date: the week's


def test_fetch_reads_new_films_pages_only() -> None:
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        if "newmovies" in request.url.path:
            return httpx.Response(200, content=(FIXTURES / "newmovies.html").read_bytes())
        mid = request.url.params["MID"]
        if mid == "505":
            return httpx.Response(200, content=(FIXTURES / "movie_505.html").read_bytes())
        return httpx.Response(404)

    known = {c.mid for c in parse_list(page("newmovies.html"))} - {505, 8660}
    cfg = FilmsSettings(seret_delay_seconds=0)
    with httpx.Client(transport=httpx.MockTransport(answer)) as client:
        films = {f.mid: f for f in fetch(cfg, known, TODAY, client=client)}
    assert len(asked) == 3  # the list and the two unknown films' pages
    assert films[505].released == date(2026, 11, 5) and films[505].genres == ["ילדים", "אנימציה", "קומדיה"]
    assert films[8660].released == date(2026, 11, 19) and films[8660].genres == ["ילדים"]  # page 404: the list's
    assert films[8652].released == date(2026, 11, 26) and films[8652].genres == []  # known: stored genres stand
