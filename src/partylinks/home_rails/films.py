"""The home row of new films in Israel's cinemas (a home_rails row with ``new_films``): one card per film.

Films only, and only this row: home_rails.exclude_genres ([cinema], the owner's rule of 29.11.2026) keeps every
other row free of screenings, and this row reads nothing but the cinema genre (minus its row's ``exclude``:
live shows, lectures, operas in cinema halls).

A film is its title without the version the chains add ("-מדובב", "(מדובב)", "מדובב לעברית", 3D, IMAX), so the
dubbed and the original copy, in every branch, chain and day, are one card: its nearest screening.

Its release date in Israel is the earliest of its listings' ``extra.released`` (partylinks.films): Cinema City's
``dateStarted`` and Planet / Rav-Hen's ``releaseDate``. A film no chain dates (only HOT, Lev, Movieland or a
cinematheque show it) is left out: past screenings are purged within the hour, so its earliest stored screening
is today for every film already running and would call each one new.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta

from sqlalchemy import ColumnElement, Date, Subquery, cast, func, select
from sqlalchemy.dialects.postgresql import distinct_on

from partylinks.db import EventRow
from partylinks.films import RELEASED

# A trailing version tag (repeated: "3D מדובב"), dashes and brackets around it; a dub in any language
# ("-מדובב לרוסית", "-מדובב לצרפתית" at Cinema City, 30.11.2026) is the same film.
_VERSION = r"([[:space:]]*[-–(]*[[:space:]]*(מדובב([[:space:]]+ל[^[:space:]()]+)?|תלת[[:space:]-]?מימד|2d|3d|4dx|imax)[)]?)+[[:space:]]*$"

FILM = func.regexp_replace(func.lower(func.btrim(EventRow.title)), _VERSION, "")
_RELEASED = EventRow.extra[RELEASED].as_string()


def _releases() -> Subquery:
    """Each dated film's release in Israel: the earliest any of its listings gives."""
    return (
        select(FILM.label("film"), func.min(cast(_RELEASED, Date)).label("released"))
        .where(_RELEASED.regexp_match(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"))  # a broken value never fails the cast
        .group_by(FILM)
        .subquery()
    )


def recent(today: date, days: int) -> ColumnElement[bool]:
    """Listings of films released in Israel in the last ``days`` days, today included (not the coming ones)."""
    rel = _releases()
    return FILM.in_(select(rel.c.film).where(rel.c.released > today - timedelta(days=days), rel.c.released <= today))


def released() -> ColumnElement[date]:
    """The listing's film's release date (None: undated), for ordering and the card."""
    rel = _releases()
    return select(rel.c.released).where(rel.c.film == FILM).scalar_subquery()


def one_per_film(where: Sequence[ColumnElement[bool]]) -> ColumnElement[bool]:
    """Each film's nearest listing ``where`` matches; at the same time, the one on the most ticket sites."""
    nearest = (
        select(EventRow.id)
        .where(*where)
        .ext(distinct_on(FILM))
        .order_by(FILM, EventRow.start_at, EventRow.group_size.desc().nulls_last(), EventRow.id)
    )
    return EventRow.id.in_(nearest)


__all__ = ["FILM", "one_per_film", "recent", "released"]
