"""Application configuration.

Values come from a YAML file (``config/settings.yaml`` by default, or the path in
``PARTYLINKS_CONFIG``) and can be overridden by ``PARTYLINKS_*`` environment
variables using ``__`` as the nesting delimiter.
"""

from __future__ import annotations

import json
import os
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)

from partylinks.accounts.config import AccountsSettings
from partylinks.ads.config import AdsSettings
from partylinks.alerts.config import AlertsSettings
from partylinks.artist_filter.config import ArtistFilterSettings
from partylinks.artist_links.config import ArtistLinksSettings
from partylinks.artwork.config import ArtworkSettings
from partylinks.bot.config import BotSettings
from partylinks.community.config import CommunitySettings
from partylinks.config_store.source import OverridesSource
from partylinks.contact.config import ContactSettings
from partylinks.coupons.config import CouponsSettings
from partylinks.evening.config import EveningSettings
from partylinks.event_text.config import EventTextSettings
from partylinks.films.config import FilmsSettings
from partylinks.hebrew_places import HebrewPlacesSettings
from partylinks.holiday_pages.config import HolidayPagesSettings
from partylinks.home_rails.config import HomeRailsSettings
from partylinks.lines.config import LinesSettings
from partylinks.mail.config import MailSettings
from partylinks.mourning.config import MourningSettings
from partylinks.notifications.config import NotificationSettings
from partylinks.pace import PaceSettings
from partylinks.placeinfo.config import PlaceInfoSettings
from partylinks.plans.config import PlansSettings
from partylinks.popularity.config import PopularitySettings
from partylinks.promote.config import PromoteSettings
from partylinks.push.config import PushSettings
from partylinks.run_priority.config import RunPrioritySettings
from partylinks.similar.config import SimilarSettings
from partylinks.smartrails.config import SmartRailsSettings
from partylinks.spam import SpamSettings
from partylinks.weekly_top.config import WeeklyTopSettings

CONFIG_ENV_VAR = "PARTYLINKS_CONFIG"
LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
# Relative paths in the config (DB file, media, inboxes) resolve against the project
# root, so commands work from any working directory.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "settings.yaml"


def project_path(path: str | Path) -> Path:
    path = Path(path)
    return path if path.is_absolute() else PROJECT_ROOT / path


class LoggingSettings(BaseModel):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # Debug mode: DEBUG level, every HTTP request (not only failed ones) and the HTTP client's own
    # lines. Also switchable at runtime from /admin, until the next restart.
    debug: bool = False
    # text: for people; json: one object per line for log platforms (Railway, Datadog, ...).
    format: Literal["text", "json"] = "text"
    access_log: bool = True  # HTTP request lines: only server errors (5xx) unless debug is on
    # Optional log file (relative to the project), today's lines only (logs._DailyFile); unset on hosts that
    # collect stdout. Past file_max_mb in one day it starts over.
    file: str | None = None
    file_max_mb: int = Field(5, ge=1)
    # One status line (uptime, events, runs, scheduler, clicks) every N minutes; 0 = off.
    status_every_minutes: int = Field(30, ge=0)


class DatabaseSettings(BaseModel):
    # PostgreSQL URL (production: PARTYLINKS_DATABASE__URL). Empty = the local server (localpg.py): an
    # embedded PostgreSQL in local_dir, database local_database, for localhost and tests.
    url: str = ""
    local_dir: str = "data/pgdata"
    local_database: str = "partylinks"
    echo: bool = False
    # Connection pool. Source threads and page requests share it:
    # pool_size stays open, max_overflow more on bursts, pool_timeout seconds to wait for a free one.
    pool_size: int = Field(15, ge=1)
    max_overflow: int = Field(25, ge=0)
    pool_timeout: float = Field(30, gt=0)
    pool_recycle: int = Field(1800, ge=-1)  # seconds; reopen older connections (-1 = never)
    connect_timeout: int = Field(10, ge=1)  # seconds to open a connection
    # Server-side safety nets (milliseconds, 0 = off): a stuck statement or an abandoned transaction
    # is cancelled by PostgreSQL instead of holding row locks forever.
    statement_timeout_ms: int = Field(120_000, ge=0)
    idle_in_transaction_timeout_ms: int = Field(300_000, ge=0)
    # The regroup's whole-table reads (read-only: no row locks) compute in Python between statements; with
    # many sources running that took over 5 minutes and the timeout above killed every attempt (Nov 2026).
    regroup_idle_timeout_ms: int = Field(1_800_000, ge=0)
    # The other whole-table reads (Database.long_read: geocoding's known venues, the areas pass, ~300k rows):
    # with 8 sources on one core the client reads the rows so slowly that the 2-minute statement cut-off
    # stopped them (recompute_areas after dice, 29.11.2026). Read-only, so no row locks are held meanwhile.
    long_read_timeout_ms: int = Field(600_000, ge=0)
    lock_timeout_ms: int = Field(60_000, ge=0)
    # Parallel workers per query (PostgreSQL's max_parallel_workers_per_gather). 0: each query runs in one
    # process. Parallel plans share data through /dev/shm, which is small on Railway's Postgres; with
    # several sources saving at once it ran out ("could not resize shared memory segment ... No space
    # left on device") and the run failed. Serial, the whole-table artwork join takes 0.4 s, not 0.3 s.
    max_parallel_workers_per_gather: int = Field(0, ge=0)
    # TCP keepalives (seconds idle before the first probe, between probes, probes before giving up):
    # a connection whose peer vanished is dropped in about a minute instead of hanging.
    keepalive_idle: int = Field(30, ge=1)
    keepalive_interval: int = Field(10, ge=1)
    keepalive_count: int = Field(3, ge=1)
    application_name: str = "partylinks"  # shown in pg_stat_activity
    # Share of each events page filled on insert: the rest is room for in-place (HOT) updates.
    events_fillfactor: int = Field(85, ge=10, le=100)
    # Same for ticket tiers: their "remaining" counters change on every scan and are in no index (HOT).
    ticket_tiers_fillfactor: int = Field(85, ge=10, le=100)
    # Created at startup when missing; one that cannot be created is logged, never fatal.
    # pg_stat_statements: per-query timings (the library is preloaded on Railway's PostgreSQL).
    extensions: list[str] = ["pg_stat_statements"]
    # Writers run concurrently on row locks; true queues this process's writers one at a time.
    serialize_writes: bool = False
    # serialize_writes: how long a writer waits for its turn before giving up (the write is then retried).
    write_wait_seconds: float = Field(120, gt=0, le=3600)
    # At startup, how long to wait for the database to answer (it may be restarting) before giving up;
    # keep it under the deploy's health-check timeout (railway.json: 120 s).
    startup_wait_s: float = Field(90, gt=0)
    # Retries of a write that hit a lock, deadlock, serialization failure or a dropped connection.
    retries: int = Field(4, ge=1)


