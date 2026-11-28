"""The ``rail_stats`` table: anonymous views and clicks per home row and day (docs/home-personalization.md §8).
No IP, cookie, user agent or visitor id: only the counters. On the app's one Base, so ``Database.create_schema``
creates it (partylinks.db imports this module)."""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import Date, Integer, Text, delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Mapped, Session, mapped_column

from partylinks.db import Base, Database

log = logging.getLogger(__name__)


class RailStatRow(Base):
    __tablename__ = "rail_stats"

    rail: Mapped[str] = mapped_column(Text, primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True, index=True)
    views: Mapped[int] = mapped_column(Integer, default=0)
    clicks: Mapped[int] = mapped_column(Integer, default=0)


# Written here, one at a time, never on the request's own thread (as popularity.record_later): a report must not
# hold a second connection of the pool while the request holds one, nor make the visitor wait.
_WRITER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rail-hits")


def record_later(db: Database, views: Iterable[str], clicks: Iterable[str], timezone: str) -> None:
    """``record`` in the background."""
    _WRITER.submit(record, db, list(views), list(clicks), timezone)


def wait() -> None:
    """Until every report sent so far is written (tests; the writer is one thread, so in order)."""
    _WRITER.submit(lambda: None).result()


def record(db: Database, views: list[str], clicks: list[str], timezone: str) -> None:
    """One upsert for the whole report, on its own connection: adds to the day's counters (two first reports of a
    day at once both count: ON CONFLICT adds, never a primary-key clash)."""
    seen, hit = Counter(views), Counter(clicks)
    day = datetime.now(ZoneInfo(timezone)).date()
    rows = [{"rail": k, "day": day, "views": seen[k], "clicks": hit[k]} for k in sorted({*seen, *hit})]
    if not rows:
        return
    stat = RailStatRow.__table__.c
    stmt = insert(RailStatRow).values(rows)
    try:
        with db.engine.begin() as conn:
            conn.execute(stmt.on_conflict_do_update(
                index_elements=[stat.rail, stat.day],
                set_={"views": stat.views + stmt.excluded.views, "clicks": stat.clicks + stmt.excluded.clicks},
            ))  # fmt: skip
    except SQLAlchemyError as exc:  # lost counts are not worth an error anywhere
        log.warning("row hits not recorded: %s", exc)


def totals(session: Session, since: date) -> dict[str, tuple[int, int]]:
    """{row key: (views, clicks)} from ``since`` (a local date) on."""
    rows = session.execute(
        select(RailStatRow.rail, func.sum(RailStatRow.views), func.sum(RailStatRow.clicks))
        .where(RailStatRow.day >= since)
        .group_by(RailStatRow.rail)
    ).all()
    return {rail: (v or 0, c or 0) for rail, v, c in rows}  # SUM of an integer is a bigint: an int


def prune(db: Database, keep_days: int, timezone: str) -> None:
    """Called with retention: days older than ``keep_days``."""
    cutoff = datetime.now(ZoneInfo(timezone)).date() - timedelta(days=keep_days)
    with db.session() as session:
        session.execute(delete(RailStatRow).where(RailStatRow.day < cutoff))
