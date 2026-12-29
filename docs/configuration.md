# Configuration

Every setting lives in `config/settings.yaml`. There are no hard-coded URLs, limits or schedules in
the code. A different file can be used with `PARTYLINKS_CONFIG=/path/to/settings.yaml`.

## Admin overrides (database)

The admin's **config** tab overrides any setting without a deploy. Only the changed keys are stored,
in the `config_overrides` table (each save is a version; the newest is in force), and they are deep-merged
over `settings.yaml` when settings load, in the web and the worker process alike, at startup and on
every apply. A deploy replaces the file, never the overrides; "Back to file" drops one key. `database`
and `admin` cannot be set there. Priority: environment variables > database overrides > `settings.yaml`.
Code: `partylinks/config_store/`.

## Environment overrides

Any key can be overridden with a `PARTYLINKS_` variable, using `__` for nesting. Variables are read
from the environment or from `.env` in the repo root.

```bash
PARTYLINKS_DATABASE__URL=postgresql://user:pass@host/partylinks
PARTYLINKS_SOURCES__ZYGO__ENABLED=false
PARTYLINKS_HTTP__CONCURRENCY=16
PARTYLINKS_MEDIA__STORAGE=filesystem
```

Secrets (admin token, proxy credentials, access headers, the Google client secret, the session secret,
the Resend key, the Telegram bot token and webhook secret) belong in variables only: Railway's variables in production, `.env` (gitignored) locally.

## Sections

