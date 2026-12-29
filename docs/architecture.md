# Architecture

SPOTX runs as two Python processes on one PostgreSQL database (production; see "Processes" below) and does four things:

1. **Collects:** a scheduler runs each source on its own cron.
2. **Stores:** events go into PostgreSQL.
3. **Serves:** the REST API, the React website and server-rendered pages for crawlers.
4. **Tells:** optional accounts (Google, Facebook, passkeys) save events and alerts; the worker matches new events against the
   alerts and sends email (see "Accounts, saved events, alerts and email" below).

## Processes (`worker/`)

Python runs one thread at a time per process, so scraping and serving pages in one process made
visitors wait behind the scrapers (a 0.6 s page took 40 s while the whole-table passes ran, and a
crawler's burst filled the server's queue). Production therefore runs:

- **the web process** (`partylinks serve`): pages, the API and the admin. It starts the worker, restarts
  it with backoff if it ever exits, and stops it on shutdown (`worker/supervisor.py`).
- **the worker** (`partylinks worker`, `worker/runner.py`): the scheduler, every source, retention, the
  account jobs (`alerts:match` every 15 minutes, `mail:welcome` every 5 minutes, `mail:digest` on Thursday
  10:00), the drawn cards (`artwork:draw`), place info (`place-info`), artist links (`artist-links`, every 30
  minutes), films (`films`, every 30 minutes), the bot's jobs, IndexNow, the short venue / artist codes (at start
  and every ~15 minutes), artist photos (after each source's run) and the startup passes (artwork to files,
  genres, WebP copies, geocoding).

Each has its own connection pool; both share the container's CPU. They talk through two tables: `worker_state` (heartbeat,
jobs, retention, write counter; read by `/health`, the admin and the page cache, which goes stale when
the worker commits data) and `worker_commands` (pause / resume, run now, apply config, from the admin).
`/health` is `degraded` when the worker's heartbeat is older than `scheduler.worker_stale_seconds`.
`scheduler.separate_process: false`, tests and localhost (scheduler off) keep everything in one process.

## Page builds: one gate, visitors first (`api.BuildGate`)

The web process builds every page and JSON answer on one core. Every cache (pages, lists, the home rows) is
served from memory, stale copies at once while they are rebuilt behind; a build takes a slot of the one
`BuildGate` of the process:

- `api.build_slots` (4) for visitors. A person's request through an assistant (`api.visitor_agents`:
  ChatGPT-User, Claude-User, Perplexity-User) counts as a visitor.
- `api.search_build_slots` (1) for the crawlers that bring visitors (`api.search_agents`: Googlebot, Bingbot),
  and `api.ai_search_build_slots` (1) for `api.ai_search_agents` (Applebot, OAI-SearchBot, Claude-SearchBot,
  PerplexityBot...). They wait for their slot.
- `api.crawler_build_slots` (1) for every other bot, and for cloud networks that crawl with a browser's user
  agent (`api.crawler_networks`). A crawler's build never starts while a visitor waits; a busy bot gets a quick
  `503` with `Retry-After`.
- Background refreshes yield to visitors.

A crawler's request that waits over `api.cache_build_wait_seconds` (8) gets `503` with `Retry-After` (`CacheBusy`); a person's waits up to `api.cache_visitor_wait_seconds` (60) and gets the page, not a 503 (7.12.2026). The
hottest pages are written to `api.cache_snapshot_dir` on shutdown and read back at startup as stale copies, and
`api.WARM_PATHS` are built at startup, so a deploy starts with less cold cache. Pages are also limited per IP
(`page_guard/`, `security.page_rate_limit_per_minute` 30 / `_per_day` 500; verified search engines exempt,
AI crawlers `welcome_page_rate_limit_per_minute` 120 / `_per_day` 50,000).

## One source run

`service.py` runs every source end to end, in this order:

```
scrape -> enrich -> save -> artwork -> regroup duplicates -> record the run
```

