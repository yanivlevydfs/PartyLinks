"""home_rails.themes: the home page's row filter chips, each row's themes from its genres, settings and own list."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from partylinks.api import create_app
from partylinks.config import Settings
from partylinks.home_rails.config import HomeRail, HomeRailsSettings, RailTheme
from partylinks.home_rails.themes import row_themes
from tests.test_storage_api import event, seed, settings_for

THEMES = [
    RailTheme(key="soon", he="הערב", en="Tonight", flags=["today"], rows=["now"]),
    RailTheme(key="parties", he="מסיבות", en="Parties", genre=["g_parties"]),
    RailTheme(key="budget", he="חינם", en="Free", flags=["free_entry", "max_price"]),
    RailTheme(key="kids", he="ילדים", en="Kids", genre=["kids"], words=["family"]),
]


def test_a_rows_themes_come_from_its_genres_settings_and_own_list(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    rails = HomeRailsSettings(
        themes=THEMES,
        rows=[
            HomeRail(key="techno", genre=["techno"]),  # g_parties -> electronic -> techno
            HomeRail(key="free_parties", free_entry=True, genre=["g_parties"]),
            HomeRail(key="cheap", max_price=50),
            HomeRail(key="tonight", today=True, genre=["techno", "kids"], theme=["soon"]),  # its own list only
            HomeRail(key="quiz", genre=["quiz_games"]),
        ],
    )
    found = row_themes(rails, settings.enrichment, ["techno", "free_parties", "cheap", "tonight", "quiz", "now", "x"])
    assert found == {
        "techno": ["parties"],
        "free_parties": ["parties", "budget"],
        "cheap": ["budget"],
        "tonight": ["soon"],
        "now": ["soon"],  # a smart row, by the theme's rows
    }  # no theme: "quiz" (quiz_games is in no theme here) and an unknown row


def test_a_rows_theme_must_be_known() -> None:
    with pytest.raises(ValidationError, match="no such theme partys"):
        HomeRailsSettings(themes=THEMES, rows=[HomeRail(key="x", theme=["partys"])])
    with pytest.raises(ValidationError, match="theme keys used twice"):
        HomeRailsSettings(themes=[*THEMES, THEMES[0]])


def test_a_themes_genres_must_be_known(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    rails = HomeRailsSettings(themes=[RailTheme(key="t", he="t", en="t", genre=["tecno"])])
    assert rails.unknown_genres(settings.enrichment) == ["tecno"]


def test_the_rails_response_sends_the_themes_of_its_rows(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    settings.home_rails.themes = THEMES
    settings.home_rails.rows = [HomeRail(key="techno", genre=["techno"]), HomeRail(key="free", free_entry=True)]
    start = datetime.now(UTC).replace(microsecond=0) + timedelta(days=1)
    seed(settings, [event("party", start, source_genres=["techno"])])
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        full = client.get("/events/rails").json()
        compact = client.get("/events/rails", params={"compact": True}).json()
    for body in (full, compact):
        assert body["row_themes"]["techno"] == ["parties"]
        assert body["row_themes"]["free"] == ["budget"]
        # Only the themes some row is in, in chip order: no row of the kids' theme was built.
        keys = [t["key"] for t in body["themes"]]
        assert keys == [t.key for t in THEMES if t.key in keys]
        assert {"parties", "budget"} <= set(keys) and "kids" not in keys
        assert {"key": "parties", "he": "מסיבות", "en": "Parties", "icon": "", "words": []} in body["themes"]


def test_the_sites_own_themes_cover_every_row() -> None:
    settings = Settings()
    rails = settings.home_rails
    found = row_themes(rails, settings.enrichment, [r.key for r in rails.rows])
    assert [r.key for r in rails.rows if r.key not in found] == []
