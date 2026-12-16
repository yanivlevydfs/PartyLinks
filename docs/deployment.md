# Deployment (Railway)

Production runs on Railway, in the `PartyLinks` project, environment `production`: the `web` service (the
site, the API and the scraping worker), the `Postgres` service and the `vpn` service ([Israeli VPN](vpn.md)).
**Every push to `master` deploys `web` automatically.**

The repo ships the files Railway uses:

- **`Dockerfile`:** builds the website (Node 22), then a Python 3.12 image that runs `python -m partylinks serve`
  as a non-root user. `serve` starts the web process, which starts the worker process (see
  [architecture](architecture.md), "Processes"). JSON logs, `TRUSTED_PROXIES ["*"]` (the visitor is
  X-Real-IP / CF-Connecting-IP; a loopback or non-address value there is ignored, so no header makes a request
  local and skip bans and limits: security audit 5.12.2026), `MALLOC_ARENA_MAX=2`.
- **`railway.json`:** Dockerfile build, `/health` check (120 s), one replica, restart on failure (5 tries),
  overlap 0 s, draining 30 s. Railway reads it on every deploy. **Keep it:** Railway calls this "Config as
  Code" deprecated, but a deploy without it (28.10.2026) was built with Railpack instead of the Dockerfile and
  failed. Moving off it: try on a separate Railway environment first, never on production.
- **`.railway/railway.ts`:** the same settings as Railway's Infrastructure as Code, plus the volume and the
  domains. See [.railway/README.md](../.railway/README.md). A push does not apply it.

## Setup

1. Create a project from this repo (Railway picks up `railway.json`).
2. **Add a PostgreSQL service** and set `PARTYLINKS_DATABASE__URL` (below). Schema: [database](database.md).
3. **Add a volume mounted at `/app/data`.** It holds the images, the page-cache snapshot and the caches
   (weather, `geonames-<version>.json`). Without it every deploy starts empty.
4. Set the variables below.
5. Generate a domain (Settings → Networking). The app listens on Railway's `$PORT`.
6. **Google sign-in (optional):** in Google Cloud, an OAuth client of type "Web application" with the redirect
   URIs `https://spotx.fun/auth/google/callback` and `http://localhost:8000/auth/google/callback` (scopes
   `openid email profile`). Without its variables sign-in is off (see [accounts](accounts.md)).
7. **Email (Resend):** verify the sending domain `spotx.fun` at Resend (SPF and DKIM records) and set
   `PARTYLINKS_MAIL__RESEND_API_KEY` (a send-only key is enough). Emails go from `SPOTX <events@spotx.fun>`,
   a sender with no inbox; replies go to `contact@spotx.fun`. Without the key no email is sent.

