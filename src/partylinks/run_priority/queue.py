"""The run queue: at most ``slots`` sources run at once, and a free slot goes to the waiting run that comes first
by priority (levels.py), within the per-level caps and reserved slots of `run_priority:` (config.py).

It replaces a ThreadPoolExecutor (first come, first served): blocked municipal sites waiting out their timeouts
held slots while GO-OUT waited behind them. Same contract: ``submit`` returns a Future, a run still waiting at
``shutdown`` is cancelled, a running one finishes on its thread."""

from __future__ import annotations

import itertools
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any

from partylinks.run_priority.config import RunPrioritySettings
from partylinks.run_priority.levels import LEVELS, Priority, raised, rank

log = logging.getLogger(__name__)


@dataclass(eq=False)
class _Waiting:
    source: str
    trigger: str
    level: Priority
    seq: int
    queued_at: float
    future: Future[Any]
    fn: Callable[..., Any]
    args: tuple[Any, ...]
    aged_to: Priority | None = None  # last aged level logged
    warned: bool = False  # the long-wait warning was logged
    passed: set[str] = field(default_factory=set)  # caps already logged for it (debug once per reason)


class PriorityRunQueue:
    def __init__(
        self,
        slots: int,
        policy: Callable[[], RunPrioritySettings],
        level_of: Callable[[str], Priority],
        thread_prefix: str,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """``policy`` and ``level_of`` are read at each decision, so an admin config change applies at once."""
        if slots < 1:
            raise ValueError(f"slots must be at least 1, got {slots}")
        self.slots = slots
        self._policy, self._level_of, self._clock = policy, level_of, clock
        self._prefix = thread_prefix
        self._cond = threading.Condition()
        self._waiting: list[_Waiting] = []
        self._running: dict[Priority, list[str]] = {lv: [] for lv in LEVELS}  # sources running now, by level
        self._seq = itertools.count()
        self._threads: list[threading.Thread] = []
        self._stopping = False
        self._check_policy(policy())

    # ------------------------------------------------------------------ public
    def submit(self, source: str, trigger: str, fn: Callable[..., Any], *args: Any) -> Future[Any]:
        future: Future[Any] = Future()
        with self._cond:
            if self._stopping:
                raise RuntimeError("cannot schedule new runs after shutdown")
            level = self._level_of(source)
            item = _Waiting(source, trigger, level, next(self._seq), self._clock(), future, fn, args)
            self._waiting.append(item)
            self._start_threads()
            log.debug(
                "queued %s (level %s, trigger %s): %d waiting, %d of %d slots busy",
                source, level, trigger, len(self._waiting), self._busy(), self.slots,
            )  # fmt: skip
            self._cond.notify_all()
        return future

    def shutdown(self) -> None:
        """Stop taking runs: waiting ones are cancelled (resumed after the restart), running ones finish."""
        with self._cond:
            self._stopping = True
            waiting, self._waiting = self._waiting, []
            self._cond.notify_all()
        for item in waiting:
            item.future.cancel()
        if waiting:
            log.info(
                "run queue stopped: %d waiting runs cancelled (%s)", len(waiting), ", ".join(w.source for w in waiting)
            )

    def snapshot(self) -> dict[str, Any]:
        """Running counts per level and the waiting runs in the order they would start (admin, logs)."""
        with self._cond:
            policy, now = self._policy(), self._clock()
            self._relevel()
            order = sorted(self._waiting, key=lambda w: self._order_key(w, policy, now))
            waiting = [
                {
                    "source": w.source,
                    "level": str(w.level),
                    "effective": str(self._effective(w, policy, now)),
                    "trigger": w.trigger,
                    "waited_seconds": round(now - w.queued_at),
                }
                for w in order
            ]
            running = {str(lv): len(self._running[lv]) for lv in LEVELS}
            sources = {str(lv): list(self._running[lv]) for lv in LEVELS}
            return {"slots": self.slots, "running": running, "running_sources": sources, "waiting": waiting}

    # ------------------------------------------------------------------ choosing the next run
    def _busy(self) -> int:
        return sum(len(names) for names in self._running.values())

    def _count(self, level: Priority) -> int:
        """Running sources whose level is ``level`` now: a run started before an admin change counts at its new
        level (six slow scans set low on 01.12.2026 still ran as mid, and the low cap of 3 counted none of them)."""
        return sum(self._level_of(name) == level for names in self._running.values() for name in names)

    def _running_text(self, policy: RunPrioritySettings) -> str:
        """What runs now, for the log: the sources of the levels in `name_running_levels`, a count for the rest."""
        parts = [
            f"{lv}: {', '.join(names)}" if lv in policy.name_running_levels else f"{lv}: {len(names)}"
            for lv, names in self._running.items()
            if names
        ]
        return "{" + "; ".join(parts) + "}"

    def _effective(self, item: _Waiting, policy: RunPrioritySettings, now: float) -> Priority:
        if not policy.enabled or policy.aging_minutes <= 0:
            return item.level
        steps = int((now - item.queued_at) // (policy.aging_minutes * 60))
        return raised(item.level, steps, policy.aging_top)

    def _order_key(self, item: _Waiting, policy: RunPrioritySettings, now: float) -> tuple[int, ...]:
        if not policy.enabled:
            return (item.seq,)
        first = 0 if item.trigger in policy.first_triggers else 1
        return (first, rank(self._effective(item, policy, now)), item.seq)

    def _blocked_by(self, item: _Waiting, policy: RunPrioritySettings, free: int) -> str | None:
        """Why this run may not take a free slot now (None: it may)."""
        if not policy.enabled:
            return None
        if policy.max_running_heavy and item.source in policy.heavy_sources:
            heavy = sum(name in policy.heavy_sources for names in self._running.values() for name in names)
            if heavy >= policy.max_running_heavy:
                return f"heavy cap {policy.max_running_heavy} reached"
        cap = policy.max_running.get(item.level)
        if cap is not None and self._count(item.level) >= cap:
            return f"level {item.level} cap {cap} reached"
        kept = sum(
            max(0, n - self._count(lv)) for lv, n in policy.reserved_slots.items() if rank(lv) < rank(item.level)
        )
        if free <= kept:
            return f"{kept} free slots kept for higher levels"
        return None

    def _pick(self) -> _Waiting | None:
        if not self._waiting:
            return None
        policy, now = self._policy(), self._clock()
        self._relevel()
        order = sorted(self._waiting, key=lambda w: self._order_key(w, policy, now))
        for item in order:  # every waiting run, also those behind the one that starts or while no slot is free
            self._note_wait(item, policy, now)
        free = self.slots - self._busy()
        if free <= 0:
            return None
        for item in order:
            reason = self._blocked_by(item, policy, free)
            if reason is None:
                return item
            if reason not in item.passed:
                item.passed.add(reason)
                log.debug("%s (level %s) waits: %s", item.source, item.level, reason)
        return None

    def _relevel(self) -> None:
        """A waiting run takes its source's level as it is now: an admin change applies to runs already waiting
        (tarbuta set high while it waited as mid behind 68 runs of an admin "run all", 01.12.2026)."""
        for item in self._waiting:
            level = self._level_of(item.source)
            if level != item.level:
                log.info("%s waiting: level %s -> %s", item.source, item.level, level)
                item.level, item.aged_to = level, None

    def _note_wait(self, item: _Waiting, policy: RunPrioritySettings, now: float) -> None:
        waited = now - item.queued_at
        effective = self._effective(item, policy, now)
        if effective != item.level and effective != item.aged_to:
            item.aged_to = effective
            log.info(
                "%s waited %.0f min: moved up from %s to %s in the queue",
                item.source,
                waited / 60,
                item.level,
                effective,
            )
        if policy.warn_wait_minutes > 0 and not item.warned and waited >= policy.warn_wait_minutes * 60:
            item.warned = True
            log.warning(
                "%s (level %s) has waited %.0f min for a slot: %d of %d busy %s",
                item.source, item.level, waited / 60, self._busy(), self.slots, self._running_text(policy),
            )  # fmt: skip

    # ------------------------------------------------------------------ worker threads
    def _start_threads(self) -> None:
        if not any(t.name == f"{self._prefix}_watch" for t in self._threads):
            watch = threading.Thread(target=self._watch, name=f"{self._prefix}_watch", daemon=True)
            self._threads.append(watch)
            watch.start()
        while len([t for t in self._threads if not t.name.endswith("_watch")]) < self.slots:
            thread = threading.Thread(target=self._work, name=f"{self._prefix}_{len(self._threads)}", daemon=True)
            self._threads.append(thread)
            thread.start()

    def _watch(self) -> None:
        """Every check_seconds, the waiting runs' aging and long-wait logs. Only a free run thread looked at them, and
        with every slot busy none is free: a run was noted only when a slot freed, so every "has waited" line said
        "7 of 8 busy" at the second a run ended (1.12.2026)."""
        with self._cond:
            while not self._stopping:
                every = self._policy().check_seconds
                self._cond.wait(every or 60)
                if not every or self._stopping:
                    continue
                policy, now = self._policy(), self._clock()
                for item in list(self._waiting):
                    self._note_wait(item, policy, now)

    def _work(self) -> None:
        try:
            while (item := self._next()) is not None:
                self._run(item)
        except BaseException:
            log.critical(
                "run queue thread %s died: one slot fewer until restart", threading.current_thread().name, exc_info=True
            )
            raise

    def _next(self) -> _Waiting | None:
        with self._cond:
            while not self._stopping:
                item = self._pick()
                if item is not None:
                    self._waiting.remove(item)
                    self._running[item.level].append(item.source)
                    log.info(
                        "starting %s (level %s, trigger %s) after %.0f s in the queue; running %s, %d waiting",
                        item.source, item.level, item.trigger, self._clock() - item.queued_at,
                        self._running_text(self._policy()), len(self._waiting),
                    )  # fmt: skip
                    return item
                # Woken by a submit or a finished run, and every check_seconds for the aging / long-wait logs.
                self._cond.wait(self._policy().check_seconds or None)
            return None

    def _run(self, item: _Waiting) -> None:
        try:
            if not item.future.set_running_or_notify_cancel():
                log.debug("%s was cancelled while waiting", item.source)
                return
            try:
                result = item.fn(*item.args)
            except BaseException as exc:  # noqa: BLE001 - the caller reads it from the Future, as with an executor
                item.future.set_exception(exc)
            else:
                item.future.set_result(result)
        finally:
            with self._cond:
                self._running[item.level].remove(item.source)
                self._cond.notify_all()

    # ------------------------------------------------------------------ config check
    def _check_policy(self, policy: RunPrioritySettings) -> None:
        reserved = sum(policy.reserved_slots.values())
        if policy.enabled and reserved >= self.slots:
            log.error(
                "run_priority.reserved_slots keep %d of %d slots: the lowest level can never start",
                reserved,
                self.slots,
            )
        log.info(
            "run queue: %d slots, priority %s, caps %s, reserved %s, aging %s min",
            self.slots, "on" if policy.enabled else "off (first come, first served)",
            {str(k): v for k, v in policy.max_running.items()}, {str(k): v for k, v in policy.reserved_slots.items()},
            policy.aging_minutes or "off",
        )  # fmt: skip
