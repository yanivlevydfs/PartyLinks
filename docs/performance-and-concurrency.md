# Performance and concurrency

How the site stays fast on one Python process, and how the scrapers share the database with it. Every value
below is the code default (`src/partylinks/config.py`) or `config/settings.yaml`, checked on 1.12.2026; the
admin's config overrides can change some of them in production. Dates are D.M.YYYY, times Israel time.

Related: [database](database.md) (tables, timeouts, the long-read rule), [scheduler](scheduler.md) (run slots,
levels, the queue), [search](search.md), [architecture](architecture.md), [deployment](deployment.md).

## Processes

Production is one Railway service (`web`, `.railway/railway.ts`: 1 replica, 8 CPU / 12 GB limit, checked on Railway 1.12.2026) running two
processes in one container, on one data volume and one PostgreSQL (`worker/__init__.py`):

- **web**: `python -m partylinks serve` (Dockerfile `CMD`). One `uvicorn.run(app)` call, no `workers`
  argument: **one process**, so page building runs on one core (the GIL), however many CPUs the container has.
  It answers visitors and the admin, and starts and watches the worker (`worker/supervisor.py`).
- **worker**: the scheduler, every source, retention and the startup passes (`worker/runner.py`). Started by
  the web process when `scheduler.enabled` and `scheduler.separate_process` are on; restarted if it exits.

They talk through the `worker_state` and `worker_commands` tables (heartbeat every
`scheduler.heartbeat_seconds`, 5 s).

## Web process: event loop, threads, GIL

- uvicorn options (`cli.py _serve`): `limit_concurrency` 1000 (open connections past it get a 503;
  it was 200 until one phone's ~230 requests for the home page failed 67 of them, 14.11.2026),
  `timeout_keep_alive` 5 s, `proxy_headers` on, no `Server` header.
- Sync routes run on Starlette's thread pool (AnyIO's default of 40 threads; nothing in the code changes it).
  Async code calls blocking work with `asyncio.to_thread` (startup maintenance, cache snapshots, geocoding at
  startup when the scheduler runs in the web process).
- Background threads in the web process:
  - 2 `cache-refresh` threads per `ResponseCache` instance (four instances: JSON, rendered pages, sitemap,
    `llms-full.txt`);
  - `name-index`: rebuilds the search's name index at most every `api.sound_index_ttl_seconds` (600 s);
  - `search-index`: fills and builds the full-text index on a large table, once ([search](search.md));
  - `views`: 2 threads that write event views (`popularity/models.py`). Views used to be written on the request's
    own thread with a second pooled connection; ~40 event pages at once deadlocked the pool (QueuePool limit
    reached, 500/503, 24.11.2026, `ce7d696`).
- **The GIL is the limit, not the database.** On 28.11.2026 the search SQL took 0.04-0.2 s but an uncached
  `/events?q=` took 6 s in the container, because crawler builds ran beside it on the same core. More CPU does
  not help; more web processes would (memory cost, not done). Hence the build gate below.

## Caches

### `ResponseCache` (`api.py`)

One class serves every page cache. An entry is `(built at, write counter, body, status)` keyed by
`(path, raw query string)`, so `?a=1&b=2` and `?b=2&a=1` are two entries; the warm-up uses the exact query
strings the web app sends.

- **Fresh** while `age < ttl` and (`age < min_fresh`, or no write committed since it was built, or
  `follow_writes` is off).
