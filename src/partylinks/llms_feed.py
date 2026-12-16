"""Every upcoming event as plain Markdown for AI assistants and answer engines (ChatGPT, Claude, Perplexity,
Gemini): ``/llms-full.txt`` is the index (one line per day, per city and per genre, with its event count),
``/llms/events/<YYYY-MM-DD>.md`` a day's events, ``/llms/city/<key>.md`` a city's and ``/llms/genre/<genre>.md`` a
genre's (in Israel; the cities and genres with a landing page, under the same keys and rules as ``/city/<key>`` and
``/genre/<genre>``), ``PAGE_SIZE`` a page (``?page=2``...). Never one giant response: llms.txt lists the next
``seo.llms_limit`` events, these pages the rest, each from this module's response cache.

Each event line: its SPOTX page (``/e/<code>``, the one link to cite), date and time (the venue's own time), venue,
city and country, price, lineup, genres and the ticket link (``/go/``, the seller's page through our redirect).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from partylinks import seo
from partylinks.config import CitySettings, Settings
from partylinks.countries import country_name
from partylinks.db import EventRow, upcoming_filter

PAGE_SIZE = 1000  # events per page: ~250 kB of Markdown
LINKS_PAGE = 5000  # landing pages per page of /llms/pages.md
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
    lines += [_index_line(day.isoformat() if day else "Undated", f"{base}{_day_path(day)}", n) for day, n in days]
    cities = city_counts(session, cfg)
    if cities:
        lines += ["", "## By city", ""]
        lines += [_index_line(c.he, f"{base}{_city_path(c.key)}", n) for c, n in cities]
    genres = genre_file_counts(session, cfg)
    if genres:
        lines += ["", "## By genre", ""]
        lines += [_index_line(seo.genre_label(g, "he"), f"{base}{_genre_path(g)}", n) for g, n in genres]
    return "\n".join(lines) + "\n"


def _index_line(name: str, url: str, n: int) -> str:
    pages = -(-n // PAGE_SIZE)
    # Every page linked, not only the first: an assistant reading the index alone missed the rest of a busy day.
    more = f" ({pages} pages: " + " ".join(f"[{i}]({url}?page={i})" for i in range(2, pages + 1)) + ")" if pages > 1 else ""
    return f"- [{name}]({url}): {n} events{more}"


# ----------------------------------------------------------------------------- by city and by genre
# In Israel only (abroad has its own country and city pages), and only the cities and genres that have a landing
# page (seo.city_pages, seo.genre_counts: the same thresholds), so every file links a page that exists.
_ISRAEL = EventRow.country.is_(None)


def _city_path(key: str) -> str:
    return f"/llms/city/{key}.md"


def _genre_path(genre: str) -> str:
    return f"/llms/genre/{genre}.md"


def city_counts(session: Session, cfg: Settings) -> list[tuple[CitySettings, int]]:
    """(city, events) for every city with a landing page and an upcoming event in Israel, most events first:
    one grouped count (``city`` is indexed), matched to the pages by the city's Hebrew name, as the pages are."""
    rows = session.execute(select(EventRow.city, func.count()).where(*_base(_ISRAEL)).group_by(EventRow.city)).all()
    counts = {city: n for city, n in rows}
    found = [(c, counts.get(c.he, 0)) for c in seo.city_pages(session, cfg)]
    return sorted((x for x in found if x[1]), key=lambda x: -x[1])


def genre_file_counts(session: Session, cfg: Settings) -> list[tuple[str, int]]:
    """(genre, events) for every genre with a landing page and an upcoming event in Israel, most events first.
    Genres are a JSON list, so one read of the upcoming events' genres, each event counted with its umbrella genres
    (``with_parents``, as seo.genre_counts): an umbrella's file lists its sub-genres' events too (``_genre_filter``)."""
    counts: Counter[str] = Counter()
    for genres in session.scalars(select(EventRow.genres).where(*_base(_ISRAEL))):
        counts.update(cfg.enrichment.with_parents(genres or []))
    pages = seo.genre_counts(session, cfg)
    return [(g, n) for g, n in counts.most_common() if g in pages]


def city_page(session: Session, cfg: Settings, key: str, page: int) -> str | None:
    """A city's upcoming events in Israel, page ``page``; None when the city has no landing page or no such page."""
    city = next((c for c in seo.city_pages(session, cfg) if c.key == key), None)
    if city is None:
        return None
    where = [_ISRAEL, EventRow.city == city.he]
    return _listing(session, cfg, f"events in {city.he} ({city.en})", _city_path(key), f"/city/{key}", where, page)


def genre_page(session: Session, cfg: Settings, genre: str, page: int) -> str | None:
    """A genre's upcoming events in Israel (an umbrella genre with its sub-genres), page ``page``; None when the
    genre has no landing page or no such page."""
    if genre not in seo.genre_counts(session, cfg):
        return None
    name = f"{seo.genre_label(genre, 'he')} ({seo.genre_label(genre, 'en')}) events in Israel"
    where = [_ISRAEL, seo._genre_filter(genre, cfg)]
    return _listing(session, cfg, name, _genre_path(genre), f"/genre/{genre}", where, page)


