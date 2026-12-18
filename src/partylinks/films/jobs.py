"""The worker's films job: every ``films.refresh_minutes`` (the first soon after start), Seret's list when due, then
every cinema listing title's film, release date and kids' flag (films.releases) into ``film_titles``."""

from __future__ import annotations

import asyncio
import logging
import threading
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

import httpx
from apscheduler.triggers.interval import IntervalTrigger

from partylinks.films import releases, seret, store
from partylinks.scrapers.base import proxy_list, redact

if TYPE_CHECKING:
    from apscheduler.schedulers.asyncio import AsyncIOScheduler

    from partylinks.config import Settings
    from partylinks.db import Database
    from partylinks.service import ScrapeService

log = logging.getLogger(__name__)


def refresh(db: Database, settings: Settings, stop: threading.Event | None = None, read_seret: bool = True) -> int:
    """One pass; returns how many titles were written. Seret failing leaves its stored films as they were."""
    cfg = settings.films
    now = datetime.now(UTC)
    today = now.astimezone(ZoneInfo(settings.timezone)).date()
    if read_seret and cfg.seret:
        with db.session(write=False) as session:
            last = store.last_listed(session)
            known = {f.mid for f in store.seret_films(session)}
        if last is None or now - last >= timedelta(hours=cfg.seret_hours):
            try:
                proxies = proxy_list(settings.http.municipal_proxy) if cfg.seret_municipal_proxy else []
                films = seret.fetch(cfg, known, today, stop, proxy=proxies[0] if proxies else None)
            except httpx.HTTPError as exc:
                log.warning("films: Seret's new-films list failed (%s); its stored dates stand", redact(str(exc)))
            else:
                with db.session() as session:
                    store.save_seret(session, films)
                log.info("films: Seret lists %d new films", len(films))
    cinema = settings.enrichment.expand_genres(["cinema"])
    with db.session(write=False) as session:
        found = store.listings(session, cinema, now - timedelta(hours=cfg.past_hours))
        dated = store.seret_films(session)
        before = {k: (r.released, r.dated_by) for k, r in store.stored_titles(session).items()}
    resolved = releases.resolve(found, dated, before)
    with db.session() as session:
        written = store.save_titles(session, resolved)
    films_dated = {r.film for r in resolved if r.released}
    log.info("films: %d titles, %d films dated", written, len(films_dated))
    return written


async def _run(scrape: ScrapeService) -> None:
    try:
        await asyncio.to_thread(refresh, scrape.db, scrape.settings, scrape._stopping)
    except Exception:
        log.exception("films refresh failed")


def schedule(scheduler: AsyncIOScheduler, settings: Settings, scrape: ScrapeService) -> None:
    """Called by ``scheduler.build_scheduler``."""
    if not settings.films.enabled:
        return
    scheduler.add_job(
        _run, IntervalTrigger(minutes=settings.films.refresh_minutes, timezone=settings.timezone), args=(scrape,),
        id="films", name="films:releases", max_instances=1, coalesce=True,
        next_run_time=datetime.now(UTC) + timedelta(minutes=3),
        misfire_grace_time=settings.scheduler.misfire_grace_seconds,
    )  # fmt: skip


__all__ = ["refresh", "schedule"]
