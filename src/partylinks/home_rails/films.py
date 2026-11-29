"""The home rows of new films in Israel's cinemas (a home_rails row with ``new_films``): one card per film.

Films only, and only these rows: home_rails.exclude_genres ([cinema], the owner's rule of 29.11.2026) keeps every
other row free of screenings, and these rows read nothing but the cinema genre (minus their row's ``exclude``:
live shows, lectures, operas in cinema halls).

Every chain's listings are in them: what film each title is, its release date and whether it is a kids' film come
from ``film_titles`` (partylinks.films, refreshed by the worker): Cinema City's and Planet / Rav-Hen's own dates,
then Seret's for the films only Lev, HOT, Movieland or a cinematheque show. A title the table does not have yet (a
film listed since its last refresh) or no source dates is left out. A card is named by a Hebrew title that is no
foreign dub (Planet's Russian copies, "-מדובב לרוסית" are the same film's versions).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta

from sqlalchemy import ColumnElement, select
from sqlalchemy.dialects.postgresql import distinct_on

from partylinks.db import EventRow
from partylinks.films.store import LISTING_KEY, FilmTitleRow


def recent(today: date, days: int, kids: bool = False) -> ColumnElement[bool]:
    """Listings of films released in Israel in the last ``days`` days, today included (not the coming ones);
    ``kids``: kids' and family films only."""
    titles = select(FilmTitleRow.key).where(
        FilmTitleRow.shown, FilmTitleRow.released > today - timedelta(days=days), FilmTitleRow.released <= today
    )
    if kids:
        titles = titles.where(FilmTitleRow.kids)
    return LISTING_KEY.in_(titles)


def released() -> ColumnElement[date]:
    """The listing's film's release date (None: undated), for ordering and the card."""
    return select(FilmTitleRow.released).where(FilmTitleRow.key == LISTING_KEY).scalar_subquery()


def one_per_film(where: Sequence[ColumnElement[bool]]) -> ColumnElement[bool]:
    """Each film's nearest listing ``where`` matches; at the same time, the one on the most ticket sites."""
    nearest = (
        select(EventRow.id)
        .join(FilmTitleRow, FilmTitleRow.key == LISTING_KEY)
        .where(*where)
        .ext(distinct_on(FilmTitleRow.film))
        .order_by(FilmTitleRow.film, EventRow.start_at, EventRow.group_size.desc().nulls_last(), EventRow.id)
    )
    return EventRow.id.in_(nearest)


__all__ = ["one_per_film", "recent", "released"]
