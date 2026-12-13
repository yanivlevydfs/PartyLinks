"""Shared parts of the football clubs' fixture sources (``mhaifafc``, ``maccabitlvfc``).

A club's site names a ground by its short or sponsor name ("סמי עופר", "שלמה ביטוח", "מרים"); each source's
config maps those names to the stadium (venue, town and a measured OSM pin). A ground in an Arab-society town
(``skip: true``: Sakhnin's Doha stadium) gives no event, by the project's rule. A name the table does not know
is a failure of that one game (the table needs a line), never a guessed place.
"""

from __future__ import annotations

from datetime import date, datetime, time

from pydantic import BaseModel

from partylinks.parsing import clean_str, zone


class Stadium(BaseModel):
    """One ground as the club's site names it (``match``), with its measured place."""

    match: str
    venue_name: str | None = None
    address: str | None = None
    city: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    skip: bool = False  # an Arab-society town: no events there


class UnknownStadiumError(ValueError):
    """The site names a ground the source's table does not hold."""


def find_stadium(name: str | None, stadiums: list[Stadium]) -> Stadium:
    """The ground the site names ("סמי עופר"), matched on the whole cleaned name."""
    key = clean_str(name) or ""
    for stadium in stadiums:
        if stadium.match == key:
            return stadium
    raise UnknownStadiumError(f"stadium {key!r} is not in the source's stadiums table")


def kickoff(day: date, clock: time | None, tz: str) -> tuple[datetime, bool]:
    """The game's start in Israel's zone; a game whose time is not final is dated only (``time_known`` false)."""
    local = zone(tz)
    if clock is None:
        return datetime.combine(day, time(0, 0), local), False
    return datetime.combine(day, clock, local), True
