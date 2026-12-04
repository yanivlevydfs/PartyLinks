# Running locally

Requirements: Python 3.12+ (the system Python, no virtualenv) and Node.js for the website.

## Backend

```bash
pip install -r requirements.txt              # once, and after dependencies change
set PYTHONPATH=src                           # PowerShell: $env:PYTHONPATH="src"; bash: export PYTHONPATH=src
python -m partylinks serve                   # API + website on http://localhost:8000
python -m partylinks scrape                  # every enabled source, once
python -m partylinks scrape goout zygo       # only these sources
python -m partylinks sources                 # list configured sources
python -m partylinks cleanup                 # run retention now
python -m partylinks chillz-links            # a page of Chillz links to open and save into the inbox
python -m partylinks venue-profiles          # read Eventer's venue catalog (logo, about, links) now
python -m partylinks artists --help          # curate the artist dictionary
python -m partylinks worker                  # the scheduler and the sources (serve starts it when the scheduler is on)
```

Holiday data and pictures, from the repo root, when they change:

```bash
python scripts/fetch_holiday_dates.py        # writes src/partylinks/holiday_dates.json (Muslim / Mimouna dates); once a year
python scripts/holiday_art.py web            # draws web/public/holidays/<key>.webp and <key>-og.webp
```

`holiday_art.py` needs Playwright (a local tool, not a project dependency) and the fonts in
`web/node_modules/@fontsource` (`cd web && npm install`). The Muslim dates are tentative: run
`fetch_holiday_dates.py` again a week before Ramadan and the Eids.