class ApiSettings(BaseModel):
    host: str = "0.0.0.0"
    port: int = 8000
    # Open connections past this get a 503 from uvicorn. One phone opening the home page fires ~230 requests in a
    # second (rail images + weather); at 200, 67 of them failed (2026-11-14). Read at startup: a restart applies it.
    limit_concurrency: int = Field(1000, ge=50)
    # Web server processes (`serve`, scraping in its worker process): each its own core, caches and a share of
    # the database pool (database.pool_size / max_overflow split between them). One Python process builds every
    # page on one core (the GIL): at 89-94% CPU, searches waited at "96%" (4.12.2026). Read at startup.
    web_processes: int = Field(1, ge=1, le=8)
    # uvicorn's parent kills a web process that does not answer its ping this long: under load a busy process
    # answers late, and uvicorn's 5 s would kill it in the middle of serving.
    web_healthcheck_seconds: float = Field(60, ge=5)
    default_page_size: int = Field(50, ge=1)
    max_page_size: int = Field(200, ge=1)
    # Deepest page of a list: a person stops scrolling long before, a dump of every event needs all of them.
    max_page: int = Field(40, ge=1)
    # Paid placements (admin, placement results | both) matching a list's filters, shown first on its page 1.
    sponsored_results: int = Field(3, ge=0)
    max_sponsored: int = Field(40, ge=1, le=1000)  # most paid placements the admin can save at once
    # The "sounds like" index of every lineup name is rebuilt at most this often.
    sound_index_ttl_seconds: float = Field(3600, ge=0, le=86400)
    event_changes_limit: int = Field(20, ge=0, le=500)  # price/tier changes shown on an event page
    # Cached pages and listings: rebuilt after cache_ttl_seconds, or after a write, but never younger than
    # cache_min_fresh_seconds. The worker commits every few seconds; without that floor every visit rebuilt its
    # page and scanned the events table (27k full scans in a few hours).
    cache_ttl_seconds: float = Field(60, gt=0)
    cache_min_fresh_seconds: float = Field(30, ge=0)
    # A page or listing that is not cached waits at most this long for a build slot, then a 503 (Retry-After):
    # crawlers opening cold pages must not hold every thread (the site went down twice on 2026-11-12). 0: no limit.
    cache_build_wait_seconds: float = Field(8, ge=0)
    # A person (not a crawler) waits this long instead: a slow search behind 4 others answered "couldn't load"
    # after 8 s (7.12.2026). Crawlers never wait for a slot, so few threads wait. 0: no limit.
    cache_visitor_wait_seconds: float = Field(60, ge=0)
    # Crawlers other than search engines (api.search_agents) may build JSON answers (False: cached copies only).
    bot_api_builds: bool = False
    # Googlebot renders our pages: the JSON calls of a page it renders wait this long for the search engines' build
    # slot. With no wait 21% of them got a 503 and the rendered page had an error for its list (15.12.2026). 0: none.
    google_json_wait_seconds: float = Field(5, ge=0, le=30)
    # Page builds of the whole process (api.BuildGate, one core for all): visitors' at once, crawlers', background
    # refreshes'. A crawler's build never starts while a visitor waits for one.
    build_slots: int = Field(4, ge=1, le=32)
    crawler_build_slots: int = Field(1, ge=1, le=32)
    search_build_slots: int = Field(1, ge=1, le=32)  # Googlebot's and Bingbot's, apart from the other bots'
    # User-agent words of the crawlers that bring visitors: they build on the search slot and wait for it, the
    # other bots wait only a moment (bot_wait_seconds).
    search_agents: list[str] = Field(
        default_factory=lambda: [
            "googlebot", "google-inspectiontool", "bingbot",
        ]
    )  # fmt: skip
    # The AI assistants' search indexes build on a slot of their own (ai_search_build_slots), so they and Google never
    # queue each other, and the JSON of a page they render waits ai_wait_seconds too: OAI-SearchBot (ChatGPT search) got
    # a 503 for 57 of 370 requests, nearly all of them /events and /landing-info, at once (16.12.2026). Applebot (Siri,
    # Spotlight) renders our pages too: on Google's slot its JSON never waited, 104 of 201 503s in 20 minutes (16.12.2026).
    ai_search_agents: list[str] = Field(
        default_factory=lambda: [
            "oai-searchbot", "claude-searchbot", "perplexitybot", "meta-webindexer", "amzn-searchbot", "mistralai-index",
            "applebot",
        ]
    )  # fmt: skip
    ai_search_build_slots: int = Field(1, ge=1, le=32)
    # Gemini has no agent of its own: it reads Google's index (Googlebot). Training crawlers (GPTBot, ClaudeBot,
    # Google-Extended is only a robots.txt name) stay bots.
    # A person's own request through an assistant ("ChatGPT-User": someone asked about this page now): built on
    # the visitors' slots like a link preview, never a bot's quick 503.
    visitor_agents: list[str] = Field(default_factory=lambda: [
        "chatgpt-user", "claude-user", "perplexity-user", "mistralai-user", "meta-externalfetcher", "duckassistbot",
        "amzn-user", "google-agent", "google-gemininotebook",
    ])  # fmt: skip
    refresh_build_slots: int = Field(2, ge=1, le=32)
    # An AI crawler (security.scraper_allowed_agents) waits this long for the other crawlers' slot to build a page, at
    # most this many at once: each holds a server thread. It got a quick 503 for 15% of its pages (GPTBot, 15.12.2026).
    ai_wait_seconds: float = Field(4, ge=0, le=30)
    ai_waiting_max: int = Field(4, ge=1, le=32)
    # Any other bot (Yandex, Reflection...) waits this long, in places of its own. It got a 503 within 15 ms whenever
    # one page was building, nearly all the 503s left after the builds became fast (16.12.2026). 0: never waits.
    bot_wait_seconds: float = Field(2, ge=0, le=30)
    bots_waiting_max: int = Field(4, ge=1, le=32)
    # Cloud networks that crawl with a browser's user agent: their cold pages build on the crawlers' slot.
    # Alibaba Cloud: thousands of /event and /e pages a day as "Chrome" from 47.79.x / 47.82.x (28.11.2026).
    crawler_networks: list[str] = Field(
        default_factory=lambda: [
            "47.74.0.0/15", "47.76.0.0/14", "47.80.0.0/13", "47.88.0.0/14",
            "47.235.0.0/16", "47.236.0.0/14", "47.240.0.0/14", "47.244.0.0/15", "47.246.0.0/16",
            "47.250.0.0/15", "47.252.0.0/15", "47.254.0.0/16",
            "222.141.0.0/16",  # China Unicom Henan: /events every few seconds as "Chrome/99" (4.12.2026)
        ]
    )  # fmt: skip
    # A stale JSON answer (a filter's counts, a list) is still served at once this long while it is rebuilt behind:
    # was an hour, so a country's filter on /abroad visited less often made its visitor wait 2-12 s (25.11.2026).
    json_max_stale_seconds: float = Field(21600, ge=0)
    # The filters' counts kept warm: every this many minutes the home filter, the abroad page's and its busiest
    # `warm_countries` countries' are read through the cache (fresh: nothing; stale: rebuilt behind). 0: off.
    warm_filters_minutes: float = Field(10, ge=0)
    warm_countries: int = Field(10, ge=0, le=100)
    # The busiest landing pages (cities, genres, a city's genres, their weekends) read every this many minutes, so
    # none is built while its visitor waits (partylinks.warm_landing). 0: off. Below html_max_stale_seconds.
    warm_landing_minutes: float = Field(240, ge=0)
    warm_landing_pages: int = Field(60, ge=1, le=500)
    # Rendered pages kept in memory (least recently used dropped first), and how long one is still served at
    # once while it is rebuilt in the background: a page built once never makes a visitor wait again that day.
    html_cache_mb: int = Field(128, ge=8)
    html_max_stale_seconds: float = Field(86400, ge=0)
    # The hottest cached pages are written here on shutdown (and every cache_snapshot_minutes) and read back at
    # startup as stale copies, served at once and rebuilt behind: a deploy no longer starts with an empty cache
    # (10-15 min of 503s after each deploy, 2026-11-23). On Railway data/ is the volume. "": off.
    cache_snapshot_dir: str = "data/page-cache"
    cache_snapshot_mb: int = Field(64, ge=0)  # per cache, most recently used first
    cache_snapshot_minutes: float = Field(15, ge=0)  # 0: only on shutdown
    # The scripts and styles of earlier versions, still served to pages from before a deploy (partylinks.old_assets):
    # each kept this many days after the last version that had it. "": off.
    old_assets_dir: str = "data/old-assets"
    old_assets_days: float = Field(30, gt=0)
    # A web process's first seconds in which its slow moments are logged with the code they stood on
    # (partylinks.startup_watch). 0: off.
    startup_watch_seconds: float = Field(300, ge=0)


class SchedulerSettings(BaseModel):
    enabled: bool = True
    run_on_startup: bool = False
    # A source whose last run a restart interrupted runs again at startup, unless this many of its last runs
    # died with the process (a deploy's clean stop does not count). 20, not 3: most deploys kill the
    # process before its clean stop, so each counted as a death and bonire (never one finished run since
    # 26.11.2026, ~2 h each) stopped resuming after 2-3 deploys; the owner's call, 29.11.2026.
    resume_max_in_a_row: int = Field(20, ge=1)
    # A run that follows an interrupted one skips the pages of events already read since that streak began, up
    # to this many hours back (sources that support it: BaseScraper.fresh_ids). ogo's ~17k pages take hours and
    # deploys restarted it from the top every 30-60 min, so it never got past the first ~2k (Nov 2026).
    # 48, not 12: a day of many pushes cut long runs for more than 12 h and they began again from the top
    # (the owner's call, 29.11.2026); a page read during the streak waits up to 2 days for its next read.
    resume_skip_hours: float = Field(48, ge=0)
    # A source whose last cron time passed with no run started since (its run waited in the queue when a
    # deploy restarted the worker, so it never got a run row) runs at startup too, oldest first.
    resume_overdue: bool = True
    misfire_grace_seconds: int = Field(600, ge=0)
    # /health flags an enabled source with no successful run for this long.
    stale_after_hours: float = Field(12, gt=0)
    # 0: no limit on a run's length (the default). A run is stopped only when it is stuck (the stall
    # watchdog below). Above 0: an optional emergency cap for every source, from the admin config tab.
    # The 3 h cap cut makore and shotgun mid-run while they still found events (2026-11-10).
    run_timeout_seconds: float = Field(0, ge=0)
    # The only stop for a live run: no progress for this long (no new event, no answer from the site,
    # no image stored, no post-processing step started) means stuck: stopped and recorded as failed.
    stall_timeout_seconds: float = Field(900, gt=0)
    # The scheduler and the sources in a worker process of their own (partylinks/worker), so scraping
    # never slows the site; false keeps them in the web process.
    separate_process: bool = True
    heartbeat_seconds: float = Field(5, gt=0)  # the worker publishes its state and reads commands this often
    worker_stale_seconds: float = Field(60, gt=0)  # no heartbeat for this long: /health says the worker is down
    command_timeout_seconds: float = Field(20, gt=0)  # how long the admin waits for the worker to answer
    restart_backoff_max_seconds: float = Field(60, gt=0)  # longest wait before restarting a crashing worker
    # A worker that ran this long before exiting restarts at once; one that dies sooner backs off (doubling).
    worker_stable_after_seconds: float = Field(600, gt=0)
    # On shutdown, time for running sources to stop before a kill. The site is closed meanwhile (the old container has
    # the volume until it ends): at 30 each deploy waited ~19 s for the scans alone (16.12.2026). What is cut runs again.
    worker_stop_seconds: float = Field(10, gt=0)
    # A running worker whose heartbeat is this old is hung: stopped and restarted. Well above worker_stale_seconds,
    # so a busy worker is never killed; judged only after its first heartbeat.
    worker_hung_after_seconds: float = Field(300, gt=0)
    worker_commands_keep_hours: float = Field(24, gt=0)  # answered admin commands are deleted after this
    startup_stagger_seconds: float = Field(180, ge=0)  # run_on_startup: each source this long after the previous
    # The first startup run (resumed, overdue or run_on_startup) waits this long, so a deploy's first minutes
    # go to building the site's pages, not to scans. The worker's whole-table passes (genres, WebP copies, codes) too.
    startup_delay_seconds: float = Field(300, ge=0)
    # Run manager (partylinks.runs): at most this many sources run at once, the rest wait in a queue.
    max_parallel_runs: int = Field(6, ge=1)
    # A bad run (failed, blocked, no events, or under low_count_ratio of the usual count) is run again
    # after each of these; still bad after the last, the source is paused (shown in the admin).
    retry_after_minutes: list[float] = Field(default_factory=lambda: [15, 60, 180])
    low_count_ratio: float = Field(0.3, ge=0, le=1)
    email_on_pause: bool = False  # also email the admins when a source is paused (the owner asked for none)
    low_count_min_usual: int = Field(10, ge=1)  # sources usually finding fewer are not judged by count
    usual_runs: int = Field(5, ge=1, le=50)  # "usual" count = median events found by this many recent good runs
    # Schema drift: a run where more than this share of items failed (parse / validation / save / fetch,
    # the run's failures list) is bad too, once it has at least failure_min failures.
    max_failure_ratio: float = Field(0.15, ge=0, le=1)
    failure_min: int = Field(5, ge=1)


def validate_cron(value: str) -> str:
    """Reject a malformed crontab at config load instead of at scheduler start."""
    from apscheduler.triggers.cron import CronTrigger  # local: config stays import-light

    CronTrigger.from_crontab(value)
    return value


