# Architecture

SPOTX runs as two Python processes on one PostgreSQL database (production; see "Processes" below) and does four things:

1. **Collects:** a scheduler runs each source on its own cron.
2. **Stores:** events go into PostgreSQL.
3. **Serves:** the REST API, the React website and server-rendered pages for crawlers.
4. **Tells:** optional Google accounts save events and alerts; the worker matches new events against the
   alerts and sends email (see "Accounts, saved events, alerts and email" below).

## Processes (`worker/`)

Python runs one thread at a time per process, so scraping and serving pages in one process made
visitors wait behind the scrapers (a 0.6 s page took 40 s while the whole-table passes ran, and a
crawler's burst filled the server's queue). Production therefore runs:

- **the web process** (`partylinks serve`): pages, the API and the admin. It starts the worker, restarts
  it with backoff if it ever exits, and stops it on shutdown (`worker/supervisor.py`).
- **the worker** (`partylinks worker`, `worker/runner.py`): the scheduler, every source, retention, the
  account jobs (`alerts:match` every 15 minutes with the instant emails after it, `mail:welcome` every 5
  minutes, `mail:digest` on Thursday 10:00), the drawn cards (`artwork:draw`, every 15 minutes), place info
  (`place-info`), artist links (`artist-links`, every 30 minutes), the bot's jobs, IndexNow, and the
  startup passes (artwork to files, genres, WebP copies, geocoding).

Each has its own CPU and connection pool. They talk through two tables: `worker_state` (heartbeat,
jobs, retention, write counter; read by `/health`, the admin and the page cache, which goes stale when
the worker commits data) and `worker_commands` (pause / resume, run now, apply config, from the admin).
`/health` is `degraded` when the worker's heartbeat is older than `scheduler.worker_stale_seconds`.
`scheduler.separate_process: false`, tests and localhost (scheduler off) keep everything in one process.

## One source run

`service.py` runs every source end to end, in this order:

```
scrape -> enrich -> save -> artwork -> regroup duplicates -> record the run
```

- **Isolation.** Each source run has its own worker thread, asyncio loop, HTTP client and lock. A
  slow, failing or blocked site never delays or breaks another source.
- **Stopped only when stuck.** A run has no length limit. It goes on while it makes progress: a new
  event, any answer from the site, an image chunk stored, a post-processing step running (a step in
  a thread counts as alive while its thread works; a hung query is cut by the database's own
  `statement_timeout` / `lock_timeout`). No progress for `scheduler.stall_timeout_seconds` (900 s)
  means stuck: the run stops, keeps what it saved, and is recorded as failed. The 3 h cap stopped
  makore and shotgun mid-run while they still found events (2026-11-10), so
  `scheduler.run_timeout_seconds` is 0 (off); above 0 it is an optional emergency cap for every source.
- **Parallel inside a source.** Listing pages, event details and artwork downloads run
  concurrently, up to `http.concurrency`.
- **Bad data stays small.** One event that fails to parse or enrich is recorded and skipped; the
  rest of the batch is saved. Collected events are flushed even on timeout or block.
- **Every run is recorded** in `scrape_runs`: counts, status (`success`, `partial`, `failed`,
  `blocked`) and per-event failures.
- **At most `scheduler.max_parallel_runs` (6) sources at once.** The rest wait in a queue.
- **Bad runs are retried** (`runs/health.py`): a run that failed, was blocked, found no events or far fewer
  than usual is run again after 15 minutes, 1 hour and 3 hours; still bad, the source is paused (kept in the
  `flags` table as `paused:<source>`) and the admins are emailed. Its cron still tries it (a "probe" run, no
  strike, no email); a healthy run unpauses it (see
  [admin](admin.md), "Run manager").

## Enrichment (`enrichment.py`)

It runs after scraping and never affects how a site is fetched. It adds:

- canonical genres and event types (party, concert, theatre, cinema, tech...)
- the lineup (DJs and performers), using the artist dictionary in `artistdb.py` (tables `artists`,
  `artist_profiles` in the main database)
- local date, weekday, time slot and weekend flag (Asia/Jerusalem; an event abroad in its venue's own
  time zone, `time_zone`). A source that gives a date without a time sets `time_known = false`: the day
  is kept, there is no time slot, and the site, the calendar entry (all day) and the JSON-LD show the
  date only, never a made-up 00:00