def _line(row: EventRow, cfg: Settings) -> str:
    place = ", ".join(p for p in [row.city, country_name(row.country, "en") if row.country and row.country != "ZZ" else "Israel" if not row.country else None] if p)  # fmt: skip
    parts = [seo._summary(row, cfg, "en"), place]
    if row.genres:
        parts.append(", ".join(seo.genre_label(g, "en") for g in row.genres[:5]))
    parts.append(f"tickets: {seo._ticket_url(row, cfg)}")
    return f"- [{row.title}]({seo._url(cfg, seo.event_path(row))}): " + " · ".join(p for p in parts if p)


def day_page(session: Session, cfg: Settings, day: date | None, page: int) -> str | None:
    """A day's events, page ``page`` (from 1); None when there is no such page."""
    on_day = EventRow.local_date.is_(None) if day is None else EventRow.local_date == day
    name = f"events on {day.isoformat() if day else 'Undated'}"
    return _listing(session, cfg, name, _day_path(day), None, [on_day], page)


def _listing(
    session: Session, cfg: Settings, name: str, path: str, landing: str | None, where: list[Any], page: int
) -> str | None:
    """Events matching ``where``, soonest first, page ``page`` (from 1) of ``PAGE_SIZE``; None when there is no such
    page. ``landing``: the site's page for the same events (/city/<key>, /genre/<genre>), linked at the top."""
    if page < 1:
        return None
    total = session.scalar(select(func.count()).select_from(EventRow).where(*_base(*where))) or 0
    pages = -(-total // PAGE_SIZE)
    if page > pages:
        return None
    rows = session.scalars(
        select(EventRow).where(*_base(*where)).order_by(EventRow.start_at.asc().nulls_first(), EventRow.id)
        .offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)
    ).all()  # fmt: skip
    base = cfg.site.base_url
    lines = [f"# {cfg.site.name}: {name}" + (f" (page {page} of {pages})" if pages > 1 else ""), ""]
    lines.append(f"{total} events. All days, cities and genres: {base}/llms-full.txt")
    if landing:
        lines.append(f"On the site: {base}{landing}")
    if page < pages:
        lines.append(f"Next page: {base}{path}?page={page + 1}")
    lines += ["", *(_line(r, cfg) for r in rows)]
    return "\n".join(lines) + "\n"


def pages_page(session: Session, cfg: Settings, page: int) -> str | None:
    """Every landing page of the site with its Hebrew and English address, ``LINKS_PAGE`` a page."""
    base, found = cfg.site.base_url, seo._landing_paths(session, cfg)
    pages = -(-len(found) // LINKS_PAGE)
    if not 1 <= page <= pages:
        return None
    lines = [f"# {cfg.site.name}: every page of events" + (f" (page {page} of {pages})" if pages > 1 else ""), ""]
    lines.append(f"{len(found)} pages, each a live list of upcoming events. Every event: {base}/llms-full.txt")
    if page < pages:
        lines.append(f"Next page: {base}/llms/pages.md?page={page + 1}")
    lines += ["", *(f"- [{he}]({base}{p}) · [{en}]({base}{p}?lang=en)" for p, he, en in found[(page - 1) * LINKS_PAGE : page * LINKS_PAGE])]
    return "\n".join(lines) + "\n"


def register(app: FastAPI) -> None:
    from partylinks.api import ResponseCache  # local: api imports seo, which registers this

    api_cfg = app.state.settings.api
    cache = ResponseCache(
        ttl=TTL_SECONDS, max_bytes=CACHE_MB << 20, max_stale=api_cfg.html_max_stale_seconds, follow_writes=False,
        build_wait=api_cfg.cache_build_wait_seconds, gate=getattr(app.state, "build_gate", None),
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

    def listing(request: Request, page: int, make: Callable[[Session, Settings, int], str | None]) -> Response:
        """A city's or a genre's file through the cache. Only keys the config knows get here (a made-up one is never
        cached); a known one without a landing page caches its 404, as a past page does."""
        if not 1 <= page <= MAX_PAGES:
            return Response(status_code=404)

        def build() -> tuple[bytes, int]:
            with request.app.state.db.session(write=False) as session:
                text = make(session, cfg(request), page)
            return (text.encode(), 200) if text is not None else (b"", 404)

        body, status = cache.get((request.url.path, f"page={page}"), build)
        return Response(body, status_code=status, media_type=MEDIA) if status == 200 else Response(status_code=404)

    @app.get("/llms/pages.md", include_in_schema=False)
    def all_pages(request: Request, page: int = 1) -> Response:
        return listing(request, page, pages_page)

    @app.get("/llms/city/{key}.md", include_in_schema=False)
    def city(key: str, request: Request, page: int = 1) -> Response:
        if key not in {c.key for c in seo._page_cities(cfg(request))}:  # the config and GeoNames: no query
            return Response(status_code=404)
        return listing(request, page, lambda session, c, p: city_page(session, c, key, p))

    @app.get("/llms/genre/{genre}.md", include_in_schema=False)
    def genre(genre: str, request: Request, page: int = 1) -> Response:
        e = cfg(request).enrichment
        if genre not in {*e.genres, *e.declared_genres, *e.genre_families, *e.genre_groups}:
            return Response(status_code=404)
        return listing(request, page, lambda session, c, p: genre_page(session, c, genre, p))
