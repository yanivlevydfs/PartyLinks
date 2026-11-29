"""Short venue and artist links: ``https://spotx.fun/v/<code>`` (a venue) and ``https://spotx.fun/a/<code>`` (an
artist), the one canonical address of their pages.

The same 8-character codes as the events' short links (``partylinks.shortlinks``: Sqids over 27 letters a reader
can't confuse), made from ``venue:<name>`` / ``artist:<name>`` (the name in lower case), so a venue or an artist
keeps its code when its events are deleted and scraped again. Stored in ``venue_codes`` / ``artist_codes`` (code
and name both unique): on the rare clash the next candidate of the same name is taken, and once stored a code
never changes.

``/venue/<name>`` and ``/artist/<name>`` (the old addresses, the name percent-encoded: long, and broken by chat
apps) answer 301 to the short one once there is a code. Codes are given to every venue and artist with a page
(an upcoming event; artists as the index lists them) by the worker, at its start and every ~15 minutes
(``fill``), never while a page is served (pages only read).
"""

from __future__ import annotations

import logging
import threading
import time
import weakref
from collections import Counter
from datetime import datetime
from typing import Literal
from urllib.parse import quote

from sqlalchemy import Engine, String, Text, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from partylinks.db import Base, Database, EventRow, UTCDateTime, dialect_insert, upcoming_filter, utcnow
from partylinks.shortlinks import candidate, normalize

log = logging.getLogger(__name__)

Kind = Literal["venue", "artist"]


class VenueCodeRow(Base):
    __tablename__ = "venue_codes"

    code: Mapped[str] = mapped_column(String(12), primary_key=True)
    key: Mapped[str] = mapped_column(Text, unique=True)  # the name, lower case (as the page matches it)
    name: Mapped[str] = mapped_column(Text)  # its spelling when the code was given
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ArtistCodeRow(Base):
    __tablename__ = "artist_codes"

    code: Mapped[str] = mapped_column(String(12), primary_key=True)
    key: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


_ROWS: dict[str, type[VenueCodeRow | ArtistCodeRow]] = {"venue": VenueCodeRow, "artist": ArtistCodeRow}
_SHORT = {"venue": "/v/", "artist": "/a/"}
_LONG = {"venue": "/venue/", "artist": "/artist/"}


def key_of(name: str) -> str:
    return name.strip().lower()


def path(kind: Kind, code: str) -> str:
    return f"{_SHORT[kind]}{code}"


def code_of(text: str) -> str | None:
    """The code a /v/ or /a/ link names ("X7K2M9QD).", "x7k2m9qd/barby"), or None."""
    return normalize(text)


# --------------------------------------------------------------------------- reading (pages)
MAX_AGE_S = 300.0  # a code given in another process shows in links within this
_cache: weakref.WeakKeyDictionary[Engine, dict[str, tuple[float, dict[str, str], dict[str, str]]]] = (
    weakref.WeakKeyDictionary()
)
_lock = threading.Lock()


def _maps(session: Session, kind: Kind) -> tuple[dict[str, str], dict[str, str]]:
    """(key -> code, code -> name), every code of ``kind``, at most every MAX_AGE_S per process and database."""
    engine = session.get_bind().engine
    if (hit := _cache.get(engine, {}).get(kind)) and time.monotonic() - hit[0] < MAX_AGE_S:
        return hit[1], hit[2]
    with _lock:
        if (hit := _cache.get(engine, {}).get(kind)) and time.monotonic() - hit[0] < MAX_AGE_S:
            return hit[1], hit[2]
        row = _ROWS[kind]
        rows = session.execute(select(row.code, row.key, row.name)).all()
        maps = ({r.key: r.code for r in rows}, {r.code: r.name for r in rows})
        _cache.setdefault(engine, {})[kind] = (time.monotonic(), *maps)
        return maps


def short_path(session: Session, kind: Kind, name: str) -> str:
    """A venue's or an artist's page address: its short link, or the old one while it has no code yet."""
    code = _maps(session, kind)[0].get(key_of(name))
    return path(kind, code) if code else f"{_LONG[kind]}{quote(name, safe='')}"


def venue_path(session: Session, name: str) -> str:
    return short_path(session, "venue", name)


def artist_path(session: Session, name: str) -> str:
    return short_path(session, "artist", name)


def name_for(session: Session, kind: Kind, code: str) -> str | None:
    """The venue or artist a code names (its spelling when the code was given), or None."""
    found = _maps(session, kind)[1].get(code)
    if found is None:  # given since this process's copy: one indexed read
        row = _ROWS[kind]
        found = session.scalar(select(row.name).where(row.code == code))
    return found


# --------------------------------------------------------------------------- giving codes (worker)
def assign(session: Session, kind: Kind, names: dict[str, str]) -> dict[str, str]:
    """A free code for each key (key -> its spelling): its own candidate, else the next one."""
    if not names:
        return {}
    row = _ROWS[kind]
    attempt = dict.fromkeys(names, 0)
    chosen: dict[str, str] = {}
    pending = sorted(names)
    while pending:
        wanted = {k: candidate(f"{kind}:{k}", attempt[k]) for k in pending}
        taken = set(session.scalars(select(row.code).where(row.code.in_(set(wanted.values())))))
        used = set(chosen.values())
        pending = []
        for key, code in wanted.items():
            if code in taken or code in used:
                attempt[key] += 1
                pending.append(key)
            else:
                chosen[key] = code
                used.add(code)
    return chosen


def _wanted(session: Session, kind: Kind, verified_only: bool) -> Counter[str]:
    """Each name with a page, counted by its events (the most used spelling of a key wins)."""
    if kind == "artist":
        from partylinks.seo import _names  # local: seo imports this module

        names = _names(session, "artists", verified_only)  # the artists the index and sitemap list
        return Counter({n: len(names) - i for i, n in enumerate(names)})  # most events first
    names = session.scalars(
        select(EventRow.venue_name).where(
            upcoming_filter(), EventRow.is_primary.is_(True), EventRow.venue_name.is_not(None)
        )
    )
    return Counter(n for n in names if n)


def fill(db: Database, kind: Kind = "venue", verified_only: bool = False, batch: int = 2000) -> int:
    """Codes for the venues / artists with a page that have none. Returns how many were given."""
    row = _ROWS[kind]
    with db.session(write=False) as session:
        counted = _wanted(session, kind, verified_only)
        have = set(session.scalars(select(row.key)))
    spelling: dict[str, tuple[int, str]] = {}  # key -> its most used spelling
    for name, n in counted.items():
        key = key_of(name or "")
        if key and any(c.isalpha() for c in key) and key not in have and n > spelling.get(key, (0, ""))[0]:
            spelling[key] = (n, name.strip())
    todo = sorted(spelling)
    given = 0
    for start in range(0, len(todo), batch):
        names = {k: spelling[k][1] for k in todo[start : start + batch]}
        try:
            with db.session() as session:
                codes = assign(session, kind, names)
                now = utcnow()
                rows = [{"code": c, "key": k, "name": names[k], "created_at": now} for k, c in codes.items()]
                session.execute(dialect_insert(session, row).values(rows).on_conflict_do_nothing())
                given += len(rows)
        except IntegrityError:  # another process gave one of these meanwhile: the next fill picks again
            log.debug("%s codes: a code was taken meanwhile, next pass retries", kind)
    if given:
        log.info("%s codes: %d got a short code", kind, given)
    return given


def fill_all(db: Database, artists_verified_only: bool) -> None:
    fill(db, "venue")
    fill(db, "artist", artists_verified_only)