- **Isolation.** Each source run has its own thread, asyncio loop, HTTP client and lock. A slow, failing or
  blocked site never delays or breaks another source.
- **Stopped only when stuck.** A run has no length limit (`scheduler.run_timeout_seconds: 0`; above 0 it is an
  optional emergency cap). It goes on while it makes progress: a new event, any answer from the site, an image
  chunk stored, a post-processing step running. No progress for `scheduler.stall_timeout_seconds` (900 s) means
  stuck: the run stops, keeps what it saved, and is recorded as failed.
- **Parallel inside a source.** Listing pages, event details and artwork downloads run concurrently, up to
  `http.concurrency`, slowed down automatically when the site answers 429 / 503 (`pace.py`).
- **Bad data stays small.** One event that fails to parse or enrich is recorded and skipped; the rest of the
  batch is saved. Collected events are flushed even on timeout or block.
- **Every run is recorded** in `scrape_runs`: trigger, counts, status (`success`, `partial`, `failed`,
  `blocked`, `interrupted`) and per-event failures.
- **Bad runs are retried** (`runs/health.py`): a run that failed, was blocked, found no events or far fewer
  than usual is run again after 15 minutes, 1 hour and 3 hours; still bad, the source is paused (kept in the
  `flags` table as `paused:<source>`). Admins are emailed only with `scheduler.email_on_pause` (off). Its cron
  still tries it (a "probe" run, no strike); a healthy run unpauses it (see [admin](admin.md), "Run manager").
- **Empty sites.** After each run of a multi-site source (munievents, Smarticket and PRES tenants...), the sites
  with no upcoming event are logged as a warning (`warn_empty_sites`, one query, no HTTP; sites whose events a
  box office we read sells, `sold_by`, are left out). It is not a bad run.

## Scheduling, the run queue and restarts

Full write-up: [scheduler](scheduler.md). In short: each source has its own cron; a turn that comes while its
last run still goes or waits is skipped. At most `scheduler.max_parallel_runs` sources run at once (8 in
production); the rest wait in the run queue (`run_priority/`), where runs a person started go first, then
`high` / `mid` / `low` (goout high; the 9 slow scans low, at most 3 at once), with aging. After a deploy, cut
runs resume (up to 20 in a row, skipping pages read in the last 48 h) and overdue sources start, 5 minutes
after the worker's scheduler starts.

## Transport: proxies and the VPN (`scrapers/base.py`)

Each source's requests go out on one route, chosen by its block (details: [deployment](deployment.md#proxies-and-the-israeli-exits)):

| Route | Setting (Railway variable) | Source field |
| --- | --- | --- |
| evomi's proxy pool (USA), so sites never see the server's IP | `http.source_proxy` | `proxied` (on by default) |
| Free Israeli proxies, then the evomi pool | `http.israel_proxy`, `israel_proxy_feed` | `israel_proxy: true` |
| Our Israeli VPN only (the `vpn` service) | `http.israel_vpn` | `vpn: true` (see [vpn](vpn.md)) |
| The paid static Israeli proxy first, the source's own route behind it | `http.municipal_proxy` | `municipal_proxy: true` (holon, and 11 munievents sites) |

