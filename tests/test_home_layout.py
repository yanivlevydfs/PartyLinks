"""The home page's sections (partylinks.home_layout) and the per-row counters (partylinks.rail_stats):
docs/home-personalization.md phases 1, 2 and 4."""

from __future__ import annotations

import inspect
import json
import logging
import threading
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select

from partylinks.api import create_app
from partylinks.config import Settings
from partylinks.db import Database
from partylinks.home_layout import known_rows, layout_out
from partylinks.home_layout.config import HomeLayoutSettings
from partylinks.rail_stats import models as rail_stats
from partylinks.rail_stats.models import RailStatRow
from partylinks.smartrails.config import SMART_ROWS
from partylinks.smartrails.rails import rail_filters
from tests.test_storage_api import event, seed


def settings_for(_: Path, **extra: Any) -> Settings:
    """tests.test_storage_api's test settings, with more (merged into the yaml's, as any setting)."""
    return Settings(
        scheduler={"enabled": False},
        media={"download": False, "storage": "database"},
        geocoding={"enabled": True, "max_lookups_per_run": 0},  # never touch the network in tests
        **extra,
    )


def _layout(**extra: Any) -> dict[str, Any]:
    return {
        "enabled": True,
        "sections": [{"key": "hot", "rows": ["trending"]}, {"key": "more"}, {"key": "holidays"}, {"key": "regions"}],
        **extra,
    }


# --------------------------------------------------------------------------- the validator
def test_a_section_or_row_twice_is_refused() -> None:
    with pytest.raises(ValidationError, match="sections used twice: hot"):
        HomeLayoutSettings.model_validate(_layout(sections=[{"key": "hot"}, {"key": "hot"}]))
    with pytest.raises(ValidationError, match="rows placed twice.*: trending"):
        HomeLayoutSettings.model_validate(
            _layout(sections=[*_layout()["sections"], {"key": "x", "rows": ["trending"]}])
        )


def test_unknown_sections_and_bad_hours_are_refused() -> None:
    with pytest.raises(ValidationError, match="default_section: no such section nope"):
        HomeLayoutSettings.model_validate(_layout(default_section="nope"))
    with pytest.raises(ValidationError, match="context late: no such section nope"):
        HomeLayoutSettings.model_validate(_layout(context=[{"key": "late", "from_hour": 21, "to_hour": 4, "sections": ["nope"]}]))  # fmt: skip
    for hours in ({"from_hour": 24, "to_hour": 4}, {"from_hour": 3, "to_hour": 25}, {"from_hour": 5, "to_hour": 5}):
        with pytest.raises(ValidationError):
            HomeLayoutSettings.model_validate(_layout(context=[{"key": "x", **hours}]))
    with pytest.raises(ValidationError, match="unknown days fryday"):
        HomeLayoutSettings.model_validate(_layout(context=[{"key": "x", "days": ["fryday"], "from_hour": 1, "to_hour": 2}]))  # fmt: skip
    HomeLayoutSettings()  # no sections at all (the switch off, a test's settings): nothing to check


def test_an_unknown_row_is_only_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="partylinks.home_layout"):
        cfg = Settings(home_layout={"sections": [{"key": "hot", "rows": ["trending", "gone_row"]}], "default_section": "hot",
                                    "holiday_section": "hot", "region_section": "hot", "context": []})  # fmt: skip
    assert cfg.home_layout.sections[0].rows == ["trending", "gone_row"]
    assert "gone_row" in caplog.text
    with pytest.raises(ValidationError, match="no such region in enrichment.regions: atlantis"):
        Settings(home_layout={"region_rows": {"atlantis": "south"}})


# --------------------------------------------------------------------------- the yaml's layout
def test_every_row_lands_in_exactly_one_section() -> None:
    cfg = Settings()
    h = cfg.home_layout
    assert h.enabled and h.stats  # both switches start on
    placed = [r for s in h.sections for r in s.rows]
    keys = known_rows(cfg)
    assert sorted(keys - set(placed)) == []  # none falls to default_section unplanned
    assert all(placed.count(k) == 1 for k in keys)
    assert h.unknown_rows(keys) == []
    assert {s.key for s in h.sections} >= {"more", h.default_section, h.region_section, h.holiday_section}
    assert len([s for s in h.sections if s.key != "more"]) == 15
    assert all(s.he and s.en and s.icon for s in h.sections)  # every section titled in Hebrew and English
    assert set(h.region_rows.values()) <= set(next(s for s in h.sections if s.key == h.region_section).rows)


def test_smart_rows_are_all_known() -> None:
    cfg = Settings()
    now = datetime(2026, 11, 6, 15, 0, tzinfo=ZoneInfo(cfg.timezone))
    slot = now.replace(hour=cfg.smart_rails.weather_hour).astimezone(UTC).isoformat()
    for temp, rain in ((15, 3.0), (24, 0.0)):  # the rainy row, then the outside one
        assert set(rail_filters(cfg, now, lambda **kw: [], [[slot, "x", temp, rain, 1]])) <= set(SMART_ROWS)


def test_layout_is_small_and_holidays_near() -> None:
    cfg = Settings()
    out = layout_out(cfg, date(2026, 12, 10), holiday=True)
    assert out is not None
    assert len(out.model_dump_json().encode()) < 5000  # kept in localStorage with the rows (~4.6KB, 1.5KB gzip)
    assert out.holiday_rows[0] == "holiday" and "christmas" in out.holiday_rows and "purim" not in out.holiday_rows
    assert "purim" in layout_out(cfg, date(2027, 3, 10), holiday=False).holiday_rows  # type: ignore[union-attr]
    assert set(out.regions) == set(out.region_rows) and out.timezone == cfg.timezone
    assert layout_out(Settings(home_layout={"enabled": False}), date(2026, 12, 10), holiday=False) is None