class HttpSettings(BaseModel):
    # A typo (timeout_secs) must fail loudly instead of silently using the default.
    model_config = ConfigDict(extra="forbid")

    timeout_seconds: float = Field(30, gt=0)
    max_retries: int = Field(3, ge=0)
    backoff_seconds: float = Field(2, ge=0)
    request_delay_seconds: float = Field(0.5, ge=0)
    concurrency: int = Field(4, ge=1)
    connect_timeout_seconds: float = Field(10, gt=0)  # longest wait to connect (capped by timeout_seconds)
    backoff_max_seconds: float = Field(60, ge=0)  # the exponential backoff between retries never waits longer
    max_retry_after_seconds: float = Field(120, ge=0)  # a site's Retry-After header is obeyed up to this long
    parse_error_attempts: int = Field(2, ge=1)  # tries of a page that came back without its data (half-built)
    # Israeli proxies (israel_proxy sources): how long one found dead is tried last, how long the free list
    # (israel_proxy_feed) is cached and may take to load, and how long each proxy gets to answer the first request.
    israel_proxy_dead_seconds: float = Field(1800, ge=0)
    israel_proxy_feed_ttl_seconds: float = Field(1800, ge=0)
    israel_proxy_feed_timeout_seconds: float = Field(10, gt=0)
    israel_proxy_probe_seconds: float = Field(15, gt=0)
    # Slower when the site throttles (429 / 503), faster again when it doesn't (partylinks.pace).
    pace: PaceSettings = Field(default_factory=PaceSettings)
    user_agent: str = "Mozilla/5.0"
    accept_language: str = "he-IL,he;q=0.9,en;q=0.8"
    # Extra request headers, e.g. a partner access key agreed with a site owner.
    # Keep secrets in the environment: PARTYLINKS_SOURCES__<NAME>__HTTP__HEADERS='{"x-key": "..."}'
    headers: dict[str, str] = Field(default_factory=dict)
    # Outgoing proxy for scraping, e.g. "http://user:pass@host:port" or "socks5://host:1080"
    # (socks needs `pip install httpx[socks]`), so source sites never see the server's own IP.
    # Keep credentials in the environment: PARTYLINKS_HTTP__PROXY=...
    proxy: str | None = None
    # Proxy for every source (unless its block sets `proxied: false`), set only on Railway so the
    # sites never see the server's IP: PARTYLINKS_HTTP__SOURCE_PROXY=... A comma-separated
    # list is a failover pool: a source moves to the next URL only when the proxy itself fails.
    source_proxy: str | None = None
    # Israeli IPs for sources that refuse everything else (`israel_proxy: true` in their block):
    # PARTYLINKS_HTTP__ISRAEL_PROXY=http://ip:port,http://ip:port,... Each run starts at a random
    # one and rotates on failure; `source_proxy` follows as the last resort.
    israel_proxy: str | None = None
    # Live list of free Israeli proxies (geonode JSON), fetched at most every 30 minutes and put
    # before `israel_proxy`, so the pool follows the free proxies as they come and go.
    israel_proxy_feed: str | None = None
    # Our own Israeli exit (vpn/: CyberGhost on Railway's private network), used alone by sources with `vpn: true` (no free
    # proxies, no pool). Set on Railway production only: PARTYLINKS_HTTP__ISRAEL_VPN=http://vpn.railway.internal:8888
    israel_vpn: str | None = None
    # One paid static Israeli proxy (http://user:pass@host:port; a comma list is a pool) for the municipal sites every
    # other route fails on (`municipal_proxy: true` in a source's block, or on a munievents site): tried first, with
    # the source's own route kept behind it. Paid by the byte: nothing else uses it. A secret, set on Railway only:
    # PARTYLINKS_HTTP__MUNICIPAL_PROXY=http://user:pass@host:port
    municipal_proxy: str | None = None
    # On it, a site that never answers gives way to the source's own route after this long (the read timeout; the
    # connect one is connect_timeout_seconds); and the proxy itself found down (407, its address refusing) is
    # left for this long by every source, which use their own route meanwhile.
    municipal_proxy_timeout_seconds: float = Field(20, gt=0)
    municipal_proxy_dead_seconds: float = Field(1800, ge=0)
    # Speak as this browser at the TLS/HTTP2 level (curl_cffi, e.g. "chrome"), for sites whose bot
    # check refuses Python's handshake. The browser's own User-Agent replaces `user_agent`.
    impersonate: str | None = None
    # A page through `source_proxy` holding one of these is a host's bot check on the proxy's IP, not the site's answer
    # ("רק רגע, בבקשה…", 12 KB, reloads itself: 5.12.2026, on 20 sources at once): the source goes on direct for
    # the rest of the run (Railway's IP got every one of them). Only pages under proxy_challenge_max_bytes are looked at.
    proxy_challenge_markers: list[str] = Field(default_factory=lambda: ["רק רגע, בבקשה"])
    proxy_challenge_max_bytes: int = Field(65536, ge=0)

    @field_validator("headers", mode="before")
    @classmethod
    def _headers_from_json(cls, value: Any) -> Any:
        """Environment variables deliver the headers mapping as a JSON string."""
        return json.loads(value) if isinstance(value, str) else value


class TargetCitySettings(BaseModel):
    name: str = "Tel Aviv"
    aliases: list[str] = Field(default_factory=list)
    drop_other_cities: bool = False


class CitySettings(BaseModel):
    key: str  # URL slug: /city/<key>
    he: str  # canonical name stored on events
    en: str
    aliases: list[str] = Field(default_factory=list)
    # Events of this city whose coordinates lie farther than radius_m from center are mis-placed.
    center: tuple[float, float] | None = None
    radius_m: float = Field(10000, gt=0)


class LineupSettings(BaseModel):
    header_keywords: list[str] = Field(default_factory=list)
    max_names: int = Field(20, ge=1)
    max_name_length: int = Field(40, ge=1)
    max_name_words: int = Field(5, ge=1)
    # Hebrew-only lines longer than this are sentences, not names.
    max_hebrew_name_words: int = Field(3, ge=1)
    ignore: list[str] = Field(default_factory=list)
    # Words that may sit next to a header keyword in a real lineup header ("THE LINE UP", "הליינאפ שלנו").
    header_filler: list[str] = Field(default_factory=list)
    # A line with one of these words is a stage / area / date sub-header, never a name ("HIP HOP STAGE").
    not_name_words: list[str] = Field(default_factory=list)
    # A sentence with one of these speaks of past guests ("כבר ניגנו אצלם: Seth Troxler"): its known artists
    # are not spotted as this event's lineup.
    past_guest_words: list[str] = Field(default_factory=list)
    # "DJ <word>" in running text that is not a name ("DJ Mag", "DJ Night").
    inline_dj_stopwords: list[str] = Field(default_factory=list)
    # Set descriptions cut from a name: "<qualifier> <word>" ("AZVELOS - Birthday Set", "NARDO WICK — MAIN EVENT").
    set_words: list[str] = Field(default_factory=list)
    set_qualifiers: list[str] = Field(default_factory=list)
    min_known_length: int = Field(4, ge=2)  # shorter known names are never used as split points
    min_glued_length: int = Field(9, ge=4)  # shorter words are never split
    # A capitals word that is an English word is not glued names ("CROSSOVER" came out as "CROS" + "SOVER" on 20
    # listings, 4.12.2026): never split at or above this Zipf frequency ("crossover" 3.7, "afterparty" 2.2; glued
    # names 0); 0 = off.
    glued_word_zipf: float = Field(2.0, ge=0)
    # A one-word curated name that is also a common English word ("Love", "Winter", "Blue", "Europe") is not
    # spotted in titles / text ("I LOVE COLLEGE PARTIES"), only taken from a source's own lineup. Its word
    # frequency (wordfreq's Zipf scale: "love" 5.8, "winter" 4.9, "Fisher" 4.0, "Solomun" 1.3); 0 = off.
    common_word_zipf: float = Field(4.5, ge=0)


class TimeSlot(BaseModel):
    name: str
    start_hour: int = Field(ge=0, le=23)
    # Exclusive; may be smaller than start_hour for slots that cross midnight.
    end_hour: int = Field(ge=0, le=24)

    def contains(self, hour: int) -> bool:
        if self.start_hour <= self.end_hour:
            return self.start_hour <= hour < self.end_hour
        return hour >= self.start_hour or hour < self.end_hour


class AreaSettings(BaseModel):
    """A part of the target city. Matched by keyword (street / neighbourhood names in the
    address or venue name) first, then by the nearest ``center`` within ``radius_m``."""

    key: str
    keywords: list[str] = Field(default_factory=list)
    center: tuple[float, float] | None = None
    radius_m: float = Field(1000, gt=0)


class RegionSettings(BaseModel):
    """A region of the country, for events outside the target city. Matched by a place name in
    the city / address / venue first, then by coordinates inside one of ``boxes``."""

    key: str
    places: list[str] = Field(default_factory=list)
    boxes: list[tuple[float, float, float, float]] = Field(default_factory=list)  # lat_min, lat_max, lng_min, lng_max


class PinCitySettings(BaseModel):
    """An Israeli event with a point and no city takes the town of its point (``partylinks.pin_city``)."""

    enabled: bool = True
    # A GeoNames town reaches at least this far from its centre (its own radius by size when bigger); a
    # configured city reaches its ``radius_m``. Farther from every town (open country): no city.
    min_radius_m: float = Field(3000, gt=0)
    # The city this share of a point's listings name, at least this many of them, wins over the nearest town.
    point_share: float = Field(0.9, gt=0.5, le=1)
    point_min: int = Field(5, ge=2)
    # GeoNames "towns" that are neighbourhoods of a bigger city or carry an unofficial name: never a pin's city.
    skip_towns: list[str] = Field(default_factory=list)
    # Polygons ([lat, lon] corners) where a nearby Israeli town says nothing about the point: beyond the Green
    # Line (a Palestinian town beside a settlement), Aqaba and Taba beside Eilat. Approximate.
    no_city_areas: list[list[tuple[float, float]]] = Field(default_factory=list)
    # Inside those areas only these towns, within this many metres of their centre (East Jerusalem).
    no_city_area_towns: dict[str, float] = Field(default_factory=dict)
    # Israeli towns inside those areas that GeoNames doesn't list as Israeli (the settlements): [name, lat, lon,
    # reach in metres]. A pin there takes that town (2.12.2026: Ariel, Ma'ale Adumim, Modi'in Illit had none).
    area_towns: list[tuple[str, float, float, float]] = Field(default_factory=list)


