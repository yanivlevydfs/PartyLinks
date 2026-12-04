"""Command line entry point.

    partylinks serve                 # API (+ the worker process when the scheduler is on)
    partylinks worker                # scheduler + sources (started by serve; see partylinks/worker)
    partylinks scrape [SOURCE ...]   # run sources once (default: all enabled)
    partylinks sources               # list configured sources
    partylinks cleanup               # purge events that are over (retention)
    partylinks chillz-links          # page of Chillz links to open and save into the inbox
    partylinks venue-profiles        # read Eventer's venue catalog (logo, about) now, not on its next run
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import threading
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select

from partylinks.artistdb import ArtistBook
from partylinks.config import get_settings
from partylinks.db import Database
from partylinks.logs import setup_logging
from partylinks.scrapers import SCRAPERS, build_scraper, configured_sources
from partylinks.service import RunResult, ScrapeService
from partylinks.worker.supervisor import WorkerProcess

# Command results. INFO even under the WARNING default: they are what the command reports.
log = logging.getLogger("partylinks.cli")


def _scrape(names: list[str]) -> int:
    settings = get_settings()
    sources = configured_sources(settings)
    selected = names or [name for name, cfg in sources.items() if cfg.enabled]
    unknown = [n for n in selected if n not in sources]
    if unknown:
        log.error("unknown or unconfigured source(s): %s", ", ".join(unknown))
        return 2

    db = Database(settings.database.url, settings.database.echo, settings.database)
    db.create_schema()
    # Never the runs' owner: in production a CLI scrape (railway ssh) runs beside the live worker, and owning them
    # marked the worker's running runs "interrupted" (1.12.2026). The worker marks a dead process's runs at its start.
    service = ScrapeService(settings, db, owns_runs=False)

    # All sources in parallel, each on its own thread / event loop / HTTP client.
    results = asyncio.run(service.run_sources(selected, trigger="cli"))
    service.shutdown()
    for name, r in zip(selected, results, strict=True):
        if not isinstance(r, RunResult):
            log.error("%-10s crashed  %s: %s", name, type(r).__name__, r)
            continue
        log.log(logging.ERROR if r.status == "failed" else logging.INFO,
                "%-10s %-8s found=%d saved=%d failed=%d%s", r.source, r.status, r.events_found, r.events_saved,
                r.events_failed, "  error=" + r.error if r.error else "")  # fmt: skip
    return 0 if all(isinstance(r, RunResult) and r.status != "failed" for r in results) else 1


def _serve(reload: bool = False) -> int:
    import uvicorn

    from partylinks.api import create_app
    from partylinks.config import project_path

    settings = get_settings()
    # Only these proxies may set the client address (X-Forwarded-For); the Server header is dropped.
    net = {"proxy_headers": True, "forwarded_allow_ips": ",".join(settings.security.trusted_proxies), "server_header": False,
           # Shed load past this many open connections (503) instead of slowing to a crawl; drop idle keep-alives fast.
           "limit_concurrency": settings.api.limit_concurrency, "timeout_keep_alive": 5}
    if reload:
        # Development: restart on any change under src/. Config changes don't need it (admin -> apply).
        # Only the worker writes the log file: two processes on one file break rotation on Windows.
        setup_logging(settings.logging.model_copy(update={"file": None}))
        uvicorn.run(
            "partylinks.api:create_app", factory=True, reload=True, reload_dirs=[str(project_path("src"))],
            host=settings.api.host, port=settings.api.port, log_config=None, **net,
        )  # fmt: skip
    else:
        # Scraping in a worker process of its own, so it never slows the site (partylinks/worker).
        separate = settings.scheduler.enabled and settings.scheduler.separate_process
        if separate and settings.api.web_processes > 1:
            return _serve_processes(settings, net)
        app = create_app(settings, start_scheduler=False if separate else None, worker_process=separate, overrides=True)
        net["limit_concurrency"] = app.state.settings.api.limit_concurrency  # with the admin's override
        # The worker's heartbeat, once the app has started (app.state.worker): a hung worker is restarted.
        state = lambda: app.state.worker.state() if getattr(app.state, "worker", None) else None
        supervisor = WorkerProcess(settings.scheduler, state) if separate else None
        if supervisor:
            supervisor.start()
        # A deploy's SIGTERM stops the worker at once, beside uvicorn's own shutdown: Railway kills the container 30 s
        # after it, and the worker was stopped only once uvicorn returned (28 s waiting on open connections), so
        # its running runs died unrecorded on every deploy (1.12.2026). uvicorn gets 5 s to close its connections.
        on_exit = (lambda: threading.Thread(target=supervisor.stop, name="worker-stop", daemon=True).start()) if supervisor else None
        config = uvicorn.Config(app, host=settings.api.host, port=settings.api.port, log_config=None,
                                timeout_graceful_shutdown=5, **net)  # fmt: skip
        try:
            _uvicorn_server(config, on_exit).run()
        finally:
            if supervisor:
                supervisor.stop()
    return 0


def _serve_processes(settings: Any, net: dict[str, Any]) -> int:
    """``api.web_processes`` web servers on one socket (uvicorn's workers, each built by ``api.serve_app``), the
    scraping worker beside them, as one process serves otherwise. The worker's heartbeat is read with a pool of
    one connection; the first stop signal stops the worker at once, as ``_uvicorn_server`` does."""
    import uvicorn
    from uvicorn.supervisors.multiprocess import Multiprocess

    from partylinks.db import Database
    from partylinks.worker.link import WorkerLink

    api = settings.api
    small = settings.database.model_copy(update={"pool_size": 1, "max_overflow": 1})
    link = WorkerLink(Database(settings.database.url, False, small), settings.scheduler)
    supervisor = WorkerProcess(settings.scheduler, link.state)
    supervisor.start()
    stopping = threading.Event()

    def stop_worker() -> None:
        if not stopping.is_set():
            stopping.set()
            threading.Thread(target=supervisor.stop, name="worker-stop", daemon=True).start()

    class Processes(Multiprocess):
        def handle_term(self) -> None:
            stop_worker()
            super().handle_term()

        def handle_int(self) -> None:
            stop_worker()
            super().handle_int()

    config = uvicorn.Config("partylinks.api:serve_app", factory=True, workers=api.web_processes, host=api.host,
                            port=api.port, log_config=None, timeout_graceful_shutdown=5,
                            timeout_worker_healthcheck=api.web_healthcheck_seconds, **net)  # fmt: skip
    try:
        Processes(config, sockets=[config.bind_socket()]).run()
    finally:
        supervisor.stop()
    return 0


def _uvicorn_server(config: Any, on_exit: Callable[[], None] | None) -> Any:
    """uvicorn's server, calling ``on_exit`` on the first stop signal (before uvicorn's own shutdown)."""
    import uvicorn

    class Server(uvicorn.Server):
        def handle_exit(self, sig: int, frame: Any) -> None:
            if on_exit is not None and not self.should_exit:
                on_exit()
            super().handle_exit(sig, frame)

    return Server(config)


def _worker() -> int:
    from partylinks.worker.runner import main as run_worker

    return run_worker(get_settings())


def _chillz_links() -> int:
    """Write a clickable list of recent Chillz pages (from the public sitemap) for manual saving."""
    from partylinks.config import project_path
    from partylinks.db import EventRow
    from partylinks.scrapers.chillz import ChillzScraper, ChillzSettings, write_links_page

    settings = get_settings()
    scraper = build_scraper("chillz", settings)
    if not isinstance(scraper, ChillzScraper) or not isinstance(scraper.settings, ChillzSettings):
        raise TypeError("the 'chillz' source is not the Chillz scraper")
    chillz = scraper.settings

    async def discover() -> list:  # type: ignore[type-arg]
        async with scraper:
            return await scraper.candidate_pages()

    pages = asyncio.run(discover())
    db = Database(settings.database.url, options=settings.database)
    db.create_schema()
    with db.session() as session:
        imported = set(session.scalars(select(EventRow.source_event_id).where(EventRow.source == "chillz")))
    inbox = project_path(chillz.inbox_dir or "data/chillz_inbox")
    target = project_path("data/chillz_links.html")
    write_links_page(target, pages, imported, inbox)
    log.info("%d pages (%d already imported) -> %s", len(pages), len(imported), target)
    return 0


def _venue_profiles() -> int:
    from partylinks.scrapers.eventer import EventerScraper
    from partylinks.venue_profiles import VenueBook
    from partylinks.venue_profiles.eventer import eventer_venues

    settings = get_settings()
    scraper = build_scraper("eventer", settings)
    if not isinstance(scraper, EventerScraper):
        raise TypeError("the 'eventer' source is not the Eventer scraper")

    async def read() -> list:  # type: ignore[type-arg]
        async with scraper:
            return await eventer_venues(scraper)

    profiles = asyncio.run(read())
    db = Database(settings.database.url, options=settings.database)
    db.create_schema()
    saved = VenueBook(db, settings.media.webp_quality).save(profiles)
    log.info("%d venue profiles (%d with a logo), %d failures", saved, sum(1 for p in profiles if p.logo), len(scraper.failures))
    return 0


def _cleanup() -> int:
    settings = get_settings()
    db = Database(settings.database.url, settings.database.echo, settings.database)
    db.create_schema()
    service = ScrapeService(settings, db, owns_runs=False)  # beside the live worker: its runs are not ours to mark
    removed = asyncio.run(service.purge_expired())
    service.shutdown()
    log.info("removed %d expired events", removed)
    return 0


def _artists(action: str, names: list[str]) -> int:
    settings = get_settings()
    db = Database(settings.database.url, settings.database.echo, settings.database)
    db.create_schema()
    book = ArtistBook(db)
    if action == "list":
        for name, seen, blocked in book.rows():
            log.info("%4d  %s%s", seen, "BLOCKED " if blocked else "", name)
        return 0
    for name in names:
        book.set(name, blocked=action == "block")
    log.info("%s: %d name(s); applied on the next scrape", action, len(names))
    return 0


def _sources() -> int:
    for name, cfg in configured_sources(get_settings()).items():
        log.info("%-10s %s  cron='%s'", name, "enabled " if cfg.enabled else "disabled", cfg.cron)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="partylinks")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="run the REST API (and the worker process when the scheduler is on)")
    serve.add_argument("--reload", action="store_true", help="restart automatically when code under src/ changes")
    scrape = sub.add_parser("scrape", help="run sources once")
    scrape.add_argument("sources", nargs="*", metavar="SOURCE", help=f"any of: {', '.join(SCRAPERS)}")
    sub.add_parser("worker", help="run the scheduler and the sources (started by serve)")
    sub.add_parser("sources", help="list configured sources")
    sub.add_parser("cleanup", help="purge events that are over (retention)")
    sub.add_parser("chillz-links", help="write a page of Chillz links to open and save into the inbox")
    sub.add_parser("venue-profiles", help="read Eventer's venue catalog (logo, about, links) now")
    posters = sub.add_parser(
        "poster-hashes", help="fingerprint stored pictures that have none yet (dedup.poster_match), in small batches"
    )
    posters.add_argument("--batch", type=int, default=200, help="pictures per batch (one short write each)")
    posters.add_argument("--limit", type=int, default=None, help="stop after this many pictures")
    posters.add_argument("--pause", type=float, default=1.0, help="seconds between batches")
    artists = sub.add_parser("artists", help="curate the artist dictionary (used to split glued names)")
    artists.add_argument("action", choices=["list", "add", "block", "unblock"])
    artists.add_argument("names", nargs="*", metavar="NAME")
    args = parser.parse_args(argv)
    try:
        setup_logging(get_settings().logging, args.verbose)
        log.setLevel(logging.INFO)
        return _dispatch(args)
    except ValidationError as exc:  # broken config.yaml / PARTYLINKS_* env: say what, no traceback
        # Logging is not set up yet (the config is what failed): Python's fallback handler writes to stderr.
        log.error("invalid configuration:\n%s", exc)
        return 2


def _dispatch(args: argparse.Namespace) -> int:
    if args.command == "serve":
        return _serve(args.reload)
    if args.command == "worker":
        return _worker()
    if args.command == "scrape":
        return _scrape(args.sources)
    if args.command == "cleanup":
        return _cleanup()
    if args.command == "chillz-links":
        return _chillz_links()
    if args.command == "venue-profiles":
        return _venue_profiles()
    if args.command == "artists":
        return _artists(args.action, args.names)
    if args.command == "poster-hashes":
        return _poster_hashes(args.batch, args.limit, args.pause)
    return _sources()


def _poster_hashes(batch: int, limit: int | None, pause: float) -> int:
    """Backfill event_images.poster_hash: one picture's small WebP copy decoded at a time, a short write per
    batch, a pause between batches (docs/dedup.md, "Poster")."""
    from partylinks.media import MediaStore
    from partylinks.poster_hash import backfill

    settings = get_settings()
    db = Database(settings.database.url)
    done = backfill(db, MediaStore(settings.media, db), batch=batch, limit=limit, pause=pause)
    log.info("poster hashes: %d pictures fingerprinted", done)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
