# Deployment (Railway)

Production runs on Railway, in the `PartyLinks` project and `web` service. **Every push to `master`
deploys automatically.**

The repo ships two files Railway uses:

- **`Dockerfile`:** builds the website, then runs the API, the scheduler and the site in one
  container, as a non-root user.
- **`railway.json`:** Dockerfile build, `/health` check (120 s), one replica, restart on failure (5
  tries), overlap 0 s, draining 30 s. Railway reads it on every deploy. **Keep it:** Railway calls this
  "Config as Code" deprecated (it works until 2026-12-01, unverified), but a deploy without it (2026-10-28) was built
  with Railpack instead of the Dockerfile and failed. Moving off it is on hold; try it on a separate
  Railway environment first, never on production.
- **`.railway/railway.ts`:** the same settings as Railway's Infrastructure as Code, pulled from the live
  service and applied once (`railway config plan` reports it up to date), plus the `/app/data` volume, the
  domains and the variables (`preserve()`: values stay in Railway, never in git). Field names follow the
  SDK's types (`node_modules/railway/dist/index-*.d.ts`, `BuildConfig` / `DeployConfig`).

  Change it, then `railway config plan` (read-only, shows the diff) and `railway config apply`.
  A push alone does not apply it. The SDK is the root `package.json` dev dependency (`npm install`).
  On Windows the SDK checks the CLI through `$env:_`: in PowerShell first
  `$env:_ = "$env:APPDATA\npm\node_modules\@railway\cli\bin\railway.exe"`.

## Setup

1. Create a project from this repo (Railway picks up `railway.json`).
2. **Add a PostgreSQL service** and set `PARTYLINKS_DATABASE__URL` (below).
3. **Add a volume mounted at `/app/data`.** It holds the images and the caches (weather, `geonames-<version>.json`: the GeoNames cities, built once per
   library version). Without it every deploy starts empty.
4. Set the variables below.
5. Generate a domain (Settings → Networking). The app listens on Railway's `$PORT`.
6. **Google sign-in (optional accounts):** in Google Cloud, an OAuth client of type "Web application" with
   the redirect URIs `https://spotx.fun/auth/google/callback` and `http://localhost:8000/auth/google/callback`
   (scopes `openid email profile`). Its id and secret go into the `PARTYLINKS_ACCOUNTS__*` variables. Without
   them sign-in is off and the site shows no account UI (see [accounts](accounts.md)).
7. **Email (Resend):** verify the sending domain `spotx.fun` at Resend (its SPF and DKIM DNS records) and set
   `PARTYLINKS_MAIL__RESEND_API_KEY` (a send-only key is enough). Emails go from `SPOTX <events@spotx.fun>`,
   a sender with no inbox; replies go to `contact@spotx.fun`. Without the key every email is off.

