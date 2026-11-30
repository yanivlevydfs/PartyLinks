"""Run priority levels (high, mid, low): a source's `run_priority:` in its settings.yaml block, or a site's in a
multi-site source (munievents `sites:`). How each level is treated lives in `run_priority:` (config.py)."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from enum import StrEnum
from typing import Any

log = logging.getLogger(__name__)

FIELD = "run_priority"  # the key in a source block and in a site entry


class Priority(StrEnum):
    """Highest first: the declaration order is the rank."""

    HIGH = "high"
    MID = "mid"
    LOW = "low"


LEVELS: tuple[Priority, ...] = tuple(Priority)


def rank(level: Priority) -> int:
    """0 is the highest."""
    return LEVELS.index(level)


def raised(level: Priority, steps: int, top: Priority) -> Priority:
    """``level`` lifted ``steps`` levels, never above ``top`` (a level already above ``top`` keeps its place)."""
    if steps <= 0 or rank(level) <= rank(top):
        return level
    return LEVELS[max(rank(level) - steps, rank(top))]


def resolve(name: str, block: Any, default: Priority) -> Priority:
    """A source's level from its raw config block; ``default`` when it sets none. A value that is not a level
    is logged and ignored (the block's own validation reports it too)."""
    value = block.get(FIELD) if isinstance(block, Mapping) else None
    if value is None:
        return default
    try:
        return Priority(value)
    except ValueError:
        log.error("%s: %s %r is not one of %s, using %s", name, FIELD, value, [str(lv) for lv in LEVELS], default)
        return default


def by_priority[T](items: Iterable[T], level_of: Callable[[T], Priority]) -> list[T]:
    """Highest level first; items of one level keep their given order."""
    return sorted(items, key=lambda item: rank(level_of(item)))
