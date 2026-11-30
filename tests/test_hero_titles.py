"""site.hero_titles (GET /site → hero_titles, web/src/pages/Home.tsx heroTitle): every hour of the week has a headline."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from partylinks.api import create_app
from partylinks.config import get_settings
from tests.test_config_store import ADMIN, _clean
from tests.test_storage_api import settings_for

DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]


def _match(day: int, hour: int) -> str | None:
    for r in get_settings().site.hero_titles:
        wraps = r.end <= r.start
        inside = (hour >= r.start or hour < r.end) if wraps else r.start <= hour < r.end
        begun = (day + 6) % 7 if wraps and hour < r.end else day
        if inside and (not r.days or DAYS[begun] in r.days):
            return r.he
    return None


def test_every_hour_has_a_title() -> None:
    assert all(_match(d, h) for d in range(7) for h in range(24))


def test_weekend_runs_thursday_morning_to_saturday_morning() -> None:
    weekend = _match(4, 5)
    assert weekend and _match(5, 23) == weekend and _match(6, 4) == weekend
    assert _match(6, 5) != weekend and _match(4, 4) != weekend


def test_admin_override_changes_the_titles_on_site(tmp_path: Path) -> None:
    """The admin's config overrides (admin panel) replace the list; GET /site serves the new one at once."""
    settings = settings_for(tmp_path)
    settings.admin.token = SecretStr("s3cret")
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        assert isinstance(client.app, FastAPI)
        db = client.app.state.db
        _clean(db)
        try:
            text = 'site:\n  hero_titles:\n    - {start: 0, end: 0, he: "בדיקה", en: "Test"}\n'
            put = client.put("/admin/api/config/overrides", headers=ADMIN, json={"yaml": text, "note": "hero"})
            assert put.status_code == 200, put.text
            assert client.get("/site").json()["hero_titles"] == [
                {"days": [], "start": 0, "end": 0, "he": "בדיקה", "en": "Test"}
            ]
            bad = 'site:\n  hero_titles:\n    - {start: 25, he: "x", en: "x"}\n'
            check = client.post("/admin/api/config/overrides/validate", headers=ADMIN, json={"yaml": bad}).json()
            assert not check["ok"]
        finally:
            _clean(db)
