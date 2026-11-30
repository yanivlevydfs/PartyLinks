"""The films' two tables, on the app's one Base (``Database.create_schema`` creates them; partylinks.db imports this
module), and their reads and writes.

* ``seret_films``: each film Seret's new-films list showed, dated, with its genres. Never purged: a film keeps its
  release date after it leaves the list (week 5), so it is never new again.
* ``film_titles``: every cinema listing's title (lowered and trimmed, ``LISTING_KEY``) -> its film (one card per
  film across chains and versions), the film's release date and which source gave it, whether it is a kids'
  film, and whether the title may name the card (Hebrew, no foreign dub). Rewritten by each refresh
  (films.jobs); a title no longer listed keeps its row.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import Boolean, Date, Integer, String, Text, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Mapped, Session, mapped_column

from partylinks.db import Base, EventRow, JSONType, UTCDateTime, utcnow
from partylinks.films import RELEASED, release_day
from partylinks.films.seret import Film

# A listing's title as the tables key it: what SQL and Python both read from the event row.
LISTING_KEY = func.lower(func.btrim(EventRow.title))


class SeretFilmRow(Base):
    __tablename__ = "seret_films"

    mid: Mapped[int] = mapped_column(Integer, primary_key=True)  # Seret's film id (s_movies.asp?MID=)
    title: Mapped[str] = mapped_column(Text)
    english: Mapped[str | None] = mapped_column(Text)
    released: Mapped[date] = mapped_column(Date)  # its release in Israel (this release's, for a re-release)
    genres: Mapped[list[str]] = mapped_column(JSONType, default=list)
    listed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)  # last seen on the list


class FilmTitleRow(Base):
    __tablename__ = "film_titles"

    key: Mapped[str] = mapped_column(Text, primary_key=True)  # LISTING_KEY of the listings
    film: Mapped[str] = mapped_column(Text, index=True)  # its film (titles.group): one card per film
    released: Mapped[date | None] = mapped_column(Date)  # the film's release in Israel; None: no source dates it
    dated_by: Mapped[str | None] = mapped_column(String(32))  # "cinemacity", "planet", "seret"...
    kids: Mapped[bool] = mapped_column(Boolean, default=False)
    shown: Mapped[bool] = mapped_column(Boolean, default=True)  # may name the film's card
    title: Mapped[str] = mapped_column(Text)  # one listing's title as listed
    sources: Mapped[list[str]] = mapped_column(JSONType, default=list)  # the sources listing it at the last refresh
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


@dataclass
class Listing:
    """One cinema listing title, with what its listings tell of the film (several events share a title)."""

    key: str
    title: str
    sources: set[str] = field(default_factory=set)
    released: dict[str, date] = field(default_factory=dict)  # source -> the earliest date it gives
    genres: set[str] = field(default_factory=set)
    english: set[str] = field(default_factory=set)
    languages: set[str] = field(default_factory=set)
    max_age: int | None = None
    live: bool = False  # a live show in a cinema hall (Cinema City's extra.live_show), not a film


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def listings(session: Session, cinema_genres: Sequence[str], since: datetime) -> list[Listing]:
    """Every title of the cinema genre's listings starting from ``since``, each with its listings' facts."""
    extra = EventRow.extra
    rows = session.execute(
        select(
            LISTING_KEY,
            EventRow.title,
            EventRow.source,
            EventRow.min_age,
            extra[RELEASED].as_string(),
            extra["movie_genres"],
            extra["original_title"].as_string(),
            extra["english_title"].as_string(),
            extra["languages"],
            extra["live_show"].as_boolean(),
        )
        .where(or_(*(EventRow.genres.contains([g]) for g in cinema_genres)), EventRow.start_at >= since)
        .distinct()
    ).all()
    found: dict[str, Listing] = {}
    for key, title, source, min_age, released, genres, original, english, languages, live in rows:
        if not key:
            continue
        item = found.setdefault(key, Listing(key=key, title=title))
        item.sources.add(source)
        item.live = item.live or bool(live)
        if (day := release_day(released)) and (d := date.fromisoformat(day)):
            item.released[source] = min(d, item.released.get(source, d))
        item.genres.update(_strings(genres))
        item.english.update(x for x in (original, english) if x)
        item.languages.update(_strings(languages))
        if min_age is not None:
            item.max_age = max(min_age, item.max_age or 0)
    return list(found.values())


def seret_films(session: Session) -> list[Film]:
    return [
        Film(r.mid, r.title, r.english, r.released, list(r.genres or [])) for r in session.scalars(select(SeretFilmRow))
    ]


# A stored date this far from the list's new one is another release's (a re-release): the new one replaces it.
_RERELEASE = timedelta(days=60)


def save_seret(session: Session, films: Iterable[Film]) -> None:
    """The list's films: a new one inserted; a known one keeps its earlier date unless the new is a re-release."""
    stored = {r.mid: r for r in session.scalars(select(SeretFilmRow))}
    now = utcnow()
    for f in films:
        row = stored.get(f.mid)
        if row is None:
            session.add(SeretFilmRow(mid=f.mid, title=f.title, english=f.english, released=f.released,
                                     genres=f.genres, listed_at=now))  # fmt: skip
            continue
        if f.released - row.released > _RERELEASE or f.released < row.released:
            row.released = f.released
        row.title, row.listed_at = f.title, now
        row.english = f.english or row.english
        row.genres = f.genres or row.genres


def last_listed(session: Session) -> datetime | None:
    return session.scalar(select(func.max(SeretFilmRow.listed_at)))


@dataclass(frozen=True)
class Resolved:
    key: str
    film: str
    released: date | None
    dated_by: str | None
    kids: bool
    shown: bool
    title: str
    sources: list[str]


def save_titles(session: Session, resolved: Iterable[Resolved]) -> int:
    """Upsert each title's film; returns how many."""
    rows = [
        {"key": r.key, "film": r.film, "released": r.released, "dated_by": r.dated_by, "kids": r.kids,
         "shown": r.shown, "title": r.title, "sources": r.sources, "updated_at": utcnow()}
        for r in resolved
    ]  # fmt: skip
    for start in range(0, len(rows), 500):
        chunk = rows[start : start + 500]
        stmt = insert(FilmTitleRow).values(chunk)
        session.execute(
            stmt.on_conflict_do_update(
                index_elements=[FilmTitleRow.key],
                set_={c: stmt.excluded[c] for c in chunk[0] if c != "key"},
            )
        )
    return len(rows)


def stored_titles(session: Session) -> dict[str, FilmTitleRow]:
    return {r.key: r for r in session.scalars(select(FilmTitleRow))}


__all__ = [
    "LISTING_KEY",
    "FilmTitleRow",
    "Listing",
    "Resolved",
    "SeretFilmRow",
    "last_listed",
    "listings",
    "save_seret",
    "save_titles",
    "seret_films",
    "stored_titles",
]
