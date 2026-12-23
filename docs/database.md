# Database

One PostgreSQL database holds everything: the events, the runs, the accounts, the bot, the admin's settings.
Production uses Railway's `Postgres` service (database `railway`, daily backups on that service), reached
through `PARTYLINKS_DATABASE__URL`. Localhost and tests use an embedded server (see "Local PostgreSQL" below).

Every table is a SQLAlchemy model on the one `Base` in `src/partylinks/db.py`. Packages keep their own
tables in their own `models.py`, and `db.py` imports them, so `create_schema` sees all of them.

Measurements and index work: [postgres-performance.md](postgres-performance.md).

## Tables

### Events and runs (`db.py`)

| Table | What it holds |
| --- | --- |
| `events` | One row per listing (`<source>:<source_event_id>`): title, text, times (`start_at` in UTC, `local_date`, `time_slot`, `time_known`, `time_zone`), venue, city, coordinates, country, genres, lineup, prices, entry type, `extra` (JSONB, per source). The duplicate-group columns (`group_id`, `is_primary`, `group_*`) are written by `dedup.regroup` only. `search_v1` is the search's full-text vector (`search_index.py`, GIN index) |
| `ticket_tiers` | Every ticket tier of a listing: price, fee, status, sale end. Cascade-deleted with the event |
| `event_images` | Artwork per listing: the URL, and the stored copy (`local_path` on disk in production, or `data`); `downloaded_at` once stored; `poster_hash` (nullable, since 4.12.2026): the stored picture's 64-bit perceptual hash (pHash, hex), `""` when it could not be read (see [artwork](artwork.md)). Cascade-deleted with the event |
| `deal_changes` | Each change between two scans (`new`, `price_down`, `sold_out`, `delisted`...). Cascade-deleted with the event |
| `scrape_runs` | One row per source run: trigger, status (`running`, `success`, `partial`, `failed`, `blocked`, `interrupted`), counts, failures |
| `geo_cache` | One geocoder lookup (hit or miss), so an address is asked once |
| `clicks` | One ticket-link click (`/go/`): what, where on the page, when. No IP, cookie or user agent. No foreign key, so clicks outlive retention |
| `searches` | One search on the site: the normalised words, the result count, when. No IP, cookie or user agent |
| `flags` | On/off switches set at runtime (for example `paused:<source>` from the run manager). A missing row is off |

### Places, artists, films

| Table | Package | What it holds |
| --- | --- | --- |
| `artists`, `artist_profiles` | `artistdb.py` | The artist dictionary (every lineup name ever saved, kept after its events are purged) and what ticket sites say about an artist; `artist_profiles.photo` is the stored WebP served at `/artist-photos/<key>.webp` (`artist_photos.py`) |
| `artist_links` | `artist_links/` | One MusicBrainz answer per lineup name (hit with links, or miss) |
| `venue_codes`, `artist_codes` | `page_codes.py` | The 8-character codes of `/v/<code>` and `/a/<code>`; code and name both unique, a code never changes |
| `venue_profiles` | `venue_profiles/` | Logo, "about" text, links and location of the venues Eventer curates |
| `place_info`, `ontopo_venues` | `placeinfo/` | A place's hours, rating, booking and links; Ontopo's venue pages read from its public sitemap |
| `film_titles`, `seret_films` | `films/store.py` | Each cinema listing title's film, release date in Israel, who dated it, kids' flag; Seret's "new in cinemas" list |

### Accounts and alerts

| Table | Package | What it holds |
| --- | --- | --- |
| `users`, `user_sessions` | `accounts/` | Google / Facebook accounts; signed-in browsers (only the SHA-256 of the cookie) |
| `user_passkeys` | `passkeys/` | A user's passkeys (credential id and public key) |
| `saved_events` | `saved/` | The save heart |
| `event_alerts`, `alert_hits`, `alert_held`, `alert_state` | `alerts/` | Saved searches; matches shown in the bell; matches over the daily cap (`accounts.max_hits_per_day`, 15) waiting for room; where the matcher stopped |
| `email_runs`, `mail_switches` | `mail/` | Each send run; the admin's on/off per kind of email |
| `event_views` | `popularity/` | One row per event, visitor (salted hash) and day; pruned after `popularity.keep_days` |
| `plans`, `plan_votes`, `plan_events` | `plans/` | "Who's coming with me?" plans, the answers, the compared events |
| `notification_prefs` | `notifications/` | A user's switch for each notification kind (reminders, prices, answers); no row: all on |
| `notifications_sent` | `notifications/` | What a user was told (reminder offsets, the last price told, plan answers up to when): nothing twice |
| `push_subscriptions` | `push/` | A user's browsers with web push on: push service endpoint, the browser's keys, device, last sent, failures in a row (with it: `event_alerts.push`, `alert_hits.push_sent_at`) |
| `community_events`, `community_uploads` | `community/` | Events posted on `/submit` and their pictures |
| `promote_requests`, `contact_messages` | `promote/`, `contact/` | The `/promote` and `/contact` forms, for the admin's requests tab |

### The bot (`bot/models.py`)

