""""Interesting events": the weekly digest's and the broadcast channel's (phase 2) selection. Upcoming
events of the weekend (or tonight) matching the words, the most clicked in the last week first, then those
with a picture, then the soonest. One show once (its soonest date). No party starting in the hours of a day of
mourning (partylinks.mourning) up to the picks' last day: the weekend's digest goes out days before."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session, defer, selectinload

from partylinks.config import Settings
from partylinks.db import ClickRow, EventRow, utcnow
from partylinks.mourning.core import clauses as mourning


def picks(
    session: Session, cfg: Settings, query: str | None, when: Literal["weekend", "tonight"], today: date, limit: int,
    exclude: set[str] | None = None,
) -> list[EventRow]:  # fmt: skip
    from partylinks.api import build_event_filters  # local: api imports the bot

    dated = {"weekend": True} if when == "weekend" else {"on_date": today}
    filters = build_event_filters(cfg, q=query or None, **dated)  # type: ignore[arg-type]
    last = today + timedelta(days=(5 - today.weekday()) % 7) if when == "weekend" else today  # to Saturday
    if when == "weekend":  # this weekend, not every weekend ahead
        filters.append(EventRow.local_date <= last)
    until = datetime.combine(last + timedelta(days=1), time(), tzinfo=ZoneInfo(cfg.timezone))
    filters += mourning(cfg, datetime.now(UTC), until)  # no party of a day of mourning's hours is a pick
    clicks = (
        select(ClickRow.event_id, func.count().label("n"))
        .where(ClickRow.at >= utcnow() - timedelta(days=cfg.bot.picks_clicks_days)).group_by(ClickRow.event_id).subquery()
    )  # fmt: skip
    rows = session.scalars(
        select(EventRow).outerjoin(clicks, clicks.c.event_id == EventRow.id).where(*filters)
        .order_by(func.coalesce(clicks.c.n, 0).desc(), EventRow.image_url.is_(None), EventRow.start_at.asc().nulls_last(), EventRow.id)
        .limit(limit * cfg.bot.picks_overshoot)
        .options(selectinload(EventRow.images), defer(EventRow.description), defer(EventRow.extra))
    ).all()  # fmt: skip
    out: list[EventRow] = []
    titles: set[str] = set()
    for row in rows:
        if row.id in (exclude or set()) or row.title.casefold() in titles:
            continue
        out.append(row)
        titles.add(row.title.casefold())
        if len(out) == limit:
            break
    return out
