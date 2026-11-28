"""The home page's sections (``home_layout:`` in settings.yaml): one layout for every visitor, sent with the rows
(/events/rails ``layout``) so the shared response cache stays shared; the browser orders it (web/src/home_layout)."""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import TYPE_CHECKING

from pydantic import BaseModel

if TYPE_CHECKING:
    from partylinks.config import Settings

log = logging.getLogger(__name__)


class LayoutSectionOut(BaseModel):
    key: str
    rows: list[str]
    show: int
    icon: str = ""
    he: str | None = None
    en: str | None = None


class ContextRuleOut(BaseModel):
    key: str
    days: list[str] = []
    from_hour: int
    to_hour: int
    sections: list[str] = []
    rows: list[str] = []


class LayoutOut(BaseModel):
    """What web/src/home_layout/arrange.ts needs, nothing per visitor (~3KB of JSON)."""

    sections: list[LayoutSectionOut]
    default_section: str
    lead_section: str | None
    holiday_first: bool
    holiday_section: str
    # Holiday rows whose holiday is near (its dates start within holiday_pages.rail_days): moved up with it.
    holiday_rows: list[str] = []
    region_section: str
    region_rows: dict[str, str] = {}
    # The region_rows' regions as enrichment.regions boxes (lat_min, lat_max, lng_min, lng_max), in their order.
    regions: dict[str, list[tuple[float, float, float, float]]] = {}
    region_keep_hours: int
    context: list[ContextRuleOut] = []
    timezone: str  # the context rules' hours and days are in this time zone
    stats: bool  # count views and clicks per row (POST /events/rails/hits)
    view_ratio: float
    max_keys: int


def known_rows(cfg: Settings) -> set[str]:
    """Every row key the home page may show: home_rails rows, the smart rows and the coming holiday's."""
    from partylinks.smartrails.config import SMART_ROWS

    return {*(r.key for r in cfg.home_rails.rows), *SMART_ROWS, "holiday"}


def near_holiday_rows(cfg: Settings, today: date) -> list[str]:
    """home_rails rows of a holiday or a month whose dates start within holiday_pages.rail_days, in config order."""
    soon = today + timedelta(days=cfg.holiday_pages.rail_days)
    out = []
    for row in cfg.home_rails.rows:
        if not (row.holiday or row.month):
            continue
        try:
            span = row.window(today, cfg.holiday_pages.seasons)
        except Exception:
            log.exception("home_layout: no dates for row %r", row.key)
            continue
        if span and span[0] <= soon and span[1] >= today:
            out.append(row.key)
    return out


def layout_out(cfg: Settings, today: date, holiday: bool) -> LayoutOut | None:
    """The layout for /events/rails; None while home_layout.enabled is off (the flat list). ``holiday``: the
    response has the coming holiday's own row."""
    h = cfg.home_layout
    if not h.enabled or not h.sections:
        return None
    boxes = {r.key: r.boxes for r in cfg.enrichment.regions if r.key in h.region_rows and r.boxes}
    return LayoutOut(
        sections=[
            LayoutSectionOut(key=s.key, rows=s.rows, show=s.show or h.show_default, icon=s.icon, he=s.he, en=s.en)
            for s in h.sections
        ],
        default_section=h.default_section,
        lead_section=h.lead_section,
        holiday_first=h.holiday_first,
        holiday_section=h.holiday_section,
        holiday_rows=[*(["holiday"] if holiday else []), *near_holiday_rows(cfg, today)],
        region_section=h.region_section,
        region_rows={k: v for k, v in h.region_rows.items() if k in boxes},
        regions=boxes,
        region_keep_hours=h.region_keep_hours,
        context=[ContextRuleOut.model_validate(c.model_dump()) for c in h.context],
        timezone=cfg.timezone,
        stats=h.stats,
        view_ratio=h.row_stats.view_ratio,
        max_keys=h.row_stats.max_keys,
    )
