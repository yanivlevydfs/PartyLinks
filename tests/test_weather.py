"""Weather: MET slots parsed, one fetch per place per hour (kept across restarts), a global fetch cap."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar, Self

import pytest

from partylinks import weather
from partylinks.config import Settings, WeatherSettings

# Years ahead: a forecast whose last slot has passed is not kept across a restart.
MET = {
    "properties": {
        "timeseries": [
            {"time": "2036-10-26T18:00:00Z", "data": {"instant": {"details": {"air_temperature": 22.4}},
             "next_1_hours": {"summary": {"symbol_code": "clearsky_night"}, "details": {"precipitation_amount": 0}}}},
            {"time": "2036-10-29T00:00:00Z", "data": {"instant": {"details": {"air_temperature": 17.0}},
             "next_6_hours": {"summary": {"symbol_code": "rainshowers_night"}, "details": {"precipitation_amount": 2.1}}}},
            {"time": "2036-11-05T00:00:00Z", "data": {"instant": {"details": {"air_temperature": 15.0}}}},
        ]
    }
}  # fmt: skip


class FakeResponse:
    headers: ClassVar[dict[str, str]] = {"expires": "Sun, 25 Oct 2026 00:00:00 GMT"}  # in the past: the 1 h minimum applies

    def raise_for_status(self) -> None: ...

    def json(self) -> dict[str, Any]:
        return MET


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    made: list[dict[str, Any]] = []

    class FakeClient:
        def __init__(self, **_: Any) -> None: ...
        async def __aenter__(self) -> Self:
            return self
        async def __aexit__(self, *_: object) -> None: ...
        async def get(self, url: str, params: dict[str, Any]) -> FakeResponse:
            made.append(params)
            return FakeResponse()

    monkeypatch.setattr(weather.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(weather, "_cache", {})
    monkeypatch.setattr(weather, "_fetched_at", [])
    monkeypatch.setattr(weather, "_loaded_from", None)
    return made


def test_parse_forecast() -> None:
    assert weather.parse_forecast(MET) == [
        ["2036-10-26T18:00:00Z", "clearsky_night", 22.4, 0, 1],
        ["2036-10-29T00:00:00Z", "rainshowers_night", 17.0, 2.1, 6],
    ]


def test_one_fetch_per_place_kept_across_restarts(tmp_path: Path, calls: list[dict[str, Any]]) -> None:
    path = tmp_path / "weather_cache.json"
    first = asyncio.run(weather.forecast(32.0853, 34.7818, "test", path))
    asyncio.run(weather.forecast(32.0612, 34.7701, "test", path))  # same 0.1° cell: from the cache
    assert len(calls) == 1 and calls[0] == {"lat": 32.1, "lon": 34.8} and len(first) == 2

    weather._cache.clear()  # a restart: the file brings it back
    weather._loaded_from = None
    assert asyncio.run(weather.forecast(32.08, 34.78, "test", path)) == first and len(calls) == 1


def test_met_hiccup_is_retried_and_a_stale_forecast_survives_a_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # MET's edge answers 502 or cuts the JSON off in bursts (Nov 2026): retried; when it stays down, the stale one is served.
    replies: list[Any] = []

    class Broken(FakeResponse):
        def json(self) -> dict[str, Any]:
            raise ValueError("Unterminated string")

    class FlakyClient:
        def __init__(self, **_: Any) -> None: ...
        async def __aenter__(self) -> Self:
            return self
        async def __aexit__(self, *_: object) -> None: ...
        async def get(self, url: str, params: dict[str, Any]) -> FakeResponse:
            return replies.pop(0)

    monkeypatch.setattr(weather.httpx, "AsyncClient", FlakyClient)
    monkeypatch.setattr(weather, "_cache", {})
    monkeypatch.setattr(weather, "_fetched_at", [])
    monkeypatch.setattr(weather, "_loaded_from", None)
    cfg = weather.WeatherSettings(retry_seconds=0, max_days=3650)
    path = tmp_path / "weather_cache.json"
    replies[:] = [Broken(), FakeResponse()]
    first = asyncio.run(weather.forecast(32.08, 34.78, "test", path, cfg))
    assert len(first) == 2 and not replies  # the cut-off reply was retried

    weather._cache.clear()  # a restart two hours on, the forecast expired, MET still down: the stale one is served
    weather._loaded_from = None
    monkeypatch.setattr(weather, "get_settings", lambda: type("S", (), {"weather": cfg})())
    later = weather.time.time() + 7200
    monkeypatch.setattr(weather.time, "time", lambda: later)
    replies[:] = [Broken()] * cfg.attempts
    assert asyncio.run(weather.forecast(32.08, 34.78, "test", path, cfg)) == first and not replies


def test_fetches_are_capped(tmp_path: Path, calls: list[dict[str, Any]]) -> None:
    cfg = WeatherSettings(max_fetches=2)
    for lat in (31.0, 32.0, 33.0):
        asyncio.run(weather.forecast(lat, 35.0, "test", tmp_path / "w.json", cfg))
    assert len(calls) == 2


def test_a_failed_place_lookup_backs_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nominatim down: one timeout, then the next unknown places answer at once (no request each)."""
    tried: list[str] = []

    class DownClient:
        def __init__(self, **_: Any) -> None: ...
        async def __aenter__(self) -> Self:
            return self
        async def __aexit__(self, *_: object) -> None: ...
        async def get(self, url: str, params: dict[str, Any]) -> Any:
            tried.append(params["q"])
            raise weather.httpx.ConnectTimeout("down")

    monkeypatch.setattr(weather.httpx, "AsyncClient", DownClient)
    monkeypatch.setattr(weather, "_found", {})
    monkeypatch.setattr(weather, "_fetched_at", [])
    monkeypatch.setattr(weather, "_nominatim_down_until", 0.0)
    settings, path = Settings(), tmp_path / "places.json"
    assert asyncio.run(weather._looked_up(settings, "כפר נידח", path)) is None
    assert asyncio.run(weather._looked_up(settings, "עוד כפר", path)) is None
    assert tried == ["כפר נידח"] and "כפר נידח" not in weather._found  # asked again once the back-off is over