Keep **one replica**: one container runs the web process and the scraping worker it starts (see
[architecture](architecture.md), "Processes"); the response cache and the bans live in the web process.
The data is in PostgreSQL (the `Postgres` service, database `railway`; daily backups on that service).
Each process has its own pool (`database.pool_size` + `max_overflow`, 40 each, 80 of Postgres' 100).

**After a deploy** the caches start empty: the web process builds the busiest pages and answers in the
background at startup (`api.WARM_PATHS`: the home page, `/events/rails?compact=true`, the map's query,
`/categories`, `/ticket-sites`, the sitemap and more), and the worker restarts the sources (interrupted runs
resume, overdue ones start `scheduler.startup_stagger_seconds` (20) apart). Until then pages are slow or answer `503` with
`Retry-After` (`seo.page`, `CacheBusy`), so batch pushes.

## Variables

| Variable | Purpose |
| --- | --- |
| `PARTYLINKS_DATABASE__URL` | `${{Postgres.DATABASE_URL}}` (private network; the driver is set in code). Required: without it the app looks for the local dev server and stops |
| `PARTYLINKS_DATABASE__SERIALIZE_WRITES` | `true` queues writers one at a time (default `false`: concurrent writers) |
| `PARTYLINKS_SCHEDULER__ENABLED=true` | Turns scraping on (it is off in `settings.yaml`, so localhost never scrapes) |
| `PARTYLINKS_SCHEDULER__RUN_ON_STARTUP` | **Unset (false).** `true` runs every source once at each start: with 6 run slots the ~130 runs queued ~10 h after every deploy and scheduled runs were skipped ("maximum number of running instances", 84 sources claimed, 2026-11-17). Restarts are covered without it: interrupted runs resume and overdue ones start (`scheduler.resume_overdue`) |
| `PARTYLINKS_SCHEDULER__MAX_PARALLEL_RUNS=8` | Sources running at once (default 6). Memory: 3.6 GB avg, 4.2 GB max of the 8 GB limit at 6 (Nov 2026); each slot adds RAM (cost) and OOM risk, so 8, not more. 6 slots ran ~12 runs an hour, under the ~133 sources x 2 a day the crons ask for: the queue never emptied (45 still waiting 2.5 h after a deploy, 2026-11-17) |
| `PARTYLINKS_ADMIN__TOKEN` | A long random string for the admin console and the mutating API |
| `PARTYLINKS_HTTP__SOURCE_PROXY` | Proxy every source goes through, so sites never see the server's IP. A comma-separated list is a failover pool: a source moves to the next URL only when the proxy itself fails. A source can opt out with `proxied: false` |
| `PARTYLINKS_HTTP__ISRAEL_PROXY` | Israeli proxies, a comma-separated list, tried first by sources with `israel_proxy: true` (`source_proxy` is the last resort) |
| `PARTYLINKS_HTTP__ISRAEL_VPN` | Our Israeli VPN, `http://vpn.railway.internal:8888` (the `vpn` service, `vpn/`). Sources with `vpn: true` go out through it and nothing else. Production only: unset on localhost, where `vpn: true` sources take their usual path. See [Israeli VPN](vpn.md) |
| `PARTYLINKS_ACCOUNTS__GOOGLE_CLIENT_ID` | The Google OAuth client id |
| `PARTYLINKS_ACCOUNTS__GOOGLE_CLIENT_SECRET` | Its secret |
| `PARTYLINKS_ACCOUNTS__FACEBOOK_APP_ID` | The Meta app id (Facebook Login; see [accounts](accounts.md#facebook-login)) |
| `PARTYLINKS_ACCOUNTS__FACEBOOK_APP_SECRET` | Its secret |
| `PARTYLINKS_ACCOUNTS__SESSION_SECRET` | A long random string: signs the sign-in state cookie and the unsubscribe links (changing it breaks every unsubscribe link already sent) |
| `PARTYLINKS_ACCOUNTS__ADMIN_EMAILS` | JSON list of emails made admins on sign-in; they also get the run manager's "source paused" emails |
| `PARTYLINKS_MAIL__RESEND_API_KEY` | Resend API key; without it no email is sent |
| `PARTYLINKS_SITE__BASE_URL` | Only for a custom domain; otherwise `https://$RAILWAY_PUBLIC_DOMAIN` is used |
| `PARTYLINKS_SECURITY__ALLOWED_HOSTS` | Host names the site answers to, e.g. `["spotx.fun","www.spotx.fun"]` |
| `PARTYLINKS_SOURCES__<NAME>__HTTP__HEADERS` | Secret headers for one source (e.g. an access key a site gave us) |

Keep secrets in Railway variables or `.env`, never in `settings.yaml`.

The allowed hosts in `settings.yaml` include `healthcheck.railway.app`. Without it, Railway's
deploy health probe is refused and no deploy goes live.

## Dependencies

`requirements.lock` pins every package for the Linux image. After changing dependencies in
`pyproject.toml` (and `requirements.txt` for local installs), regenerate it:

```bash
uv pip compile pyproject.toml --python-version 3.12 --python-platform linux -o requirements.lock
```

## Logs

Logs are JSON lines on stdout (`level`, `logger`, `message`), with warnings and errors on stderr,
so Railway's log filters work. Each source run logs whether it went through the proxy (`via <host>`).