With `israel_vpn` set, every proxied source that is not `vpn: true` also ends its pool on the VPN, used when
the proxies fail with a 500. `http.impersonate` (e.g. `chrome`, through curl_cffi) speaks as a browser at the
TLS level for sites that refuse Python's handshake. Its cookies stay in curl_cffi's own jar: httpx's Cookie header is
not passed on (the same cookies sent twice made Beit Berl's F5 firewall cut every request after the first, 5.12.2026).

## Enrichment (`enrichment.py`)

It runs after scraping and never affects how a site is fetched. It adds:

- canonical genres and event types (party, concert, theatre, cinema, tech...)
- the lineup (DJs and performers), using the artist dictionary in `artistdb.py` (tables `artists`,
  `artist_profiles` in the main database); names written together in capitals ("MOSKOMILLEROADARU") are split on
  known artists, never an English word (`lineup.glued_word_zipf`: "CROSSOVER" is not CROS + SOVER, 4.12.2026)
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

## Places, cities and the map

- **Points** come from the seller, a manual pin (`geocoding.venues`, `city_venues`), a duplicate listing, another
  event at the same venue or street and number, then OpenStreetMap Nominatim (cached in `geo_cache`, street
  precision inside the right city only). Each pass also clears bad points. Full write-up:
  [map and geocoding](map-and-geocoding.md).
- **Cities, regions, countries:** one spelling per city (`enrichment.cities`, GeoNames towns, aliases), Tel
  Aviv's areas, the regions, and the country and local time zone of events abroad: [cities](cities.md).
- **Venue names.** Spellings of the same place are merged by location (same spot or same street and number),
  not by alias lists (`venues.py`).
  Another house number is another place. Exceptions are settings, never code: `enrichment.address_venues`, `own_venues`.

## Home page rows, holidays and mourning days

- **Rows** (`home_rails/`, `smartrails/`, `api.py` `/events/rails`): every row of `home_rails.rows` (107 now)
  plus the smart rows (`smart_rails`, after the `tonight` row) and the coming holiday's row, in one cached
  response. Each row is cached on its own (`home_rails.RowCache`, `row_ttl_seconds`; per pass the
  `rows_per_build` stalest rows are rebuilt, a row whose cards are mostly over first). The site asks for
  `?compact=true` (each event once, rows as ids), and the home page's server-rendered `<head>` preloads that
  URL (`seo.HOME_RAILS_URL`). Admin pins (`home_pins/`) lead their rows. A row's `art` names its banner
  (`web/public/holidays/<art>.webp`). A row shows a show once: one card per title, its nearest date
  (`railcards/`); lists, search and the map keep every date.
- **No movies in the rows** (`home_rails.exclude_genres: [cinema]`), except the new-films rows: a row with
  `new_films: N` lists films released in Israel in the last N days, one card per film across chains and dubs,
  newest first (`new_films`, and `new_kids_films` with `kids_films: true`). The films come from `films/`
  (below).
- **Row filter** (`web/src/row_filter`): ~100 rows are a lot to scroll, so the hero has a row search beside the
  site search (one box at a time on a phone), theme chips (`home_rails.themes`, 15, multi-select, each with its
  row count) and a jump-to-row list. A row's themes come from its genres, its settings and the theme's `rows`,
  or its own `theme:` list (`home_rails/themes.py`); the response carries `themes` and `row_themes`.
- **Hero title by the hour**: `site.hero_titles` (Israel time, by hour and weekday; the admin can edit it),
  served by `GET /site` (`hero_titles`). The first match wins; none: "לאן יוצאים?".
- **Holidays** (`holiday_pages/`, dates in `search._holiday`): Jewish and Israeli holidays from the Hebrew
  calendar (Hanukkah, Tu BiShvat, Purim with Shushan Purim, Pesach, the Mimouna, Independence Day, Lag BaOmer,
  Jerusalem Day, Shavuot, Tu BeAv, Rosh Hashanah, Sukkot, Simchat Torah, the Sigd, Family Day); Halloween,
  Silvester, Valentine's, Women's Day and the Druze Nabi Shu'ayb feast (25 April) on fixed dates
  (`search.YEARLY_DATES`); Easter and Orthodox Easter by the computus (`search.easter`, Palm Sunday to Easter
  Monday); Ramadan, the Eids, the Mawlid and the Mimouna from `src/partylinks/holiday_dates.json`, written by
  `scripts/fetch_holiday_dates.py` (Google's "Holidays in Israel" calendar; our Hebrew-calendar dates, memorial
  days and Easters checked against Hebcal and Google; run once a year). Their names (`holiday_pages.names`) are
  words the search and the bot read as dates ("מסיבות חנוכה"). A holiday with at least `min_events` events gets
  `/holiday/<key>` and a line on `/holidays`; its home row shows from `rail_days` before it. Season holidays
  (`holiday_pages.seasons`: Christmas 1.12-20.1, Ramadan, the Eids, both Easters, the Mawlid, Nabi Shu'ayb,
  Family Day with the kids' events) list only their own genre's events, so a community's day never takes the
  home's holiday row. The genre group `g_holidays` gathers the holiday genres. The pictures
  (`web/public/holidays/<key>.webp` row banners, `<key>-og.webp` page previews) are drawn by
  `scripts/holiday_art.py` (original vector art, objects and patterns only, no people or religious figures:
  `python scripts/holiday_art.py web [key ...]`); every holiday has its own (`holiday_pages.art`), no day of
  mourning has one.
- **Mourning and memorial days** (`mourning/`, settings `mourning`): Yom HaShoah, Memorial Day, Tisha B'Av, Yom
  Kippur, the Swords of Iron (7 October) memorial day (24 Tishrei), 7 October itself, Rabin's memorial day
  (12 Cheshvan) and the Ethiopian Jews' memorial day (by law on Jerusalem Day, 28 Iyar), each by its own rule.
  Its hours cover Jerusalem Day's: that holiday's page, search and count keep only what starts before its eve's
  18:00, and its row and bot button hide from `ahead_hours` before. When one falls on a holiday (7 October on Sukkot 2028, Rabin's day in
  Halloween's week 2028, Yom HaShoah's eve on Orthodox Easter), the day of mourning wins on every promoted surface. From the eve at `eve_hour` to the day's `end_hour` (applied `ahead_hours`
  before), the home rows, the week's top, the bot's highlights, picks, daily tip, channel and digest, the
  email digest's own picks and the paid picks promote no party (`mourning.genres`) starting in those hours (the
  digests look up to their last day). They are never a holiday: no page, row, genre or search word (the config
  refuses one, `Settings._holidays_known`); no event of their hours is on a holiday's page, count, home row, bot
  button or search dates (`mourning.core.outside`: Independence Day's eve is Memorial Day until 20:00); and
  while their hours are on, no holiday row, banner or bot button shows (`mourning.core.quiet`). Listings and
  plain search stay complete.

## Films (`films/`)

The new-films rows need one film across every cinema chain, its release date in Israel and whether it is for
kids. The worker's `films` job (every `films.refresh_minutes`, 30) fills `film_titles`:

- `titles.py`: a listing's title -> its film, whatever the chain, version or dub ("-מדובב לרוסית", "(ה"ק)");
  a live show in a cinema hall is no film, a preview screening is the film itself;
- `releases.py`: the release date, from the chains' own dates first (Cinema City, Planet / Rav-Hen), then Seret;
- `seret.py`: seret.co.il's "new in cinemas" list and film pages, a dating source only (at most every
  `films.seret_hours`, 6);
