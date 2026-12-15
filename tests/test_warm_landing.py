"""The busiest landing pages are read every few hours, so no visitor waits for a cold build (partylinks.warm_landing)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from partylinks.api import create_app
from partylinks.warm_landing import landing_paths, read_all
from tests.test_landing_counts import _seed_eighties


def test_only_pages_that_exist_are_read_and_each_once(tmp_path: Path) -> None:
    settings, db = _seed_eighties(tmp_path, primary=12, duplicates=0)
    with db.session() as session:
        paths = landing_paths(session, settings, 60)
        assert landing_paths(session, settings, 3) == paths[:3]
    assert "/genre/eighties" in paths and any(p.startswith("/city/") for p in paths)
    assert len(paths) == len(set(paths))
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        for path in paths:
            assert client.get(path).status_code == 200, path


def test_no_events_no_pages(tmp_path: Path) -> None:
    settings, db = _seed_eighties(tmp_path, primary=1, duplicates=0)
    with db.session() as session:
        assert landing_paths(session, settings, 60) == []


def test_a_busy_answer_is_tried_again_and_a_failure_does_not_stop_the_rest() -> None:
    asked: list[str] = []

    async def get(path: str) -> SimpleNamespace:
        asked.append(path)
        if path == "/broken":
            raise RuntimeError("no page")
        return SimpleNamespace(status_code=503 if path == "/full" or asked == ["/busy"] else 200)

    assert asyncio.run(read_all(["/busy", "/broken", "/full", "/ok"], get, pause=0)) == 2
    assert asked == ["/busy", "/busy", "/broken", "/full", "/full", "/full", "/ok"]
