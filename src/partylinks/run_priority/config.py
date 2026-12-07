"""``run_priority:`` in settings.yaml; the admin changes any of it in the config tab (config_overrides)."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from partylinks.run_priority.levels import Priority


class RunPrioritySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Off: the run queue is first come, first served, with no per-level caps or reserved slots.
    enabled: bool = True
    # The level of a source whose block sets no `run_priority:`.
    default: Priority = Priority.MID
    # At most this many sources of a level run at once (a level not listed: no cap of its own).
    max_running: dict[Priority, Annotated[int, Field(ge=1)]] = Field(default_factory=dict)
    # Large aggregators / slow scans that hold a slot for hours. At most ``max_running_heavy`` of them run at
    # once, across all levels, so the ~190 quick sources are not all stuck behind them. This is independent of
    # a source's level: a heavy source keeps its owner-set priority in the queue's order, it just may not take
    # the last of the shared "heavy" slots. 0: no such cap (the level caps still apply).
    heavy_sources: list[str] = Field(default_factory=list)
    max_running_heavy: int = Field(0, ge=0)
    # Slots only that level (or a higher one) may take: a free slot is kept for it while lower levels wait.
    reserved_slots: dict[Priority, Annotated[int, Field(ge=0)]] = Field(default_factory=dict)
    # A waiting run goes up one level (in the queue's order only) for each this many minutes it waited; 0: never.
    aging_minutes: float = Field(0, ge=0)
    # Aging never lifts a run above this level.
    aging_top: Priority = Priority.MID
    # A run waiting this long is logged as a warning (once); 0: never.
    warn_wait_minutes: float = Field(0, ge=0)
    # How often waiting runs are looked at between starts (aging and long-wait logs); 0: only when a slot frees.
    check_seconds: float = Field(0, ge=0)
    # The log names the running sources of these levels ("high: goout"); the other levels show a count.
    name_running_levels: list[Priority] = Field(default_factory=list)
    # Runs started by these triggers go before every level (a person waiting for them).
    first_triggers: list[str] = Field(default_factory=list)
