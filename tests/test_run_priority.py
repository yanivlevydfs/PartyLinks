"""Scan run priority (partylinks.run_priority): levels, the run queue's order and caps, live apply, admin tab."""

from __future__ import annotations

import threading
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import delete

from partylinks.config import get_settings
from partylinks.run_priority import Priority, PriorityRunQueue, RunPrioritySettings, by_priority, resolve
from partylinks.run_priority.levels import raised
from partylinks.run_priority.live import with_levels

H, M, L = Priority.HIGH, Priority.MID, Priority.LOW
WAIT = 5  # seconds a test waits for a thread at most


# --------------------------------------------------------------------------- levels
def test_a_source_level_comes_from_its_block_else_the_default(caplog: pytest.LogCaptureFixture) -> None:
    assert resolve("goout", {"run_priority": "high"}, M) is H
    assert resolve("klika", {"cron": "0 * * * *"}, M) is M
    assert resolve("empty", None, L) is L
    assert resolve("typo", {"run_priority": "urgent"}, M) is M
    assert "typo: run_priority 'urgent' is not one of" in caplog.text


def test_aging_lifts_a_level_up_to_its_top_only() -> None:
    assert raised(L, 1, M) is M
    assert raised(L, 5, M) is M  # never above the top
    assert raised(L, 5, H) is H
    assert raised(H, 3, M) is H  # already above the top: kept
    assert raised(M, 0, H) is M


def test_by_priority_keeps_the_order_within_a_level() -> None:
    levels = {"a": L, "b": M, "c": H, "d": M, "e": L}
    assert by_priority(["a", "b", "c", "d", "e"], levels.__getitem__) == ["c", "b", "d", "a", "e"]


# --------------------------------------------------------------------------- the queue
class _Gate:
    """Runs that block until released, recording the order they started in."""

    def __init__(self) -> None:
        self.started: list[str] = []
        self.release: dict[str, threading.Event] = {}
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)

    def job(self, name: str) -> str:
        with self._changed:
            self.started.append(name)
            event = self.release.setdefault(name, threading.Event())
            self._changed.notify_all()
        assert event.wait(WAIT), f"{name} never released"
        return name

    def wait_started(self, count: int) -> list[str]:
        with self._changed:
            assert self._changed.wait_for(lambda: len(self.started) >= count, WAIT), self.started
            return list(self.started)

    def finish(self, name: str) -> None:
        with self._lock:
            self.release.setdefault(name, threading.Event()).set()


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _queue(slots: int, levels: dict[str, Priority], clock: _Clock | None = None, **policy: Any) -> PriorityRunQueue:
    settings = RunPrioritySettings(**policy)
    return PriorityRunQueue(slots, lambda: settings, levels.__getitem__, "test-run", clock or _Clock())


def _submit(q: PriorityRunQueue, gate: _Gate, name: str, trigger: str = "schedule") -> Future[Any]:
    return q.submit(name, trigger, gate.job, name)


def test_a_free_slot_goes_to_the_highest_level_then_arrival_order() -> None:
    levels = {"busy": M, "low1": L, "mid1": M, "low2": L, "mid2": M, "high1": H}
    q, gate = _queue(1, levels), _Gate()
    try:
        futures = [_submit(q, gate, "busy")]
        gate.wait_started(1)  # the one slot is taken: the rest queue
        futures += [_submit(q, gate, n) for n in ("low1", "mid1", "low2", "mid2", "high1")]
        assert [w["source"] for w in q.snapshot()["waiting"]] == ["high1", "mid1", "mid2", "low1", "low2"]
        for i, name in enumerate(["busy", "high1", "mid1", "mid2", "low1", "low2"]):
            gate.finish(name)
            if i < 5:
                gate.wait_started(i + 2)
        assert [f.result(WAIT) for f in futures] == ["busy", "low1", "mid1", "low2", "mid2", "high1"]
        assert gate.started == ["busy", "high1", "mid1", "mid2", "low1", "low2"]
    finally:
        q.shutdown()


