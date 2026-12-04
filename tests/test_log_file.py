"""The log file holds today's lines only (the owner, 4.12.2026: 60 MB of old logs on disk): no copies."""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path

from partylinks.logs import _DailyFile


def _line(handler: logging.Handler, text: str) -> None:
    handler.emit(logging.LogRecord("t", logging.INFO, __file__, 1, text, None, None))


def test_a_new_day_empties_the_file_and_keeps_no_copies(tmp_path: Path) -> None:
    path = tmp_path / "partylinks.log"
    handler = _DailyFile(path, max_bytes=1 << 20)
    handler.setFormatter(logging.Formatter("%(message)s"))
    _line(handler, "yesterday")
    handler.flush()
    day_ago = time.time() - 26 * 3600
    os.utime(path, (day_ago, day_ago))  # written yesterday
    _line(handler, "today")
    _line(handler, "later today")
    handler.close()
    assert path.read_text("utf-8") == "today\nlater today\n"
    assert [p.name for p in tmp_path.iterdir()] == ["partylinks.log"]  # no partylinks.log.1


def test_past_its_size_in_one_day_it_starts_over(tmp_path: Path) -> None:
    path = tmp_path / "partylinks.log"
    handler = _DailyFile(path, max_bytes=50)
    handler.setFormatter(logging.Formatter("%(message)s"))
    for i in range(10):
        _line(handler, f"line {i} " + "x" * 10)
    handler.close()
    assert path.stat().st_size <= 50 + 20 and "line 9" in path.read_text("utf-8")
