"""Landing-page counts (``genre_counts`` / ``city_genre_counts``): the database does the counting,
over the primary (shown) copy only, and a sub-genre event also counts for its parent genre."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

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