# --------------------------------------------------------------------------- /events/rails
def test_layout_comes_with_the_rows_the_same_for_everyone(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    seed(settings, [event(n, datetime.now(UTC) + timedelta(days=1)) for n in ("a", "b", "c")])
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        first = client.get("/events/rails?compact=true")
        other = client.get(
            "/events/rails?compact=true",
            headers={"user-agent": "Other/1.0", "accept-language": "en"},
            cookies={"spotx_session": "someone"},
        )
        assert first.json()["layout"] == other.json()["layout"] is not None
        assert first.content == other.content  # one shared cached body
        assert first.json()["layout"]["sections"][0]["key"] == "hot"
        assert client.get("/events/rails").json()["layout"] == first.json()["layout"]
    # No per-visitor parameter on the shared row cache's endpoint.
    route = next(
        r for r in create_app(settings, start_scheduler=False).routes if getattr(r, "path", "") == "/events/rails"
    )
    assert set(inspect.signature(route.endpoint).parameters) == {"request", "compact"}  # type: ignore[attr-defined]


def test_layout_is_none_when_switched_off(tmp_path: Path) -> None:
    settings = settings_for(tmp_path, home_layout={"enabled": False})
    seed(settings, [event("a", datetime.now(UTC) + timedelta(days=1))])
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        assert client.get("/events/rails?compact=true").json()["layout"] is None


# --------------------------------------------------------------------------- the counters
def _stats(db: Database) -> dict[str, tuple[int, int]]:
    with db.session(write=False) as s:
        return {r.rail: (r.views, r.clicks) for r in s.scalars(select(RailStatRow))}


def test_hits_add_up_and_drop_unknown_rows(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    db = seed(settings, [])
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        hit = lambda body: client.post(
            "/events/rails/hits", content=json.dumps(body), headers={"content-type": "application/json"}
        )
        assert (
            hit(
                {"views": ["trending", "techno", "trending", "no_such_row"], "clicks": ["techno", "techno"]}
            ).status_code
            == 204
        )
        assert hit({"views": ["techno"], "clicks": ["<script>"]}).status_code == 204
        assert hit({"views": "x"}).status_code == 422
        rail_stats.wait()
    assert _stats(db) == {"trending": (1, 0), "techno": (2, 2)}  # a view once a report; no unknown key stored


def test_two_first_reports_at_once_both_count(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    db = seed(settings, [])
    start = threading.Barrier(2)

    def report() -> None:
        start.wait()
        rail_stats.record(db, ["trending"], ["trending"], settings.timezone)

    threads = [threading.Thread(target=report) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert _stats(db) == {"trending": (2, 2)}  # no primary-key clash: ON CONFLICT adds


def test_hits_are_rate_limited_and_off_with_the_switch(tmp_path: Path) -> None:
    settings = settings_for(tmp_path, accounts={"rate_limits": {"rail_hits": 2}})
    db = seed(settings, [])
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        codes = [client.post("/events/rails/hits", json={"views": ["trending"]}).status_code for _ in range(3)]
        assert codes == [204, 204, 429]
    off = settings_for(tmp_path, home_layout={"stats": False})
    with TestClient(create_app(off, start_scheduler=False)) as client:
        assert client.post("/events/rails/hits", json={"views": ["techno"]}).status_code == 204
    rail_stats.wait()
    assert _stats(db) == {"trending": (2, 0)}  # nothing counted while stats is off


def test_admin_rows_tab_and_prune(tmp_path: Path) -> None:
    settings = settings_for(tmp_path, home_layout={"row_stats": {"min_views": 10, "min_ctr": 0.1}})
    db = seed(settings, [])
    today = datetime.now(ZoneInfo(settings.timezone)).date()
    with db.session() as s:
        s.add_all([
            RailStatRow(rail="techno", day=today, views=20, clicks=1),  # 5% < 10%: weak
            RailStatRow(rail="techno", day=today - timedelta(days=20), views=30, clicks=0),
            RailStatRow(rail="house", day=today, views=20, clicks=5),
            RailStatRow(rail="old_removed_row", day=today, views=3, clicks=0),
            RailStatRow(rail="house", day=today - timedelta(days=500), views=9, clicks=9),
        ])  # fmt: skip
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        out = client.get("/admin/api/insights/rows?days=7").json()
        assert out["windows"] == [7, 30] and out["days"] == 7
        rows = {r["key"]: r for r in out["rows"]}
        assert rows["techno"]["windows"]["7"] == {"views": 20, "clicks": 1}
        assert rows["techno"]["windows"]["30"] == {"views": 50, "clicks": 1}
        assert rows["techno"]["weak"] and not rows["house"]["weak"] and rows["techno"]["section"] == "parties"
        assert rows["trending"]["windows"]["7"] == {"views": 0, "clicks": 0} and not rows["trending"]["weak"]
        assert not rows["old_removed_row"]["configured"] and rows["techno"]["configured"]
        assert client.get("/admin/api/insights/rows").json()["days"] == 30  # weak over the longest window
    rail_stats.prune(db, settings.home_layout.row_stats.keep_days, settings.timezone)
    with db.session(write=False) as s:
        assert len(s.scalars(select(RailStatRow)).all()) == 4  # the 500-day-old row is gone