class EnrichmentSettings(BaseModel):
    # Hosts of profiles and posts, not sellers: an extra.purchase_url there is dropped, any source.
    social_hosts: list[str] = Field(default_factory=list)
    target_city: TargetCitySettings = Field(default_factory=TargetCitySettings)
    cities: list[CitySettings] = Field(default_factory=list)
    # Every other Israeli locality of at least this many people (GeoNames, places.py) is known too:
    # its spelling and its area on the map. Smaller ones are often plain words ("מגדל").
    places_min_population: int = Field(2000, ge=0)
    # A bare town name that is not Israeli is placed at a city abroad only if it has at least this many people.
    town_abroad_min_population: int = Field(100_000, ge=0)
    # A venue name whose events span more than this (degrees, ~100 m) is no one place: it ties no names together.
    venue_max_spread_degrees: float = 0.001
    # City -> {street + number: the venue there}, for a place whose sources give only its address (partylinks.venues).
    address_venues: dict[str, dict[str, str]] = Field(default_factory=dict)
    # City -> {venue: its other spellings}: a venue that shares its address with another and is never shown under
    # the other's name (partylinks.venues).
    own_venues: dict[str, dict[str, list[str]]] = Field(default_factory=dict)
    # A venue name longer than this is a description a site put in the place field: no venue (and no geocoding).
    venue_name_max_chars: int = Field(130, ge=10)
    # Venue names / addresses in Arabic script -> Hebrew (partylinks.hebrew_places), before anything reads them.
    hebrew_places: HebrewPlacesSettings = Field(default_factory=HebrewPlacesSettings)
    # Words a city field puts before the locality's name ("קיבוץ יגור", "מועצה אזורית גדרות"): dropped.
    city_prefixes: list[str] = Field(default_factory=list)
    # City fields that name no city ("ישראל"): no city.
    not_cities: list[str] = Field(default_factory=list)
    # Canonical city -> more spellings GeoNames lacks ("פרדס חנה", "oranit"), found like a town's names.
    city_aliases: dict[str, list[str]] = Field(default_factory=dict)
    # City from the point, for an Israeli event that names no town (service.recompute_areas).
    pin_city: PinCitySettings = Field(default_factory=PinCitySettings)
    genres: dict[str, list[str]] = Field(default_factory=dict)
    # More words per genre matched only against what the source declares (its categories), never the
    # title or description: too short or common to trust in free text ("AI", "ענן").
    declared_genres: dict[str, list[str]] = Field(default_factory=dict)
    # Umbrella genres: filtering or counting the parent ("electronic") includes every listed sub-genre.
    genre_families: dict[str, list[str]] = Field(default_factory=dict)
    # The genre filter's families ("g_parties"): each member, and a member family's sub-genres.
    genre_groups: dict[str, list[str]] = Field(default_factory=dict)
    detect_genres_from_text: bool = True
    # Sources whose own categories are precise: their text is not read for genres (a Funzing tour of
    # "the Greek market" is not Greek music).
    declared_genres_only: list[str] = Field(default_factory=list)
    # Sources whose description is not read for genres, only their title: a page's whole text that is about more
    # than the event (New Acropolis: a teacher's bio "הורים וילדים" read as kids, its course's ad "קורס" as a workshop).
    title_genres_only: list[str] = Field(default_factory=list)
    # Sources whose description is read for genres only up to this many characters: the whole page text names more
    # than the event's kind (Ticket Tailor's English pages: "strictly no children" read as kids, "in-house" as house,
    # "chill" as downtempo). Its start is what the JSON-LD's cut text (140) gave before the page was read.
    genre_text_chars: dict[str, int] = Field(default_factory=dict)
    # A source's genres when nothing else names one (a box office that sells only concerts).
    source_default_genres: dict[str, list[str]] = Field(default_factory=dict)
    # Words read in title + description only when nothing else gave the event a genre.
    fallback_genres: dict[str, list[str]] = Field(default_factory=dict)
    # Phrases removed from title + description before genres are read ("הכרטיס האלקטרוני").
    text_ignore: list[str] = Field(default_factory=list)
    # A source category that lumps kinds together ("מחול אמנות ומוזיקה (קלאסית, ג'ז)"): not read for genres,
    # its words would each add one. Any declared category starting with one of these is skipped.
    declared_ignore: list[str] = Field(default_factory=list)
    # Pages that are not an event, from any source ("MAKE SENSE | Ticket Management": a promoter's page of
    # passes to several parties, past ones included). Case-insensitive, anywhere in the title: dropped.
    skip_titles: list[str] = Field(default_factory=list)
    # Spam posing as events: a phone number for a "service" listed as an event (partylinks/spam.py).
    spam: SpamSettings = Field(default_factory=SpamSettings)
    # Online-only events get the genre "online", told apart from events people go out to (telaviv's "מפגש
    # באפליקציית זום - Zoom" came in as a tour and showed in "perfect evening outside", Nov 2026). A venue or address containing one of
    # ``online_places``; a venue that is exactly one of ``online_venues`` with no street number (a real club named
    # "Zoom" has one); a title with one of ``online_titles`` (whole words, "בזום") unless it also has one of
    # ``online_hybrid`` (a show on stage, streamed too). All case-insensitive.
    online_places: list[str] = Field(default_factory=list)
    online_venues: list[str] = Field(default_factory=list)
    online_titles: list[str] = Field(default_factory=list)
    online_hybrid: list[str] = Field(default_factory=list)
    # A title with one of these is a talk, not a party: genres it describes ("the birth of house and
    # techno") are its subject, so only the genres its source declares are kept.
    talk_keywords: list[str] = Field(default_factory=list)
    # An event with one of these genres (or their sub-genres) is a talk too: its text gives no music genres.
    talk_genres: list[str] = Field(default_factory=list)
    # Genres (and their sub-genres) read from the text only when the source declares one of them.
    declared_text_genres: list[str] = Field(default_factory=list)
    # A source-only word (declared_genres) read from the text too, beside genres of "with" and none of "without".
    declared_genres_beside: dict[str, dict[str, list[str]]] = Field(default_factory=dict)
    # A source's category dropped when the same source also declares one of these genres and the title and
    # description never name it (Go-Out producers tick "דיסקו" beside "טכנו" for a techno / house night).
    declared_dropped_beside: dict[str, list[str]] = Field(default_factory=dict)
    # A genre the description alone names (not the title, not the source's category) dropped when the source declares
    # one of these: a stand-up comic who "fled the World Cup (מונדיאל) in Qatar" is no football match.
    text_dropped_beside: dict[str, list[str]] = Field(default_factory=dict)
    # Genres read from the title only, never the description.
    title_genres: list[str] = Field(default_factory=list)
    # The holidays one by one: when an event's title names one of them, the others count only from the title.
    holiday_genres: list[str] = Field(default_factory=list)
    # A holiday genre is kept only this many days around its holiday's dates ("טכנו בפורים" in November is a
    # party's name); 0: always. The holiday key of a genre named otherwise (new_year_eve: the new_year holiday).
    holiday_genre_days: int = Field(45, ge=0, le=180)
    holiday_genre_keys: dict[str, str] = Field(default_factory=lambda: {"new_year_eve": "new_year"})
    # Genres that only add to an event's others (who it is for, a narrower kind): alone they still let the
    # fallback words and the source default give its kind, so a museum tour stays a tour and an exhibition.
    extra_genres: list[str] = Field(default_factory=list)
    lineup: LineupSettings = Field(default_factory=LineupSettings)
    time_slots: list[TimeSlot] = Field(default_factory=list)
    # A daytime audience's event (these genres) "starting" within daytime_typo_hours (local, from-until) is a
    # 12-hour clock's afternoon and moves 12 h on, never with one of daytime_never_genres (a party mis-tagged kids
    # keeps its 02:00). Empty = off; config/settings.yaml sets them.
    daytime_genres: list[str] = Field(default_factory=list)
    daytime_never_genres: list[str] = Field(default_factory=list)
    daytime_typo_hours: tuple[int, int] = (1, 6)
    # A free tier's sale end more than free_until_max_hours after the start (or at / after the end) is no free-entry
    # deadline; an hour its text names ("עד 23:30") counts from free_until_early_hours before the start to
    # free_until_max_hours after it.
    free_until_max_hours: int = Field(10, ge=1)
    free_until_early_hours: int = Field(3, ge=0)
    weekend_days: list[str] = Field(default_factory=list)
    # Areas of the target city, in priority order; events outside it get area "outside".
    areas: list[AreaSettings] = Field(default_factory=list)
    # Regions of the country, in priority order; an event outside the target city gets its region
    # key as area ("abroad" when its coordinates fall in no box, else "outside").
    regions: list[RegionSettings] = Field(default_factory=list)
    # A "ticket" priced at or below this (in the listing's own currency) is effectively free entry: a ₪1 RSVP
    # "ticket" is free for every practical purpose. The real price is kept (buy buttons / seller rows still show
    # it), but the event counts as free — it surfaces in the free-entry filter and is badged "free". 0 = only a
    # truly 0-price (or text-declared free) tier is free. Applies to a priced tier, never to pay-at-door.
    free_price_max: Decimal = Field(default=Decimal(0), ge=Decimal(0))
    free_entry_keywords: list[str] = Field(default_factory=list)
    pay_at_door_keywords: list[str] = Field(default_factory=list)
    # A discount code is on offer ("קוד הנחה"); a 0 price tier that says so is a code redemption, not free entry.
    coupon_keywords: list[str] = Field(default_factory=list)

    def expand_genres(self, genres: list[str]) -> list[str]:
        """The genres plus every sub-genre of the umbrella ones and families among them, all the way down
        (dance -> latin_dance -> salsa), for filters."""
        out = list(dict.fromkeys(genres))
        for g in out:  # grows while walking: each sub-genre is expanded in turn
            out += [x for x in (*self.genre_groups.get(g, []), *self.genre_families.get(g, [])) if x not in out]
        return out

    def with_parents(self, genres: list[str]) -> list[str]:
        """An event's genres plus the umbrella genres and filter families they fall under (for counts)."""
        # All the way up: psytrance -> trance -> electronic.
        parents: list[str] = []
        while new := [
            p for p, subs in self.genre_families.items()
            if p not in genres and p not in parents and any(g in subs for g in (*genres, *parents))
        ]:  # fmt: skip
            parents += new
        known = {*genres, *parents}
        groups = [k for k, members in self.genre_groups.items() if k not in known and not known.isdisjoint(members)]
        return [*genres, *parents, *groups]


