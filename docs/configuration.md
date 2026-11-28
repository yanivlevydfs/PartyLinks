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
| `database` | PostgreSQL URL (empty: the embedded local server in `local_dir`), pool, timeouts, keepalives, write mode, retries, startup wait |
| `logging` | Level, text or JSON, access log, rotating file |
| `site` | `base_url`, brand name (`SPOTX`), the contact address (`email`; empty: `privacy.email`, now contact@spotx.fun), accessibility and privacy contacts |
| `utm` | UTM tags on ticket links: `enabled`, `source`, `medium` (see [ticket links](ticket-links.md)) |
| `accounts` | Optional Google / Facebook accounts: `enabled`, `session_days`, `max_alerts`, `max_saved`; secrets (`google_client_id`, `google_client_secret`, `facebook_app_id`, `facebook_app_secret`, `session_secret`, `admin_emails`) from the environment only (see [accounts](accounts.md)) |
| `mail` | Email through Resend: `from_address` (`SPOTX <events@spotx.fun>`, sender only; replies go to the site's contact address), `digest_cron` (Thursday 10:00), `digest_max_events`, `instant_enabled` (`false`: alerts show in the bell only), `instant_min_interval_minutes`, `instant_max_age_minutes`, `matcher_interval_minutes`, `calendar_attachment` (the events' `.ics` on every email with events; on); `PARTYLINKS_MAIL__RESEND_API_KEY` from the environment only |
| `bot` | The Telegram bot: `enabled`, `webhook_url` (default `site.base_url` + `/bot/telegram`), `results`, `inline_results`, `max_text_length`, `messages_per_minute`, `inline_per_minute`, `memory_minutes`, `near_km`, `max_alerts`, `alert_interval_minutes`, `alert_max_events`, `alert_max_per_day`, `reminder_hours`, `max_reminders`, `max_watches`, `watch_min_drop_percent`, `similar_results`, `digest_weekday`, `digest_hour`, `digest_results`, `channel_id`, `channel_hour`,  `PARTYLINKS_BOT__TELEGRAM_TOKEN` and `PARTYLINKS_BOT__TELEGRAM_WEBHOOK_SECRET` from the environment only (see [bot](bot.md)) |
| `security` | Trusted proxies, allowed hosts, `redirect_hosts`, rate limits (site, admin, `/go/`, `/weather`; the JSON data API's `data_rate_limit_per_minute` / `_per_hour`, 60 / 1,200, code defaults), `bans` (now `false`: limits answer 429, no address is locked out), blocked bots, `blocked_clients` (scripts refused on the data API and ticket links), API docs |
| `api` | Host, port, page sizes, page cache freshness |
| `scheduler` | On or off (off locally), run on startup, run timeout, the worker process (`separate_process`, heartbeat, stale / command timeouts, restart backoff), and the run manager: `max_parallel_runs` (6), `retry_after_minutes` (15, 60, 180), `low_count_ratio` (0.3), `low_count_min_usual` (10), `max_failure_ratio` (0.15), `failure_min` (5) (see [admin](admin.md)) |
| `http` | Default transport for every source: timeout, retries, delay, concurrency, user agent, proxy (`source_proxy`; `israel_proxy` and `israel_proxy_feed` for sources with `israel_proxy: true`; `israel_vpn` for sources with `vpn: true`), `impersonate` (speak as a browser, e.g. `chrome`, through curl_cffi) |
| `enrichment` | Genre keywords, `genre_groups` (`g_parties`, `g_live`, ... `g_holidays`), `title_genres` (genres read from the title only, e.g. `christmas_markets`), `skip_titles` (non-events from any source), lineup parsing, time slots, weekend days, free-entry words, cities, areas, regions, `hebrew_places` (Arabic-script venue names and addresses shown in Hebrew, `partylinks/hebrew_places.py`) |
| `dedup` | Rules for grouping duplicate listings |
| `geocoding` | Nominatim settings, manual venue pins (`venues`: keyword matched inside "venue \| address" -> [lat, lon]; ~590 pins, for halls OSM doesn't know by the sellers' names) and `city_venues` |
| `retention` | Purge schedule, in-progress window, run-history age, `max_future_days` (730: a start further ahead is a broken date, never imported, hidden, purged) |
| `event_text` | How a description is laid out on the event page and the server-rendered page: `long_line_chars`, `paragraph_chars` (a flat text cut into paragraphs, between sentences), `tight_line_chars`, `heading_chars`, `list_min_items`, `ltr_block_chars`, `collapse_chars` (longer opens behind "read more", all of it stays in the page) |
| `community` | Events users post on `/submit` (see [community events](community-events.md)): `enabled`, `captcha_required` (Cloudflare Turnstile; the secret `PARTYLINKS_COMMUNITY__TURNSTILE_SECRET` from the environment only), `auto_publish` (`false`: every event waits for an admin), `trusted_after`, `max_per_day` |
| `home_rails` | The home page's rows (`partylinks/home_rails`): `pool` (cards per row), `row_ttl_seconds` and `rows_per_build` (each row cached on its own), and `rows`: per row `key` (its title is `t.rails[key]` in `web/src/i18n.ts`), filters (`genre`, `exclude`, `days`, `today`, `weekend`, `time_slot`, `region`, `day_of_week`, `free_entry`, `discount`, `max_price`, `min_age`, `multi`, `abroad`, `places` and the place filters), `holiday` / `month` (the next dates of a holiday or month), `sort` (`trending`, `latest`, `rating`) and `art` (a banner from `web/public/holidays/<art>.webp`) |
| `smart_rails` | The rows built from live signals after the `after` row (free if you come now, revealed today, price dropped, most viewed, most saved, starting soon, rainy day / perfect evening by tonight's forecast) |
| `holiday_pages` | Israeli holidays (`partylinks/holiday_pages`): `names` (per key, the words a search reads as its dates; the first Hebrew and first Latin name title its page), `seasons` (Christmas, Ramadan, the Eids: a genre, and Christmas its own `start` / `end`, 12-01 to 01-20), `icons`, `art` (drawn pictures), `ahead_days`, `min_events` (3: fewer, no page), `rail_days` (21: the home row of the next holiday from that many days before it) |
| `mourning` | Israel's days of mourning (`partylinks/mourning`): Yom HaShoah, Memorial Day, Tisha B'Av, Yom Kippur. From the eve (`eve_hour`, 18) to each day's `end_hour`, applied `ahead_hours` (24) before, the home rows, the week's top, the bot's highlights and the paid picks promote no party (`genres`) starting in those hours; listings and search stay complete |
| `evening` | "Plan the evening" on an event page (`partylinks/evening`): places within `walk_m` open before / after the event, per `steps` |
| `lines` | Weekly lines (`partylinks/lines`): the same title, place and weekday on `min_dates` upcoming dates gets "🔁 every ..." |
| `similar` | "If you liked X" on artist pages (`partylinks/similar`): weights and limits |
| `weekly_top` | This week's top (`/top`, `partylinks/weekly_top`): days, weights, rising genres |
| `place_info` | Places' hours and booking links (`partylinks/placeinfo`): a daily worker pass over Ontopo's public sitemap, then the places' own JSON-LD |
| `artist_links` | Artists' music / social links from MusicBrainz (`partylinks/artist_links`), a worker pass every `interval_minutes` (30) |
| `weather` | Forecast fetches (MET Norway / Nominatim): timeouts, cache times, `max_fetches` per window |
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
    unlist_missing: true         # hide events a complete run no longer lists
```

`sources.curated` is SPOTX's own hand-made list: public events no readable site lists, each from the page
that states it, under `sources.curated.events` (no request is made; `scrapers/curated.py`).

Each source validates its own block with its own settings model, so a bad block only disables that
source and the others keep running.

## Changing settings in production

Use the admin console's **config** tab: it writes database overrides (above), validated as file + overrides,
applied in both processes without a restart (`partylinks/config_store/`, `/admin/api/config/overrides`).
The older file editor (`PUT /admin/api/config`: rewrites `settings.yaml` on the container's disk, with a
backup in `config/backups/`) is still in `admin.py`, but a deploy replaces that file. Changes to `database`
and `api` need a restart (`admin.RESTART_KEYS`).

Not every model has a block in the file: `seo` (page limits, sitemap part size, cache times) and `admin`
(`keep_backups`; the token from the environment only) use their defaults in `config.py` unless set.
