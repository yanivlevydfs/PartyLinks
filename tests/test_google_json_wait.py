"""Googlebot renders our pages, so the JSON its page asks for waits a little for a build slot (15.12.2026: 20 of 96 such
calls got a 503 at once and the page Google saw had an error for its list). So do the AI assistants' search indexes, on a
slot of their own. Every other crawler still never waits."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from partylinks.api import create_app
from tests.test_storage_api import settings_for

GOOGLE = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
BING = "Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)"
APPLE = "Mozilla/5.0 (Macintosh) Safari/605.1.15 (Applebot/0.1; +http://www.apple.com/go/applebot)"
OPENAI = "Mozilla/5.0 (compatible; OAI-SearchBot/1.0; +https://openai.com/searchbot)"


@pytest.mark.parametrize(("agent", "status"), [(GOOGLE, 200), (BING, 503)])
def test_only_google_waits_for_the_search_slot(tmp_path: Path, agent: str, status: int) -> None:
    app = create_app(settings_for(tmp_path), start_scheduler=False)
    with TestClient(app) as client:
        slot = app.state.build_gate.search
        assert slot.acquire(timeout=5)  # another search engine is building
        threading.Timer(1, slot.release).start()
        started = time.monotonic()
        answer = client.get("/events?q=nothing-cached", headers={"user-agent": agent})
        took = time.monotonic() - started
    assert answer.status_code == status
    assert took >= 0.5 if status == 200 else took < 0.9


@pytest.mark.parametrize("agent", [OPENAI, APPLE])
def test_an_assistants_search_has_a_slot_of_its_own_and_waits_for_it(tmp_path: Path, agent: str) -> None:
    app = create_app(settings_for(tmp_path), start_scheduler=False)
    with TestClient(app) as client:
        gate = app.state.build_gate
        assert gate.search.acquire(timeout=5)  # Google is building: not in its way
        assert client.get("/events?q=one", headers={"user-agent": agent}).status_code == 200
        assert gate.ai_search.acquire(timeout=5)  # another assistant's index is building: it waits
        threading.Timer(0.5, gate.ai_search.release).start()
        assert client.get("/events?q=two", headers={"user-agent": agent}).status_code == 200
        places = app.state.settings.api.ai_waiting_max  # every waiting place is free again
        assert all(gate.patient.acquire(blocking=False) for _ in range(places)) and not gate.patient.acquire(blocking=False)
        assert gate.ai_search.acquire(timeout=5)  # busy, and no place to wait in: the quick 503
        assert client.get("/events?q=three", headers={"user-agent": agent}).status_code == 503


def test_google_gets_the_503_when_the_slot_stays_busy(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    settings.api.google_json_wait_seconds = 0.3
    app = create_app(settings, start_scheduler=False)
    with TestClient(app) as client:
        assert app.state.build_gate.search.acquire(timeout=5)
        assert client.get("/events?q=nothing-cached", headers={"user-agent": GOOGLE}).status_code == 503
        app.state.build_gate.search.release()