- descriptions cleaned on the way in (`parsing.tidy_text`, on `ScrapedEvent` and again on output):
  ftfy repairs broken encodings, entities and line breaks; then stray markup, every kind of space,
  trimmed lines, one blank line at most, a line repeated right after itself once
- entry type: `free`, `paid` or `free_and_paid`
- city, target-city match and area
- Hebrew venue names (`hebrew_places.py`, `enrichment.hebrew_places`): a venue name or address some sites
  send in Arabic script ("فندق رمادا") becomes its Hebrew name before the slug, area, map and dedup read it;
  Arabic beside the site's own Hebrew or Latin text is dropped; a wholly Arabic name not in `names` is not
  shown (kept in `extra["arabic_venue"]` / `extra["arabic_address"]` to add later). Titles and descriptions
  are never translated

Titles in `enrichment.skip_titles` are dropped (not public events, from any source), and the genres in
`enrichment.title_genres` are read from the title only, never the description (a YMCA concert whose ticket
"also lets you into the Christmas market" is not a market).

## Places (`geo.py`, `venues.py`)

- **Coordinates for the map.** These come from, in order: a manual pin in `geocoding.venues`,
  another event at the same venue or address, then OpenStreetMap Nominatim (cached in
  `geo_cache`). Only street-level answers inside the right city are trusted.
- **Events abroad** are not on the map, but get their city's centre for the weather: the GeoNames city
  of that name in that country when it has 50,000+ people (`places.city_point`, no network), else
  Nominatim. A centre found wrong later (Nominatim's village of the same name) is corrected on the
  next geocoding pass; a venue's own point from the seller is never touched.
- **Venue names.** Spellings of the same place are merged by location (same spot or same street
  and number), not by alias lists.

## Home page rows, holidays and mourning days

- **Rows** (`home_rails/`, `smartrails/`, `api.py` `/events/rails`): every row of `home_rails.rows` (106 now)
  plus the smart rows (`smart_rails`, after the `tonight` row) and the coming holiday's row, in one cached
  response. Each row is cached on its own (`home_rails.RowCache`, `row_ttl_seconds`; the `rows_per_build`
  stalest rows rebuilt per pass). The site asks for `?compact=true` (each event once, rows as ids), and the
  home page's server-rendered `<head>` preloads that URL (`seo.HOME_RAILS_URL`), so the rows download with the
  page. Admin pins (`home_pins/`) lead their rows. A row's `art` names its banner
  (`web/public/holidays/<art>.webp`); the response's `art` map carries them.
- **Holidays** (`holiday_pages/`, dates in `search._holiday`): Jewish and Israeli holidays from the Hebrew
  calendar; Halloween, Silvester and Valentine's on fixed dates (`search.YEARLY_DATES`); the Christian and
  Muslim days and the Mimouna from `src/partylinks/holiday_dates.json`, written by
  `scripts/fetch_holiday_dates.py` (Google's "Holidays in Israel" calendar, our Hebrew-calendar dates checked
  against Hebcal; run once a year). Their names (`holiday_pages.names`) are words the search and the bot read
  as dates ("מסיבות חנוכה"). A holiday with at least `min_events` events gets `/holiday/<key>` and a line on
  `/holidays`; its home row shows from `rail_days` before it. Season holidays (`holiday_pages.seasons`:
  Christmas 1.12-20.1, Ramadan, the Eids) list only their own genre's events. The genre group `g_holidays`
  gathers the holiday genres. The pictures (`web/public/holidays/<key>.webp` row banners, `<key>-og.webp` page
  previews) are drawn by `scripts/holiday_art.py` (original vector art: `python scripts/holiday_art.py web`).
- **Mourning days** (`mourning/`, settings `mourning`): Yom HaShoah, Memorial Day, Tisha B'Av and Yom Kippur,
  each by its own Hebrew-calendar rule. From the eve at `eve_hour` to the day's `end_hour` (applied
  `ahead_hours` before), the home rows, the week's top, the bot's highlights and the paid picks promote no
  party (`mourning.genres`) starting in those hours. Listings and search stay complete; these are no holiday
  page, row or search word.

## Duplicates (`dedup.py`)

The same event is often listed several times: on several platforms, or once per promoter or
entry time. Every listing is kept, because each is a real purchase link with its own prices.
Matching listings share a `group_id`, and one of them is primary:

- `/events` shows one event per group.
- `/events/{id}` lists the others as `alternatives`.

