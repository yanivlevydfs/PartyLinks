"""The home rows of new films (home_rails.films): films only, every chain, one card per film, recent releases only,
newest first; and the kids' row."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from partylinks.api import create_app
from partylinks.films import jobs, release_day, store
from partylinks.films.seret import Film
from partylinks.home_rails.config import HomeRail
from partylinks.models import ScrapedEvent
from tests.test_storage_api import event, seed, settings_for

EXCLUDE = ["theatre", "live_show", "stand_up", "lectures", "classical_opera", "festival", "sport"]


def film(event_id: str, start: datetime, title: str, released: date | None, **fields: Any) -> ScrapedEvent:
    extra = {"released": released.isoformat()} if released else {}
    return event(event_id, start, **{"title": title, "source_genres": ["cinema"], "extra": extra, **fields})


def rails_of(
    tmp_path: Path, events: list[ScrapedEvent], seret: list[Film] | None = None
) -> dict[str, list[dict[str, Any]]]:
    settings = settings_for(tmp_path)
    settings.home_rails.rows = [
        HomeRail(key="all"),
        HomeRail(key="new_films", new_films=28, exclude=EXCLUDE),
        HomeRail(key="new_kids_films", new_films=28, kids_films=True, exclude=EXCLUDE),
    ]
    settings.home_rails.exclude_genres = ["cinema"]
    db = seed(settings, events)
    with db.session() as session:
        store.save_seret(session, seret or [])
    jobs.refresh(db, settings, read_seret=False)  # the worker's films job
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        return client.get("/events/rails").json()["rails"]


def test_new_films_row(tmp_path: Path) -> None:
    today = datetime.now(ZoneInfo("Asia/Jerusalem")).date()
    soon = datetime.now(UTC).replace(microsecond=0) + timedelta(days=1)
    rails = rails_of(tmp_path, [
        # One film in two branches and its 3D copy at another chain (undated there): one card, the nearest,
        # dated by the chain that dates it.
        film("a-glilot", soon + timedelta(hours=2), "נמר של נייר", today - timedelta(days=4)),
        film("a-ashdod", soon, "נמר של נייר", today - timedelta(days=4)),
        film("a-dubbed", soon - timedelta(hours=1), "נמר של נייר 3D", None),  # the nearest
        film("newest", soon, "שעתיד לבוא", today - timedelta(days=1)),
        film("today", soon, "פגוש את הכלה", today),
        # Cinema City's dubs in other languages are the same film: one card, never named by a foreign dub.
        film("today-ru", soon - timedelta(hours=2), "פגוש את הכלה-מדובב לרוסית", today),
        film("today-fr", soon + timedelta(hours=3), "פגוש את הכלה-מדובב לצרפתית", today),
        film("old", soon, "האודיסאה", today - timedelta(days=60)),  # running for two months: not new
        film("coming", soon + timedelta(days=4), "עצום!", today + timedelta(days=4)),  # not released yet
        film("undated", soon, "סרט של לב בלבד", None),  # no chain and no Seret dates it: left out
        # What cinema halls host besides films, dated by the chain all the same: never in the row.
        film("show", soon, "יאיר יעקבי סטנדאפ", today - timedelta(days=2), source_genres=["cinema", "stand up"]),
        film("opera", soon, "אופרה בשלייקס", today - timedelta(days=2), source_genres=["cinema", "אופרה"]),
        event("party", soon, source_genres=["techno"], extra={"released": (today - timedelta(days=2)).isoformat()}),
    ])  # fmt: skip
    row = rails["new_films"]
    assert [e["id"] for e in row] == ["test:today", "test:newest", "test:a-dubbed"]  # newest release first
    assert [e["released"] for e in row] == [
        today.isoformat(),
        (today - timedelta(days=1)).isoformat(),
        (today - timedelta(days=4)).isoformat(),
    ]
    assert all("cinema" in e["genres"] for e in row)
    assert not rails.get("new_kids_films")  # none of them a kids' film
    # The other rows still show no film (home_rails.exclude_genres), only the party.
    assert [e["id"] for e in rails["all"]] == ["test:party"]
    assert all(e.get("released") is None for e in rails["all"])


def test_every_chain_and_the_kids_row(tmp_path: Path) -> None:
    """Films only Lev, HOT, Movieland or a cinematheque show, dated by Seret or by another chain's listing."""
    today = datetime.now(ZoneInfo("Asia/Jerusalem")).date()
    soon = datetime.now(UTC).replace(microsecond=0) + timedelta(days=1)
    week = today - timedelta(days=5)
    rails = rails_of(
        tmp_path,
        [
            film("lev", soon, "וולפגנג", None, source="lev"),  # Seret dates it
            film("jlm", soon - timedelta(hours=1), 'לראות את הכל  (ה"ק)', None, source="cinematheque_jlm"),
            film("cc-all", soon, "לראות את הכל", week, source="cinemacity"),  # dates the cinematheque's too
            film("hot", soon - timedelta(hours=1), "לאן لوين", None, source="hotcinema"),
            film("planet", soon, "לאן", week, source="planet"),
            film("ru", soon - timedelta(hours=3), "СКРУДЖ - Ebenezer", week, source="planet"),  # no Hebrew: no card
            film(
                "cc-scrooge",
                soon,
                "סקרוג'",
                week,
                source="cinemacity",
                extra={"released": week.isoformat(), "original_title": "Ebenezer"},
            ),
            film("dino", soon, "סודות פארק הדינוזאורים מדובב לעברית", None, source="hotcinema"),
            film(
                "ml",
                soon,
                "פיניק להציל את המפלצות (מדובב)",
                today - timedelta(days=40),
                source="movieland",
                extra={"movie_genres": ["ילדים", "אנימציה"], "released": (today - timedelta(days=40)).isoformat()},
            ),
            film("classic", soon, "סינמה נוסטלגיה - נשק קטלני", None, source="hotcinema"),  # never dated: out
        ],
        seret=[
            Film(8655, "וולפגנג", "Wolfgang", today - timedelta(days=10), ["דרמה"]),
            Film(8660, "סודות פארק הדינוזאורים", "Jurassic Pet The Lost Secret", today - timedelta(days=10), ["ילדים"]),
        ],
    )
    row = rails["new_films"]
    # Named by a plain title: Cinema City's and Planet's copies, not the cinematheque's "(ה"ק)" or HOT's "لوين".
    assert sorted(e["id"] for e in row) == [
        "cinemacity:cc-all", "cinemacity:cc-scrooge", "hotcinema:dino", "lev:lev", "planet:planet"
    ]  # fmt: skip
    assert {e["title"] for e in row} >= {"וולפגנג", "לאן", "סודות פארק הדינוזאורים מדובב לעברית"}
    assert [e["id"] for e in rails["new_kids_films"]] == ["hotcinema:dino"]  # the Movieland one is 40 days old


def test_new_films_row_hides_without_films(tmp_path: Path) -> None:
    soon = datetime.now(UTC).replace(microsecond=0) + timedelta(days=1)
    rails = rails_of(tmp_path, [event("party", soon, source_genres=["techno"])])
    assert not rails.get("new_films") and not rails.get("new_kids_films")


def test_release_day() -> None:
    assert release_day("2026-11-26T00:00:00") == "2026-11-26"
    assert release_day("2026-11-26") == "2026-11-26"
    assert release_day(None) is None
    assert release_day("soon") is None
