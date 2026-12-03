"""Scrapers are blocked, not only rate limited (partylinks.scrape_guard): pages without the app, going on after
429s, the trap link. A person browsing, phones behind one carrier address, the owner and welcomed crawlers are not."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from partylinks import page_guard
from partylinks.api import create_app
from tests.test_storage_api import settings_for

BROWSER = {"user-agent": "Mozilla/5.0 (Linux; Android 14) Chrome/131.0 Mobile Safari/537.36"}


@pytest.fixture
def app(tmp_path: Path):  # type: ignore[no-untyped-def]
    settings = settings_for(tmp_path)
    sec = settings.security
    sec.bans = False  # production (26.11.2026): the scraper block works without bans
    sec.page_rate_limit_per_minute = 1000
    sec.page_rate_limit_per_day = 1000
    sec.scraper_pages_without_app = 5
    sec.scraper_refusals = 4
    page_guard._verified.clear()
    return create_app(settings, start_scheduler=False)


def test_pages_without_the_app_get_blocked(app) -> None:  # type: ignore[no-untyped-def]
    with TestClient(app, client=("198.51.100.20", 1)) as c:
        assert [c.get("/about", headers=BROWSER).status_code for _ in range(6)] == [200] * 5 + [403]
        assert c.get("/categories", headers=BROWSER).status_code == 403  # the whole site
        with TestClient(app, client=("127.0.0.1", 1)) as admin:
            listed = admin.get("/admin/api/scrapers").json()
        assert listed[0]["ip"] == "198.51.100.20" and "the app never ran" in listed[0]["reason"]


def test_a_person_browsing_is_not_blocked(app) -> None:  # type: ignore[no-untyped-def]
    with TestClient(app, client=("198.51.100.21", 1)) as c:
        for _ in range(12):
            assert c.get("/about", headers=BROWSER).status_code == 200
            c.get("/api/me", headers=BROWSER)  # the app, on every load


def test_going_on_after_429s_gets_blocked(app) -> None:  # type: ignore[no-untyped-def]
    app.state.settings.security.data_rate_limit_per_minute = 1
    with TestClient(app, client=("198.51.100.22", 1)) as c:
        codes = [c.get("/categories", headers=BROWSER).status_code for _ in range(7)]
        assert codes[:5] == [200, 429, 429, 429, 429] and codes[-1] == 403


def test_phones_behind_one_carrier_address_are_not_blocked_for_429s(app) -> None:  # type: ignore[no-untyped-def]
    app.state.settings.security.data_rate_limit_per_minute = 1
    with TestClient(app, client=("198.51.100.23", 1)) as c:
        for _ in range(3):
            c.get("/api/me", headers=BROWSER)
        codes = [c.get("/categories", headers=BROWSER).status_code for _ in range(8)]
        assert 403 not in codes and codes[-1] == 429


def test_the_trap_blocks_even_with_bans_off(app) -> None:  # type: ignore[no-untyped-def]
    with TestClient(app, client=("198.51.100.24", 1)) as c:
        assert c.get("/archive/all-events", headers=BROWSER).status_code == 410
        assert c.get("/about", headers=BROWSER).status_code == 403


def test_welcomed_crawlers_and_the_switch(app) -> None:  # type: ignore[no-untyped-def]
    gpt = {"user-agent": "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; GPTBot/1.2)"}
    with TestClient(app, client=("198.51.100.25", 1)) as c:
        assert all(c.get("/about", headers=gpt).status_code == 200 for _ in range(10))
    app.state.settings.security.scraper_block = False
    with TestClient(app, client=("198.51.100.26", 1)) as c:
        assert all(c.get("/about", headers=BROWSER).status_code == 200 for _ in range(10))


def test_lifting_bans_lifts_a_scraper_block(app) -> None:  # type: ignore[no-untyped-def]
    with TestClient(app, client=("198.51.100.27", 1)) as c:
        c.get("/archive/all-events", headers=BROWSER)
        assert c.get("/about", headers=BROWSER).status_code == 403
        with TestClient(app, client=("127.0.0.1", 1)) as admin:
            assert admin.post("/admin/api/bans/lift", params={"ip": "198.51.100.27"}).json()["lifted"] == [
                "198.51.100.27"
            ]
        assert c.get("/about", headers=BROWSER).status_code == 200