`bot_chats`, `bot_alerts`, `bot_alert_hits`, `bot_state`, `bot_refs`, `bot_reminders`, `bot_watches`,
`bot_channel_posts`, `bot_groups`, `bot_usage`. See [bot](bot.md).

### Admin and the worker

| Table | Package | What it holds |
| --- | --- | --- |
| `config_overrides` | `config_store/` | The admin's settings overrides, one row per saved version; the newest is in force |
| `sponsored`, `sponsored_stats` | `ads/` | Paid placements and their daily views / clicks |
| `home_pins` | `home_pins/` | Events pinned to home rows |
| `event_artwork` | `artwork/` | Drawn cards for events with no picture |
| `worker_state`, `worker_commands` | `worker/` | The worker's heartbeat and state; the admin's commands to it |

## Keys and deletes

Every table has a primary key. Foreign keys with `ON DELETE CASCADE`: `ticket_tiers`, `event_images` and
`deal_changes` to `events`; `plan_votes` and `plan_events` to `plans`; sessions, passkeys, saved events,
alerts, community posts and a user's plan answers to `users` (deleting a user deletes what is theirs; a plan
they created stays, its `owner_id` set to NULL); alert hits and held matches to `event_alerts`; the bot's
tables to `bot_chats` / `bot_alerts`.

`clicks`, `sponsored`, `home_pins`, `plans`, `saved_events`, `event_views` and the alert matches point at
events with no foreign key, on purpose: the event table is rewritten by upserts, and these either outlive
retention or are deleted with the event in code (`db.delete_events`).

## How the schema changes

There are no migration files. `Database.create_schema()` (`db.py`) runs at every start of every process,
under a PostgreSQL advisory lock so one process at a time:

1. waits for the database to answer (`database.startup_wait_s`, 90 s, with backoff), so a deploy that starts
   while PostgreSQL restarts waits instead of crashing;
2. creates missing tables (`create_all`);
3. adds every model column the table lacks (`ALTER TABLE ... ADD COLUMN`, with its default, and `NOT NULL`
   when the model says so and there is a default), and drops `NOT NULL` from a column the model made optional;
4. builds missing indexes; one that cannot be built (say, duplicates under a new unique index) is logged and
   retried at the next start, and the site still starts;
5. sets the `fillfactor` of `events` and `ticket_tiers` (`database.events_fillfactor`,
   `ticket_tiers_fillfactor`, 85), creates the extensions in `database.extensions` (`pg_stat_statements`), and
   makes sure the search index (`search_index.ensure`) exists.

So adding a table, a column or an index needs only the model change. A rename, a type change, a dropped
column or a data backfill is not handled: write it by hand (and run it once in production), or move to
Alembic when that becomes common. Old columns a model no longer has stay in the table untouched.

## Timeouts and the long-read rule

Every connection has server-side limits: `database.statement_timeout_ms` 120,000 (2 minutes),
`lock_timeout_ms` 60,000, `idle_in_transaction_timeout_ms` 300,000 (5 minutes). Pools, retries and write
concurrency: [performance and concurrency](performance-and-concurrency.md).

### Whole-table reads

A read of a whole table (~300k event rows, ~330k image rows) beside 8 running sources is slow: the process
shares one core, so the client reads rows slowly and the 2-minute statement cut-off cancels the query.
This happened again and again in November 2026 (geocoding, the areas pass, `/categories`, IndexNow, the
artwork sweep).

**Rule: a read of a whole table goes through `Database.long_read()`.** It is a read-only session whose
`statement_timeout` and `idle_in_transaction_session_timeout` are `database.long_read_timeout_ms` (600,000,
10 minutes). It holds no row locks, so it blocks no writer. Read and judge inside it; write only the changed
rows afterwards, in a normal session. Users now: the geocoding passes (`geo.py`), the areas pass
(`service.py`), the facet counts behind `/categories` (`api.py`), the IndexNow sitemap read (`indexnow.py`),
the artwork sweep and variant check (`media.py`), the artist-links cache read (`artist_links/lookup.py`), and the artist book's reads at every run's start (`ArtistBook.load` / `profiles`, `artistdb.py`). The regroup has its own longer idle limit,
`database.regroup_idle_timeout_ms` (30 minutes).

## Local PostgreSQL (`localpg.py`)

With `database.url` empty (no `PARTYLINKS_DATABASE__URL`), the app starts an embedded PostgreSQL
(`pgserver`, in `requirements.txt`) in `database.local_dir` (`data/pgdata`), database `local_database`
(`partylinks`), and stops it when the last process using it exits. Nothing to install. Production never
uses it.

- A throwaway database on the same server: `PARTYLINKS_DATABASE__LOCAL_DATABASE=scratch python -m partylinks scrape issta`.
- **Tests** (`tests/conftest.py`): one embedded server per pytest run in a temporary directory (database
  `partylinks_test`), or the server in `PARTYLINKS_TEST_PG_URL` when set. Every test starts from an empty
  database (all tables dropped) and gets its URL through `PARTYLINKS_DATABASE__URL`.
- `scripts/time_matcher.py` times an alert-matcher pass at production size on its own throwaway local database.

See also: [performance and concurrency](performance-and-concurrency.md), [search](search.md) (the `search_v1` column and its indexes).