- `kids.py`: kids' / family films by the chains' own fields and Seret's genres.

The settings (`films:`) use their code defaults (`films/config.py`); there is no block in settings.yaml.

## Duplicates (`dedup.py`)

The same event is often listed several times: on several platforms, or once per promoter or
entry time. Every listing is kept, because each is a real purchase link with its own prices.
Matching listings share a `group_id`, and one of them is primary:

- `/events` shows one event per group.
- `/events/{id}` lists the others as `alternatives`.

The owner's dedup plan (4.12.2026), see [dedup](dedup.md): step 1, a hand-labelled evaluation set of 301 production
pairs at one spot within 90 minutes (135 one event, 166 two; `tests/fixtures/dedup_eval/`: `pairs.jsonl` with
what the grouping reads and the poster's pHash, `day_words.json` with the days' word weights); step 2, poster
fingerprints (`event_images.poster_hash`, [artwork](artwork.md)).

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
ends (`in_progress_max_hours`), if it is one night long (`in_progress_max_length_hours`, 12: a market or
season spanning days started yesterday is over at midnight, 13.12.2026). An event with no end time is over `assumed_duration_hours` (3) after it
starts, by then nobody is still arriving, and never after its own calendar day (a 23:00 show with no end is
gone at midnight; an end equal to the start counts as none). Enrichment stores that end on every event
(`Enricher._fill_end`): no event is saved without an end. That estimate is flagged `end_known = false`: it
decides when the event is over, but the API never shows it as an hour (`end_at: null`, no "on now"); an all-day listing (no hour given, or a 00:00 start) stays until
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
`plans.cleanup.delete_plans`); a compared event that is over just leaves the options. All code lives in
`src/partylinks/plans/` and `web/src/plans/`; the rest of the app has one-line hooks only.