## Deals over time

Each scan replaces an event's ticket tiers and compares them with the previous state. Every
change is stored in `deal_changes`: `new`, `price_down`, `price_up`, `free_entry_started`,
`free_entry_ended`, `sold_out`, `back_on_sale`, `tiers_changed`, `delisted`, `relisted`.

- **Unlisted events are hidden.** An event a complete run no longer returns is marked unlisted
  and hidden.
- **Time still counts between scans.** "Free until 23:30" stops being free at 23:31.

## Retention (`retention.py`)

Only current events are kept. An hourly job purges events that are over, with their tickets,
artwork and change history. An event of today whose end has passed is over too (a 08:00-10:00 show
is not listed in the evening). A party that started last night and is still running stays until it
ends (`in_progress_max_hours`). An event with no end time is over `assumed_duration_hours` (3) after it
starts, by then nobody is still arriving; an all-day listing (no hour given, or a 00:00 start) stays until
midnight. The same rule decides import, display and purge. Run history older than `keep_runs_days` is deleted too; PostgreSQL's
autovacuum reuses the freed space.

## Artwork (`media.py`)

Image URLs are always stored. The images themselves are downloaded into the database (default) or
onto disk, and served at `/images/{id}`.

With disk storage (production), artwork is kept as WebP only: each file becomes two resized
copies, `<file>.640.webp` for cards and `<file>.960.webp` for the event page (quality
`webp_quality`, no upscaling, EXIF rotation applied, transparency kept), and the original is
deleted. Animations become animated WebP; HEIC (iPhone) and MPO photos are converted too. Only pictures over
50M pixels (after JPEG draft decoding) and unreadable files keep their original. Stored rows whose files are
gone are downloaded again at startup.
Every source stores artwork through `MediaStore._store`, which writes the download, converts it
and deletes it (`webp_only`), on a worker thread after the run's scrape, so every scraper's images
are WebP right at import. Copies are named after the file (`local_path` keeps the original name),
so a flyer shared by several listings shares its copies, and `delete_files` removes them.

Originals stored before WebP-only storage are converted by `build_missing_variants`. It starts in
the background after the startup maintenance (it never delays the scrapers), runs
`variant_threads` threads, makes any missing copies and deletes each original (so a restart
resumes), and logs progress every 500 files. Copies made 1280 wide before 2026-11-23 are shrunk to 960 by
`shrink_legacy_copies`, and stand in for the 960 copy until then (`media.LEGACY_WIDTHS`).

The site requests `/images/{id}/640.webp` or `/images/{id}/960.webp` (`sized()` in `web/src/ui.tsx`;
`1280.webp`, from old pages and emails, serves the 960). That route never converts on request. A copy is
served with a one-year `immutable` cache, because an id's picture never changes: a new URL is a new row.
Until the copy exists, the route serves the original with a one-hour cache. `/images/{id}` (used by
`og:image`, JSON-LD and `cover_url`) serves the original while it exists and the 960 copy (`image/webp`)
once it is converted, also with a one-year `immutable` cache.

Every way artwork rows go away removes the files too, both copies and any original left, unless another row
still uses the same file: retention (`retention.py`, scheduled and `POST /maintenance/retention`)
and an image URL a source replaced (`upsert_events` returns the stale files, and `service._save_batch`
deletes them). After each retention pass, `sweep_orphans` deletes any file under the media
directory that no row claims, such as leftovers of crashes or earlier bugs. It keeps files changed
in the last hour, because a download writes its file before its row is saved. It deletes nothing
when the image table holds no stored file. It also runs on demand through
`POST /admin/api/maintenance/orphans`.

## Events abroad

Sources that sell shows abroad set `abroad_only`. Their events carry an ISO country code, which
keeps them out of the Israeli feed and puts them in the `/abroad` section.

`scrapers/abroad.py` handles the location data for these sources:

- **Country names to ISO codes**, in Hebrew or English: `countries.py` (pycountry, one index per process).
- **Local time zones**: the GeoNames city (Hebrew names too), then an airport's city, then the country's
  main zone (`airportsdata`).
- **City names** without the seller's extras ("ברלין, גרמניה" is stored as "ברלין", `places.city_name`).
  The city list shows a city once in either language, and the city filter and the search match both
  names ("פריז" also finds "Paris").
- **Weather** for every event abroad with a city, at its venue's time; a date-only event takes that day's
  noon forecast.

