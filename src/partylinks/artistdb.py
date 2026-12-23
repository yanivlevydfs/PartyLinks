"""Artist dictionary in the main database (tables ``artists`` and ``artist_profiles``).

Every lineup name ever saved is recorded here and kept after its event is purged, so a name a
source glues together ("MOSKOMILLEROADARU") can be split on artists seen before. Blocked names are
never accepted as artists (``partylinks artists block``).

``artist_profiles`` holds artists a ticket site curates (Go-Out, Eventer and Mevalim artist catalogs,
or performers an event links): photo, type, genre and links. Their names are always known, and are
also spotted in event text. A profile sent again only fills in what is still missing or changed;
another source's photo / links are never wiped by a sparser profile.
"""

from __future__ import annotations

import builtins
import logging
from collections import Counter
from collections.abc import Iterable
from datetime import datetime, timedelta
from itertools import batched
from urllib.parse import quote

from sqlalchemy import Boolean, Integer, LargeBinary, Text, func, select, update
from sqlalchemy.orm import Mapped, Session, mapped_column

from partylinks.artists import ArtistProfile
from partylinks.db import Base, Database, NullableJSON, UTCDateTime, dialect_insert, utcnow, with_db_retry

log = logging.getLogger(__name__)

_PROFILE_COLUMNS = ("name", "source", "kind", "genre", "image_url", "spotify_url", "profile_url", "links")


class ArtistRow(Base):
    __tablename__ = "artists"

    key: Mapped[str] = mapped_column(Text, primary_key=True)  # casefolded name
    name: Mapped[str] = mapped_column(Text)  # spelling as first seen
    seen: Mapped[int] = mapped_column(Integer, default=0)  # times saved in a lineup
    blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    first_seen: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ArtistProfileRow(Base):
    __tablename__ = "artist_profiles"

    key: Mapped[str] = mapped_column(Text, primary_key=True)  # casefolded name
    name: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    kind: Mapped[str | None] = mapped_column(Text)  # dj / producer / singer
    genre: Mapped[str | None] = mapped_column(Text)
    image_url: Mapped[str | None] = mapped_column(Text)
    spotify_url: Mapped[str | None] = mapped_column(Text)
    profile_url: Mapped[str | None] = mapped_column(Text)
    links: Mapped[list[str] | None] = mapped_column(NullableJSON)  # Instagram, YouTube, SoundCloud, site...
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    # The stored copy of image_url (partylinks.artist_photos): photo_url is the URL last tried, photo its
    # WebP (None when that download failed: the site shows an event picture instead), photo_at when.
    photo_url: Mapped[str | None] = mapped_column(Text)
    photo: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    photo_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


def photo_path(key: str) -> str:
    return f"/artist-photos/{quote(key, safe='')}.webp"


def shown_image(key: str, image_url: str | None, photo_url: str | None, stored: bool) -> str | None:
    """The picture the site shows for a profile: the stored copy only; else none (the index then shows one
    of the artist's event pictures). Never the source site's URL (2026-11-28)."""
    return photo_path(key) if stored else None


def _stored_keys(session: Session) -> builtins.set[str]:
    return set(session.scalars(select(ArtistProfileRow.key).where(ArtistProfileRow.photo.is_not(None))))


def profile_of(session: Session, name: str) -> ArtistProfile | None:
    """One curated artist's profile, as ``ArtistBook.profiles`` gives it, without loading every profile: the web
    app's artist page draws its heading (photo, kind, genre) from its /landing-info, not from every artist's list."""
    key = name.strip().casefold()
    r = session.scalar(select(ArtistProfileRow).where(ArtistProfileRow.key == key))  # photo is deferred: not loaded
    if r is None:
        return None
    stored = session.scalar(
        select(ArtistProfileRow.key).where(ArtistProfileRow.key == key, ArtistProfileRow.photo.is_not(None))
    )
    return ArtistProfile(name=r.name, source=r.source, kind=r.kind, genre=r.genre,
                         image_url=shown_image(r.key, r.image_url, r.photo_url, stored is not None),
                         spotify_url=r.spotify_url, profile_url=r.profile_url, links=list(r.links or []))  # fmt: skip