Keep **one replica**: one container runs the web process and the worker (the response cache lives in the web
process). The data is in PostgreSQL (database `railway`, daily backups on that service). Each process has its
own pool (`database.pool_size` + `max_overflow`, 40 each, 80 of Postgres' 100).

## After a deploy

Every deploy restarts both processes. Pushes are batched for this reason:

- **The site.** The caches start from the snapshot of the hottest pages (`api.cache_snapshot_dir`, written at
  shutdown) and `api.WARM_PATHS` are built in the background (the home page, `/events/rails?compact=true`,
  `/categories`, `/stores`, the sitemap and more). Until a page is built, it is slow or answers `503` with
  `Retry-After` (`CacheBusy`); this can last 10-15 minutes or more. Caches, pools and concurrency:
  [performance and concurrency](performance-and-concurrency.md).
- **Pages from before it.** Every build renames the files in `/assets/`. Each start copies its own to
  `api.old_assets_dir` (on the volume), and the site serves from there what the running version lacks, for
  `api.old_assets_days` (30) after the last version that had it (`partylinks.old_assets`, 16.12.2026). A tab left
  open, or a copy Google kept, still finds its scripts; they got 410 before.
- **The minute without a site.** Two versions cannot hold the volume, so the old one ends before the new one starts. What
  the code adds is kept short (16.12.2026): the worker ends within 10 s, `src/` is compiled in the build, and the
  ownership walk over the volume runs 10 minutes after the start (before it only when `data/` is not `app`'s).
  Right after the start, look for `startup watch:` in the log.
- **The sources.** Running scans are cut. The worker resumes them and starts the overdue ones by run priority,
  the first 5 minutes after start (`scheduler.startup_delay_seconds`). See [scheduler](scheduler.md).
- **The `vpn` service** is not redeployed by a push (only by `railway up`, see [vpn](vpn.md)).

## Variables

| Variable | Purpose |
| --- | --- |
| `PARTYLINKS_DATABASE__URL` | `${{Postgres.DATABASE_URL}}` (private network; the driver is set in code). Required: without it the app looks for the local embedded server |
| `PARTYLINKS_SCHEDULER__ENABLED=true` | Turns scraping on (it is off in `settings.yaml`, so localhost never scrapes) |
| `PARTYLINKS_SCHEDULER__RUN_ON_STARTUP` | **Unset (false).** `true` runs every source at each start: the runs queued ~10 h after every deploy and scheduled runs were skipped (17.11.2026). Restarts are covered without it (resumed and overdue runs) |
| `PARTYLINKS_SCHEDULER__MAX_PARALLEL_RUNS=8` | Sources running at once (default 6). Each slot adds memory (cost) and OOM risk on the 12 GB limit (29.11.2026: OOM at ~11.65 GB), so 8, not more |
| `PARTYLINKS_ADMIN__TOKEN` | A long random string for the admin console and the mutating API |
| `PARTYLINKS_HTTP__SOURCE_PROXY` | evomi's proxy pool (USA). A comma-separated list is a failover pool. See below |
| `PARTYLINKS_HTTP__ISRAEL_PROXY` | Fixed Israeli proxies added to the free list for `israel_proxy: true` sources |
| `PARTYLINKS_HTTP__ISRAEL_VPN` | `http://vpn.railway.internal:8888`, our Israeli VPN (the `vpn` service). Production only |
| `PARTYLINKS_HTTP__MUNICIPAL_PROXY` | The paid static Israeli proxy, `http://user:pass@host:port`. A secret: only in Railway, never in git. Production only |
| `PARTYLINKS_ACCOUNTS__GOOGLE_CLIENT_ID`, `..._GOOGLE_CLIENT_SECRET` | The Google OAuth client |
| `PARTYLINKS_ACCOUNTS__FACEBOOK_APP_ID`, `..._FACEBOOK_APP_SECRET` | The Meta app (Facebook Login; see [accounts](accounts.md)) |
| `PARTYLINKS_ACCOUNTS__SESSION_SECRET` | Signs the sign-in state cookie and the unsubscribe links (changing it breaks every unsubscribe link already sent) |
| `PARTYLINKS_ACCOUNTS__ADMIN_EMAILS` | JSON list of emails made admins on sign-in |
| `PARTYLINKS_MAIL__RESEND_API_KEY` | Resend API key; without it no email is sent |
| `PARTYLINKS_BOT__TELEGRAM_TOKEN`, `PARTYLINKS_BOT__TELEGRAM_WEBHOOK_SECRET` | The Telegram bot (see [bot](bot.md)) |
| `PARTYLINKS_SITE__BASE_URL` | Only for a custom domain; otherwise `https://$RAILWAY_PUBLIC_DOMAIN` is used |
| `PARTYLINKS_SECURITY__ALLOWED_HOSTS` | Host names the site answers to, e.g. `["spotx.fun","www.spotx.fun"]` |
| `PARTYLINKS_SOURCES__<NAME>__HTTP__HEADERS` | Secret headers for one source (e.g. an access key a site gave us) |

Keep secrets in Railway variables or `.env`, never in `settings.yaml`. The allowed hosts in `settings.yaml`
include `healthcheck.railway.app`; without it Railway's deploy health probe is refused and no deploy goes live.

## Proxies and the Israeli exits

Sites must never see the server's own IP, and many Israeli sites refuse every IP abroad. There are four exits,
chosen per source in `config/settings.yaml` (code: `BaseScraper.__init__` in `src/partylinks/scrapers/base.py`):

| Exit | What it is | Setting | Who uses it |
| --- | --- | --- | --- |
| evomi pool | Paid rotating proxies, USA | `http.source_proxy` | Every source with `proxied: true` (the default) |
| Free Israeli proxies | A public list, refreshed every 30 minutes (`http.israel_proxy_feed`), mostly dead | `http.israel_proxy` (+ feed) | Sources with `israel_proxy: true` |
| Our VPN | CyberGhost Israel through our `vpn` service, a datacenter IP in Israel | `http.israel_vpn` | Sources with `vpn: true` (29), and the last exit of every other proxied source |
| Municipal proxy | One paid **static Israeli** proxy (bought 30.11.2026), paid by the byte | `http.municipal_proxy` | Only what sets `municipal_proxy: true` (below) |

### The order of routes

- **`vpn: true`:** the VPN only. No free proxies, no evomi.
- **`israel_proxy: true`:** the free Israeli proxies (the one that worked last first), then the evomi pool, then
  the VPN.
- **`proxied: true` (default):** the evomi pool, then the VPN. The VPN is used when the proxies fail with a
  500 (evomi's exit cannot reach the site).
- **`proxied: false`:** a direct connection, the evomi pool kept in reserve for when the site rations our IP.
- **`municipal_proxy: true`:** the municipal proxy first, then the source's own route as above (a direct
  source: its direct connection).

### The municipal proxy (`http.municipal_proxy`)

Set only on Railway, as `PARTYLINKS_HTTP__MUNICIPAL_PROXY` (unset locally: every route stays as it was). It
goes first for:

- **beitberl** (`municipal_proxy: true`): direct times out, the VPN's exit is banned.
- **holon** (`municipal_proxy: true` in its block). No other route answered it (the run was paused, blocked);
  through the proxy it read 89 listed, 58 events in 6 s on 30.11.2026. Behind it: holon's own route, the free
  Israeli proxies, evomi, the VPN.
- **11 munievents sites** (`municipal_proxy: true` on the site's line under `munievents.sites`): rosh-haayin,
  ariel, nahariya, lod, oryehuda, arraba, gvanim-ariel, shomron, rng, mvhr, efrat. These are the sites the VPN
  gets 502 on. Each of them gets its own client (`BaseScraper.via_municipal_proxy`), so the other munievents
  sites never touch the paid IP. Behind it: munievents' own route, the VPN.

**What it reaches.** holon, yes. The 11 munievents sites: on 30.11.2026 none answered through it either
(CONNECT timeout, 502, RemoteProtocolError, ReadTimeout); they stay switched on in case they come back.

**Failing over.** On the municipal proxy a request gets 10 s to connect and `municipal_proxy_timeout_seconds`
(20) to read, with no retries; a site that does not answer moves to the source's own route at once. A connection
the proxy cuts mid-way (curl 56 "Connection closed abruptly") goes through it again, up to
`MUNICIPAL_CUT_RETRIES` (2) times a run, before that: beitberl's next GETs through it answered (3.12.2026), and
its own route, the VPN, is banned. A 500 / 502
from the proxy is that one site's answer, not a dead proxy. The proxy itself down (407, or its address refusing
the connection) is logged once as a WARNING and left by every source for `municipal_proxy_dead_seconds` (1800),
on their own routes meanwhile (kept in memory: a restart tries it again).

**Secrets in logs.** Proxy credentials are removed from log lines, run failures and errors (`base.redact`);
logs show the proxy's host only.

**Startup status.** The startup block in the log (`status.py`) has a `proxy` line (the evomi hosts) and a
`municipal` line: the municipal proxy's host and how many enabled sources use it (a source counts once, holon
and munievents make 2), or `none`.

### How the three Israeli exits differ

| | Free Israeli proxies | Our VPN | Municipal proxy |
| --- | --- | --- | --- |
| Cost | Free | CyberGhost subscription + the `vpn` service | Paid by the byte |
| IP | Changing home and server IPs | One CyberGhost datacenter IP in Israel | One static Israeli IP |
| Reliability | Mostly dead | Up, reconnects itself | Up; some municipal sites still don't answer it |
| Used by | `israel_proxy: true` | `vpn: true`, and every proxied source's last exit | `municipal_proxy: true` only |

## Dependencies

`requirements.lock` pins every package for the Linux image. After changing dependencies in `pyproject.toml`
(and `requirements.txt` for local installs), regenerate it:

```bash
uv pip compile pyproject.toml --python-version 3.12 --python-platform linux -o requirements.lock
```

## Logs

Logs are JSON lines on stdout (`level`, `logger`, `message`), with warnings and errors on stderr, so Railway's
log filters work. A source run's debug line names its exit (`via <host>` or `via direct connection (no proxy)`).