## Sponsored placements (`ads/`)

All advertising code lives in `src/partylinks/ads/` and `web/src/ads/`. The rest of the app touches
it through two hooks: `api.py` includes its routers, and the `/events` list calls
`ads.service.promoted_for`. The admin picks paid events (`sponsored` table, by event id: scrapes
rewrite event rows, so a flag there would be lost). Each pick has a `placement`: `rails` (the side rails on every page,
`/events/sponsored`), `results` (first in the event results it matches) or `both`. Picks made
before results existed are `rails`.

For results, `GET /events?sponsored=true` evaluates the list's own filter clauses on the picks'
duplicate groups only (primary card, upcoming, campaign not over): three small queries per list
build, nothing per row. The clauses are a selected column there, not the `WHERE`, so they are judged
on the groups' few rows only, never through a filter column's index over the whole table. The matches
lead page 1 and are excluded from
the rest of the list. The answer sits in the response cache like any list; an admin save or switch
is a write, which makes every cached entry stale, so the change shows within the browser's 30 s.
Views and clicks go to `sponsored_stats`, with the part from results counted separately.

## Plans: "who's coming with me?" (`plans/`)

WhatsApp gives a web page no way to open a group or a poll, so the poll is ours. The 👥 button on an
event card or page creates a plan (`/plan/<id>`, a random 8-character id); the creator sends it with a
ready WhatsApp message (the link preview is server-rendered, never indexed). Friends answer with a name
only, no sign-up: in / maybe / not this time, which of the plan's events (up to four of the same day,
"which party?"), and a car with free seats or the need of a ride. A plan whose event has free entry with
a known end shows when it closes, with a ready reminder for the group and a calendar alarm.

Each browser keeps a random voter key (localStorage) to change its own answer; keys are never sent back.
Up to 60 answers per plan. A plan is deleted with its own event (`db.delete_events` calls
`plans.routes.delete_plans`); a compared event that is over just leaves the options. All code lives in
`src/partylinks/plans/` and `web/src/plans/`; the rest of the app has one-line hooks only.

## Accounts, saved events, alerts and email (`accounts/`, `saved/`, `alerts/`, `mail/`)

Browsing never needs an account. Signing in with Google (Authlib, a server redirect, no Google script on
our pages) adds saved events, alerts ("save search"), the header bell, a "For you" row and email. Each part
is its own package, with `web/src/accounts/`, `web/src/saved/` and `web/src/alerts/` on the site; the rest
of the app has hook lines only: `api.py` installs the routers and serves `accounts` in `/site`,
`admin.require_admin` accepts an admin's Google session, `scheduler.py` adds the account jobs, `db.delete_events`
removes saved events and alert matches with their event, `logs.py` adds the `Redact` filter (no email
address or sign-in / unsubscribe token in any log line, tracebacks too), and `seo.py` serves `/account`,
`/saved`, `/alerts` as `noindex` pages.

- **Saving** an event (the ♡ save heart on every card, the home page's rows, the event page and map pins)
  and **saving an alert** need an account; a signed-out visitor gets a sign-in popup, and the event or alert
  is saved on the way back from Google.
- **The matcher** (`alerts/matcher.py`) takes the new duplicate groups (first seen since the last pass, at
  least 30 minutes old) and matches them through `api.build_event_filters`, the function `/events` uses, so
  an alert finds what the same filters show on the site.
- **Email** goes through Resend from the worker: welcome, instant (at most hourly per user) and the weekly
  digest (only for users who ticked it). The web process sends only the admin's test. Emails with events
  carry them as schema.org Event JSON-LD and one `.ics` attachment (`mail/events.py`).
- **Popularity** (`popularity/`, `web/src/popularity/`): every event shows how many liked it (saved hearts),
  viewed it (one per visitor per day, recorded inside `GET /events/{id}`, crawlers left out, a salted hash of
  IP + user agent, nothing else kept) and are watching now (distinct visitors in the last
  `popularity.watching_minutes`). No extra request per page; table `event_views`, pruned after
  `popularity.keep_days`.

Details, tables and endpoints: [accounts](accounts.md); the design record: [accounts-alerts-design.md](accounts-alerts-design.md).

## The Telegram bot (`bot/`)

A chat bot that finds events from what people write ("טכנו בתל אביב בסופ״ש", "jazz tonight") and sends
event cards with ticket links (through `/go/`, `at=tg`). `bot/core/` is the conversation and knows no chat
app; `bot/telegram/` is the adapter. Search is `api.build_event_filters` with the site's `smart_filters`, so
the bot finds what the site finds. Telegram posts updates to `POST /bot/telegram` in the web process (a
webhook, checked by its secret, outside the per-IP rate limit); the worker matches new events against the
chats' alerts (`alerts.matcher`'s new events and filter sets) and sends them, with reminders, price and
ticket watches, the opt-in weekly digest and a daily broadcast-channel post. Its usage is counted in
`bot_usage` for the admin's bot tab (`GET /admin/api/bot`). Hook lines only: `api.py`
installs the route, `config.py` adds `bot:`, `db.py` imports the tables, `scheduler.py` adds the job,
`security.py` exempts the webhook, `utm.py` knows `tg`. Details: [bot](bot.md).

