"""A film's release date in Israel, as the cinema chains' own feeds give it.

Cinema City's PRES features (``dateStarted``) and Planet / Rav-Hen's films (``releaseDate``) date each film's
opening in Israel; their events keep it in ``extra[RELEASED]`` (an ISO date). The home row of new films
(``home_rails.films``) reads it for every listing of the same film, whichever chain sells it.
"""

from __future__ import annotations

from datetime import date
from typing import Any

RELEASED = "released"  # the event's extra key: the film's release date in Israel, "2026-11-26"


def release_day(value: Any) -> str | None:
    """'2026-11-26' / '2026-11-26T00:00:00' -> '2026-11-26'; anything else (none, a broken date) -> None."""
    text = str(value or "").strip()[:10]
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


__all__ = ["RELEASED", "release_day"]
