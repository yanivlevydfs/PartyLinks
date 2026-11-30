"""partylinks.films.releases: each film's release date (chains first, then Seret, then the stored one), kids'
flag and card titles, from the listings of 30.11.2026."""

from __future__ import annotations

from datetime import date

from partylinks.films.releases import resolve
from partylinks.films.seret import Film
from partylinks.films.store import Listing


def listing(title: str, source: str, released: date | None = None, **fields: object) -> Listing:
    item = Listing(key=title.strip().lower(), title=title, sources={source}, **fields)  # type: ignore[arg-type]
    if released:
        item.released[source] = released
    return item


def by_key(found: list[Listing], seret: list[Film] | None = None, before: dict | None = None) -> dict:
    return {r.key: r for r in resolve(found, seret or [], before)}


def test_chain_dates_reach_every_chain() -> None:
    out = by_key([
        listing("פגוש את הכלה", "cinemacity", date(2026, 11, 26), english={"Focker In-Law"}),
        listing("פגוש את הכלה-מדובב לרוסית", "cinemacity", date(2026, 11, 26)),
        listing("פגוש את הכלה מדובב לרוסית ЗНАКОМСТВО С ФАКЕРАМИ:", "hotcinema"),
        listing("ЗНАКОМСТВО С ФАКЕРАМИ: НОВАЯ ГЛАВА - Foc", "planet", date(2026, 11, 27)),  # its own film: no match
        listing("נמר של נייר", "hotcinema"),
        listing("נמר של נייר", "planet", date(2026, 11, 26)),
    ])  # fmt: skip
    bride = out["פגוש את הכלה"]
    assert (bride.released, bride.dated_by) == (date(2026, 11, 26), "cinemacity")
    hot = out["פגוש את הכלה מדובב לרוסית знакомство с факерами:"]
    assert hot.film == bride.film and hot.released == bride.released
    assert not hot.shown and not out["פגוש את הכלה-מדובב לרוסית"].shown  # a foreign dub never names the card
    assert not out["знакомство с факерами: новая глава - foc"].shown  # no Hebrew title: no card
    assert out["נמר של נייר"].released == date(2026, 11, 26)


def test_seret_dates_what_no_chain_dates() -> None:
    seret = [Film(8655, "וולפגנג", "Wolfgang", date(2026, 11, 19), ["דרמה"]),
             Film(8660, "סודות פארק הדינוזאורים", "Jurassic Pet The Lost Secret", date(2026, 11, 19), ["ילדים"])]  # fmt: skip
    out = by_key([
        listing("וולפגנג", "lev"),
        listing("סודות פארק הדינוזאורים מדובב לעברית", "hotcinema"),
        listing('לראות את הכל  (ה"ק)', "cinematheque_jlm"),  # neither Seret here nor a chain: undated
        listing("סינמה נוסטלגיה - נשק קטלני", "hotcinema"),  # a classic: never new
    ], seret)  # fmt: skip
    assert (out["וולפגנג"].released, out["וולפגנג"].dated_by) == (date(2026, 11, 19), "seret")
    dino = out["סודות פארק הדינוזאורים מדובב לעברית"]
    assert dino.released == date(2026, 11, 19) and dino.kids and dino.shown
    assert out['לראות את הכל  (ה"ק)'].released is None
    assert out["סינמה נוסטלגיה - נשק קטלני"].released is None


def test_chain_date_beats_seret_and_stored_one_stays() -> None:
    seret = [Film(505, "שרק - חגיגות 25 שנה", "Shrek", date(2026, 11, 6), ["ילדים", "אנימציה"])]
    out = by_key([listing("שרק אנגלית - חגיגות 25 שנה", "hotcinema"),
                  listing("שרק-חגיגות 25 שנה!-מדובב", "cinemacity", date(2026, 11, 5))], seret)  # fmt: skip
    assert {(r.released, r.dated_by, r.kids) for r in out.values()} == {(date(2026, 11, 5), "cinemacity", True)}
    # Cinema City stopped listing it and Seret's list is past it: the title's stored date stands.
    out = by_key([listing("האודיסאה", "lev")], before={"האודיסאה": (date(2026, 7, 16), "planet")})
    assert (out["האודיסאה"].released, out["האודיסאה"].dated_by) == (date(2026, 7, 16), "planet")


def test_kids_by_any_chain() -> None:
    out = by_key([
        listing("יער פרא", "cinemacity", date(2026, 11, 12), genres={"אנימציה"}, max_age=12),
        listing("יער פרא", "hotcinema"),
        listing("פגוש את הכלה", "cinemacity", date(2026, 11, 26), genres={"קומדיה"}, max_age=9),
        listing("ריי גאן", "cinemacity", date(2026, 12, 3), genres={"מדע בדיוני,אנימציה"}, max_age=16),
        listing("מרגלים מהאגדות", "planet", date(2026, 9, 24), genres={"animation", "family"}),
    ])  # fmt: skip
    assert out["יער פרא"].kids and out["מרגלים מהאגדות"].kids
    assert not out["פגוש את הכלה"].kids and not out["ריי גאן"].kids


def test_a_live_show_in_a_hall_is_no_film() -> None:
    """Cinema City's live shows (רעותי, היי סקול דרמה) were dated and could name a card (30.11.2026): undated and
    never a card, whatever date an earlier run stored or Seret gives the same title."""
    seret = [Film(9, "רעותי הילדה הישראלית", None, date(2026, 11, 30), ["ילדים"])]
    show = listing("רעותי הילדה הישראלית – תעלומה בשכונה", "cinemacity", date(2026, 11, 30), live=True)
    out = by_key([show], seret, before={show.key: (date(2026, 11, 30), "cinemacity")})
    assert (out[show.key].released, out[show.key].dated_by, out[show.key].shown) == (None, None, False)
    film = listing("נמר של נייר", "cinemacity", date(2026, 11, 26))
    assert by_key([film])[film.key].shown  # a film beside it is untouched
