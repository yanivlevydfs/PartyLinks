"""Apply a run-priority change at once. A whole config version waits for the worker's running sources (hours
after a deploy); the levels touch no scraper, so only they are taken from the newest version, the rest stays."""

from __future__ import annotations

import logging
from typing import Any

from partylinks.config import Settings
from partylinks.run_priority.levels import FIELD

log = logging.getLogger(__name__)

# Worker commands (partylinks.worker.runner) the admin sends: apply the newest levels, send the run queue.
APPLY_COMMAND = "run_priority"
QUEUE_COMMAND = "run_queue"


def with_levels(current: Settings, newest: Settings) -> Settings:
    """``current`` with the `run_priority:` block and every source's level taken from ``newest``."""
    sources: dict[str, dict[str, Any] | None] = {}
    for name, block in current.sources.items():
        if not isinstance(block, dict):
            sources[name] = block
            continue
        fresh = newest.sources.get(name)
        level = fresh.get(FIELD) if isinstance(fresh, dict) else None
        updated = {k: v for k, v in block.items() if k != FIELD}
        if level is not None:
            updated[FIELD] = level
        if updated.get(FIELD) != block.get(FIELD):
            log.info("run priority of %s: %s -> %s", name, block.get(FIELD) or "default", level or "default")
        sources[name] = updated
    if newest.run_priority != current.run_priority:
        log.info("run_priority settings changed: %s", newest.run_priority.model_dump(mode="json"))
    return current.model_copy(update={"sources": sources, "run_priority": newest.run_priority})
