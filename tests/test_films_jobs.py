"""partylinks.films.jobs / store: the refresh writes every cinema listing title's film into ``film_titles``."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select

from partylinks.films import jobs, store
from partylinks.films.seret import Film
from partylinks.models import ScrapedEvent
from tests.test_storage_api import event, seed, settings_for


def screening(event_id: str, title: str, source: str, start: datetime, **extra: Any) -> ScrapedEvent:
    return event(event_id, start, title=title, source=source, source_genres=["cinema"], extra=extra)


def test_refresh_writes_each_title_film(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    soon = datetime.now(UTC).replace(microsecond=0) + timedelta(days=1)
    db = seed(settings, [
        screening("cc-1", "פגוש את הכלה", "cinemacity", soon, released="2026-11-26", original_title="Focker In-Law"),
        screening("cc-2", "פגוש את הכלה-מדובב לרוסית", "cinemacity", soon, released="2026-11-26"),
        screening("hot-1", "פגוש את הכלה מדובב לרוסית ЗНАКОМСТВО С ФАКЕРАМИ:", "hotcinema", soon),
        screening("lev-1", "וולפגנג", "lev", soon, english_title="Wolfgang"),
        screening("ml-1", "פיניק להציל את המפלצות (מדובב)", "movieland", soon, movie_genres=["ילדים", "אנימציה"]),
        screening("old", "האודיסאה", "planet", soon - timedelta(days=3), released="2026-07-16"),  # over: not read
        event("party", soon, source_genres=["techno"]),  # no film
    ])  # fmt: skip
    with db.session() as session:
        store.save_seret(session, [Film(8655, "וולפגנג", "Wolfgang", date(2026, 11, 19), ["דרמה"])])
    assert jobs.refresh(db, settings, read_seret=False) == 5
    with db.session(write=False) as session:
        rows = {
            r.title: r for r in session.scalars(select(store.FilmTitleRow))
        }  # SQL lowers the key (its locale's way)
    assert set(rows) == {
        "פגוש את הכלה",
        "פגוש את הכלה-מדובב לרוסית",
        "פגוש את הכלה מדובב לרוסית ЗНАКОМСТВО С ФАКЕРАМИ:",
        "וולפגנג",
        "פיניק להציל את המפלצות (מדובב)",
    }
    bride = rows["פגוש את הכלה"]
    assert (bride.film, bride.released, bride.dated_by, bride.shown) == (
        "פגוש את הכלה",
        date(2026, 11, 26),
        "cinemacity",
        True,
    )
    assert rows["פגוש את הכלה מדובב לרוסית ЗНАКОМСТВО С ФАКЕРАМИ:"].film == "פגוש את הכלה"
    assert not rows["פגוש את הכלה-מדובב לרוסית"].shown
    assert (rows["וולפגנג"].released, rows["וולפגנג"].dated_by) == (date(2026, 11, 19), "seret")
    finnik = rows["פיניק להציל את המפלצות (מדובב)"]
    assert finnik.kids and finnik.released is None  # nothing dates it
    assert rows["וולפגנג"].sources == ["lev"]


def test_save_seret_keeps_the_first_date_but_takes_a_rerelease(tmp_path: Path) -> None:
    db = seed(settings_for(tmp_path), [])
    with db.session() as session:
        store.save_seret(session, [Film(505, "שרק", "Shrek", date(2025, 6, 1), ["ילדים"])])
    with db.session() as session:  # a week later Seret's list (lagging) dates it a week on: the first date stays
        store.save_seret(session, [Film(505, "שרק", None, date(2025, 6, 8), [])])
    with db.session(write=False) as session:
        assert [(f.released, f.genres, f.english) for f in store.seret_films(session)] == [
            (date(2025, 6, 1), ["ילדים"], "Shrek")
        ]
    with db.session() as session:  # its 25th-anniversary release
        store.save_seret(session, [Film(505, "שרק - חגיגות 25 שנה", None, date(2026, 11, 5), [])])
    with db.session(write=False) as session:
        assert [f.released for f in store.seret_films(session)] == [date(2026, 11, 5)]
        assert store.last_listed(session) is not None