## Code layout

```
config/settings.yaml          all settings (no hard-coded URLs or limits in code)
content/blog/                 blog posts (HTML with a YAML header)
src/partylinks/
  config.py                   settings models, YAML + PARTYLINKS_* env overrides
  models.py                   ScrapedEvent / TicketTier: what every scraper produces
  scrapers/base.py            per-source transport: retries, proxy, parallel pagination
  scrapers/<source>.py        one module per site
  scrapers/abroad.py          time zones for sources abroad (country codes: countries.py)
  countries.py                every country (pycountry), one index built once per process: codes,
                              English and Hebrew names; the only module importing pycountry
  geonames.py                 GeoNames cities (geonamescache) read once and cached small in data/
                              (geonames-<version>.json); the only module importing geonamescache
  places.py                   Israeli localities and cities abroad, from geonames.py
  parsing.py                  generic parsing helpers
  enrichment.py               genres, lineup, time categories, free/paid, city
  hebrew_places.py            Arabic-script venue names and addresses shown in Hebrew (enrichment.hebrew_places)
  search.py                   text search, date words, holiday dates (_holiday)
  holiday_dates.json          Christian / Muslim / Mimouna dates, written by scripts/fetch_holiday_dates.py
  artistdb.py                 artist dictionary (tables artists, artist_profiles)
  localpg.py                  the embedded PostgreSQL of localhost and tests (pgserver)
  artists.py                  ArtistProfile, what a ticket site tells about an artist
  geo.py, venues.py           coordinates and venue names
  dedup.py                    duplicate grouping
  media.py                    artwork download and storage
  retention.py                purge finished events
  db.py                       schema, lightweight auto-migration, bulk writes
  service.py                  threaded runner (at most scheduler.max_parallel_runs at once)
  runs/health.py              run manager: bad runs retried, a broken source paused, admins emailed
  scheduler.py                one cron job per source + retention + the account jobs
  api.py                      FastAPI app, public API, /go/ redirect
  admin.py                    admin API (/admin/api)
  security.py                 headers, host check, bot blocking, rate limits, bans
  seo.py                      server-rendered pages, sitemap, robots.txt, llms.txt
  blog.py                     blog / magazine
  utm.py, clicks.py           ticket-link UTM tags and click counting
  plans/                      "who's coming with me?" plans: models.py (plans, plan_votes,
                              plan_events), routes.py (API, link preview, clean-up with the event)
  ads/                        advertising, apart from the rest: models.py (sponsored,
                              sponsored_stats tables), routes.py (rails, hits, admin picks),
                              service.py (sponsored first in matching results)
  accounts/                   optional Google accounts: config.py, models.py (users, user_sessions),
                              google.py (Authlib sign-in), sessions.py (spotx_session cookie), routes.py
                              (/api/me), guard.py (rate limits, same-origin writes), admin_routes.py
                              (users tab), redact.py (log scrubbing)
  saved/                      saved events: models.py (saved_events), routes.py (/api/me/saved, /events/cards)
  popularity/                 likes / views / watching now: config.py, models.py (event_views, counts, prune)
  alerts/                     alerts: criteria.py, models.py (event_alerts, alert_hits, alert_state),
                              matcher.py, routes.py (/api/me/alerts, bell, for-you), jobs.py (worker jobs)
  mail/                       email through Resend: config.py, models.py (email_runs, mail_switches),
                              send.py, render.py + templates/ (Jinja2), jobs.py (welcome, instant, digest),
                              events.py (event JSON-LD + .ics attachment),
                              tokens.py + routes.py (unsubscribe), admin_routes.py (email tab)
  home_rails/, smartrails/    the home page's rows (settings home_rails, smart_rails); home_pins/: admin pins
  holiday_pages/              /holiday/<key>, /holidays, /holidays/list (core.py, pages.py, routes.py)
  mourning/                   days of mourning: dates (core.py), the clause that keeps parties out of promotion
  artwork/                    drawn cards for events with no picture (see artwork.md)
  community/, contact/, promote/   posted events (/submit), the /contact form, promotion requests
  config_store/               the admin's settings overrides (config_overrides)
  admin_insights/             the admin's features and quality tabs
  bot/                        the Telegram bot (see bot.md)
  evening/, lines/, similar/, weekly_top/, placecards/, placeinfo/, artist_links/
                              page features (settings: configuration.md)
  logs.py                     one logging setup for every process
  cli.py                      command line
web/                          React + TypeScript website (Vite)
web/src/plans/                the plan page, the 👥 button, which-party, rides, free-entry reminder
web/src/ads/                  the paid side rails, the results' Sponsored label, their CSS and the admin's sponsored tab
web/src/accounts/             header account corner and menu, sign-in popup (SignInSheet), welcome sheet,
                              /account, the admin's users and email tabs
web/src/saved/                the save heart (SaveButton), the header's "Saved" button with the count, /saved
web/src/alerts/               "Save as alert", the header's alert-news bell, /alerts, the "For you" row
web/src/holidays/             the /holidays page (HolidaysPage.tsx); /holiday/<key> is a landing page (main.tsx)
web/public/holidays/          drawn holiday pictures (<key>.webp, <key>-og.webp), made by scripts/holiday_art.py
scripts/time_matcher.py       times a matcher pass at production size on a throwaway local database
scripts/fetch_holiday_dates.py   writes src/partylinks/holiday_dates.json (run once a year)
scripts/run_sources.py        start sources, list runs and bans, through the live admin API
tests/                        pytest, with real-page fixtures under tests/fixtures/
```