class DedupSettings(BaseModel):
    enabled: bool = True
    # difflib ratio between normalized titles (dates/emojis/punctuation/stopwords removed).
    title_similarity: float = Field(0.85, ge=0, le=1)
    max_start_gap_minutes: int = Field(60, ge=0)
    max_distance_meters: float = Field(300, ge=0)
    # Near-identical title at (almost) the same start time: allow a coarser location, e.g. an
    # aggregator that pins "Tel Aviv Port" instead of the club inside it.
    strong_title_similarity: float = Field(0.95, ge=0, le=1)
    strong_max_start_gap_minutes: int = Field(15, ge=0)
    # One date, hours at least this far apart and the same name: one site's "00:50" for the others' "23:50".
    night_typo_min_gap_hours: int = Field(18, ge=1)
    # A party's copy at a morning hour (local, from-until) beside the same party at a night hour (until-from) up to
    # morning_copy_max_gap_hours apart, on the night's date or the next one, is a copy with a wrong hour: a Zygo
    # producer's private page of PETTRA • FRIDAY TEL AVIV • 18.12 at 06:00 on the 19th (OGO, Bonire, Popit copy
    # it) for GO-OUT's 23:00 on the 18th (30.11.2026). It groups with the night, at the night's hour.
    morning_copy_hours: tuple[int, int] = (5, 12)
    night_hours: tuple[int, int] = (18, 4)
    morning_copy_max_gap_hours: int = Field(20, ge=1)
    strong_max_distance_meters: float = Field(1500, ge=0)
    title_stopwords: list[str] = Field(default_factory=list)
    # Words box offices add to a show's name ("במופע", "סטנדאפ", "חנוכה"): titles equal without them are
    # identical. A title whose remaining words are all in the other's (one site adds "מחזמר הרפתקאות") is
    # one event only within subset_max_start_gap_minutes and max_distance_meters (or one venue), and only
    # when its words are distinctive: subset_min_words words, subset_min_chars letters ("techno" alone no).
    title_filler: list[str] = Field(default_factory=list)
    subset_min_words: int = Field(2, ge=1)
    subset_min_chars: int = Field(6, ge=1)
    subset_max_start_gap_minutes: int = Field(15, ge=0)
    # A price from a listing with no ticket tiers (a guide like Makore copying the box office) below this
    # share of the lowest tiered listing's price is a typo ("13" for "130"): not the merged event's price.
    secondhand_price_min_ratio: float = Field(0.3, ge=0, le=1)
    # Which listing represents a merged event (first = preferred). Unlisted sources rank last.
    source_priority: list[str] = Field(default_factory=list)
    # One site's short name and full name of one evening at one place this far apart are its doors and its
    # show, not two sessions (OGO: "מדע על הבר" 19:30, "מדע על הבר: התחדשות עירונית כהזדמנות" 20:00).
    doors_gap_minutes: int = Field(30, ge=0)
    # A one-word name ("DARWISH") matches a longer title holding it only this long, at the very minute and spot.
    one_name_min_chars: int = Field(5, ge=1)
    # Never a one-word name: kinds of event, not names (the kinds' genre names are added to these).
    one_name_stopwords: list[str] = Field(
        default_factory=lambda: ["live", "party", "concert", "festival", "opening", "workshop", "מסיבה", "הופעה",
                                 "פסטיבל", "סדנה", "הרצאה", "פתיחה", "קונצרט", "מופע"]
    )  # fmt: skip
    # Sources made of many sites, one per tenant (the id's second part, "smarticket:lotus:1488"): two
    # tenants' pages are two box offices, not one site's sessions.
    tenant_sources: list[str] = Field(default_factory=lambda: ["smarticket", "smarticket_il", "munievents", "pres", "pres_il"])
    # Kinds one event carries on different sites: a kids' play is "kids" on one and "theatre" on another
    # (Haifa's "הענק וגנו", Nov 2026). Pairs listed here never part two listings.
    compatible_kinds: list[list[str]] = Field(
        default_factory=lambda: [["kids", "stage"], ["kids", "cinema"], ["kids", "music"], ["kids", "art"]]
    )
    # A city's own event pages: they say where the city's event really is, while its box office lists the
    # unit's default hall (Herzliya's Smarticket: "מרכז הקיימות" for a talk at Cafe Anat). Every listing of
    # an event with one of these takes its place (group_fill), and its listing joins the box office copy of
    # the same name, city and hour wherever the pins are (dedup._city_page). Empty = off.
    place_sources: list[str] = Field(
        default_factory=lambda: ["munievents", "haifamuni", "jerusalemmuni", "petahtikvamuni", "ramatganmuni", "sharepointmuni"]
    )
    # Sites with a page per promoter / entry time of one party (20:00 and 21:00 pages). Any other site's
    # pages at different hours are separate sessions (a workshop at 14:00 and 15:00) and never merge.
    promoter_page_sources: list[str] = Field(default_factory=list)
    # A party's listings may give entry times this far apart (20:00 doors on one site, 21:30 on another):
    # music only, and across sites only under a near-identical title (strong_title_similarity).
    party_max_start_gap_minutes: int = Field(90, ge=0)
    # A club night's doors and its party hour on two sites: OMIKI at Reading 3 on 28.1.2027, 20:30 on Muzi,
    # 22:30 on GO-OUT (6 cards). Electronic dance only (dance_genres on a listing of the two groups; a concert's
    # two shows at 20:00 and 22:30 are two events), one name (dedup._same_name), one city; joining also needs
    # one hall (by name, "רדינג3" / "רידינג 3", or max_distance_meters).
    party_doors_max_start_gap_minutes: int = Field(150, ge=0)
    dance_genres: list[str] = Field(
        default_factory=lambda: ["techno", "house", "trance", "edm", "electronic", "drum_and_bass", "bass_dubstep",
                                 "hardstyle", "nightclubs"]
    )  # fmt: skip
    # Venues' own box offices: one session of a show there on a date sets the hour other sites' copies of
    # it (same venue, same name) group by - a guide's "14:00" for the venue's 20:30 is a typo, not a matinee.
    box_office_sources: list[str] = Field(default_factory=list)
    # A guide's daily "open today" card of a club (HappyTLV's /tel-aviv-clubs/: a place listing under one of these
    # genres) is that night's party where one is at the club: it joins the party's group, never fronting it.
    # "Reading 3" beside "Sixx Paxx" at Reading (29.11.2026). Empty = off.
    club_genres: list[str] = Field(default_factory=lambda: ["nightclubs"])
    # Guides (sites that list other sites' events): their "free" does not make an event free while a seller in
    # the same group sells it (OGO's "free" Mitchell College lecture, ₪125 at the city's own box office).
    guide_sources: list[str] = Field(default_factory=list)
    # Listing ids checked by hand to be one event, whose titles share nothing a rule can read (a guide's translation:
    # OGO's "כל כך טעים" for the City Museum's "איך טעים"). Their groups join; other local dates or gone ids do nothing.
    joined: list[list[str]] = Field(default_factory=list)
    kinds: dict[str, list[str]] = Field(default_factory=dict)
    # Weighted titles (off until the owner sees the numbers, docs/dedup.md): two sites naming one show their own
    # way ("אוזן על פטיפון ★ התקליט האחרון" / "אוזן על פטיפון 💿 מסיבת נוסטלגיה 80s 90s") match by the words
    # they share, each weighted by how rare it is that day (IDF) and at that venue: "סדנת", "מדובב", the hall's
    # own name count little, "פטיפון" a lot. One spot (max_distance_meters or one venue), the hour within
    # strong_max_start_gap_minutes (a party's: party_max_start_gap_minutes), no other kind. A match: the
    # weighted Dice at weighted_title_similarity, or the smaller title's weight that much inside the other
    # (weighted_title_containment), with a shared word at least weighted_title_min_rare heavy.
    weighted_titles: bool = False
    weighted_title_similarity: float = Field(0.65, ge=0, le=1)
    weighted_title_containment: float = Field(0.75, ge=0, le=1)
    weighted_title_min_rare: float = Field(2.5, ge=0)
    # The poster (off until the owner sees the numbers): two listings showing one flyer (pHash within
    # poster_max_distance bits, poster_hash.py) on one date, in one city, within strong_max_start_gap_minutes
    # and of no other kind are one event when their titles share a weighted word at least
    # weighted_title_min_rare heavy and poster_min_title_similarity of their weight (weighted Dice or the
    # lighter title's share): one studio's stock photo on its "קורס רקיחת בשמים למתחילים" and "...למתקדמים"
    # shares "רקיחת" and no more. A flyer one site shows on two of its listings that day under other names
    # proves nothing.
    poster_match: bool = False
    poster_max_distance: int = Field(6, ge=0, le=64)
    poster_min_title_similarity: float = Field(0.7, ge=0, le=1)


class RetentionSettings(BaseModel):
    enabled: bool = True
    cron: str = "5 4 * * *"
    # 0 = only events from today (local) onwards; yesterday and earlier are over.
    keep_days_back: int = Field(0, ge=0)
    # A party that started last night and is still going stays until its end time
    # (only if it started within this many hours, so multi-week "season" listings don't).
    keep_in_progress: bool = True
    in_progress_max_hours: float = Field(16, gt=0)
    # ...and only a one-night event: start to end at most this long. A span of days (a market "12.12 20:00 ->
    # 14.12 03:00", a season "12.12 -> 8.4") is no party still going: 37 such rows of the day before still showed
    # under yesterday's date at 11:30 the next morning (13.12.2026, the owner's screenshot).
    in_progress_max_length_hours: float = Field(12, gt=0)
    # An event with no end time is over this many hours after it starts (nobody arrives later). An all-day
    # listing (no hour: time_known false, or a 00:00 start) stays until the day ends instead.
    assumed_duration_hours: float = Field(3, gt=0)
    # A start further ahead than this is a source's broken date (2038-01-19 03:14:07 is the 32-bit clock's end,
    # "EXIT FESTIVAL 2025" sent as 2032): never imported, never shown, purged. Real tours sell ~1.5 years ahead.
    max_future_days: int = Field(730, ge=1)
    # Sources whose undated listings (no start: a course with no round set, a lecture booked on request) are
    # current while their source lists them, but are found by search only (a text query, ``q``): date-ordered
    # lists would put them first. Other sources' undated rows stay hidden (eventbuzz's are past pages).
    undated_sources: list[str] = Field(default_factory=list)

    @field_validator("cron")
    @classmethod
    def _valid_cron(cls, value: str) -> str:
        return validate_cron(value)

    # Scrape run history older than this is deleted too.
    keep_runs_days: int = Field(30, ge=1)
    # An event a complete run no longer found (is_listed false: cancelled, sold off, taken down) is hidden at once
    # and deleted, with its artwork, this many days after it was last seen (0 = kept until its date passes).
    keep_unlisted_days: int = Field(14, ge=0)


