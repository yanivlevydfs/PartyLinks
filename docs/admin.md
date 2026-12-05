# Admin console

`/admin` is not linked from the site and is marked `noindex`. All times are in Asia/Jerusalem.

**Sign in** with Google, using an account whose role is `admin` (the owner's is spotxisrael@gmail.com).
Emails listed in `PARTYLINKS_ACCOUNTS__ADMIN_EMAILS` become admins when they sign in, and the **users** tab
can make any account an admin. The site header's account menu shows "⚙️ ניהול האתר / Site admin" to admins.
With the Google session, every change (any method but GET and HEAD) must also carry the header
`X-Requested-With: spotx` and, when the browser sends one, our own `Origin`: the cookie rides along on a
cross-site request, so changes are taken only from our own pages (the console sends the header).
`PARTYLINKS_ADMIN__TOKEN` still works as a fallback: the token is kept for the browser session only. With
neither configured, the console works only from the same machine. An empty token counts as none (an empty
`Authorization` header matched it; security audit 5.12.2026).

## Tabs

In the order the console shows them:

| Tab | What it shows and does |
| --- | --- |
| **overview** | Events (upcoming, total, not on the map, ticket tiers), storage (database, artwork stored), scheduler state and jobs, the worker (alive, heartbeat, up since) with the paused sources and a ▶ resume button for each, the background jobs (next run, pause / resume), events per source and per box office (a multi-site source's sites and tenants), and warnings: no accessibility coordinator, no privacy email, a localhost `site.base_url` |
| **features** | The features built around the listings over the last N days (alerts, saves, views, plans, sign-in, drawn artwork, place info, deal changes): read-only counts (`partylinks/admin_insights`, `GET /admin/api/insights/features?days=`) |
| **quality** | Per source, of its upcoming listings, how many lack a map place, a genre, a venue, a city, a picture, a price, an area: a share that jumps is a scraper that drifted (`GET /admin/api/insights/quality`) |
| **health** | Every source's last 24 hours at a glance: OK, flaky, down, running; per source its runs by status, events of the latest good run, last good run, average time and latest error |
| **clicks** | Ticket-link clicks for the last 1, 7, 30, 90 or 365 days: today, total, daily average, a per-day chart, per seller, per spot on the page, per city, and the top 50 events |
| **searches** | What visitors searched for over a period: today, total, distinct, with no results, per day, the top searches, the ones that found nothing, and the latest |
| **bot** | The Telegram bot's usage counts and what is set up (`GET /admin/api/bot`; see [bot](bot.md)) |
| **users** | Google accounts: sign-ups (total, last 7 and 30 days, per day), digest opt-ins; search by email or name; per user: sign out everywhere, block or unblock, make admin or user, delete (type the email to confirm) |
| **email** | Resend ready or not, from address and digest schedule; on / off for welcome, instant and digest; "send me" a test digest or welcome (to the signed-in admin); preview any user's digest or welcome (sandboxed, nothing sent); the last 20 runs with sent / failed / skipped and the first error |
| **sponsored** | Paid placements: the site-wide switch, search and add events, per pick where it shows (side rails, top of results, or both), rail side and order, campaign end; and the advertiser report (views, clicks, CTR, the part from results) with CSV download |
| **pins** | Home-page pins (`partylinks.home_pins`, Hebrew or English as the site): search any upcoming event, check the home rows it should lead (✓ marks rows it matches by itself; none checked = 🔥 Trending plus every row it matches), optional end date and note; the pins in force with where each shows now, ↑↓ order, edit, unpin. The same picker opens from 📌 on an event page and from ➕ in a home row's head (admins only; the row comes checked). A change shows within a minute (response cache); an event over or deleted drops its pin |
| **submissions** | Events users posted on `/submit` (`partylinks/community`, `/admin/api/community`): approve or reject; every event waits for an admin while `community.auto_publish` is `false` (see [community events](community-events.md)) |
| **requests** | Messages from the /contact form (`/admin/api/contact-messages`) and promotion requests from /promote (`/admin/api/promote-requests`) |
| **sources** | Each source's schedule, next run, last run and found / saved / failed; run now, pause or resume a source (kept across deploys; resume also lifts a run-manager pause); "Run full scan" (every enabled source), "Run selected" (the ticked ones), pause / resume all schedules |
| **priority** | Scan priority (`partylinks/run_priority`, `/admin/api/run-priority`): the rules in force (caps per level, aging, which triggers go first), the run queue now (slots busy per level, each waiting scan with its level, trigger and wait), and per source its level (high / mid / low) beside the `settings.yaml` one. A click saves the level as a config override, applied at once, also to runs already waiting; "Back to file" drops it |
| **runs** | Run history, filtered by source and status, with counts (found, saved, failed, changed, removed) and errors |
| **config** | Overrides of any setting, saved in the database and versioned (see **The config tab** below) |
| **maintenance** | Purge now, database size, locate events missing from the map, count artist links (MusicBrainz matches), recompute areas, banned addresses, count or delete orphan artwork files, logging level (debug on / off), regroup duplicates |

## The config tab

Code: `src/partylinks/config_store/` (server), `web/src/config_store/AdminOverrides.tsx` (the tab),
`/admin/api/config/overrides`.

- **Where:** `config/settings.yaml` (from git, replaced by each deploy) stays the base. The admin's changes are a
  sparse override (only the changed keys), stored in the table `config_overrides`, one row per saved version. The
  newest version is in force; the last 50 are kept (`KEEP_VERSIONS`). Priority: environment variables
  (`PARTYLINKS_*`) > database overrides > `settings.yaml`. Both processes load the overrides at startup.
- **Edit:** the overrides YAML (only the keys you write; a list replaces the file's list whole) and an optional
  note. The table above it shows each overridden key, its value now and the file's value, with "Back to file"
  (`DELETE /key/<dotted.key>`, saved as a new version "reset <key>").
- **Validate** (`POST /validate`): the YAML must be a mapping of known top-level settings; `database` and `admin`
  are locked (environment or file only); file + overrides are then checked exactly as the server loads them (every
  source block against its own model, the time zone, every cron).
- **Save & apply** (`PUT`): validated, stored as a new version, then applied:
  - the web process takes it at once;
  - the worker takes it at once too. With no source running it rebuilds its service and scheduler; with sources
    running (almost always) it puts the new settings into the live service and rebuilds the scheduler, and the
    running runs pick them up at their next event (`ScrapeService.apply_settings`, since 1.12.2026; before that
    the worker answered "waiting for running sources" and a version waited for the next restart);
  - a change to `database` or `api`, or, while sources run, to `scheduler.max_parallel_runs` or `media`, needs a
    restart (`restart_required`). If the worker still does not apply (an older worker during a deploy), `site.*`
    display settings are put in force on the site at once anyway.
  The tab warns when the newest saved version is not in force yet: press Save again.
- **Rollback:** "Load version…" puts an older version's YAML in the editor; Save stores it as a new version.
  Versions are numbered: the run priority of the 9 slow scans was applied in production as config override version 10
  (1.12.2026).
- **Read-only:** `settings.yaml` as deployed, and the settings in use (file + database + environment, secrets
  hidden).

The older file editor routes (`GET/PUT /admin/api/config`, `POST /admin/api/config/apply`, backups of the file,
`admin.keep_backups` 30) still exist in the API, but the tab does not use them: a deploy overwrites the file.

## Actions and their routes

Every route needs an admin (`AdminDep`).

| Tab | Action | Route | What the server does |
| --- | --- | --- | --- |
| sources | Run now | `POST /sources/<name>/run` | Starts that source in the web process (409 when it already runs); one at a time, never in a loop |
| sources | Run full scan / Run selected | `POST /admin/api/scan` | Asks the worker to start every enabled (or the chosen) source; busy ones are reported |
| sources | Pause / Resume | `POST /admin/api/jobs/<name>/pause\|resume` | Sets or clears `paused:<name>` (survives deploys) and pauses the job; resume also lifts a run-manager pause |
| sources | Pause / Resume all schedules | `POST /admin/api/scheduler/pause\|resume` | Every job, until the next restart |
| overview | ▶ (paused source), job Pause / Resume | `POST /admin/api/jobs/<id>/...` | As above; background jobs (retention...) until the next restart |
| priority | A level, Back to file | `PUT /admin/api/run-priority/<name>` | Saves a config version and applies the level at once, also to waiting runs |
| config | Validate, Save & apply, Back to file | `/admin/api/config/overrides` | See **The config tab** |
| maintenance | Purge expired now | `POST /maintenance/retention` | Retention now: past events, their artwork, old runs |
| maintenance | Locate missing events | `POST /admin/api/maintenance/geocode` | Geocodes events without coordinates |
| maintenance | Count artist links | `POST /admin/api/maintenance/artist-links` | MusicBrainz matches of upcoming artists |
| maintenance | Recompute areas | `POST /admin/api/maintenance/areas` | Every event's area from its place |
| maintenance | Regroup duplicates | `POST /admin/api/maintenance/regroup` | One dedup pass ([dedup](dedup.md)) |
| maintenance | Orphan files: Count / Delete | `POST /admin/api/maintenance/orphans?dry_run=` | The artwork sweep ([artwork](artwork.md)) |
| maintenance | Banned addresses: lift | `POST /admin/api/bans/lift` | Lifts a ban |
| maintenance | Logging on / off | `POST /admin/api/logging` | Debug logging in this process until restart |
| users | Sign out, block, unblock, role, delete | `/admin/api/users/<id>/revoke\|block\|unblock\|role`, `DELETE` | As named |
| email | Switches, test, preview | `/admin/api/email/switches`, `/email/test`, `/email/preview` | Welcome / instant / digest on or off; a test to the signed-in admin; a sandboxed preview |
| sponsored | Switch, picks, report | `/admin/api/sponsored...` | Paid placements and their stats |
| pins | Pin, edit, order, unpin | `/admin/api/home-pins...` | Home-page pins |
| submissions | Approve, reject, delete | `/admin/api/community/<id>/approve\|reject`, `DELETE` | Moderation of posted events |

Read-only data: `/admin/api/overview`, `/admin/api/clicks`, `/admin/api/searches`, `/admin/api/insights/features`,
`/admin/api/insights/quality`, `/admin/api/bot`, `/admin/api/users/stats`, `/runs`, `/sources`, `/admin/api/bans`,
`/admin/api/contact-messages`, `/admin/api/promote-requests`.

## Run manager (`runs/health.py`)

At most `scheduler.max_parallel_runs` sources run at once (6 in the file, 8 in production); the rest wait in a
queue, taken by scan priority (high, mid, low; low at most 3 at once; see the **priority** tab). After every
scheduled run or retry the run manager judges it. A bad run is `failed`, `blocked`, found no events, or found
under `low_count_ratio` (30%) of the usual count (the median of the last 5 good runs, for sources usually
finding `low_count_min_usual` (10) or more), or had more than `max_failure_ratio` (15%) of its items fail
(at least `failure_min`, 5): the site's markup changed and items stop parsing (schema drift). Every item
passes `ScrapedEvent` validation (pydantic) before it is saved, so a malformed item is skipped, never
stored half-read. A bad run is run again after each of
`scheduler.retry_after_minutes` (15 min, 1 h, 3 h). Still bad after the last retry, the source is paused
(`paused:<source>` in the `flags` table, so it survives deploys) and the admins in
`PARTYLINKS_ACCOUNTS__ADMIN_EMAILS` get an email (when Resend is set up). An admin's own "run now" never
counts as a strike, and any healthy run unpauses the source: fix it, then run it now. A paused source is
still tried at each of its cron times (a "probe" run: no strike, no email), so a site that was only down
unpauses by itself once it answers again.

## Bans

**Bans are off** (`security.bans: false`, the owner's call on 26.11.2026: a check's reloads banned the
owner's own address for an hour); rate limits still answer `429`. When on, repeated failed attempts
(probes, wrong admin tokens, rate-limit hits) ban an IP for `ban_minutes` (60), in memory (a deploy lifts
every ban). Requests with the valid admin token are not rate limited, but a banned IP
is refused even with the token. To lift a ban:
`railway run --service web -- python scripts/run_sources.py --unban [ip]` from another network (`railway
run` runs the script on this machine with the service's variables), or inside the server (`railway ssh
--service web`, then `PARTYLINKS_URL=http://localhost:$PORT python scripts/run_sources.py --unban`);
`--bans` lists them.

## Checking a source

To see whether a source is working in production:

1. Open **runs** and filter by the source.
2. Read the status:
   - `success`: everything was read.
   - `partial`: some events failed, and the run lists them.
   - `failed`: an error stopped the run.
   - `blocked`: the site refused us.
3. A source that stays bad is paused by the run manager: the **overview** lists it. Fix it, then
   **run now** (a healthy run resumes it) or **resume** it in **sources**.

Railway's logs show whether a run went through the proxy (`via <host>`).