| Section | What it controls |
| --- | --- |
| `timezone` | App time zone (`Asia/Jerusalem`): local dates, cron times, display |
| `database` | PostgreSQL URL (empty: the embedded local server in `local_dir`), pool, timeouts (`statement_timeout_ms` 2 min; `long_read_timeout_ms` 10 min for whole-table reads), keepalives, write mode, retries, startup wait (see [database](database.md)) |
| `logging` | Level, text or JSON, access log, a file of today's lines only |
| `site` | `base_url`, brand name (`SPOTX`), the contact address (`email`; empty: `privacy.email`, now contact@spotx.fun), accessibility and privacy contacts, `hero_titles` (the home headline by Israel time: `days`, `start` / `end` hour, `he`, `en`; first match wins; served by `GET /site`), `web` (the site's tunable numbers), `card_sources_shown` |
| `utm` | UTM tags on ticket links: `enabled`, `source`, `medium` (see [ticket links](ticket-links.md)) |
| `accounts` | Optional Google / Facebook accounts: `enabled`, `session_days`, `max_alerts`, `max_saved`, `max_hits_per_pass` (30) and `max_hits_per_day` (15: alert matches per user; the rest wait in `alert_held`), `rate_limits`; secrets (`google_client_id`, `google_client_secret`, `facebook_app_id`, `facebook_app_secret`, `session_secret`, `admin_emails`) from the environment only (see [accounts](accounts.md)) |
| `mail` | Email through Resend: `from_address` (`SPOTX <events@spotx.fun>`, sender only; replies go to the site's contact address), `digest_cron` (Thursday 10:00), `digest_max_events`, `instant_enabled` (`false`: alerts show in the bell only), `instant_min_interval_minutes`, `instant_max_age_minutes`, `matcher_interval_minutes`, `calendar_attachment` (the events' `.ics` on every email with events; on); `PARTYLINKS_MAIL__RESEND_API_KEY` from the environment only |
| `push` | Web push notifications of alert matches (`partylinks.push`): `enabled`, `vapid_public_key` (off while empty), `subject`, `ttl_seconds` (12 h), `max_age_hours` (36), `max_subscriptions` (10 browsers a user), `timeout_seconds`, `service_hosts` (the push services an endpoint may be on); `PARTYLINKS_PUSH__VAPID_PRIVATE_KEY` from the environment only |
| `bot` | The Telegram bot: `enabled`, `webhook_url` (default `site.base_url` + `/bot/telegram`), `results`, `inline_results`, `max_text_length`, `messages_per_minute`, `inline_per_minute`, `memory_minutes`, `near_km`, `max_alerts`, `alert_interval_minutes`, `alert_max_events`, `alert_max_per_day`, `reminder_hours`, `max_reminders`, `max_watches`, `watch_min_drop_percent`, `similar_results`, `digest_weekday`, `digest_hour`, `digest_results`, `channel_id`, `channel_hour`,  `PARTYLINKS_BOT__TELEGRAM_TOKEN` and `PARTYLINKS_BOT__TELEGRAM_WEBHOOK_SECRET` from the environment only (see [bot](bot.md)) |
| `security` | Trusted proxies, allowed hosts, `redirect_hosts`, rate limits (site, admin, `/go/`, `/weather`, pages per IP `page_rate_limit_per_minute` / `_per_day` 30 / 500; the JSON data API's `data_rate_limit_per_minute` / `_per_hour`, 60 / 1,200, code defaults), `bans` (now `false`: limits answer 429, no address is locked out), blocked bots, `blocked_clients` (scripts refused on the data API and ticket links), API docs |
| `api` | Host, port, page sizes, page cache freshness, earlier versions' scripts (`old_assets_dir` `data/old-assets`, `old_assets_days` 30), the build gate (`build_slots` 4, `search_build_slots` 1, `crawler_build_slots` 1, `cache_build_wait_seconds` 8, `cache_visitor_wait_seconds` 60: a person's wait, never a 503 for load), `search_agents` (crawlers that bring visitors: their own slot), `visitor_agents` (a person's request through an assistant: a visitor), `crawler_networks`, the cache snapshot (`cache_snapshot_dir`) |
| `scheduler` | On or off (off locally), `stall_timeout_seconds` (900), run timeout (0: none), the worker process (`separate_process`, heartbeat, stale / command timeouts, restart backoff), restarts (`resume_max_in_a_row` 20, `resume_skip_hours` 48, `resume_overdue`, `startup_delay_seconds` 300, `startup_stagger_seconds` 20), and the run manager: `max_parallel_runs` (6; 8 in production), `retry_after_minutes` (15, 60, 180), `low_count_ratio` (0.3), `low_count_min_usual` (10), `max_failure_ratio` (0.15), `failure_min` (5), `email_on_pause` (off) (see [scheduler](scheduler.md)) |
| `run_priority` | The run queue (`partylinks/run_priority`): `default` (mid), `max_running` (`{low: 3}`), `reserved_slots` (`{}`), `aging_minutes` (60) up to `aging_top` (mid), `warn_wait_minutes` (120), `first_triggers`, `name_running_levels`. A source's level is `run_priority: high \| mid \| low` in its block (see [scheduler](scheduler.md)) |
| `http` | Default transport for every source: timeout, retries, delay, concurrency, `pace` (slower on 429 / 503), user agent, the exits: `source_proxy` (evomi pool), `israel_proxy` and `israel_proxy_feed` (free Israeli proxies, `israel_proxy: true`), `israel_vpn` (our VPN, `vpn: true`), `municipal_proxy` (the paid static Israeli proxy, `municipal_proxy: true`; with `municipal_proxy_timeout_seconds` 20 and `municipal_proxy_dead_seconds` 1800), `impersonate` (speak as a browser, e.g. `chrome`, through curl_cffi). Every proxy URL is a secret, set as a Railway variable only (see [deployment](deployment.md#proxies-and-the-israeli-exits)) |
| `enrichment` | Genre keywords, `genre_groups` (`g_parties`, `g_live`, ... `g_holidays`), `title_genres` (genres read from the title only, e.g. `christmas_markets`), `skip_titles` (non-events from any source), `address_venues` (city -> street + number -> the venue there, when the sources give only the address), `own_venues` (city -> venue -> its other spellings: never shown under the name of another venue at its address), lineup parsing, time slots, weekend days, free-entry words, cities, areas, regions, `hebrew_places` (Arabic-script venue names and addresses shown in Hebrew, `partylinks/hebrew_places.py`) |
| `dedup` | Rules for grouping duplicate listings |
| `geocoding` | Nominatim settings, manual venue pins (`venues`: keyword matched inside "venue \| address" -> [lat, lon]; ~590 pins, for halls OSM doesn't know by the sellers' names) and `city_venues` |
| `retention` | Purge schedule, in-progress window, run-history age, `max_future_days` (730: a start further ahead is a broken date, never imported, hidden, purged) |
| `event_text` | How a description is laid out on the event page and the server-rendered page: `long_line_chars`, `paragraph_chars` (a flat text cut into paragraphs, between sentences), `tight_line_chars`, `heading_chars`, `list_min_items`, `ltr_block_chars`, `collapse_chars` (longer opens behind "read more", all of it stays in the page) |
| `community` | Events users post on `/submit` (see [community events](community-events.md)): `enabled`, `captcha_required` (Cloudflare Turnstile; the secret `PARTYLINKS_COMMUNITY__TURNSTILE_SECRET` from the environment only), `auto_publish` (`false`: every event waits for an admin), `trusted_after`, `max_per_day` |
| `home_rails` | The home page's rows (`partylinks/home_rails`): `pool` (cards per row), `row_ttl_seconds` and `rows_per_build` (each row cached on its own), `exclude_genres` (`[cinema]`: no movies in any row but the new-films rows), `themes` (the row filter's 15 chips: key, names, icon, genres, flags, rows, words), and `rows` (107): per row `key` (its title is `t.rails[key]` in `web/src/i18n.ts`), filters (`genre`, `exclude`, `days`, `today`, `weekend`, `time_slot`, `region`, `day_of_week`, `free_entry`, `discount`, `max_price`, `min_age`, `multi`, `abroad`, `places` and the place filters), `holiday` / `month` (the next dates of a holiday or month), `sort` (`trending`, `latest`, `rating`), `art` (a banner from `web/public/holidays/<art>.webp`), `new_films` (films released in the last N days, one card per film) with `kids_films`, `theme` (the row's own themes) |
| `films` | New films' dates (`partylinks/films`): `refresh_minutes` (30), Seret (`seret`, `seret_hours` 6; through the paid Israeli proxy `http.municipal_proxy` while `seret_municipal_proxy`, since Cloudflare answers Railway's IP 403), timeouts. No block in settings.yaml: code defaults |
| `smart_rails` | The rows built from live signals after the `after` row (free if you come now, revealed today, price dropped, most viewed, most saved, starting soon, rainy day / perfect evening by tonight's forecast) |
| `holiday_pages` | Israeli holidays (`partylinks/holiday_pages`): `names` (per key, the words a search reads as its dates; the first Hebrew and first Latin name title its page), `seasons` (Christmas, Ramadan, the Eids: a genre, and Christmas its own `start` / `end`, 12-01 to 01-20), `icons`, `art` (drawn pictures), `ahead_days`, `min_events` (3: fewer, no page), `rail_days` (21: the home row of the next holiday from that many days before it) |
| `mourning` | Israel's days of mourning (`partylinks/mourning`): Yom HaShoah, Memorial Day, Tisha B'Av, Yom Kippur. From the eve (`eve_hour`, 18) to each day's `end_hour`, applied `ahead_hours` (24) before, the home rows, the week's top, the bot's highlights and the paid picks promote no party (`genres`) starting in those hours; listings and search stay complete |
| `evening` | "Plan the evening" on an event page (`partylinks/evening`): places within `walk_m` open before / after the event, per `steps` |
| `lines` | Weekly lines (`partylinks/lines`): the same title, place and weekday on `min_dates` upcoming dates gets "🔁 every ..." |
| `similar` | "If you liked X" on artist pages (`partylinks/similar`): weights and limits |
| `weekly_top` | This week's top (`/top`, `partylinks/weekly_top`): days, weights, rising genres |
| `place_info` | Places' hours and booking links (`partylinks/placeinfo`): a daily worker pass over Ontopo's public sitemap, then the places' own JSON-LD |
| `artist_links` | Artists' music / social links from MusicBrainz (`partylinks/artist_links`), a worker pass every `interval_minutes` (30) |
| `weather` | Forecasts (`weather.py`, MET Norway's Locationforecast): timeouts, cache times, `max_fetches` (120) per `fetch_window_seconds` (600), browser cache. No horizon: every slot MET gives is shown (~9.5 days: hourly, then 6-hour slots; an event past the hourly range takes the 6-hour slot holding its start). `max_days` was removed 4.12.2026; an old file's is ignored |
| `search` | Text search: `synonyms` (genre keys -> the words that mean them), `region_aliases`, `source_aliases` |
| `popularity` | Likes / views / watching now: `watching_minutes` (5), `min_watching` (2: the reader counts too), `keep_days` (365, view rows) |
| `media` | Download artwork or not, store in the DB or on disk, size and type limits, WebP copies (`webp_quality`, default 78; `variant_threads`, default 2, 0 = no backfill of older files) |
| `sources` | One block per source (see below) |

## A source block

```yaml
sources:
  issta:
    enabled: true
    cron: "47 4,16 * * *"        # Israel time
    site_url: https://www.issta.co.il
    listing_path: /tickets
    # optional, any source:
    http:                        # overrides of the global http block
      concurrency: 2
      request_delay_seconds: 1.0
    proxied: true                # go through http.source_proxy (default)
    israel_proxy: true           # free Israeli proxies first
    vpn: true                    # our Israeli VPN only
    municipal_proxy: true        # the paid static Israeli proxy first, the own route behind it
    run_priority: low            # high | mid | low in the run queue (default mid)
    may_be_empty: true           # 0 events is not a bad run
    unlist_missing: true         # hide events a complete run no longer lists
```

A munievents site (`sources.munievents.sites`) may set `municipal_proxy: true` and `run_priority` of its own.

`sources.curated` is SPOTX's own hand-made list: public events no readable site lists, each from the page
that states it, under `sources.curated.events` (no request is made; `scrapers/curated.py`).

Each source validates its own block with its own settings model, so a bad block only disables that
source and the others keep running.

## Changing settings in production

Use the admin console's **config** tab: it writes database overrides (above), validated as file + overrides,
applied in both processes without a restart (`partylinks/config_store/`, `/admin/api/config/overrides`). The
worker applies a new version at once, also while sources run (`ScrapeService.apply_settings`, 1.12.2026): the
live service takes the new settings and the running runs use them from their next event. While sources run,
`scheduler.max_parallel_runs` and `media` wait for a restart; `database` and `api` always do (`restart_required`).
The older file editor (`PUT /admin/api/config`: rewrites `settings.yaml` on the container's disk, with a
backup in `config/backups/`) is still in `admin.py`, but a deploy replaces that file. Changes to `database`
and `api` need a restart (`admin.RESTART_KEYS`).

Not every section has a block in the file. These use their code defaults unless set (in the file, the
config tab or the environment): `seo` (page limits and thresholds, sitemap part size, cache times), `admin`
(`keep_backups`; the token from the environment only), `films`, `ads`, `promote`, `contact`, `alerts`, `plans`,
`blog`, `artwork`, `artist_filter`.