def test_every_slot_met_gives_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No fixed horizon (weather.max_days cut 6-hour slots a week out: 11.12 22:00 showed nothing on 4.12):
    MET's own end is the horizon, and an old settings file that still sets max_days loads."""
    now = datetime.now(UTC)
    slots = [[(now + timedelta(days=d)).strftime("%Y-%m-%dT%H:00:00Z"), "clearsky_day", 20.0, 0, 6] for d in (1, 6, 8, 9.4)]

    async def fetch(*_: Any) -> list[list[Any]]:
        return slots

    monkeypatch.setattr(weather, "_fetch", fetch)
    assert asyncio.run(weather.forecast(32.0, 34.8, "test", tmp_path / "w.json", WeatherSettings(max_days=7))) == slots
    assert not hasattr(WeatherSettings(), "max_days")


def test_far_event_takes_its_six_hour_slot() -> None:
    """Past MET's hourly range the slots are 00/06/12/18 UTC, 6 hours each: 22:00 in Israel (20:00 UTC)
    is inside 18:00's window, so it gets that one; past the last slot's end, nothing."""
    from partylinks.bot.core.forecast import slot_at

    now = datetime(2026, 12, 4, 13, tzinfo=UTC)
    slots = weather.parse_forecast({"properties": {"timeseries": [
        {"time": "2026-12-11T12:00:00Z", "data": {"instant": {"details": {"air_temperature": 19.0}},
         "next_6_hours": {"summary": {"symbol_code": "cloudy"}, "details": {"precipitation_amount": 0}}}},
        {"time": "2026-12-11T18:00:00Z", "data": {"instant": {"details": {"air_temperature": 15.0}},
         "next_6_hours": {"summary": {"symbol_code": "rain"}, "details": {"precipitation_amount": 3.2}},
         "next_12_hours": {"summary": {"symbol_code": "rain"}}}},
        {"time": "2026-12-12T00:00:00Z", "data": {"instant": {"details": {"air_temperature": 13.0}}}},
    ]}})  # fmt: skip
    assert slot_at(slots, datetime(2026, 12, 11, 20, tzinfo=UTC), now) == ["2026-12-11T18:00:00Z", "rain", 15.0, 3.2, 6]
    assert slot_at(slots, datetime(2026, 12, 12, 1, tzinfo=UTC), now) is None