class MediaSettings(BaseModel):
    download: bool = True
    # "database": image bytes in the event_images table; "filesystem": files under `directory`.
    storage: Literal["database", "filesystem"] = "database"
    directory: Path = Path("data/media")
    max_bytes: int = Field(15_000_000, ge=1)
    # Bigger pictures (width x height) are not resized (the decode alone is ~200MB): the original is served.
    max_pixels: int = Field(50_000_000, ge=1_000_000)
    # A failed download (timeout, 503...) is retried on runs after this many hours.
    retry_failed_after_hours: float = Field(6, gt=0)
    # Resized WebP copies (640 / 960 wide) stored beside each file: their encoder quality, and how
    # many threads make the copies files from before still lack (0 = none; startup, in the background).
    webp_quality: int = Field(78, ge=1, le=100)
    variant_threads: int = Field(2, ge=0)
    # Artist profile photos (partylinks.artist_photos): stored here as one WebP, never hotlinked (Israeli
    # ticket sites refuse browsers abroad and the card showed a letter). Only artists with an upcoming
    # event in Israel when israel_only; at most artist_photos_per_run downloads after each source's run.
    artist_photos: bool = True
    artist_photos_israel_only: bool = True
    artist_photos_per_run: int = Field(400, ge=1)
    artist_photo_width: int = Field(640, ge=64, le=1600)
    # Never SVG / HTML: they would run as pages on this site's origin.
    allowed_content_types: list[str] = Field(
        default_factory=lambda: ["image/jpeg", "image/png", "image/webp", "image/gif", "image/avif", "image/heic", "image/heif"]
    )


class GeocodingSettings(BaseModel):
    """Coordinates for events whose source gives only an address (OpenStreetMap Nominatim)."""

    enabled: bool = True
    url: str = "https://nominatim.openstreetmap.org/search"
    # Nominatim's policy: identify the app, at most one request per second, cache results.
    user_agent: str = "SPOTX/0.1 (Israel event listings)"
    min_interval_seconds: float = Field(1.1, ge=1)
    max_lookups_per_run: int = Field(120, ge=0)
    country_codes: str = "il"
    # Prefer hits inside this box (lon1,lat1,lon2,lat2; Tel Aviv-Yafo) without excluding the rest.
    viewbox: str = "34.739,32.030,34.852,32.147"
    # Results requested per query; the first one that passes the checks is used.
    results_per_query: int = Field(5, ge=1, le=10)
    retry_failed_days: int = Field(14, ge=1)
    # One Nominatim request's limit; a failed request is not cached and ends the pass's lookups.
    timeout_seconds: float = Field(20, gt=0)
    # A Nominatim hiccup (5xx such as "503 first byte timeout", or a timeout) is asked once more after this
    # pause before the pass gives up; a refusal (429, other 4xx) is not.
    retry_wait_seconds: float = Field(5, ge=0)
    # A hit further than this from the area its address keywords name is a same-name street elsewhere.
    max_area_distance_m: float = Field(2500, gt=0)
    # A source point farther than this from a small town (under places_min_population) named as the event's
    # city is wrong ("קיבוץ דן" on Tel Aviv's opera house); bigger towns use their own radius.
    small_town_radius_m: float = Field(3000, gt=0)
    # An abroad city centre this far from the GeoNames city of that name is another place (Freiburg on the Elbe).
    wrong_city_m: float = Field(25_000, gt=0)
    # A bare city name abroad means the GeoNames city of that name only if it is this big (else maybe a namesake).
    sure_city_population: int = Field(50_000, ge=0)
    # One point given for this many different venues is a source's fallback ("somewhere in Tel Aviv"), not a place.
    placeholder_venues: int = Field(4, ge=2, le=100)
    # Manual pins, only for places OpenStreetMap doesn't know: venue-name / address keyword
    # (case-insensitive) -> [lat, lon]. Checked first.
    venues: dict[str, tuple[float, float]] = Field(default_factory=dict)
    # Pins that hold in one town only: {town: {venue or address keyword: [lat, lon]}}, for names other towns'
    # venues share ("אולם תרבות", "מרכז הפיס"). Matched against an event in that town, before ``venues``.
    city_venues: dict[str, dict[str, tuple[float, float]]] = Field(default_factory=dict)


class AccessibilitySettings(BaseModel):
    """Accessibility statement (/accessibility). Israeli law (Equal Rights for Persons with
    Disabilities regulations, 2013, reg. 35) requires a reachable accessibility coordinator."""

    coordinator: str = ""
    email: str = ""
    phone: str = ""
    # Date the statement was last reviewed (shown on the page).
    updated: date | None = None

    @property
    def has_contact(self) -> bool:
        return bool(self.coordinator and (self.email or self.phone))


class PrivacySettings(BaseModel):
    """Privacy and cookie policy (/privacy). The Israeli Privacy Protection Law (Amendment 13) expects
    a way to reach the site about access, correction and deletion requests."""

    email: str = ""
    # Date the policy was last reviewed (shown on the page).
    updated: date | None = None


class IndexNowSettings(BaseModel):
    """partylinks.indexnow: new pages pushed to Bing / Yandex as they appear."""

    key: str = ""  # public; served at /<key>.txt. Empty: off
    cron: str = "40 * * * *"
    state_file: str = "data/indexnow-sent.txt"
    timeout_seconds: float = Field(60, gt=0, le=600)  # one submit request's limit


class VerificationSettings(BaseModel):
    """Ownership tokens from the search consoles, rendered as <meta> tags in every page's head."""

    google: str = ""  # Search Console: HTML tag method, the content="..." value
    bing: str = ""  # Bing Webmaster Tools (msvalidate.01)
    yandex: str = ""  # Yandex Webmaster


class WebSettings(BaseModel):
    """Numbers the website (web/src) reads from GET /site → web; each file keeps the same value as its fallback."""

    events_page_size: int = Field(24, ge=1, le=200)  # cards per page of an event list (web/src/api.ts)
    index_page_size: int = Field(60, ge=10, le=1000)  # venues / artists shown per "load more" (pages/Browse.tsx)
    home_row_events: int = Field(12, ge=3, le=60)  # cards in each home-page row (pages/Home.tsx Rail)
    map_popup_events: int = Field(20, ge=5, le=50)  # events per page in the map's side panel, each page one /events/cards request (map/SpotPanel.tsx)
    home_search_debounce_ms: int = Field(200, ge=0, le=3000)  # home search box: wait after typing before searching
    search_debounce_ms: int = Field(300, ge=0, le=3000)  # abroad search and a plan's "add option" search box wait
    card_lineup_shown: int = Field(4, ge=0, le=20)  # lineup names on an event card (ui.tsx)
    card_genres_shown: int = Field(3, ge=0, le=10)  # genre tags on an event card (ui.tsx)
    footer_genres: int = Field(12, ge=0, le=50)  # genre links in the footer (ui.tsx)
    footer_min_events: int = Field(3, ge=0, le=100)  # a city or genre needs this many events for a footer link
    install_delay_seconds: int = Field(10, ge=0, le=600)  # mobile "add to home screen" banner shows after this long
    install_snooze_days: int = Field(14, ge=0, le=365)  # "Not now" on that banner hides it this many days
    telegram_bubble_snooze_days: int = Field(30, ge=0, le=365)  # closed "ask the bot" bubble stays closed this long
    bell_poll_seconds: int = Field(60, ge=10, le=3600)  # signed-in alerts bell refresh, visible tab only (rate limit)
    plan_poll_seconds: int = Field(10, ge=2, le=600)  # an open group plan refreshes its votes this often
    saved_local_max: int = Field(500, ge=10, le=5000)  # saved events kept on a signed-out device


class HeroTitle(BaseModel):
    """One home-hero headline (web/src/pages/Home.tsx heroTitle): shown in these Israel-time hours on these days.

    end <= start wraps past midnight (22 → 5), start == end is the whole day; a wrapped span after midnight
    belongs to the day it began (Friday 02:00 of a "thu" 22 → 5 span is Thursday's night)."""

    # Empty: every day.
    days: list[Literal["sun", "mon", "tue", "wed", "thu", "fri", "sat"]] = Field(default_factory=list)
    start: int = Field(0, ge=0, le=23)
    end: int = Field(0, ge=0, le=24)
    he: str
    en: str


class SiteSettings(BaseModel):
    # Public address of the website (no trailing slash): canonical links, sitemap, JSON-LD, share previews.
    base_url: str = "http://localhost:8000"
    # Ticket-site names on a card's picture before a "+N" chip (web/src/card_stores): 12 covered the picture.
    # 0 hides them on every screen (the owner's call, 2026-11-13: they add nothing over the picture).
    card_sources_shown: int = Field(0, ge=0, le=12)
    # After a Google / Facebook sign-in, offer "sign in with fingerprint next time" on a device without a
    # passkey (web/src/passkeys/PasskeyOffer.tsx); "Not now" asks again after this many days, 0 never offers.
    passkey_offer_days: int = Field(30, ge=0, le=365)
    name: str = "SPOTX"
    # The artists index (/artists, the filter's artist list) and the sitemap's /artist/ pages list verified
    # artists only: names with a profile in the artist book (sellers' artist pages). Names read from free text
    # ("00h00 - 06h30", "16 Rue Saglio 67100") stay on their events but are not listed as artists.
    artists_verified_only: bool = True
    # Other upcoming events listed on an event's page (same venue, else same city): Google left thin event
    # pages "Crawled - currently not indexed"; these give each page context and links. 0: none.
    related_events: int = 8
    # Contact and partnerships address shown on /contact and /partners (falls back to privacy.email).
    email: str = ""
    # The site's own profiles elsewhere (its Telegram bot, social pages): Organization.sameAs in the home's JSON-LD.
    same_as: list[str] = Field(default_factory=list)
    # Other names people search the site by: WebSite / Organization alternateName on the home page, before the
    # domain (Google's site name). The owner, 6.12.2026: "SPOX" too, every name in Hebrew and in English.
    alternate_names: list[str] = Field(default_factory=lambda: ["ספוטאקס", "ספוט אקס", "Spot X", "ספוקס", "SPOX"])
    accessibility: AccessibilitySettings = Field(default_factory=AccessibilitySettings)
    privacy: PrivacySettings = Field(default_factory=PrivacySettings)
    indexnow: IndexNowSettings = Field(default_factory=IndexNowSettings)
    verification: VerificationSettings = Field(default_factory=VerificationSettings)
    web: WebSettings = Field(default_factory=WebSettings)  # the website's lists, delays and polls (GET /site → web)
    # The home hero by Israel time (GET /site → hero_titles); the first that matches wins, none: "לאן יוצאים?".
    hero_titles: list[HeroTitle] = Field(default_factory=list)

    @field_validator("base_url")
    @classmethod
    def _strip_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @property
    def contact_email(self) -> str:
        return self.email or self.privacy.email