Heavy libraries load once per process, each behind one module: pycountry (`countries.py`),
geonamescache (`geonames.py`, plus a small disk cache, so later starts skip the 96 MB of city files),
airportsdata (`scrapers/abroad.py`, `airports()`).

## Database

PostgreSQL: production on Railway (`PARTYLINKS_DATABASE__URL`), localhost and tests on an embedded
server that starts itself (`localpg.py`). Writes are batched: one multi-row upsert per batch of events,
and bulk insert or delete for tickets and images.

- **Connections:** psycopg 3 and a pool (`database.pool_size` + `max_overflow`, `pool_timeout`, pre-ping,
  recycle), TCP keepalives, and server-side `statement_timeout`, `lock_timeout` and
  `idle_in_transaction_session_timeout`, so nothing stuck holds locks for long.
- **Concurrency:** readers never wait for writers, and writers run concurrently on row locks; rows are
  always written in key order, so they never deadlock. `database.serialize_writes: true` queues this
  process's writers one at a time instead.
- **Transient errors are retried** (`db.with_db_retry`, `database.retries`): deadlock, serialization
  failure, lock timeout, a server restarting, a dropped connection, a full pool.
- **Startup:** `create_schema` first waits for the database to answer (`database.startup_wait_s`, with
  backoff), so a deploy that starts while PostgreSQL restarts waits instead of crashing. `/health`
  queries the database; Railway only switches to a deploy whose `/health` answers.
- **Data:** JSON columns are JSONB; scraped text is stripped of NUL characters (`models.without_nul`);
  missing dates and prices sort as the smallest value; the short-word search rule is `db.whole_word`
  (a regex); duplicate grouping sorts in Python, never by the database's collation.
- **Keys:** every table has a primary key; foreign keys with `ON DELETE CASCADE` from tickets, images
  and deal changes to events, from plan answers and options to plans, and from sessions, saved events,
  alerts and their matches to users (deleting a user removes everything that is theirs). Clicks, sponsored picks,
  plans, saved events and alert matches point at events without a foreign key on purpose: they outlive
  retention or go with it in code.

`Database.create_schema()` creates missing tables, adds new columns (with their default, `NOT NULL`
where the model says so) and builds missing indexes, at every start, under an advisory lock (one
process at a time); an index that cannot be built is logged and the site still starts. A rename or
type change needs a real migration.
