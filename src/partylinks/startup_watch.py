"""What holds a web process in its first minutes: one log line for every 15 slow seconds.

After the deploy of 16.12.2026, 14:46, the site was up and for 45 s answered almost nothing: even a stored picture
waited a minute, and 160 requests were given up on in one minute. The logs did not say what the threads were doing.
This thread looks at them once a second and names, per slow window, the lines of our code they stood on."""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from types import FrameType

log = logging.getLogger(__name__)

PACKAGE = str(Path(__file__).parent)
WINDOW = 15  # seconds a line sums up
LATE = 1.0  # the event loop this late to answer, or
BUSY = 20  # this many threads inside our code (of the pool's 40): a slow window


def our_line(frame: FrameType | None) -> str | None:
    """The innermost line of our code in this stack ("api.py:812 visitor"), None when none of it is ours."""
    while frame is not None:
        code = frame.f_code
        if code.co_filename.startswith(PACKAGE) and code.co_filename != __file__:
            return f"{Path(code.co_filename).relative_to(PACKAGE).as_posix()}:{frame.f_lineno} {code.co_name}"
        frame = frame.f_back
    return None


def watch(
    loop: asyncio.AbstractEventLoop, seconds: float, window: float = WINDOW, every: float = 1.0
) -> threading.Thread:
    """Start watching this process for ``seconds``; the thread ends by itself."""
    started = time.monotonic()

    def run() -> None:
        me = threading.get_ident()
        while (begun := time.monotonic()) - started < seconds:
            cpu, late, most, samples = time.process_time(), 0.0, 0, 0
            lines: Counter[str] = Counter()
            answered, asked = threading.Event(), 0.0
            answered.set()
            while time.monotonic() - begun < window:
                if answered.is_set():  # ask the loop again; until it answers, its lateness grows
                    answered, asked = threading.Event(), time.monotonic()
                    try:
                        loop.call_soon_threadsafe(answered.set)
                    except RuntimeError:  # the loop is closed: the server stopped
                        return
                answered.wait(every)
                late = max(late, time.monotonic() - asked)
                found = [
                    line for ident, frame in sys._current_frames().items() if ident != me and (line := our_line(frame))
                ]
                lines.update(found)
                samples, most = samples + 1, max(most, len(found))
                if answered.is_set():
                    time.sleep(every)
            if late >= LATE or most >= BUSY:
                took = time.monotonic() - begun
                top = ", ".join(f"{line} x{count / samples:.1f}" for line, count in lines.most_common(8))
                log.warning(
                    "startup watch: %.0f-%.0fs after the start: loop up to %.1fs late, %.2f cores, up to %d threads busy: %s",
                    begun - started, begun - started + took, late, (time.process_time() - cpu) / took, most, top,
                )  # fmt: skip

    thread = threading.Thread(target=run, name="startup-watch", daemon=True)
    thread.start()
    return thread