def test_cache_keeps_a_forecast_until_its_last_slot_passes(tmp_path: Path, calls: list[dict[str, Any]]) -> None:
    """After a restart: an expired forecast with slots still ahead stays (MET down: the fallback); one whose
    last slot has ended is dropped, whatever its age in days."""
    now = datetime.now(UTC)
    ahead = [[(now + timedelta(days=9)).strftime("%Y-%m-%dT%H:00:00Z"), "rain", 15.0, 3.2, 6]]
    gone = [[(now - timedelta(hours=7)).strftime("%Y-%m-%dT%H:00:00Z"), "rain", 15.0, 3.2, 6]]
    past = (now - timedelta(days=12)).timestamp()
    path = tmp_path / "weather_cache.json"
    path.write_text(json.dumps([[32.1, 34.8, past, ahead], [31.8, 35.2, past, gone]]), "utf-8")
    weather._load(path)
    assert weather._cache == {(32.1, 34.8): (past, ahead)}


def test_many_places_in_one_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A page of cards asks every cell in one /weather/many (40 /weather at once banned the owner):
    each key answers its own slots, duplicates and malformed keys are dropped, an unavailable one is []."""
    from fastapi.testclient import TestClient

    from partylinks.api import create_app
    from tests.test_storage_api import settings_for

    asked: list[tuple[float, float]] = []

    async def forecast(lat: float, lng: float, *_: Any) -> list[list[Any]]:
        asked.append((lat, lng))
        return [] if lat > 33 else [["2026-11-27T18:00:00Z", "clearsky_night", lat, 0, 1]]

    monkeypatch.setattr(weather, "forecast", forecast)
    app = create_app(settings_for(tmp_path), start_scheduler=False)
    with TestClient(app) as client:
        res = client.get("/weather/many", params={"p": ["32.1,34.8", "31.8,35.2", "32.1,34.8", "33.5,35.5", "x,y"]})
        assert res.status_code == 200
        assert res.json()["slots"] == {
            "32.1,34.8": [["2026-11-27T18:00:00Z", "clearsky_night", 32.1, 0, 1]],
            "31.8,35.2": [["2026-11-27T18:00:00Z", "clearsky_night", 31.8, 0, 1]],
            "33.5,35.5": [],  # MET down for it: no pill, not a failed page
        }
        assert sorted(asked) == [(31.8, 35.2), (32.1, 34.8), (33.5, 35.5)]  # one forecast per distinct place
        assert client.get("/weather/many", params={"p": [f"32.{i},34.8" for i in range(61)]}).status_code == 422


def test_the_cache_is_saved_through_this_process_own_temp_file(tmp_path, monkeypatch) -> None:
    """The web process and the worker save at once: a ``.tmp`` another process already moved is never ours
    (ENOENT in production, 5.12.2026)."""
    import os
    import time as _time

    path = tmp_path / "weather_cache.json"
    other = path.with_suffix(".tmp")  # the shared name the other process used to write and move away
    monkeypatch.setattr(weather, "_cache", {(32.1, 34.8): (_time.time() + 60, [["t", "sun", 20, 0, 1]])})
    moved: list[str] = []
    replace = Path.replace
    monkeypatch.setattr(Path, "replace", lambda self, target: (moved.append(self.name), replace(self, target))[1])
    weather._save(path)
    assert moved == [f"weather_cache.{os.getpid()}.tmp"] and path.exists() and not other.exists()


def test_threads_of_one_process_save_one_at_a_time(tmp_path, monkeypatch) -> None:
    """The run queue's threads save the cache at the same moment: every save lands, none hits a moved .tmp."""
    import time as _time
    from concurrent.futures import ThreadPoolExecutor

    path = tmp_path / "weather_cache.json"
    monkeypatch.setattr(weather, "_cache", {(32.1, 34.8): (_time.time() + 60, [["t", "sun", 20, 0, 1]])})
    warnings: list[str] = []
    monkeypatch.setattr(weather.log, "warning", lambda msg, *a: warnings.append(msg % a))
    with ThreadPoolExecutor(16) as pool:
        list(pool.map(lambda _: weather._save(path), range(400)))
    assert warnings == [] and json.loads(path.read_text("utf-8"))[0][:2] == [32.1, 34.8]