class UtmSettings(BaseModel):
    """UTM tags added to ticket links in GET /go/... (see partylinks.utm)."""

    enabled: bool = True
    source: str = "spotx"
    medium: str = "affiliate"


class AdminSettings(BaseModel):
    # Bearer token for /admin and the mutating API routes. Keep it out of the YAML:
    # PARTYLINKS_ADMIN__TOKEN=... in the environment or in .env. Unset = localhost only.
    token: SecretStr | None = None
    keep_backups: int = Field(30, ge=1, le=1000)  # settings.yaml backups kept when the config tab saves


class SecuritySettings(BaseModel):
    """Request filtering in front of the site and API (see partylinks.security)."""

    enabled: bool = True
    # Reverse proxies (nginx, Caddy, a tunnel) whose X-Forwarded-For / -Proto are trusted for the
    # real client address. Anyone else sending those headers is ignored. Restart to apply.
    trusted_proxies: list[str] = Field(default_factory=lambda: ["127.0.0.1", "::1"])
    # Host names the site answers to (e.g. ["spotx.fun", "www.spotx.fun"]).
    # Empty = any host. localhost always works.
    allowed_hosts: list[str] = Field(default_factory=list)
    # Old addresses of the site: a request to one is sent (301) to site.base_url, keeping the path, so
    # links and search rankings move to the domain. Only when base_url is on another host, so while the
    # domain is not live (base_url still the Railway address) nothing moves. /health never redirects.
    redirect_hosts: list[str] = Field(default_factory=list)
    # Requests per client IP per minute; over it = 429. Admin API has its own, lower limit.
    rate_limit_per_minute: int = Field(300, ge=1)
    admin_rate_limit_per_minute: int = Field(30, ge=1)
    go_rate_limit_per_minute: int = Field(20, ge=1)
    # The listing data (/events, /categories...): a browsing person needs a few requests a minute,
    # a scraper thousands. Over it = 429, no strike (many phones share one carrier IP).
    data_rate_limit_per_minute: int = Field(60, ge=1)
    data_rate_limit_per_hour: int = Field(1200, ge=1)
    # /images/ requests that miss Cloudflare's cache, per IP: a person's cold pages need a few hundred,
    # copying every picture by id needs thousands.
    images_rate_limit_per_minute: int = Field(300, ge=1)
    images_rate_limit_per_hour: int = Field(3000, ge=1)
    # /weather and /weather/many per IP, outside the site-wide limit: over it = 429, no strike.
    weather_rate_limit_per_minute: int = Field(120, ge=1)
    # Vulnerability probes (/.env, /wp-login.php...), failed admin logins and rate-limit hits are
    # strikes; this many within ban_minutes bans the IP for ban_minutes. bans: false turns every ban off
    # (strikes, the trap link's instant ban): requests are refused or rate limited, never an address locked out.
    bans: bool = True
    ban_after_strikes: int = Field(5, ge=1)
    ban_minutes: float = Field(60, gt=0)
    max_body_bytes: int = Field(1_000_000, ge=1)
    # Cache-Control on the public listings (/events, /categories...): browsers and Cloudflare reuse one this long,
    # and serve it stale this much longer while refetching.
    public_cache_seconds: int = Field(30, ge=0, le=86400)
    public_stale_seconds: int = Field(60, ge=0, le=86400)
    # Interactive API docs at /docs, /redoc and /openapi.json. Off = a smaller map for attackers.
    api_docs: bool = False
    # Crawlers that only harvest data (SEO tools, dataset scrapers): disallowed in robots.txt
    # and refused with 403 (matched case-insensitively in the User-Agent).
    blocked_bots: list[str] = Field(default_factory=lambda: [
        "AhrefsBot", "SemrushBot", "MJ12bot", "DotBot", "DataForSeoBot",
        "BLEXBot", "serpstatbot", "MegaIndex", "Barkrowler", "ZoominfoBot", "Scrapy",
    ])  # fmt: skip
    # Scripts and headless browsers: refused (403) on the JSON data API, /go/ and /images/ only, so AI assistants
    # browsing for a person can still read the pages and llms.txt.
    blocked_clients: list[str] = Field(default_factory=list)
    # Pages (text/html answers) per IP (partylinks.page_guard): the app moves between pages without the server,
    # so a person loads few; copying every event page takes thousands. Over it = 429, no strike. Search engines
    # whose address checks out in DNS (verified_crawler_domains) are not limited.
    page_rate_limit_per_minute: int = Field(30, ge=1)
    page_rate_limit_per_day: int = Field(500, ge=1)
    # The same for the crawlers of scraper_allowed_agents (AI and search engines with no DNS check): one address reads
    # for the whole engine. At 500 a day ClaudeBot got no page at all, only 429 (15.12.2026; the owner: open to all).
    welcome_page_rate_limit_per_minute: int = Field(120, ge=1)
    welcome_page_rate_limit_per_day: int = Field(50_000, ge=1)
    verified_crawler_domains: list[str] = Field(default_factory=lambda: [
        "googlebot.com", "google.com", "search.msn.com", "yandex.ru", "yandex.net", "yandex.com",
        "applebot.apple.com", "crawl.baidu.com", "crawl.baidu.jp",
    ])  # fmt: skip
    # A link no person sees (hidden, nofollow, disallowed in robots.txt): fetching it bans the address at once.
    # Empty: no trap. Not under a data path (/events...), which have their own rules.
    trap_path: str = "/archive/all-events"
    # Scrapers are blocked, not only rate limited (partylinks.scrape_guard): 403 on the whole site for
    # scraper_block_minutes. Its own switch, apart from bans. Never the owner's token or localhost.
    scraper_block: bool = True
    scraper_block_minutes: float = Field(360, gt=0)
    # This many pages within scraper_window_minutes and not one app load (GET /api/me) = a script reading the HTML.
    scraper_pages_without_app: int = Field(40, ge=1)
    scraper_window_minutes: float = Field(30, gt=0)
    # This many 429 answers within 10 minutes = it kept going after being told to stop.
    scraper_refusals: int = Field(40, ge=1)
    # Crawlers the site welcomes that don't run the app (AI search): never blocked here, still limited per page.
    scraper_allowed_agents: list[str] = Field(default_factory=lambda: [
        "GPTBot", "OAI-SearchBot", "ChatGPT-User", "ClaudeBot", "Claude-User", "Claude-SearchBot",
        "PerplexityBot", "Perplexity-User", "Google-Extended", "facebookexternalhit", "WhatsApp", "TelegramBot",
        "Twitterbot", "LinkedInBot", "Slackbot", "Discordbot",
        "meta-externalagent", "meta-externalfetcher", "meta-webindexer", "Amazonbot", "Amzn-SearchBot", "Amzn-User",
        "MistralAI", "Google-Agent", "Google-GeminiNotebook", "Google-CloudVertexBot", "OAI-AdsBot", "CCBot", "Bytespider", "PetalBot",
        "DuckDuckBot", "DuckAssistBot", "YouBot", "cohere-ai", "ExaSearchBot", "LinkupBot", "Timpibot", "SeznamBot",
    ])  # fmt: skip


class WeatherSettings(BaseModel):
    """Event forecasts (partylinks.weather): MET Norway's Locationforecast, cached per 0.1° cell."""

    url: str = "https://api.met.no/weatherapi/locationforecast/2.0/compact"
    # One MET or Nominatim request's limit: a slow upstream never holds a visitor's request longer.
    timeout_seconds: float = Field(10, gt=0)
    min_ttl_seconds: float = Field(3600, gt=0)  # never refetch a place sooner, whatever MET's Expires says
    failure_ttl_seconds: float = Field(300, gt=0)  # a failed fetch / lookup is not retried for every card
    # Tries per MET fetch on a 5xx / network error / cut-off JSON (MET's edge does that in bursts).
    attempts: int = Field(3, ge=1, le=6)
    retry_seconds: float = Field(1, ge=0)
    # Whatever callers ask (the endpoint is public), at most this many upstream fetches per window.
    max_fetches: int = Field(120, ge=1)
    fetch_window_seconds: float = Field(600, gt=0)
    browser_cache_seconds: int = Field(900, ge=0)  # Cache-Control on a forecast
    unknown_place_cache_seconds: int = Field(86400, ge=0)  # ...and on "no such place" (looked up, not found)
    # No horizon setting: every slot MET gives is shown (its forecast's own end, ~9.5 days). An old file's
    # max_days is ignored (unknown keys are, here).


class SeoSettings(BaseModel):
    """Server-rendered pages, sitemap and llms.txt (partylinks.seo)."""

    list_limit: int = Field(60, ge=1, le=500)  # events listed (and in the ItemList) on an index or landing page
    landing_rows: int = Field(500, ge=1, le=5000)  # events a landing / holiday page reads for its counts and FAQ
    map_rows: int = Field(200, ge=1, le=2000)  # events on the /map page
    index_names: int = Field(300, ge=1, le=5000)  # names listed on /artists and /venues
    llms_limit: int = Field(400, ge=0, le=5000)  # upcoming events listed in llms.txt
    description_chars: int = Field(300, ge=50, le=1000)  # a page's meta description (and link preview) is cut here
    event_description_chars: int = Field(160, ge=50, le=1000)  # an event page's meta description is cut here
    genre_page_min: int = Field(3, ge=1)  # fewer upcoming events than this: no landing page (thin content)
    town_page_min: int = Field(10, ge=1)  # same for a town that is not in enrichment.cities
    html_ttl_seconds: float = Field(300, gt=0)  # a rendered page is reused this long (restart to apply)
    sitemap_part_urls: int = Field(10_000, ge=100, le=50_000)  # URLs per sitemap file (Google reads at most 50,000)
    sitemap_soon_days: int = Field(14, ge=1, le=90)  # Israel's events this near get a sitemap of their own, listed first
    sitemap_ttl_seconds: float = Field(3600, gt=0)  # the sitemap URL list is rebuilt this often (restart to apply)
    sitemap_max_stale_seconds: float = Field(86400, ge=0)  # an old list is served this long while rebuilding


