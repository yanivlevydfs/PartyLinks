"""home_rails.exclude_genres: no home row shows those genres, the smart rows (revealed today...) included."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from partylinks.api import create_app
from partylinks.home_rails.config import HomeRail
from tests.test_storage_api import event, seed, settings_for


def test_excluded_genres_reach_no_row(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    settings.home_rails.rows = [HomeRail(key="all"), HomeRail(key="movies", genre=["cinema"])]
    settings.home_rails.exclude_genres = ["cinema"]
    start = datetime.now(UTC).replace(microsecond=0) + timedelta(days=1)
    seed(settings, [
        event("film", start, title="Jaws", source_genres=["cinema"]),
        event("party", start, source_genres=["techno"]),
    ])  # fmt: skip
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        rails = client.get("/events/rails").json()["rails"]
        assert client.get("/events", params={"genre": "cinema"}).json()["total"] == 1  # still on the site
    assert [e["id"] for e in rails["all"]] == ["test:party"]
    assert not rails.get("movies")
    assert rails.get("new_today"), "the smart row of events revealed today is built"
    assert all(e["id"] != "test:film" for cards in rails.values() for e in cards)


def test_excluded_genres_must_be_known(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    settings.home_rails.exclude_genres = ["cinemma"]
    assert settings.home_rails.unknown_genres(settings.enrichment) == ["cinemma"]