class ArtistBook:
    def __init__(self, db: Database) -> None:
        self.db = db

    def load(self) -> tuple[builtins.set[str], builtins.set[str]]:  # builtins: the class's own set() shadows it
        """(known names, blocked names), both casefolded. Profiled artists are always known."""
        # Whole-table reads at every run's start (~95k + ~47k rows): long_read, as the run's 2-minute statement
        # cut-off also counts a busy worker's slow taking of the rows (mjc, 23.12.2026 19:42).
        with self.db.long_read() as session:
            rows = session.execute(select(ArtistRow.key, ArtistRow.blocked)).all()
            profiled = set(session.scalars(select(ArtistProfileRow.key)))
        blocked = {k for k, b in rows if b}
        return ({k for k, b in rows if not b} | profiled) - blocked, blocked

    def profiles(self) -> dict[str, ArtistProfile]:
        """Curated artists by casefolded name."""
        with self.db.long_read() as session:  # whole-table read: see load()
            rows = session.scalars(select(ArtistProfileRow)).all()  # photo is deferred: never loaded here
            stored = _stored_keys(session)
        return {
            r.key: ArtistProfile(name=r.name, source=r.source, kind=r.kind, genre=r.genre,
                                 image_url=shown_image(r.key, r.image_url, r.photo_url, r.key in stored),
                                 spotify_url=r.spotify_url, profile_url=r.profile_url, links=list(r.links or []))
            for r in rows
        }  # fmt: skip

    def photo(self, key: str) -> tuple[bytes, datetime] | None:
        """The stored WebP of an artist's photo, and when it was stored."""
        with self.db.session(write=False) as session:
            row = session.execute(
                select(ArtistProfileRow.photo, ArtistProfileRow.photo_at).where(ArtistProfileRow.key == key)
            ).first()
        return (row.photo, row.photo_at or utcnow()) if row and row.photo else None

    def pending_photos(
        self, source: str, names: Iterable[str], retry_after: timedelta, wanted: builtins.set[str] | None
    ) -> list[tuple[str, str]]:
        """(key, image_url) of this source's profiles (its own, or named in its run) whose photo is not stored
        for that URL yet: never tried, or failed more than ``retry_after`` ago. ``wanted``: only these keys."""
        keys = {n.strip().casefold() for n in names if n.strip()}
        with self.db.session(write=False) as session:
            rows = session.execute(
                select(ArtistProfileRow.key, ArtistProfileRow.image_url, ArtistProfileRow.photo_url,
                       ArtistProfileRow.photo_at, ArtistProfileRow.source).where(ArtistProfileRow.image_url.is_not(None))
            ).all()  # fmt: skip
            stored = _stored_keys(session)
        cutoff = utcnow() - retry_after
        out = []
        for r in rows:
            if r.source != source and r.key not in keys:
                continue
            if wanted is not None and r.key not in wanted:
                continue
            if not str(r.image_url).startswith(("http://", "https://")):
                continue
            done = r.photo_url == r.image_url and (r.key in stored or (r.photo_at is not None and r.photo_at > cutoff))
            if not done:
                out.append((r.key, r.image_url))
        return out

    def save_photos(self, results: list[tuple[str, str, bytes | None]]) -> None:
        """(key, url, webp or None when the download failed). A failure keeps an earlier stored photo."""
        now = utcnow()

        def save() -> None:
            with self.db.session() as session:
                for key, url, webp in sorted(results):  # key order: lock order
                    values: dict[str, object] = {"photo_url": url, "photo_at": now}
                    if webp is not None:
                        values["photo"] = webp
                    session.execute(update(ArtistProfileRow).where(ArtistProfileRow.key == key).values(**values))

        if results:
            with_db_retry("artist photos", save)

    def save_profiles(self, profiles: Iterable[ArtistProfile]) -> int:
        now = utcnow()
        by_key = {
            p.name.strip().casefold(): {"key": p.name.strip().casefold(), **{c: getattr(p, c) for c in _PROFILE_COLUMNS},
                                        "name": p.name.strip(), "links": p.links or None, "updated_at": now}
            for p in profiles if p.name.strip()
        }  # fmt: skip
        rows = [by_key[k] for k in sorted(by_key)]  # one row per key, in key order (lock order)
        if not rows:
            return 0

        def save() -> None:
            with self.db.session() as session:
                table = ArtistProfileRow.__table__.c
                # Another source's photo / links survive a sparser profile of the same artist.
                keep = {"name", "source", "updated_at"}
                for chunk in batched(rows, 2000):  # PostgreSQL takes at most 65,535 parameters a statement
                    stmt = dialect_insert(session, ArtistProfileRow).values(list(chunk))
                    session.execute(stmt.on_conflict_do_update(index_elements=["key"], set_={
                        c: stmt.excluded[c] if c in keep else func.coalesce(stmt.excluded[c], table[c])
                        for c in (*_PROFILE_COLUMNS, "updated_at")
                    }))  # fmt: skip

        with_db_retry("artist profiles", save)
        return len(rows)

    def rows(self) -> list[tuple[str, int, bool]]:
        """(name, seen, blocked), most seen first."""
        with self.db.session(write=False) as session:
            rows = session.execute(select(ArtistRow.key, ArtistRow.name, ArtistRow.seen, ArtistRow.blocked)).all()
        return [(r.name, r.seen, r.blocked) for r in sorted(rows, key=lambda r: (-r.seen, r.key))]

    def set(self, name: str, blocked: bool) -> None:
        """Add a name by hand, or (un)block it."""
        now = utcnow()

        def save() -> None:
            with self.db.session() as session:
                stmt = dialect_insert(session, ArtistRow).values(
                    key=name.strip().casefold(), name=name.strip(), seen=0, blocked=blocked, first_seen=now, last_seen=now
                )
                session.execute(stmt.on_conflict_do_update(index_elements=["key"], set_={"blocked": stmt.excluded.blocked}))

        with_db_retry("artist", save)

    def record(self, names: Iterable[str], session: Session | None = None) -> None:
        """Count lineup names. Inside ``session`` (the caller's write transaction) when given, so a batch
        of events and its artists commit together; else in a transaction of its own."""
        spelling: dict[str, str] = {}
        seen: Counter[str] = Counter()
        for name in (n.strip() for n in names):  # spellings of one name ("Dali", "DALI") are one row
            if name:
                spelling.setdefault(name.casefold(), name)
                seen[name.casefold()] += 1
        if not seen:
            return
        now = utcnow()
        rows = [{"key": k, "name": spelling[k], "seen": seen[k], "blocked": False, "first_seen": now, "last_seen": now}
                for k in sorted(seen)]  # key order: concurrent writers lock rows in the same order

        def write(session: Session) -> None:
            for chunk in batched(rows, 2000):  # PostgreSQL takes at most 65,535 parameters a statement
                stmt = dialect_insert(session, ArtistRow).values(list(chunk))
                session.execute(stmt.on_conflict_do_update(
                    index_elements=["key"], set_={"seen": ArtistRow.seen + stmt.excluded.seen, "last_seen": stmt.excluded.last_seen}
                ))  # fmt: skip

        if session is not None:
            write(session)
            return

        def save() -> None:
            with self.db.session() as own:
                write(own)

        with_db_retry("artists", save)


def lineup_images(session: Session, names: list[str]) -> dict[str, str]:
    """Lineup name -> its profile photo, for the names a ticket site pictured."""
    keys = {n.strip().casefold(): n for n in names if n.strip()}
    if not keys:
        return {}
    rows = session.execute(
        select(
            ArtistProfileRow.key, ArtistProfileRow.image_url, ArtistProfileRow.photo_url,
            ArtistProfileRow.photo.is_not(None).label("stored"),
        ).where(ArtistProfileRow.key.in_(list(keys)), ArtistProfileRow.image_url.is_not(None))
    ).all()  # fmt: skip
    found = {keys[r.key]: shown_image(r.key, r.image_url, r.photo_url, bool(r.stored)) for r in rows}
    return {name: url for name, url in found.items() if url}