The first start builds `data/geonames-<version>.json` (the GeoNames cities the app uses, read once from
geonamescache's 96 MB of city files, a few seconds); every later start reads only that file.

## Database

PostgreSQL, with nothing to install: with no `PARTYLINKS_DATABASE__URL`, the app starts an embedded
PostgreSQL server (`pgserver`) in `data/pgdata`, database `partylinks` (`localpg.py`), and stops it when the
last process using it exits. A fresh local database is empty: run `scrape` for some events. Tables, schema
changes and the test database: [database](database.md).

The scheduler is **off locally** (`scheduler.enabled: false`), so `serve` never scrapes on its own.
Only Railway scrapes on a schedule. Use `scrape` to run a source by hand.

To try a source without touching your local database, give it a throwaway database on the local
server (created on first use):

```bash
PARTYLINKS_DATABASE__LOCAL_DATABASE=scratch python -m partylinks scrape issta
```

Interactive API docs at `/docs` are off by default (`security.api_docs`).

## Accounts and email locally

Settings and secrets are read from `.env` in the repo root (gitignored; `.env.example` shows the format).
Google sign-in works on localhost when `.env` has `PARTYLINKS_ACCOUNTS__GOOGLE_CLIENT_ID`,
`PARTYLINKS_ACCOUNTS__GOOGLE_CLIENT_SECRET` and `PARTYLINKS_ACCOUNTS__SESSION_SECRET` (and
`PARTYLINKS_ACCOUNTS__ADMIN_EMAILS` to sign in to `/admin` with Google). The OAuth client allows
`http://localhost:8000/auth/google/callback`, so use port 8000. Without those variables sign-in is off: the
site shows no account UI, and the save heart keeps saved events on the device (localStorage `spotx-saved`).

The alert matcher and the welcome, instant and digest emails are scheduler jobs, so with the scheduler off
they never run locally, even with `PARTYLINKS_MAIL__RESEND_API_KEY` set (only the admin's test send would go). To time a matcher pass at production size, on its own throwaway
local database: `python scripts/time_matcher.py [--events 28000] [--alerts 50000] [--new 500]`.

## Tests and lint

```bash
python -m pytest tests/test_<area>.py         # the tests of what you changed
ruff check src tests
uvx pyrefly check src tests --python-interpreter-path "$(python -c 'import sys; print(sys.executable)')"   # type check: 0 errors expected
```

Parser tests run against real pages saved under `tests/fixtures/<source>/`.

The full suite (~2,200 tests) takes about 45 minutes. Run it in the background with its output to a file, not
under a short timeout, and not beside live scans on the same machine. Each test starts from an empty database.

Local checks of the website (Vite, Playwright) use mocked data: no request goes to spotx.fun.

This clone's `.git/hooks/pre-commit` (local, not versioned) checks that a staged `config/settings.yaml`
loads, and runs ruff and pyrefly on the staged Python files.

## Website (React + TypeScript, Hebrew / English)

Stack: Vite, React Router, TanStack Query, zustand, Leaflet. The map draws OpenFreeMap vector
tiles through MapLibre (`@maplibre/maplibre-gl-leaflet`), so labels follow the site language
(`name:he` / `name:en`, then the English or Latin name); raster OSM tiles write each place in its
local script (Lebanon and Syria in Arabic). The RTL text plugin shapes Hebrew labels. The CSP
allows `tiles.openfreemap.org` and `blob:` workers for it.

The footer shows `© <year> SPOTX · All rights reserved · v<short sha> · <build date>`. The SHA is
`RAILWAY_GIT_COMMIT_SHA` (a Docker build arg) on Railway, `git rev-parse HEAD` locally.

```bash
cd web && npm install
npm run dev        # http://localhost:5173, proxies the API on :8000, hot reload
npm run build      # into web/dist
```

`python -m partylinks serve` serves `web/dist`, so **rebuild after every change under `web/`**,
or localhost keeps showing the old site.

## Scripts (repo root)

| Script | Does |
| --- | --- |
| `scripts/check_source.py <name>` | Dry-runs one source and checks it against the new-source checklist; writes nothing |
| `scripts/audit_sources.py` | Audits every enabled source against the checklist ([adding a source](adding-a-source.md)) |
| `scripts/audit_free_prices.py` | Read-only: listings shown free while a paid listing of the same event says otherwise |
| `scripts/run_sources.py` | Starts sources on the live server through `/admin/api/scan`, lists runs and bans (needs the admin token) |
| `scripts/time_matcher.py` | Times an alert-matcher pass at production size on a throwaway local database |
| `scripts/fetch_holiday_dates.py`, `scripts/holiday_art.py`, `scripts/bot_banner.py` | Holiday dates, holiday pictures, the bot's banners |

## Windows shortcuts (repo root)

| File | Does |
| --- | --- |
| `start.bat` | Builds the site if missing, then runs API + site on <http://localhost:8000/> |
| `build.bat` | `npm install` + `npm run build` into `web/dist` |
| `dev.bat` | API in its own window + the Vite dev server on <http://localhost:5173/> |
| `reload.bat` | Rebuilds the site, then serves it with auto-restart on code changes (`serve --reload`) |

## Logs

The same log format is used everywhere (app, uvicorn, access lines), configured under `logging:`.
The default level is **INFO**: server status, source runs, geocoding and warnings. Debug mode (`-v`,
`logging.debug: true` or the switch in `/admin`) adds every HTTP request and the HTTP client's lines
on top.

- **Server status:** a block at startup (version, URLs, database and its size, events, scheduler and
  next job, sources, the evomi proxy host, the municipal proxy host and how many sources use it, admin token
  set or not, logging), then one status line every
  `logging.status_every_minutes` (uptime, events, runs in the last 24 hours, scheduler, clicks), and
  a line at shutdown (`status.py`). Secrets never appear.

- **stdout:** INFO and below.
- **stderr:** WARNING and above.
- **File:** `data/logs/partylinks.log`, today's lines only: the first line of a new day (Israel time) empties it, no copies are kept, and past `logging.file_max_mb` (5 MB) in one day it starts over (`logs._DailyFile`, 4.12.2026).
- **JSON:** `format: json` writes one JSON object per line.

In debug mode each source run logs its exit (`via <host>` or
`via direct connection (no proxy)`).