def test_a_level_changed_while_waiting_applies_to_the_waiting_run() -> None:
    """tarbuta set high in the admin while it waited as mid behind an admin "run all" (01.12.2026)."""
    levels = {"busy": M, "a": M, "b": M, "late": M}
    q, gate = _queue(1, levels), _Gate()
    try:
        futures = [_submit(q, gate, "busy")]
        gate.wait_started(1)
        futures += [_submit(q, gate, n) for n in ("a", "b", "late")]
        levels["late"] = H
        first = q.snapshot()["waiting"][0]
        assert (first["source"], first["level"]) == ("late", "high")
        gate.finish("busy")
        assert gate.wait_started(2)[1] == "late"
        for name in ("late", "a", "b"):
            gate.finish(name)
        assert [f.result(WAIT) for f in futures] == ["busy", "a", "b", "late"]
    finally:
        q.shutdown()


def test_a_level_cap_keeps_the_others_waiting_for_another_level() -> None:
    levels = {"low1": L, "low2": L, "mid1": M}
    q, gate = _queue(3, levels, max_running={L: 1}), _Gate()
    try:
        _submit(q, gate, "low1")
        gate.wait_started(1)
        _submit(q, gate, "low2")
        _submit(q, gate, "mid1")
        assert gate.wait_started(2) == ["low1", "mid1"]  # a free slot, but low is at its cap
        assert [w["source"] for w in q.snapshot()["waiting"]] == ["low2"]
        gate.finish("low1")
        assert gate.wait_started(3)[-1] == "low2"
    finally:
        for name in levels:
            gate.finish(name)
        q.shutdown()


def test_a_cap_counts_a_running_source_at_its_level_now() -> None:
    """The slow scans set low while they ran as mid (01.12.2026): the low cap counts them."""
    levels = {"slow": M, "low1": L, "mid1": M}
    q, gate = _queue(3, levels, max_running={L: 1}), _Gate()
    try:
        _submit(q, gate, "slow")
        gate.wait_started(1)
        levels["slow"] = L
        _submit(q, gate, "low1")
        _submit(q, gate, "mid1")
        assert gate.wait_started(2) == ["slow", "mid1"]  # low1 waits: slow is low now, at the cap
        gate.finish("slow")
        assert gate.wait_started(3)[-1] == "low1"
    finally:
        for name in levels:
            gate.finish(name)
        q.shutdown()


def test_a_heavy_cap_keeps_a_slot_for_quick_sources_across_levels() -> None:
    """The giants (makore, eventbrite, eventer, tiktik, chillz: all mid) held every slot and the many quick
    sources waited hours (7.12.2026). At most ``max_running_heavy`` of them run at once, whatever their level."""
    levels = {"big1": M, "big2": M, "big3": M, "quick": M}
    q, gate = _queue(3, levels, max_running_heavy=2, heavy_sources=["big1", "big2", "big3"]), _Gate()
    try:
        _submit(q, gate, "big1")
        _submit(q, gate, "big2")
        assert gate.wait_started(2) == ["big1", "big2"]
        _submit(q, gate, "big3")  # a slot is free, but two heavy already run
        _submit(q, gate, "quick")
        assert gate.wait_started(3) == ["big1", "big2", "quick"]  # the quick one takes the free slot, big3 waits
        assert [w["source"] for w in q.snapshot()["waiting"]] == ["big3"]
        gate.finish("big1")  # a heavy slot frees
        assert gate.wait_started(4)[-1] == "big3"
    finally:
        for name in levels:
            gate.finish(name)
        q.shutdown()


def test_a_reserved_slot_waits_free_for_a_high_source() -> None:
    levels = {"mid1": M, "mid2": M, "high1": H}
    q, gate = _queue(2, levels, reserved_slots={H: 1}), _Gate()
    try:
        _submit(q, gate, "mid1")
        _submit(q, gate, "mid2")
        assert gate.wait_started(1) == ["mid1"]
        assert q.snapshot()["running"] == {"high": 0, "mid": 1, "low": 0}  # the second slot is kept
        _submit(q, gate, "high1")
        assert gate.wait_started(2) == ["mid1", "high1"]
    finally:
        for name in levels:
            gate.finish(name)
        q.shutdown()


def test_a_long_wait_moves_a_run_up_and_a_first_trigger_jumps_the_queue(caplog: pytest.LogCaptureFixture) -> None:
    levels = {"busy": H, "low1": L, "mid1": M, "admin_low": L}
    clock = _Clock()
    q, gate = _queue(1, levels, clock, aging_minutes=60, aging_top=M, first_triggers=["admin"]), _Gate()
    caplog.set_level("INFO", logger="partylinks.run_priority")
    try:
        _submit(q, gate, "busy")
        gate.wait_started(1)
        _submit(q, gate, "low1")
        clock.now += 61 * 60  # low1 waited an hour: mid now, and it came before mid1
        _submit(q, gate, "mid1")
        _submit(q, gate, "admin_low", trigger="admin")
        waiting = q.snapshot()["waiting"]
        assert [w["source"] for w in waiting] == ["admin_low", "low1", "mid1"]
        assert waiting[1]["effective"] == "mid"
        gate.finish("busy")
        assert gate.wait_started(2)[-1] == "admin_low"
        assert "low1 waited 61 min: moved up from low to mid" in caplog.text
    finally:
        for name in levels:
            gate.finish(name)
        q.shutdown()