## Accounts, saved events, alerts and email (`accounts/`, `saved/`, `alerts/`, `mail/`)

Browsing never needs an account. Signing in with Google or Facebook (a server redirect, no Google or Meta
script on our pages), or with a passkey once the account has one (`passkeys/`), adds saved events, alerts ("save search"), the header bell, a "For you" row and email. Each part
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
  an alert finds what the same filters show on the site. A user gets at most `accounts.max_hits_per_pass` (30)
  new bell notifications a pass and `max_hits_per_day` (15) in any 24 hours, the soonest events first; the
  rest wait in `alert_held` and take the room the 24 hours free on later passes (`alerts/held.py`). The bell
  says how many wait and from when they come.
- **Email** goes through Resend from the worker: welcome and the weekly digest (only for users who ticked
  it). Instant alert emails exist but are off (`mail.instant_enabled: false`): alerts show in the bell. The web process sends only the admin's test. Emails with events
  carry them as schema.org Event JSON-LD and one `.ics` attachment (`mail/events.py`).
- **Popularity** (`popularity/`, `web/src/popularity/`): every event shows how many liked it (saved hearts),
  viewed it (one per visitor per day, recorded inside `GET /events/{id}`, crawlers left out, a salted hash of
  IP + user agent, nothing else kept) and are watching now (distinct visitors in the last
  `popularity.watching_minutes`). No extra request per page; table `event_views`, pruned after
  `popularity.keep_days`.

Details, tables and endpoints: [accounts](accounts.md).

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

## The website: one version from the first paint (`web/src/`)

The owner's rule (4.12.2026): a page draws one version from its first paint. No default text that is swapped for
the real one after a request answers, no empty line that fills in later, nothing that pushes the page down. While a
request is on its way, the small loader (`<Loader small />`, `web/src/ui.tsx`) holds the place, at the height the
answer will take; an empty answer keeps that place with a line that says so instead of collapsing.

- **Site details:** `seo.render` puts `GET /site`'s answer (`api.site_payload`) in every page the server renders
  (`<script id="site-data" type="application/json">`); `web/src/main.tsx` seeds the `["site"]` query with it
  before the first render (the home headline, the account UI, the web parameters).
- **Signed in:** while `/api/me` loads, `useSignedInGuess` (`accounts/useMe.ts`) answers with this browser's last
  answer (`localStorage` `me:in`): the header's signed-in layout (bell, avatar, a phone's hidden language button)
  from the first paint; who is signed in still comes only from `/api/me`. The saved hearts are filled from the
  account's ids kept in this browser (`saved:account-ids`, `{id, ids}`, used only for that account, removed on
  sign-out) until `/api/me/saved` answers; a click goes by what the heart shows. The saved page's "sign in" box
  waits for `/api/me`. "Still waiting" is `useMeWaiting` (`/site` not answered yet, or accounts on and `/api/me` not
  answered): the header's guest "Saved" pill and the plan page's "sign in to keep the group" box use the guess too,
  so a signed-in reload no longer flashes them.