- **Stale** but younger than `max_stale`: served at once, rebuilt in the background (one refresh per key at a
  time, on the cache's 2 refresh threads).
- **Older, or missing**: built in the request, on a build slot (see BuildGate). A person waits for a slot up to
  `api.cache_visitor_wait_seconds` (60 s; a search behind 4 slow ones answered "couldn't load" after 8 s,
  7.12.2026); a search engine up to `api.cache_build_wait_seconds` (8 s); other crawlers not at all. If no slot frees in
  that time and an older copy exists, the old copy is served and refreshed behind;
  with no copy the answer is `503 {"detail": "busy, try again shortly"}` with `Retry-After: 30`.
- Size: bodies up to `max_bytes`; least recently used entries go first (it used to clear everything at once,
  which emptied the home page during crawler walks).
- **Write following**: `Database.changes` counts committed writing transactions in the process
  (`db.py _count_commit`). The worker publishes its own counter in `worker_state`; the web's
  `WorkerLink.follow_writes` bumps the web counter when it changes (checked every 5 s), so a scrape's commit
  makes the JSON cache stale.
- An event merged into another's group raises `Uncached` while its page is built: the copy is dropped and the
  next request gets the 301.

The instances:

| Cache | Where | ttl | min fresh | max stale | size | follows writes |
|---|---|---|---|---|---|---|
| JSON listings (`app.state.response_cache`) | `api.py` | `api.cache_ttl_seconds` 60 s | `api.cache_min_fresh_seconds` 30 s | `api.json_max_stale_seconds` 21,600 s (6 h) | 64 MB | yes |
| Rendered HTML pages (`app.state.html_cache`) | `seo.py register` | `seo.html_ttl_seconds` 300 s | 0 | `api.html_max_stale_seconds` 86,400 s | `api.html_cache_mb` 128 MB | no |
| Sitemap URL list | `seo.py` | `seo.sitemap_ttl_seconds` 3600 s | 0 | `seo.sitemap_max_stale_seconds` 86,400 s | 64 MB | no |
| `llms-full.txt`, `/llms/events/<day>.md` | `llms_feed.py` | 3600 s | 0 | 86,400 s | 32 MB | no |

The JSON cache also holds `/llms.txt` (key `text:/llms.txt`), `/artists/tags`, `/categories`, `/events`,
`/events/map`, `/events/rails`, `/ticket-sites` and the other `_cached` routes. The HTML key is the path and
the language only (`seo.html_key`): share links' `?fbclid=` and `utm_` tags do not miss the cache.

`CachedPages` (ASGI middleware) serves any GET whose key is in the HTML or JSON cache, fresh or stale with a
known builder, **straight from the event loop before routing**, so a full thread pool never delays a cached
page (a WhatsApp preview timed out on 26.10.2026 before this). A cache hit never reaches the route.

### Smaller caches

| What | Where | Life |
|---|---|---|
| Home rows, each row's cards (`RowCache`) | `home_rails/__init__.py` | `home_rails.row_ttl_seconds` 900 s; at most `rows_per_build` (10) stale rows rebuilt per `/events/rails` build, worn rows first; a row's tag change (settings, a new day) rebuilds it at once. 81 rows built together took 42 s (26.11.2026). Seeded from the snapshot's last `/events/rails` after a deploy. |
| SEO facets (which cities, genres, regions, countries have pages) | `seo.py _facets` | in-process dict with a lock per key, `api.cache_ttl_seconds` (60 s), the old answer served up to 10 min while one request recounts |
| Venue profiles (~19k) | `venue_profiles.cached_profiles` | 300 s per process; dropped when a profile is saved |
| Search name index (`NameIndex`) | `api.py _name_index` | 600 s, rebuilt in a background thread |
| Search suggestions (`SuggestIndex`) | `api.py suggest_index` | rebuilt when the cached `/categories?anywhere=true` body changes |
| "For you" per user | `alerts/routes.py` | `TTLCache` 10,000 users, 600 s; cleared for a user when their alerts change |
| Verified crawler IPs | `page_guard` | `TTLCache` 20,000, one day |
| Weather forecasts | `weather.py` | per 0.1° cell, at least `weather.min_ttl_seconds` 3600 s, failures 300 s; saved to `data/weather_cache.json` (through a temporary file of its own per process, one save at a time within it: web, worker and the run queue's threads save at once), reloaded after a restart while unexpired or its last slot has not ended |
| Artist links | `artist_links` | `artist_links.cache_seconds` 600 s |

The facet counts (`seo.py genre_counts`, `city_genre_counts`) are aggregated in the database with `GROUP BY`
over the primary (shown) copy (`is_primary`), and the genre parents are expanded once per distinct genre
combination, not per event. They used to stream every upcoming row to Python and count there (~160K rows a
call, the transaction held open for seconds); the counts now match the list the page shows, so a thin genre or
city page no longer rides on a hidden duplicate's copy.

### BuildGate: one gate for every cache, visitors first

Since 28.11.2026 (`331a211`) the JSON, HTML and `llms` caches share one `api.BuildGate`
(`app.state.build_gate`). Before, each cache had slots of its own, so a crawler wave ran a dozen builds beside
a visitor's search (6 s instead of under one).

Slots (`api.*`):

- `build_slots` 4: visitors. A visitor waits up to 8 s for one.
- `crawler_build_slots` 1: other bots. They wait up to `bot_wait_seconds` (2), at most `bots_waiting_max` (4) at once, in
  places of their own; the rest get the 503 at once. From 29.11.2026 (`1fe26f8`) to 16.12.2026 they never waited:
  each had held a thread for 8 s and got the 503 anyway. Builds are fast now (an event page ~45 ms), and nearly all
  the 503s left were Yandex's and Reflection's, answered within 15 ms.
  **AI crawlers** (`security.scraper_allowed_agents`) wait up to `ai_wait_seconds` (4) for a page, at most
  `ai_waiting_max` (4) at once (15.12.2026: GPTBot got the 503 for 83 of 572 requests).
  **They build no JSON answer** (`api.bot_api_builds: false`, 4.12.2026): the API (`/events`, `/categories`...)
  gives them a cached copy or the 503, never a build; they get the server's pages for content. Search engines
  still build JSON on their slot, but never wait for it (4.12.2026): a free slot with no visitor building, or the
  503 at once. Every /events answer of 8 s in production was OAI-SearchBot waiting the whole
  `cache_build_wait_seconds` and getting the 503 anyway, a thread held each time, in waves of 3-5.
  **Google alone waits** up to `api.google_json_wait_seconds` (5) for that slot (15.12.2026): it renders our pages,
  and 20 of its 96 `/events` and `/landing-info` calls got the 503, so the rendered page had an error for its list.
- `search_build_slots` 1: search engines (user agents in `api.search_agents`: `googlebot`,
  `google-inspectiontool`, `bingbot`). They
  wait up to 8 s for visitors' builds to end and for their own slot (server pages; the JSON API: no wait, Google 5 s). Applebot and OAI-SearchBot were added after
  233 of an hour's 503s were theirs (30.11.2026).
- `ai_search_build_slots` 1: the AI assistants' search indexes (`api.ai_search_agents`: `oai-searchbot`,
  `claude-searchbot`, `perplexitybot`, `meta-webindexer`, `amzn-searchbot`, `mistralai-index`, `applebot`), apart from Google's slot
  since 16.12.2026: OAI-SearchBot got a 503 for 57 of 370 requests, nearly all JSON. Their JSON waits up to
  `ai_wait_seconds` (4), a bounded number at a time. Applebot moved here from Google's slot (16.12.2026), where its JSON
  never waited: 104 of the 201 503s of 16:15-16:34 were its.
- `refresh_build_slots` 2: background refreshes. A refresh waits up to 10 s for visitors to be quiet, then
  builds anyway.

Who counts as a crawler (`CachedPages`, per request, in a `ContextVar` the route threads see): a user agent
matching `bot|crawl|spider|slurp|externalagent|indexer|lightpanda|headless`, except link previews (WhatsApp,
Telegram, Facebook, Twitter, Slack, Discord, LinkedIn, Skype), or a client inside `api.crawler_networks`
(Alibaba Cloud ranges that crawl as "Chrome", 28.11.2026; China Unicom Henan `222.141.0.0/16`, 4.12.2026). User agents in `api.visitor_agents`
(`chatgpt-user`, `claude-user`, `perplexity-user`: a person asking an assistant now) build on visitors' slots.
A rendered page that gets `CacheBusy` returns the plain app shell with status 503 and `Retry-After: 30`: a
visitor's browser renders it, a crawler retries.

### Several web processes (`api.web_processes`)

Since 4.12.2026 `serve` runs `api.web_processes` (2 in settings.yaml) web servers on one socket, uvicorn's
workers (`cli._serve_processes`, each built by `api.serve_app`), beside the scraping worker. One Python
process builds every page on one core (the GIL); at 89-94% CPU searches waited at "96%".

- Each process has its own caches and build gate (`BuildGate`: 4 visitor slots each), loads the cache
  snapshots and warms its own caches.
- The database pool is split between them (`pool_size` / `max_overflow` divided, rounded up: 8 + 13 each
  for 2), so the web processes together and the worker stay within PostgreSQL's 100 connections.
- The first process (a lock file, `web-first.lock` in `cache_snapshot_dir`) alone saves the snapshots and
  logs the status every few minutes. A process started after a crash takes the lock.
- uvicorn's parent restarts a web process that dies, and kills one that does not answer its ping for
  `api.web_healthcheck_seconds` (60; uvicorn's 5 s would kill a busy one). A stop signal stops the
  scraping worker at once, then the web processes (5 s each to close connections).
- Per process, not shared: rate limits (`security.py` counts in memory, so a client spread over both may
  make up to twice the limit).
- Memory: about 2.4 GB a web process (4.12.2026: web 2.4 GB, worker 5.4 GB, container peak 10 GB of 16).
- Test: `tests/test_web_processes.py` (two processes on one socket, the pool's share, the first process).

### After a deploy: snapshots, warm-up, delayed scans

Each deploy restarts the process, and an in-memory cache starts empty. With ~200k upcoming events and crawlers
on cold URLs, the site answered 503 for 10-15 minutes after each deploy (22-23.11.2026). What prevents it now:

1. **Snapshots** (`32e5cb8`, 24.11.2026): the JSON and HTML caches are written to `api.cache_snapshot_dir`
   (`data/page-cache/response_cache.gz`, `html_cache.gz`, on the volume) on shutdown and every
   `api.cache_snapshot_minutes` (15), up to `api.cache_snapshot_mb` (64 MB) per cache, most recently used first.
   At startup they load as stale entries (older than `max_stale`: dropped): the route serves them at once and
   rebuilds behind.
2. **Warm-up** (`api.py lifespan warm`): 1 s after startup, one at a time through an in-process client: `/`,
   `/artists`, `/venues`, `/stores`, `/tonight`, `/weekend`, `/map`, `/abroad`, `/blog`, `/posts`,
   `/posts?lang=en`, `/categories`, `/categories?anywhere=true`, `/categories?abroad=true&lists=false`,
   `/ticket-sites`, `/events/rails`, `/events/rails?compact=true`, `/sitemap.xml`, the first page of
   `/facets/venues` and `/facets/artists`, and `/events/map?sort=start_at&compact=true`.
3. **Kept warm**: every `api.warm_filters_minutes` (10): `/categories`, the map, both `/events/rails` forms, the
   abroad filter and the abroad filters of the `api.warm_countries` (10) busiest countries
   (`aee9b69`, 25.11.2026: a country's filter took 2-12 s cold).
4. **Landing pages kept ready** (`partylinks.warm_landing`, 15.12.2026): 2 minutes after startup and then every
   `api.warm_landing_minutes` (240), the `api.warm_landing_pages` (60) busiest city, genre, city + genre and weekend
   pages are read one at a time, 2 s apart. Cold, `/city/tel-aviv` and `/genre/g_tech` took 5.6-6 s.
5. **Scans start late**: `scheduler.startup_delay_seconds` (300 s) before the first startup run, then
   `startup_stagger_seconds` (20 s in settings.yaml) apart, so the first minutes go to building pages. The worker's
   whole-table passes wait the same 300 s (16.12.2026).
6. **What still holds a process** is named in the log (`partylinks.startup_watch`, `api.startup_watch_seconds` 300): for
   every 15 s in which the event loop was late by 1 s or 20 threads stood in our code, one line `startup watch: ...` with
   the lines they stood on. After the deploy of 16.12.2026, 14:46, the site answered almost nothing for 45 s and no log
   said why.

A deploy still costs warm-up time and cuts running scans: batch pushes into one deploy.

### The page lists every page asks for

Which cities, genres, regions and countries have a page (`seo.genre_counts`, `city_pages`, `abroad_cities`...) is kept in
the process for `api.cache_ttl_seconds` (`seo._facet`). When it expires one request counts again and the others get the last
answer (up to 10 minutes old). The database counts (`seo._tally`, GROUP BY): never read all events row by row for a count.
Until 16.12.2026 `genre_counts` was not kept (315 ms twice per event page) and six lists read ~356,000 rows each, every
minute, in each web process. The crawlers' build slots stayed taken and the rest got "busy" (1,204 answers of 503 in 105
minutes without a deploy). Measured in production on the same pages: an event page in both languages ~45 ms instead of
~640-1,980, all the lists from nothing 5.0 s instead of 10.5.

### HTTP cache headers

- `/assets/*` (Vite build): `public, max-age=31536000, immutable` (`security.py _cache_policy`).
- Public listings (paths starting with `/events`, `/categories`, `/changes`, `/site`, `/posts`,
  `/ticket-sites`), GET 200 only, when the route sets none: `public, max-age=30, stale-while-revalidate=60`
  (`security.public_cache_seconds`, `public_stale_seconds`). Admin answers: `no-store`.
- `/search/suggest`: `public, max-age=60`.
- `/images/{id}` and `/images/{id}/{640|960}.webp`: `public, max-age=31536000, immutable` with an ETag; 304 on
  `If-None-Match` without reading the blob. A WebP copy not made yet serves the original with `max-age=3600`, so
  the edge picks up the copy later; copies are never made on request. These routes use `ReleasedSessionDep`:
  the session closes when the route returns, not after the file is sent (a burst of image requests used to hold
  every pooled connection while waiting for threads, `7612ed9`).
- `/artist-photos/*.webp` and `/venue-logos/*.webp`: `public, max-age=86400` with an ETag.
- `/go/...`: `private, no-store`. Old event addresses' 301: `public, max-age=86400`.
- Image requests that miss Cloudflare are rate limited per IP: `security.images_rate_limit_per_minute` 300,
  per hour 3000. Every picture is stored locally; the browser never gets an external image URL
  ([artwork](artwork.md)).

## Database

### Pools (`db.py Database.__init__`, `database:` in settings.yaml)

The same settings in each process, so web and worker each have their own pool:

| Setting | Value |
|---|---|
| `pool_size` | 15 |
| `max_overflow` | 25 (so up to 40 per process, 80 for both; the settings.yaml comment puts Railway Postgres' `max_connections` at 100) |
| `pool_timeout` | 30 s to wait for a free connection |
| `pool_recycle` | 1800 s |
| `pool_pre_ping` | on: a dropped connection is replaced, not used |
| `pool_use_lifo` | on: the warmest connections are reused |
| `connect_timeout` | 10 s |
| TCP keepalives | idle 30 s, interval 10 s, 3 probes |
| `application_name` | `partylinks` (seen in `pg_stat_activity`) |

Server settings sent on every connection (`_postgres_connect_args`): `statement_timeout` 120,000 ms (2 min),
`idle_in_transaction_session_timeout` 300,000 ms (5 min), `lock_timeout` 60,000 ms,
`max_parallel_workers_per_gather` 0 (parallel plans filled Railway Postgres' `/dev/shm`).

### Retries

`with_db_retry` retries a transaction up to `database.retries` (4) times, sleeping 2, 4, 8 s, on: a pool timeout,
an invalidated connection, deadlock, serialization failure, lock timeout, server shutdown or lost connection
(SQLSTATEs in `RETRYABLE_SQLSTATES`). **A statement timeout (57014) is never retried**: it would run the same
slow statement again.

### Transactions

- `Database.session()` is one transaction per `with` block. `write=False` is used for page reads; they read
  beside writers and never queue. `serialize_writes` is off: writers run concurrently on row locks.
- A page request gets one read session (`get_session`). A cache build opens its own session
  (`_cached`), because it may run later on a refresh thread.
- Scrapers save in batches of `SAVE_BATCH_SIZE` (200) events, one transaction per batch, together with the
  artist names. If PostgreSQL rejects a batch (`DataError`, `IntegrityError`), it is saved one event per
  transaction and the bad events go to the run's failures.
- Whole-table passes read first and write only the changed rows, by id, in a short write transaction
  (`recompute_areas`, the regroup, geocoding). A row saved between the read and the write keeps its values until
  the next pass.

### Whole-table reads and the 2-minute cut-off

A read of ~300k rows beside 8 running sources is slow on one core, and the 2-minute `statement_timeout`
cancelled it again and again. The rule: **a whole-table read goes through `Database.long_read()`**, a read
session with `statement_timeout` and `idle_in_transaction_session_timeout` at `long_read_timeout_ms` (600,000,
10 min). It holds no row locks. Details and users: [database](database.md#whole-table-reads).

| Date | Commit | Read moved to a long read |
|---|---|---|
| 29.11.2026 | `788c43e`, `fdf238d` | Geocoding's whole-table reads; `drop_bad_points` and the abroad repoint (jerusalemmuni's geocode step beside 8 runs). The areas pass (`recompute_areas`) too, after dice. |
| 30.11.2026 | `9e9e224` | IndexNow's sitemap read (the hourly submit was cancelled) |
| 30.11.2026 | `26457fc` | `/categories` facet read (its background refresh was cancelled) |
| 1.12.2026 | `707d4fc` | The artwork sweep and the variant check (~330k image rows) |

The regroup's planning reads use `database.regroup_idle_timeout_ms` (1,800,000, 30 min) for the idle limit, since
they compute in Python between reads (`service.py _planning`).

### Locks

- Row locks: PostgreSQL's, with `lock_timeout` 60 s.
- Advisory locks: schema changes (`SCHEMA_LOCK_KEY`, one process at a time) and the search index build
  (`search_index.LOCK_KEY`).
- In-process locks in `ScrapeService`: one per source (a source never runs twice), `_dedup_lock` (one regroup),
  `_geo_lock` (one geocoding pass), `_retention_lock`. Regroup and geocode requests from sources finishing
  together are coalesced (`Coalesced`): one pass runs, the requests meanwhile share one re-run
  (74 sources x 3 passes once starved the writers, Oct 2026).

## Worker concurrency

- **Run slots and levels**: at most `scheduler.max_parallel_runs` sources at once (6 by default, 8 in
  production), with priority levels, a cap of 3 for `low`, and a cap of 2 on the heavy sources (large
  aggregators / slow scans) across all levels so the quick long tail is not starved. See
  [scheduler](scheduler.md); not repeated here.
- **An interrupted run's counts**: each saved batch writes the run's running found / saved totals onto its
  `scrape_runs` row, so a run a deploy's SIGKILL cuts shows what it had saved, not 0 (its batches were in the
  database all along; the final row update is skipped when the process is killed). See [scheduler](scheduler.md).
- **Inside a run**: each run has its own thread (`partylinks-src-*`) and its own event loop (`asyncio.run`) and
  HTTP client. Requests in flight per source: `http.concurrency` (8), `request_delay_seconds` 0.5 apart; a
  source may set its own under its `http:` block.
- **Pace** (`pace.py`, per source, per run): a 429 or 503 halves the requests in flight and doubles the pause
  (at most `pace.max_delay_seconds` 10, first pause at least 0.25 s); every `up_after` (50) answers in a row
  without one bring the pause back down and then one more request at once, up to `max_concurrency` (0: the
  source's concurrency). A direct source still throttled at the slowest pace moves to the source proxy for the
  rest of the run (`proxy_when_slowest`). The next run starts from the configured values.
- **Artwork**: a source's pending images download with `http.concurrency` in parallel, persisted in chunks.
  WebP copies are made by at most `media.variant_threads` (2) at once across the process (a big PNG takes
  ~200 MB to resize); pictures over `media.max_pixels` (50 M) are not resized. Artist photos: at most
  `media.artist_photos_per_run` (400) after each run.
- **Geocoding**: one pass at a time; Nominatim at most one request per `geocoding.min_interval_seconds` (1.1 s),
  at most `max_lookups_per_run` (120) lookups a pass, 20 s timeout, one retry after 5 s on a 5xx or timeout.
- **Memory**: there is no memory guard in the code. Memory is what bounds the run slots: each running source
  holds its pages, images and client in memory. Scripts run by hand in the container (below) must bring their
  own guard.

## Incidents and the rules they left

| Date | What happened | Rule / fix |
|---|---|---|
| 12.11.2026 (twice) | Crawlers opening cold pages held every build slot; waiting requests held threads until the server was full; the whole site answered 503. | A request waits at most `cache_build_wait_seconds` (8 s) for a build slot, then a 503 or an older copy. |
| 7.12.2026, ~11:30 | A visitor's search ("Electro-Disco party") showed "couldn't load": 4 slow searches held the visitors' slots for over 8 s and the person got the 503 meant for crawlers. | A person waits up to `cache_visitor_wait_seconds` (60 s) for a slot and gets the answer; crawlers keep their quick 503. |
| 22-24.11.2026 | Every deploy: empty cache plus restarted scans, 10-15+ min of 503; ~9 pushes in one evening cut 172 runs. | Snapshots and warm-up (above). Batch commits into one push; never several deploys in a row. |
| 24.11.2026, ~01:00 | `POST /sources/{name}/run` was called in a loop for every source. That route runs the scan **in the web process** (`service.start_source` there, on the web's pool of 40), not in the worker. The pool ran out (QueuePool timeout), the site answered 500/503 until a restart. | Trigger at most 1-2 sources through the API, when the site is calm. Scheduled runs go through the worker. |
| 24.11.2026 | Views written on the request's thread with a second connection deadlocked the pool. | Views on their own 2 threads (`ce7d696`). |
| 26.11.2026 | About 15 Playwright loads of spotx.fun in a few minutes (hundreds of requests each) hit the rate limit; the strikes banned the owner's shared IP for 60 min. | `security.bans: false` (rate limits still answer 429). Load production at most once or twice per check; test UI locally on mocked data. |
| 28.11.2026 | Crawler waves ran ~24 builds beside visitors; a search took 6 s. | One `BuildGate` for every cache, visitors first (`331a211`). |
| 29.11.2026 | Bots held a thread 8 s each for a 503. | Other bots get the 503 at once; Google and Bing wait on their own slot (`1fe26f8`). |
| 4.12.2026 | Searches stuck at "96%": the web process at 89-94% CPU on 5 build threads, a search from inside the container 503 after 11 s; bots (OpenAI, Meta, Baidu, a Chinese range as "Chrome") calling the JSON API. | Bots other than search engines get JSON from the cache only; a second web process (below). |
| 29.11.2026 | Three extra scan processes started by hand over `railway ssh` beside the worker's 8 slots pushed the container's memory to ~11.65 GB; Railway restarted it, every run was cut, the site answered 503. | At most one extra process, checked memory first, with a memory guard that stops it under the limit. A guard stops a run only at its next event, so a scraper reading pages with no events ignores it. Killing a production process needs the owner's yes. |
| 29.11-1.12.2026 | Whole-table reads cancelled by the 2-minute statement timeout beside running sources. | `Database.long_read()` for every whole-table read (table above). |
| 1.12.2026 | Six slow scans held 6 of 8 slots; 169 scans waited up to 8.5 h. | Slow scans are `low`, at most 3 at once ([scheduler](scheduler.md)). |

## Measuring

- Slowness: compare in-container timings with `pg_stat_statements` (created at startup, `database.extensions`)
  before blaming the database; usually the cause is the GIL.
- The gate's 503s log at DEBUG: `busy: <path> waited 8s for a build slot`.
- Cache snapshot loads and saves log at DEBUG (`cache snapshot: load N response_cache entries in Xs`).
- Don't probe cold endpoints in a loop on production; read the Railway logs.