def test_the_start_log_names_the_running_high_sources_and_counts_the_rest(caplog: pytest.LogCaptureFixture) -> None:
    levels = {"goout": H, "mid1": M, "mid2": M}
    q, gate = _queue(3, levels, name_running_levels=[H]), _Gate()
    caplog.set_level("INFO", logger="partylinks.run_priority")
    try:
        for name in ("goout", "mid1", "mid2"):
            _submit(q, gate, name)
            gate.wait_started(len(gate.started) + 1)
        assert (
            "starting mid2 (level mid, trigger schedule) after 0 s in the queue; running {high: goout; mid: 2}"
            in caplog.text
        )
        assert q.snapshot()["running_sources"] == {"high": ["goout"], "mid": ["mid1", "mid2"], "low": []}
    finally:
        for name in levels:
            gate.finish(name)
        q.shutdown()


def test_priority_off_is_first_come_first_served() -> None:
    levels = {"busy": M, "low1": L, "high1": H}
    q, gate = _queue(1, levels, enabled=False, max_running={L: 1}), _Gate()
    try:
        _submit(q, gate, "busy")
        gate.wait_started(1)
        _submit(q, gate, "low1")
        _submit(q, gate, "high1")
        assert [w["source"] for w in q.snapshot()["waiting"]] == ["low1", "high1"]
    finally:
        for name in levels:
            gate.finish(name)
        q.shutdown()


def test_shutdown_cancels_waiting_runs_and_refuses_new_ones() -> None:
    levels = {"busy": M, "waiting": M}
    q, gate = _queue(1, levels), _Gate()
    busy = _submit(q, gate, "busy")
    gate.wait_started(1)
    waiting = _submit(q, gate, "waiting")
    q.shutdown()
    assert waiting.cancelled()
    gate.finish("busy")
    assert busy.result(WAIT) == "busy"  # a running one finishes
    with pytest.raises(RuntimeError, match="after shutdown"):
        _submit(q, gate, "busy")


def test_a_failing_run_frees_its_slot_and_reports_through_its_future() -> None:
    q = _queue(1, {"bad": M, "next": M})

    def boom() -> None:
        raise ValueError("site changed")

    try:
        bad = q.submit("bad", "schedule", boom)
        nxt = q.submit("next", "schedule", lambda: "ok")
        with pytest.raises(ValueError, match="site changed"):
            bad.result(WAIT)
        assert nxt.result(WAIT) == "ok"
    finally:
        q.shutdown()


def test_reserving_every_slot_is_logged_as_an_error(caplog: pytest.LogCaptureFixture) -> None:
    _queue(2, {}, reserved_slots={H: 2}).shutdown()
    assert "the lowest level can never start" in caplog.text


# --------------------------------------------------------------------------- config and live apply
def test_settings_yaml_sets_goout_high_and_no_munievents_site_low() -> None:
    """Blocked munievents sites set low were read one after another at the run's end: 15 min with no answer and
    the run was stopped as stuck with 0 events (01.12.2026)."""
    from partylinks.scrapers import configured_sources
    from partylinks.scrapers.munievents import MuniEventsSettings

    sources = configured_sources(get_settings())
    assert sources["goout"].run_priority is H
    muni = sources["munievents"]
    assert isinstance(muni, MuniEventsSettings)
    assert [s.url for s in muni.sites if s.run_priority is L] == []


def test_with_levels_takes_only_the_levels_from_the_newest_settings() -> None:
    base = get_settings()
    current = base.model_copy(
        update={"sources": {"a": {"cron": "0 * * * *"}, "b": {"cron": "1 * * * *", "run_priority": "low"}}}
    )
    newest = base.model_copy(
        update={
            "sources": {"a": {"cron": "5 5 * * *", "run_priority": "high"}, "b": {"cron": "9 9 * * *"}},
            "run_priority": RunPrioritySettings(default=L),
        }
    )
    out = with_levels(current, newest)
    assert out.sources == {"a": {"cron": "0 * * * *", "run_priority": "high"}, "b": {"cron": "1 * * * *"}}
    assert out.run_priority.default is L
    assert current.sources["b"] == {"cron": "1 * * * *", "run_priority": "low"}  # the old one untouched


