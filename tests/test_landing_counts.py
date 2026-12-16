"""Landing-page counts (``genre_counts`` / ``city_genre_counts``): the database does the counting,
over the primary (shown) copy only, and a sub-genre event also counts for its parent genre."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from partylinks import seo
from partylinks.config import Settings
from partylinks.db import Database, EventRow
from partylinks.seo import city_genre_counts, genre_counts
from tests.test_storage_api import event, seed, settings_for


def _seed_eighties(tmp_path: Path, primary: int, duplicates: int) -> tuple[Settings, Database]:
    """``primary`` shown 80s parties plus ``duplicates`` repeats of one show (not the shown copy)."""
    settings = settings_for(tmp_path)
    tz = ZoneInfo(settings.timezone)
    future = datetime.now(tz) + timedelta(days=2)
    total = primary + duplicates
    db = seed(settings, [event(str(i), future + timedelta(days=i), title=f"מסיבת שנות ה-80 {i}") for i in range(total)])
    with db.session() as session:
        rows = session.query(EventRow).order_by(EventRow.id).all()
        for row in rows[primary:]:  # the extras are the non-primary copies dedup would hide
            row.is_primary = False
        session.commit()
    return settings, db


def test_genre_counts_count_the_shown_copy_only_and_include_the_parent_genre(tmp_path: Path) -> None:
    settings, db = _seed_eighties(tmp_path, primary=3, duplicates=2)
    with db.session() as session:
        counts = genre_counts(session, settings)
    assert counts["eighties"] == 3  # the 3 primary, not all 5
    assert counts["throwback"] == 3  # the parent genre, once per event (not inflated by the array holding both)
    assert "nineties" not in counts


def test_a_page_that_only_crossed_the_threshold_on_duplicates_does_not_appear(tmp_path: Path) -> None:
    # Two real 80s parties plus two duplicates: four rows, but a thin page of two must not show.
    settings, db = _seed_eighties(tmp_path, primary=2, duplicates=2)
    with db.session() as session:
        counts = genre_counts(session, settings)
    assert "eighties" not in counts and "throwback" not in counts  # 2 < genre_page_min (3)


def test_city_genre_counts_count_the_shown_copy_only_and_include_the_parent_genre(tmp_path: Path) -> None:
    settings, db = _seed_eighties(tmp_path, primary=3, duplicates=2)
    with db.session() as session:
        row = session.query(EventRow.city).filter(EventRow.city.is_not(None)).first()
        assert row is not None and row[0] is not None
        city: str = row[0]
        by_city = city_genre_counts(session, settings)
    assert by_city[city]["eighties"] == 3
    assert by_city[city]["throwback"] == 3


def test_an_event_page_does_not_count_the_genres_again(tmp_path: Path) -> None:
    """Counted afresh for every event page in both languages: 315 ms of its build (production, 16.12.2026), so the
    crawlers' build slots were taken and the rest got "busy"."""
    from sqlalchemy import event as sa_event

    settings, db = _seed_eighties(tmp_path, primary=3, duplicates=0)
    asked: list[str] = []
    sa_event.listen(db.engine, "before_cursor_execute", lambda c, cur, stmt, *_: asked.append(stmt))
    with db.session(write=False) as session:
        codes = [code for code, in session.query(EventRow.code).all() if code]
        for lang in ("he", "en"):
            for code in codes:
                assert seo.event_page(session, settings, lang, code) is not None
    assert len(codes) == 3
    grouped = [q for q in asked if "GROUP BY events.genres" in q]
    assert len(grouped) == 1
    # No list is read row by row: every read of all upcoming events is a count.
    assert not [q for q in asked if q.startswith(("SELECT events.city \n", "SELECT events.area \n", "SELECT events.country \n"))]


def test_one_request_counts_and_the_others_get_the_last_answer() -> None:
    store, counted, release = seo._facets(), [], threading.Event()

    def slow() -> str:
        counted.append(1)
        release.wait(5)
        return "new"

    key = ("test",)
    store.items[key] = (time.monotonic() - 120, "old")  # expired
    first = threading.Thread(target=seo._facet, args=(key, slow))
    first.start()
    while not counted:
        time.sleep(0.01)
    assert seo._facet(key, slow) == "old" and len(counted) == 1  # served at once, not counted a second time
    release.set()
    first.join(5)
    assert seo._facet(key, slow) == "new" and len(counted) == 1


def test_the_first_answer_is_counted_once_for_all_who_wait() -> None:
    counted: list[int] = []

    def slow() -> int:
        counted.append(1)
        time.sleep(0.2)
        return 7

    answers: list[int] = []
    threads = [threading.Thread(target=lambda: answers.append(seo._facet(("cold",), slow))) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert answers == [7] * 8 and len(counted) == 1


def test_a_count_that_fails_is_tried_again() -> None:
    import pytest

    def fails() -> int:
        raise RuntimeError("database away")

    with pytest.raises(RuntimeError):
        seo._facet(("fails",), fails)
    assert seo._facet(("fails",), lambda: 1) == 1  # its lock was released

