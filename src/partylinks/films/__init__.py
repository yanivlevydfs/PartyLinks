"""Films in Israel's cinemas: one film across every chain, its release date in Israel, and whether it is for kids.

The home rows of new films (``home_rails.films``) are built on this package:

* ``titles``: a listing's title -> its film's key, whatever the chain, version or dub ("-מדובב לרוסית", "(ה"ק)",
  "אנגלית - חגיגות 25 שנה", Arabic / Cyrillic second titles), and the grouping of listings into films;
* ``kids``: a kids' / family film by the chains' own fields (Cinema City's categories, Planet's attributes,
  Movieland's genres, a Hebrew dub) and Seret's genres;
* ``seret``: seret.co.il's national "new in cinemas" list and its films' premiere dates, a dating source only;
* ``releases``: each film's release date: the chains' own dates first (Cinema City's ``dateStarted``, Planet /
  Rav-Hen's ``releaseDate``, kept on their events as ``extra[RELEASED]``), then Seret's;
* ``store``: the two tables (Seret's films, every listing title's film) and their reads and writes;
* ``jobs``: the worker's refresh of both.

This module stays light: the scrapers import ``RELEASED`` and ``release_day`` from it.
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