class SearchSettings(BaseModel):
    """Smart search (partylinks.search)."""

    typo_cutoff: float = Field(0.85, gt=0, le=1)  # difflib ratio for a typo of a known name to count
    did_you_mean_cutoff: float = Field(0.75, gt=0, le=1)  # looser: a "did you mean" suggestion to click
    city_min_population: int = Field(100_000, ge=0)  # smaller towns abroad are not searched by name
    short_word_chars: int = Field(3, ge=0, le=10)  # words this short must stand alone in the text
    umbrella_genres: int = Field(4, ge=1, le=50)  # a listing with more genres ranks one part lower
    # Genre or genre group -> more words people search it by; region / source key -> more names for it.
    synonyms: dict[str, list[str]] = Field(default_factory=dict)
    region_aliases: dict[str, list[str]] = Field(default_factory=dict)
    source_aliases: dict[str, list[str]] = Field(default_factory=dict)


class BlogSettings(BaseModel):
    """The blog (partylinks.blog)."""

    embed_max: int = Field(24, ge=1, le=200)  # most events a live embed in a post shows
    embed_default: int = Field(6, ge=1, le=200)  # events an embed shows when it names no limit
    words_per_minute: int = Field(200, ge=50, le=1000)  # reading speed for "N min read"
    related: int = Field(3, ge=0, le=20)  # related posts under a post
    image_refresh_minutes: float = Field(60, ge=1)  # a post's picture from its live list, looked up again after this


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="PARTYLINKS_",
        env_nested_delimiter="__",
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    timezone: str = "Asia/Jerusalem"
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)
    api: ApiSettings = Field(default_factory=ApiSettings)
    scheduler: SchedulerSettings = Field(default_factory=SchedulerSettings)
    http: HttpSettings = Field(default_factory=HttpSettings)
    enrichment: EnrichmentSettings = Field(default_factory=EnrichmentSettings)
    retention: RetentionSettings = Field(default_factory=RetentionSettings)
    dedup: DedupSettings = Field(default_factory=DedupSettings)
    media: MediaSettings = Field(default_factory=MediaSettings)
    admin: AdminSettings = Field(default_factory=AdminSettings)
    site: SiteSettings = Field(default_factory=SiteSettings)
    geocoding: GeocodingSettings = Field(default_factory=GeocodingSettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)
    utm: UtmSettings = Field(default_factory=UtmSettings)
    accounts: AccountsSettings = Field(default_factory=AccountsSettings)
    mail: MailSettings = Field(default_factory=MailSettings)
    weather: WeatherSettings = Field(default_factory=WeatherSettings)
    bot: BotSettings = Field(default_factory=BotSettings)  # the chat bot (partylinks.bot)
    popularity: PopularitySettings = Field(default_factory=PopularitySettings)  # likes / views / watching now
    home_rails: HomeRailsSettings = Field(default_factory=HomeRailsSettings)  # home rows (partylinks.home_rails)
    films: FilmsSettings = Field(default_factory=FilmsSettings)  # new films' dates (partylinks.films)
    smart_rails: SmartRailsSettings = Field(default_factory=SmartRailsSettings)  # home rows (partylinks.smartrails)
    evening: EveningSettings = Field(default_factory=EveningSettings)  # plan the evening (partylinks.evening)
    event_text: EventTextSettings = Field(default_factory=EventTextSettings)  # how a description reads (partylinks.event_text)
    holiday_pages: HolidayPagesSettings = Field(default_factory=HolidayPagesSettings)  # partylinks.holiday_pages
    mourning: MourningSettings = Field(default_factory=MourningSettings)  # no parties promoted on days of mourning
    lines: LinesSettings = Field(default_factory=LinesSettings)  # weekly lines (partylinks.lines)
    artist_filter: ArtistFilterSettings = Field(default_factory=ArtistFilterSettings)  # the artists index's filter
    similar: SimilarSettings = Field(default_factory=SimilarSettings)  # artists like an artist (partylinks.similar)
    weekly_top: WeeklyTopSettings = Field(default_factory=WeeklyTopSettings)  # this week's top (partylinks.weekly_top)
    artwork: ArtworkSettings = Field(default_factory=ArtworkSettings)  # drawn cards for events with no picture
    ads: AdsSettings = Field(default_factory=AdsSettings)  # paid placements' side rails (partylinks.ads)
    promote: PromoteSettings = Field(default_factory=PromoteSettings)  # the /promote request form (partylinks.promote)
    community: CommunitySettings = Field(default_factory=CommunitySettings)  # events users post (partylinks.community)
    contact: ContactSettings = Field(default_factory=ContactSettings)  # the /contact form (partylinks.contact)
    place_info: PlaceInfoSettings = Field(default_factory=PlaceInfoSettings)  # hours, booking of places (partylinks.placeinfo)
    coupons: CouponsSettings = Field(default_factory=CouponsSettings)  # community discount codes (docs/coupons.md)
    artist_links: ArtistLinksSettings = Field(default_factory=ArtistLinksSettings)  # artists' Spotify / YouTube... (MusicBrainz)
    alerts: AlertsSettings = Field(default_factory=AlertsSettings)  # the bell, For you, alert preview (partylinks.alerts)
    plans: PlansSettings = Field(default_factory=PlansSettings)  # who's coming / which party (partylinks.plans)
    push: PushSettings = Field(default_factory=PushSettings)  # web push notifications of alerts (partylinks.push)
    # reminders, price drops, plan answers as push notifications (partylinks.notifications)
    notifications: NotificationSettings = Field(default_factory=NotificationSettings)
    seo: SeoSettings = Field(default_factory=SeoSettings)  # server-rendered pages, sitemap (partylinks.seo)
    search: SearchSettings = Field(default_factory=SearchSettings)  # smart search (partylinks.search)
    blog: BlogSettings = Field(default_factory=BlogSettings)  # partylinks.blog
    # Which waiting scan starts first, per-level caps and reserved slots (partylinks.run_priority); a source's
    # own level is `run_priority:` in its block.
    run_priority: RunPrioritySettings = Field(default_factory=RunPrioritySettings)
    # Raw per-source blocks; each scraper validates its own block with its own model.
    # None = a block whose keys are all commented out (reported as invalid, not a crash).
    sources: dict[str, dict[str, Any] | None] = Field(default_factory=dict)

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:  # fail at startup with a clear message, not on every request
            ZoneInfo(value)
        except (KeyError, ValueError) as exc:  # ZoneInfoNotFoundError is a KeyError
            raise ValueError(f"unknown timezone {value!r}") from exc
        return value

    @model_validator(mode="after")
    def _home_rails_genres(self) -> Settings:
        if unknown := self.home_rails.unknown_genres(self.enrichment):
            raise ValueError(f"home_rails: unknown genres {', '.join(unknown)}")
        return self

    @model_validator(mode="after")
    def _mourning_genres(self) -> Settings:
        e = self.enrichment
        known = {*e.genres, *e.declared_genres, *e.genre_families, *e.genre_groups}
        if unknown := sorted(set(self.mourning.genres) - known):
            raise ValueError(f"mourning: unknown genres {', '.join(unknown)}")
        return self

    @model_validator(mode="after")
    def _holidays_known(self) -> Settings:
        """Every holiday a setting names is one of holiday_pages.names and the calendar can date each of those; a
        season's genre is a known one; a row's banner is one of the drawn pictures (holiday_pages.art); no day of
        mourning (mourning.core.RULES, mourning.days' names) is a holiday, holiday genre or holiday row."""
        from datetime import datetime as _datetime

        from partylinks.search import _next_holiday  # here: search imports this module

        h = self.holiday_pages
        named = {*h.seasons, *h.icons, *h.art, *(r.holiday for r in self.home_rails.rows if r.holiday)}
        if unknown := sorted(named - set(h.names)):
            raise ValueError(f"holidays not in holiday_pages.names: {', '.join(unknown)}")
        e = self.enrichment
        genres = {*e.genres, *e.declared_genres, *e.genre_families, *e.genre_groups}
        if unknown := sorted({s.genre for s in h.seasons.values()} - genres):
            raise ValueError(f"holiday_pages.seasons: unknown genres {', '.join(unknown)}")
        if unknown := sorted({r.art for r in self.home_rails.rows if r.art} - set(h.art.values())):
            raise ValueError(f"home_rails.rows[].art: no such picture in holiday_pages.art: {', '.join(unknown)}")
        # A day of mourning or memorial is never a holiday: no page, row, genre or search word (the owner's rule, 2.12.2026).
        from partylinks.mourning.core import RULES as MOURNING_RULES

        mourning_names = {d.he.casefold() for d in self.mourning.days.values()}
        holiday_names = {n.casefold() for names in h.names.values() for n in names}
        festive = {*h.names, *e.holiday_genres, *(r.holiday for r in self.home_rails.rows if r.holiday)}
        if clash := sorted((festive & set(MOURNING_RULES)) | (holiday_names & mourning_names)):
            raise ValueError(f"a day of mourning is no holiday: {', '.join(clash)}")
        today = _datetime.now(ZoneInfo(self.timezone)).date()
        for key in h.names:
            try:
                _next_holiday(today, key, h.seasons)
            except Exception as exc:
                raise ValueError(f"holiday_pages.names: no dates for {key!r}") from exc
        return self

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        yaml_path = config_path()
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            OverridesSource(settings_cls),  # the admin's changes, from the database (partylinks.config_store)
            YamlConfigSettingsSource(settings_cls, yaml_file=yaml_path, yaml_file_encoding="utf-8"),
        )


def config_path() -> Path:
    return project_path(os.environ.get(CONFIG_ENV_VAR, DEFAULT_CONFIG_PATH))


@lru_cache
def get_settings() -> Settings:
    return Settings()
