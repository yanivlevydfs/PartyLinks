"""A home row's full list: GET /events?row=<key> and its page /row/<key> (the row's title opens it)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from partylinks.api import create_app
from partylinks.home_rails.config import HomeRail
from tests.test_storage_api import event, seed, settings_for


def test_row_lists_every_event_of_its_kind(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    settings.home_rails.rows = [
        HomeRail(key="techno", genre=["techno"]),
        HomeRail(key="soon", genre=["techno"], days=7),
        HomeRail(key="all"),
    ]
    settings.home_rails.exclude_genres = ["cinema"]
    now = datetime.now(UTC).replace(microsecond=0)
    seed(settings, [
        event("near", now + timedelta(days=2), title="Near", source_genres=["techno"]),
        event("far", now + timedelta(days=60), title="Far", source_genres=["techno"]),
        event("film", now + timedelta(days=2), title="Jaws", source_genres=["cinema"]),
    ])  # fmt: skip
    with TestClient(create_app(settings, start_scheduler=False)) as client:

        def ids(**params: str) -> set[str]:
            answer = client.get("/events", params=params)
            assert answer.status_code == 200, answer.text
            return {e["id"] for e in answer.json()["items"]}

        assert ids(row="techno") == {"test:near", "test:far"}  # past the row's own month
        assert ids(row="soon") == {"test:near"}  # a row about the coming days keeps them
        assert ids(row="all") == {"test:near", "test:far"}  # the genres no row shows
        assert ids(row="techno", q="Far") == {"test:far"}  # the visitor's own filter, within the row
        assert ids(row="new_today") == {"test:near"}  # a smart row
        assert ids(row="nothing") == set()  # never every event
        counts = client.get("/categories", params={"row": "all", "lists": "false"}).json()["genres"]
        assert "cinema" not in {g["value"] for g in counts}


def test_every_configured_row_lists(tmp_path: Path) -> None:
    """settings.yaml's own rows and the smart ones: each one's query runs."""
    from partylinks.config import Settings
    from partylinks.smartrails.rails import SMART_ROWS

    settings = settings_for(tmp_path)
    real = Settings()
    assert len(real.home_rails.rows) > 50, "settings.yaml is read"
    settings.home_rails, settings.enrichment = real.home_rails, real.enrichment
    settings.holiday_pages = real.holiday_pages
    seed(settings, [event("a", datetime.now(UTC) + timedelta(days=1), source_genres=["techno"])])
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        for key in [*(r.key for r in settings.home_rails.rows), *SMART_ROWS]:
            assert client.get("/events", params={"row": key}).status_code == 200, key


def test_row_page_is_served_and_not_indexed(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    settings.home_rails.rows = [HomeRail(key="techno", genre=["techno"])]
    seed(settings, [event("a", datetime.now(UTC) + timedelta(days=1), source_genres=["techno"])])
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        page = client.get("/row/techno")
        if page.headers["content-type"].startswith("text/html"):  # the web app is built here
            assert page.status_code == 200 and "noindex" in page.text
            assert client.get("/row/new_today").status_code == 200
            assert client.get("/row/no-such-row").status_code == 404
        assert "/row/" in client.get("/robots.txt").text