- **Where the loader stands in:** the home theme chips and row counts (until `/events/rails`, a first visit), the
  quiz's counts, the stores page's three numbers, the map's genre-family counts (names and icons are the page's
  own), the city bar's forecast strip ("התחזית לא זמינה כרגע" when there is none), the abroad country / city
  filters and list (`filter_scope` `ScopedWait`, until `/landing-info`), the venue and artist headings (until
  `/landing-info`, which carries `venue_logo`, `venue_links` and `artist_profile`; the pages no longer ask for
  `/categories?anywhere=true`), the no-results "without X: N events" pills ("בלי X: 0 אירועים" when relaxing
  finds nothing), the blog category's title and chips, and on the event page the forecast line ("אין תחזית"
  past MET's last slot, at the chip's usual width), community coupons, the place's details and "plan the
  evening" ("אין מקומות פתוחים בסביבה"). A blog post's live list holds as many skeleton cards as
  `GET /posts/{slug}` says it shows (`shown` per list), none for 0.
- **Event page poster** (desktop and tablet): a fixed square box from the first paint (`object-fit: contain` over
  the blurred backdrop, dark bands for a banner or a tall poster); phones keep their 4:3 box.
- **Fonts:** `web/index.html` preloads Rubik 900, Rubik 700 (Hebrew, section titles) and Heebo 400 (Hebrew and
  Latin, body text), so text is less often drawn in the fallback font and re-wrapped (`font-display: swap`).

Each such fix is checked locally with mocked data (requests held 1-2 s, nothing sent off localhost), measuring that
nothing moves. Still collapsing (4.12.2026): the coupons section when `/api/coupons` fails, and the venue's "this
week at the place" cards.

## Code layout

