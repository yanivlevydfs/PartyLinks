"""The landing pages people search for, kept ready: the busiest cities, genres and city + genre pairs.

A landing page that no one had opened since the process started was built in its first visitor's request: 2.5-6 s
for /city/tel-aviv, /genre/g_tech and the like (production, 15.12.2026), and the warm-up covered none of them. A page
built once is served at once for ``api.html_max_stale_seconds`` (a day) while it is rebuilt behind, so one read
every few hours keeps it from ever being cold (and keeps it among the recently used, last out of the page cache)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.orm import Session

from partylinks.config import Settings

log = logging.getLogger(__name__)

PAUSE_SECONDS = 2.0  # between pages: visitors' builds go first, and the two refresh threads keep up
TRIES = 3  # a 503 (a visitor is building) is tried again


def landing_paths(session: Session, cfg: Settings, limit: int) -> list[str]:
    """At most ``limit`` addresses, the busiest first, taking turns: a city, a genre, a city's genre, and the weekend
    pages of the same city and genre. Only pages that exist now."""
    from partylinks.seo import city_genre_counts, city_pages, genre_counts  # local: seo imports the api

    by_city = city_genre_counts(session, cfg)
    # An event counts once per genre here, so this ranks the cities; it is no event count.
    cities = sorted(city_pages(session, cfg), key=lambda c: -sum(by_city.get(c.he, {}).values()))
    city_weekend = {c.key for c in city_pages(session, cfg, "weekend")}
    genres, genre_weekend = genre_counts(session, cfg), genre_counts(session, cfg, "weekend")
    pairs = sorted(((n, c.key, g) for c in cities for g, n in by_city.get(c.he, {}).items()), key=lambda p: -p[0])
    turns = [
        [f"/city/{c.key}" for c in cities],
        [f"/genre/{g}" for g in genres],
        [f"/city/{key}/{g}" for _, key, g in pairs],
        [f"/city/{c.key}/weekend" for c in cities if c.key in city_weekend],
        [f"/genre/{g}/weekend" for g in genre_weekend],
    ]
    longest = max(map(len, turns))
    return [turn[i] for i in range(longest) for turn in turns if i < len(turn)][:limit]


async def read_all(paths: list[str], get: Callable[[str], Awaitable[Any]], pause: float = PAUSE_SECONDS) -> int:
    """Each page read once, one at a time; returns how many answered 200."""
    ready = 0
    for path in paths:
        for _ in range(TRIES):
            try:
                status = (await get(path)).status_code
            except Exception:  # a cold page is only slower
                log.exception("landing page warm-up of %s failed", path)
                break
            await asyncio.sleep(pause)
            if status != 503:
                ready += status == 200
                break
    return ready


async def keep_warm(app: Any, get: Callable[[str], Awaitable[Any]]) -> None:
    """Reads the landing pages every ``api.warm_landing_minutes``, the first time after the startup warm-up's minutes."""
    await asyncio.sleep(120)
    while True:
        api = app.state.settings.api

        def paths() -> list[str]:
            with app.state.db.session(write=False) as session:
                return landing_paths(session, app.state.settings, api.warm_landing_pages)  # noqa: B023 (run at once)

        try:
            found = await asyncio.to_thread(paths)
            ready = await read_all(found, get)
            log.info("landing pages kept warm: %d of %d", ready, len(found))
        except Exception:  # a cold page is only slower
            log.exception("landing page warm-up failed")
        await asyncio.sleep(api.warm_landing_minutes * 60)