def test_startup_runs_go_by_priority_after_overdue_then_resumed_order() -> None:
    from partylinks.scheduler import startup_order

    levels = {"old_low": L, "never": M, "goout": H, "posh": M, "muni": L}
    overdue, resume = ["old_low", "never", "goout"], {"posh", "muni"}
    assert startup_order(overdue, resume, levels.__getitem__, True) == ["goout", "never", "posh", "old_low", "muni"]
    assert startup_order(overdue, resume, levels.__getitem__, False) == ["old_low", "never", "goout", "muni", "posh"]


# --------------------------------------------------------------------------- admin tab
ADMIN = {"authorization": "Bearer s3cret"}


def test_the_admin_sets_a_level_that_applies_at_once_and_goes_back_to_the_file(tmp_path: Path) -> None:
    from partylinks.api import create_app
    from partylinks.config_store.models import ConfigOverrideRow
    from partylinks.config_store.source import set_active
    from tests.test_storage_api import settings_for

    settings = settings_for(tmp_path)
    settings.admin.token = SecretStr("s3cret")

    def clean(db: Any) -> None:
        with db.session() as session:
            session.execute(delete(ConfigOverrideRow))
        set_active({})
        get_settings.cache_clear()

    with TestClient(create_app(settings, start_scheduler=False)) as client:
        db = client.app.state.db  # type: ignore[attr-defined]
        clean(db)
        try:
            view = client.get("/admin/api/run-priority", headers=ADMIN).json()
            goout = next(s for s in view["sources"] if s["name"] == "goout")
            assert goout == {
                "name": "goout",
                "enabled": True,
                "level": "high",
                "file_level": "high",
                "overridden": False,
            }
            assert view["queue"]["slots"] == settings.scheduler.max_parallel_runs

            put = client.put("/admin/api/run-priority/klika", headers=ADMIN, json={"level": "low"})
            assert put.status_code == 200, put.text
            body = put.json()
            assert body["applied"] is True
            klika = next(s for s in body["sources"] if s["name"] == "klika")
            assert klika["level"] == "low" and klika["overridden"]
            assert client.app.state.service.run_level("klika") is L  # type: ignore[attr-defined]

            back = client.put("/admin/api/run-priority/klika", headers=ADMIN, json={"level": None}).json()
            klika = next(s for s in back["sources"] if s["name"] == "klika")
            assert klika["level"] == "mid" and not klika["overridden"]
            assert client.app.state.service.run_level("klika") is M  # type: ignore[attr-defined]

            assert (
                client.put("/admin/api/run-priority/nope", headers=ADMIN, json={"level": "low"}).status_code == 410
            )  # the app's not found
            assert (
                client.put("/admin/api/run-priority/klika", headers=ADMIN, json={"level": "urgent"}).status_code == 422
            )
            assert client.get("/admin/api/run-priority").status_code in (401, 403)
        finally:
            clean(db)


def test_a_long_wait_is_logged_while_every_slot_is_busy(caplog: pytest.LogCaptureFixture) -> None:
    """Only a free run thread looked at the waiting runs, and with every slot busy none was free: the "has waited"
    line came only as a slot freed, always reading "7 of 8 busy" (1.12.2026). A watcher looks every check_seconds."""
    import logging
    import time

    clock, gate = _Clock(), _Gate()
    q = _queue(1, {"a": Priority.MID, "b": Priority.MID}, clock, check_seconds=0.05, warn_wait_minutes=1)
    try:
        _submit(q, gate, "a")
        gate.wait_started(1)  # the one slot is busy
        _submit(q, gate, "b")
        clock.now += 120  # b has waited 2 minutes, a still runs
        with caplog.at_level(logging.WARNING, logger="partylinks.run_priority.queue"):
            deadline = time.monotonic() + 3
            while "has waited" not in caplog.text and time.monotonic() < deadline:
                time.sleep(0.05)
        assert "b (level mid) has waited 2 min for a slot: 1 of 1 busy" in caplog.text
    finally:
        gate.finish("a")
        q.shutdown()
