"""What holds a web process after its start, named in the log (partylinks.startup_watch)."""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

import pytest

from partylinks import startup_watch
from partylinks.api import BuildGate


def test_a_blocked_process_is_logged_with_the_line_it_stood_on(caplog: pytest.LogCaptureFixture, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(startup_watch, "LATE", 0.5)
    gate = BuildGate(visitors=1)

    def waits_for_a_slot() -> None:
        with gate.visitor(1.5):
            time.sleep(1)  # the others wait in our code meanwhile

    async def scenario() -> None:
        thread = startup_watch.watch(asyncio.get_running_loop(), seconds=1, window=1, every=0.1)
        await asyncio.gather(*(asyncio.to_thread(waits_for_a_slot) for _ in range(2)), _block())
        await asyncio.to_thread(thread.join, 5)
        assert not thread.is_alive()  # ends by itself

    async def _block() -> None:
        time.sleep(1.2)  # noqa: ASYNC251  the event loop held: what the watch is for

    with caplog.at_level(logging.WARNING, logger="partylinks.startup_watch"):
        asyncio.run(scenario())
    line = caplog.text
    assert "startup watch: 0-" in line and "visitor" in line and "api.py:" in line


def test_a_quiet_process_logs_nothing_and_a_closed_loop_ends_it(caplog: pytest.LogCaptureFixture) -> None:
    async def scenario() -> object:
        thread = startup_watch.watch(asyncio.get_running_loop(), seconds=30, window=0.3, every=0.05)
        await asyncio.sleep(0.8)
        return thread

    with caplog.at_level(logging.WARNING, logger="partylinks.startup_watch"):
        thread = asyncio.run(scenario())
        thread.join(5)  # type: ignore[attr-defined]
    assert not thread.is_alive() and "startup watch" not in caplog.text  # type: ignore[attr-defined]


def test_only_our_code_is_named() -> None:
    import sys

    assert startup_watch.our_line(sys._getframe()) is None  # a test file is not the package
    assert Path(startup_watch.PACKAGE).name == "partylinks"