```
config/settings.yaml          all settings (no hard-coded URLs or limits in code)
content/blog/                 blog posts (HTML with a YAML header)
src/partylinks/
  config.py                   settings models, YAML + database overrides + PARTYLINKS_* env overrides
  models.py                   ScrapedEvent / TicketTier: what every scraper produces
  scrapers/base.py            per-source transport: retries, proxies / VPN / municipal proxy, pace, parallel pages
  scrapers/<source>.py        one module per site
  scrapers/abroad.py          time zones for sources abroad
  pace.py                     a source's request pace: slower on 429 / 503, faster when the site allows
  countries.py                every country (pycountry), one index per process
  geonames.py                 GeoNames cities (geonamescache), read once, cached small in data/
  places.py                   Israeli localities and cities abroad, from geonames.py
  parsing.py                  generic parsing helpers
  enrichment.py               genres, lineup, time categories, free/paid, city, area, region
  hebrew_places.py            Arabic-script venue names and addresses shown in Hebrew
  search.py, search_index.py  smart search (words -> filters) and its full-text index (events.search_v1)
  searches.py                 our count of searches (no IP, cookie or user agent)
  holiday_dates.json          Muslim / Mimouna dates, written by scripts/fetch_holiday_dates.py
  artistdb.py, artists.py     artist dictionary (artists, artist_profiles); what a ticket site says of an artist
  artist_photos.py            artist photos downloaded after each run, stored as WebP (/artist-photos/)
  artist_bio.py               an artist page's short "about", written from our own listings
  geo.py, venues.py           coordinates and venue names
  dedup.py, group_fill.py     duplicate grouping; filling one listing's gaps from its group's other listings
  box_offices.py              the stores inside multi-store sources (tenants, municipal sites), sold_by
  media.py, pictures.py       artwork download and storage; which picture an event shows (never a site's URL)
  retention.py                purge finished events
  db.py, localpg.py           schema, auto-migration, bulk writes, long reads; the embedded local PostgreSQL
  service.py                  one source run end to end, the stall watchdog, regroup / geocode / areas passes
  scheduler.py                one cron job per source + the other jobs; resume / overdue at startup
  run_priority/               run levels high / mid / low and the run queue (see scheduler.md)
  runs/health.py              run manager: bad runs retried, a broken source paused, empty sites logged
  worker/                     the worker process: runner, supervisor, worker_state / worker_commands
  api.py                      FastAPI app, public API, /go/ redirect, caches and the build gate
  admin.py                    admin API (/admin/api)
  config_store/               the admin's settings overrides (config_overrides), applied in both processes
  head_requests.py            HEAD on public pages and files: their GET without the body
  warm_landing.py             the busiest city / genre pages read every few hours, so none is built cold
  security.py, page_guard/    headers, host check, bot blocking, rate limits, bans; pages per IP and the trap link
  seo.py                      server-rendered pages, sitemap, robots.txt, llms.txt, landing pages
  event_hubs/                 an event page's landing pages, breadcrumb and schema.org type
  shortlinks.py, page_codes.py   /e/<code> events; /v/<code> venues and /a/<code> artists
  llms_feed.py                /llms-full.txt and the day / city / genre Markdown feeds
  blog.py                     blog / magazine (also each post as .md)
  indexnow.py                 tells Bing and others about new pages
  partners_page.py            /partners for crawlers (texts shared with web/src/partners)
  utm.py, clicks.py           ticket-link UTM tags and click counting
  weather.py                  forecasts (MET Norway), GET /weather
  status.py, logs.py          status lines in the log; one logging setup for every process
  plans/                      "who's coming with me?" plans (plans, plan_votes, plan_events)
  ads/                        paid placements (sponsored, sponsored_stats), apart from the rest
  accounts/, passkeys/        Google / Facebook accounts and sessions; passkeys (WebAuthn)
  saved/, alerts/, mail/      saved events; alerts, the bell, held matches; email through Resend
  popularity/                 likes / views / watching now (event_views)
  home_rails/, smartrails/    the home rows (themes, new-films rows); smart rows; railcards/: one card per show
  home_pins/                  admin pins on home rows
  films/                      films across chains, release dates, Seret, kids' flag (film_titles, seret_films)
  holiday_pages/, mourning/   holiday pages and rows; days of mourning
  artwork/                    drawn cards for events with no picture (see artwork.md)
  community/, contact/, promote/   posted events (/submit), the /contact form, promotion requests (/promote)
  admin_insights/             the admin's features and quality tabs
  bot/                        the Telegram bot (see bot.md)
  evening/, lines/, similar/, weekly_top/, placecards/, placeinfo/, artist_links/, artist_filter/,
  facet_list/, event_text/, venue_profiles/
                              page features (settings: configuration.md)
  cli.py                      command line
web/src/                      React + TypeScript website (Vite); one folder per feature, mirroring the packages:
                              accounts, ads, alerts, plans, saved, popularity, home_pins, row_filter (the home
                              row search and theme chips), run_priority and config_store (admin tabs), map,
                              city, holidays, top, places, partners, passkeys, promote, contact, community...
web/public/holidays/          drawn holiday pictures, made by scripts/holiday_art.py
scripts/                      check / audit sources, run sources on the live server, holiday data and art
tests/                        pytest, with real-page fixtures under tests/fixtures/
```

`src/partylinks/home_layout/` and `rail_stats/` hold only `__pycache__` (left from the reverted home sections of
28.11.2026): nothing imports them.

Heavy libraries load once per process, each behind one module: pycountry (`countries.py`),
geonamescache (`geonames.py`, plus a small disk cache, so later starts skip the 96 MB of city files),
airportsdata (`scrapers/abroad.py`, `airports()`).

## Database, caches and search

PostgreSQL, with every table a model on one `Base`; the schema grows at startup (`create_schema`), and a
whole-table read uses a long read session. See [database](database.md). Caches, pools and concurrency:
[performance and concurrency](performance-and-concurrency.md). The site search: [search](search.md).
