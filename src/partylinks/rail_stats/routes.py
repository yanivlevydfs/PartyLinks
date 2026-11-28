"""``POST /events/rails/hits``: one visit's home-row views and clicks (web/src/home_layout/hits.ts, a beacon at
pagehide); ``GET /admin/api/insights/rows``: the admin's rows tab."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query, Request, Response, status
from pydantic import BaseModel, Field

from partylinks.accounts.guard import limited
from partylinks.admin import AdminDep
from partylinks.home_layout import known_rows
from partylinks.rail_stats import models

if TYPE_CHECKING:
    from partylinks.config import Settings

public = APIRouter(tags=["events"])
admin = APIRouter(prefix="/admin/api/insights", tags=["admin"], dependencies=[AdminDep])


class RailHitsIn(BaseModel):
    # Bounded here too (the configured cap, row_stats.max_keys, is applied below): a huge body is refused early.
    views: list[str] = Field(default_factory=list, max_length=1000)
    clicks: list[str] = Field(default_factory=list, max_length=1000)


# No SameOrigin: a beacon can't set our header. Nothing personal is written, only counters of known rows, under a
# per-IP rate limit; and never a session of the request (SessionDep): the write runs in the background.
@public.post(
    "/events/rails/hits",
    status_code=status.HTTP_204_NO_CONTENT,
    include_in_schema=False,
    dependencies=[limited("rail_hits", "rail_hits")],
)
def rail_hits(body: RailHitsIn, request: Request) -> Response:
    cfg: Settings = request.app.state.settings
    h = cfg.home_layout
    if h.stats:
        known, cap = known_rows(cfg), h.row_stats.max_keys
        views = list(dict.fromkeys(k for k in body.views if k in known))[:cap]  # a view once per row and visit
        clicks = [k for k in body.clicks if k in known][:cap]
        if views or clicks:
            models.record_later(request.app.state.db, views, clicks, cfg.timezone)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _rows(request: Request, days: int | None) -> dict[str, Any]:
    cfg: Settings = request.app.state.settings
    s = cfg.home_layout.row_stats
    windows = sorted({*s.windows, *([days] if days else [])})
    flag = days or windows[-1]  # the window "weak" is read from
    today = datetime.now(ZoneInfo(cfg.timezone)).date()
    with request.app.state.db.session(write=False) as session:
        # A window of N days: today and the N - 1 before it.
        per = {w: models.totals(session, today - timedelta(days=w - 1)) for w in windows}
    section = cfg.home_layout.section_of()
    order, known = [r.key for r in cfg.home_rails.rows], known_rows(cfg)
    # The rows in config order, then the smart ones, then rows counted before they were removed.
    keys = list(dict.fromkeys([*order, *sorted(known - set(order)), *sorted(per[windows[-1]])]))
    rows = []
    for key in keys:
        counts = {str(w): {"views": per[w].get(key, (0, 0))[0], "clicks": per[w].get(key, (0, 0))[1]} for w in windows}
        views, clicks = per[flag].get(key, (0, 0))
        rows.append({
            "key": key,
            "section": section.get(key, cfg.home_layout.default_section),
            "windows": counts,
            "weak": views >= s.min_views and clicks / views < s.min_ctr,
            "configured": key in known,
        })  # fmt: skip
    return {
        "enabled": cfg.home_layout.stats,
        "days": flag,
        "windows": windows,
        "min_views": s.min_views,
        "min_ctr": s.min_ctr,
        "rows": rows,
    }


@admin.get("/rows")
async def rows(request: Request, days: int | None = Query(None, ge=1, le=400)) -> dict[str, Any]:
    """Every home row's views, clicks and click-through for each of row_stats.windows (and ``days``), its
    section, and whether it is weak (seen at least min_views times, clicked under min_ctr) over ``days``."""
    return await asyncio.to_thread(_rows, request, days)
