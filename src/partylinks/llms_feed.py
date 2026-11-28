"""Every upcoming event as plain Markdown for AI assistants and answer engines (ChatGPT, Claude, Perplexity,
Gemini): ``/llms-full.txt`` is the index (one line per day, with its event count), ``/llms/events/<YYYY-MM-DD>.md``
a day's events, ``PAGE_SIZE`` a page (``?page=2``...). Never one giant response: llms.txt lists the next
``seo.llms_limit`` events, these pages the rest, each from the API's response cache.

Each event line: its SPOTX page (``/e/<code>``, the one link to cite), date and time (the venue's own time), venue,
city and country, price, lineup, genres and the ticket link (``/go/``, the seller's page through our redirect).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from partylinks import seo
from partylinks.config import Settings
from partylinks.countries import country_name
from partylinks.db import EventRow, upcoming_filter

PAGE_SIZE = 1000  # events per page: ~250 kB of Markdown
MEDIA = "text/markdown; charset=utf-8"
# A cache of its own: a crawler reading every day would push the API's JSON out of the shared one, and a page is
# reused for an hour (scrapes write all day; following each write rebuilt it on every read).
TTL_SECONDS = 3600
CACHE_MB = 32
MAX_DAYS = 3 * 366  # the furthest day served (events are listed years ahead at most)
MAX_PAGES = 1000


def _base(*where: Any) -> list[Any]:
    """Upcoming primary events, in Israel and abroad, not places open every day (as the sitemap)."""
    return [upcoming_filter(), EventRow.is_primary.is_(True), seo._NOT_PLACE, *where]


def day_counts(session: Session) -> list[tuple[date | None, int]]:
    """(day, events) for every day with an upcoming event, soonest first (undated ones first)."""
    rows = session.execute(
        select(EventRow.local_date, func.count()).where(*_base()).group_by(EventRow.local_date).order_by(EventRow.local_date.asc().nulls_first())
    ).all()  # fmt: skip
    return [(d, n) for d, n in rows]


def _day_path(day: date | None) -> str:
    return f"/llms/events/{day.isoformat() if day else 'undated'}.md"


def index(session: Session, cfg: Settings) -> str:
    base = cfg.site.base_url
    days = day_counts(session)
    now = datetime.now(ZoneInfo(cfg.timezone))
    lines = [
        f"# {cfg.site.name}: every upcoming event",
        "",
        (f"> Every upcoming event on {cfg.site.name}, in Israel and abroad, one Markdown file per day ({PAGE_SIZE} events "
         "a page, `?page=2`...). Each event: its page on the site (cite this link), date and time (the venue's own time), "
         "venue, city, country, price, lineup, genres and the ticket link."),
        "",
        f"Last updated: {now:%Y-%m-%d %H:%M} (Asia/Jerusalem). {sum(n for _, n in days)} events. Summary: {base}/llms.txt",
        "",
        "## Days",
    ]  # fmt: skip
    for day, n in days:
        pages = -(-n // PAGE_SIZE)
        more = f" ({pages} pages)" if pages > 1 else ""
        lines.append(f"- [{day.isoformat() if day else 'Undated'}]({base}{_day_path(day)}): {n} events{more}")
    return "\n".join(lines) + "\n"


def _line(row: EventRow, cfg: Settings) -> str:
    place = ", ".join(p for p in [row.city, country_name(row.country, "en") if row.country and row.country != "ZZ" else "Israel" if not row.country else None] if p)  # fmt: skip
    parts = [seo._summary(row, cfg, "en"), place]
    if row.genres:
        parts.append(", ".join(seo.genre_label(g, "en") for g in row.genres[:5]))
    parts.append(f"tickets: {seo._ticket_url(row, cfg)}")
    return f"- [{row.title}]({seo._url(cfg, seo.event_path(row))}): " + " · ".join(p for p in parts if p)


def day_page(session: Session, cfg: Settings, day: date | None, page: int) -> str | None:
    """A day's events, page ``page`` (from 1); None when there is no such page."""
    if page < 1:
        return None
    on_day = EventRow.local_date.is_(None) if day is None else EventRow.local_date == day
    total = session.scalar(select(func.count()).select_from(EventRow).where(*_base(on_day))) or 0
    pages = -(-total // PAGE_SIZE)
    if page > pages:
        return None
    rows = session.scalars(
        select(EventRow).where(*_base(on_day)).order_by(EventRow.start_at.asc().nulls_first(), EventRow.id)
        .offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)
    ).all()  # fmt: skip
    base, name = cfg.site.base_url, day.isoformat() if day else "Undated"
    lines = [f"# {cfg.site.name}: events on {name}" + (f" (page {page} of {pages})" if pages > 1 else ""), ""]
    lines.append(f"{total} events. All days: {base}/llms-full.txt")
    if page < pages:
        lines.append(f"Next page: {base}{_day_path(day)}?page={page + 1}")
    lines += ["", *(_line(r, cfg) for r in rows)]
    return "\n".join(lines) + "\n"


def register(app: FastAPI) -> None:
    from partylinks.api import ResponseCache  # local: api imports seo, which registers this

    api_cfg = app.state.settings.api
    cache = ResponseCache(
        ttl=TTL_SECONDS, max_bytes=CACHE_MB << 20, max_stale=api_cfg.html_max_stale_seconds, follow_writes=False,
        build_wait=api_cfg.cache_build_wait_seconds,
    )  # fmt: skip

    def cfg(request: Request) -> Settings:
        return request.app.state.settings

    @app.get("/llms-full.txt", include_in_schema=False)
    def full(request: Request) -> PlainTextResponse:
        def build() -> bytes:
            with request.app.state.db.session(write=False) as session:
                return index(session, cfg(request)).encode()

        body = cache.get(("/llms-full.txt", ""), build)[0]
        return PlainTextResponse(body, media_type=MEDIA)

    @app.get("/llms/events/{name}.md", include_in_schema=False)
    def day(name: str, request: Request, page: int = 1) -> Response:
        if name == "undated":
            on: date | None = None
        else:
            try:
                on = date.fromisoformat(name)
            except ValueError:
                return Response(status_code=404)
            today = datetime.now(ZoneInfo(cfg(request).timezone)).date()
            if not -1 <= (on - today).days <= MAX_DAYS:  # never cache a page per made-up day
                return Response(status_code=404)
        if not 1 <= page <= MAX_PAGES:
            return Response(status_code=404)

        def build() -> tuple[bytes, int]:
            with request.app.state.db.session(write=False) as session:
                text = day_page(session, cfg(request), on, page)
            return (text.encode(), 200) if text is not None else (b"", 404)

        body, status = cache.get((request.url.path, f"page={page}"), build)
        return Response(body, status_code=status, media_type=MEDIA) if status == 200 else Response(status_code=404)
