# API

FastAPI, served by the same process as the website.

- **Times:** stored in UTC and returned with their offset.
- **Local fields:** dates and weekdays are in Asia/Jerusalem.
- **Interactive docs:** `/docs` is off by default (`security.api_docs`).

## Public

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/events` | Events, one per duplicate group. Filters below; `sort` (`start_at`, `-start_at`, `min_price`, `-min_price`, `-last_seen_at`, `-group_size`; no price is last both ways), `page` (at most `api.max_page`, 40), `page_size` (max 50) |
| GET | `/events/sponsored` | The paid side rails (placement `rails` or `both`): `right` and `left`, each in the admin's order. Empty while the admin's sponsored switch is off. `Cache-Control: no-cache`: an admin's change shows on the next request |
| POST | `/events/sponsored/hit` | One `view` or `click` of a paid placement, `where` = `rails` (default) or `results`, for the advertiser report. Only placements on show count |
| GET | `/events/rails` | Every home-page row (`home_rails.rows`, plus the smart rows and the coming holiday's row) in one cached response: `rails` (row key -> cards), `holiday` (the holiday the `holiday` row is about), `art` (row key -> its banner name, `web/public/holidays/<art>.webp`). `?compact=true` (what the site asks for, and what the home page's server-rendered `<head>` preloads, `seo.HOME_RAILS_URL`) sends each event once: `events` (id -> card), `rails` (row key -> ids), `pinned` (row key -> pinned ids), `holiday`, `art` |
| GET | `/holidays/list` | The coming Israeli holidays (`partylinks/holiday_pages`), soonest first: `key`, `he`, `en`, `start` / `end` (local dates, eve to last day), `genre` (a season holiday: only that genre's events), `events`, `page` (enough events for `/holiday/<key>`) |
| GET | `/events/map` | Every matching event with coordinates at once (same filters, no paging), plus a count of events without a place |
| GET | `/events/cards?ids=` | Cards for up to 100 event ids (upcoming only; each group's primary). The save heart's list on the device when Google sign-in is not configured |
| GET | `/events/{id}` | One event by id (`<source>:<source_event_id>`) or slug: tickets with live status, images, other listings (`alternatives`), the latest deal changes, `likes` / `views` / `watching`, `description_layout` (the description as `blocks`: paragraphs, headings, lists; `collapse`) (opening it counts a view; cards in every list carry `likes` / `views`) |
| GET | `/go/{id}` | Redirect (302) to the seller's page, UTM-tagged and counted (crawlers are not counted). `?at=` is where on our page it was clicked; `?link=N` picks one of a posted event's ticket links. Rate-limited per IP (see [ticket links](ticket-links.md)) |
| GET | `/changes` | Deal-change feed, newest first: `since` (default last 24 hours), `kind` (e.g. `price_down`), `source`, `limit` |
| GET | `/categories` | Counts per genre, date, weekday, time slot, entry type, venue, city, lineup, event type, source |
| GET | `/images/{id}` | Stored artwork: the 960px WebP copy (originals are deleted once converted); the original only for pictures that can't be converted. Cached a year (`immutable`) |
| GET | `/images/{id}/{640\|960}.webp` | The artwork resized to that width as WebP (640 cards, 960 the event page; `1280.webp`, the old size, serves the 960), cached a year (`immutable`). Until the copy exists: the original, cached an hour |
| GET | `/artwork/{id}`, `/artwork/{id}/{640\|960\|1280}.webp` | Drawn cards for events with no picture (see [artwork](artwork.md)) |
| GET | `/images/{id}/mail-{1104x552\|224x168}.jpg`, `/artwork/{id}/mail-….jpg` | For emails: the picture center-cropped to that size as JPEG (mail apps don't crop or reliably draw WebP). Made on first request, kept in `<media>/_mail/`, cached a week |
| POST | `/plans` | "Who's coming with me?": a new plan for an event (`{"event_id": id or slug}`). Returns its `id`; the link to send is `/plan/{id}` (server-rendered for WhatsApp's preview, never indexed) |
| GET | `/plans/{id}` | The plan's events (`event` = option one, `options` = all of them) and every answer (`id`, `name`, `answer` = `yes` / `maybe` / `no`, `picks`, `ride`, `seats`, `note`), `max_options` and `decision` (`event_id`, `meet_time`, `meet_place`, or null). The header `X-Plan-Voter: <voter key>` marks this browser's own answer (`mine`); keys are never returned |
| POST | `/plans/{id}/events` | "Which party?": another event of the same day to compare (`{"event_id": id or slug}`; another day: 422), up to `plans.max_options` (4) per plan (409); anyone with the link |
| DELETE | `/plans/{id}/events/{event_id}`, `/plans/{id}/votes/{vote id}` | The creator (signed in) removes an added event or an answer (spam); others 403 |
| PUT / DELETE | `/plans/{id}/decision` | "We're going to X": the creator sets `{"event_id": one of the plan's, "meet_time"?: "21:30", "meet_place"?}` or clears it |
| PATCH | `/plans/{id}` | Rename the group (`{"name"}`), its creator only (signed in) |
| POST | `/plans/{id}/votes` | Answer or change an answer: `{"voter": key, "name", "answer", "picks"?: [event ids of the plan], "ride"?: "drive" \| "need", "seats"?: 1–8, "note"?: up to 60 characters ("" clears it)}`. One answer per voter key, at most 60 per plan (409). Not coming: no picks, no ride. A plan is deleted with its own event; a compared event that is over just leaves the options. Code: `partylinks/plans/`, `web/src/plans/` |
| GET | `/posts`, `/posts/{slug}` | Blog posts as JSON; a post's live lists each say how many cards they show now (`shown`), so the page holds that many places |
| GET | `/site` | Also embedded in every server-rendered page (`<script id="site-data">`), seeding the app's first paint. Site name, base URL, the contact, accessibility and privacy addresses (encoded; the site reveals them on a click), `accounts` (any sign-in configured) and `providers` (the sign-in buttons), `telegram` (the bot's name), `card_sources_shown`, `passkey_offer_days`, `web` (the site's tunable numbers), `hero_titles` (the home headline by hour, `site.hero_titles`) |
| GET | `/auth/google/login?next=`, `/auth/google/callback` | Sign in with Google (server redirect). Only when sign-in is configured; 10 requests a minute per IP |
| GET | `/auth/facebook/login`, `/auth/facebook/callback` | Sign in with Facebook (see [accounts](accounts.md)) |
| POST | `/auth/facebook/deletion` | Meta's data-deletion callback |
| POST | `/api/passkeys/login/options`, `/api/passkeys/login/verify` | Sign in with a passkey |
| GET / POST | `/api/email/unsubscribe?t=` | An email's unsubscribe link: GET shows a confirm page (changes nothing), POST unsubscribes (also RFC 8058 one-click). `t` is a signed `{user, kind}`, kind `digest`, `instant` or `all` |
| POST | `/api/contact` | The /contact form, no sign-in: `{name, email, subject?, page? (http/https), message, lang}` saved in `contact_messages` for the admin's "requests" tab (`/admin/api/contact-messages`: list, PATCH status, DELETE); nothing is emailed. `201` saved, `404` off (`contact.enabled`). Our pages only (`X-Requested-With: spotx`), hidden `website` field for bots. Code: `partylinks/contact/`, `web/src/contact/` |
| GET | `/search/suggest?q=&limit=` | Artists and venues matching what was typed in the search box, busiest first (up to 10) |
| GET | `/ticket-sites` | The ticket sites events come from, with how many upcoming events each sells (the /stores page) |
| GET | `/locate?lat=&lng=` | Region and city of a point ("near me"); outside Israel `country` and `abroad_city` |
| GET | `/cities-index`, `/landing-info?path=` | Every city with a page, by country; a landing page's title, intro and related links; a venue's `venue_logo` and `venue_links`, an artist's `artist_profile` (name, kind, genre, photo, ticket site's page) |
| GET | `/top/list` | This week's top (`partylinks/weekly_top`, the /top page) |
| GET | `/events/{id}/evening?budget=` | "Plan the evening": places near the event open before and after it (`partylinks/evening`) |
| GET | `/artists/similar?name=`, `/artists/tags` | "If you liked X" (`partylinks/similar`); the artist filter's tags |
| GET | `/facets/venues`, `/facets/artists` | The venue and artist indexes, paged and searchable |
| GET | `/places/categories`, `/places/info/{id}` | The places hub's categories; a place's hours, booking and details (with the source's own FAQ, `faq`, when it has one: HappyTLV) |
| GET | `/weather?lat=&lng=`, `/weather/many?p=` | Forecast slots (MET Norway) for one place or a page of cards |
| GET | `/venue-logos/{key}.webp`, `/artist-photos/{key}.webp` | Venue logos (Eventer's venue profiles) and artist photos, stored here as WebP; never the source site's URL |
| GET | `/e/{code}`, `/v/{code}`, `/a/{code}` | Server-rendered event, venue and artist pages by their 8-character codes (`shortlinks.py`, `page_codes.py`). `/event/{ref}`, `/venue/{name}`, `/artist/{name}` answer 301 to them |
| GET | `/llms.txt`, `/llms-full.txt`, `/llms/events/{YYYY-MM-DD}.md`, `/llms/city/{key}.md`, `/llms/genre/{genre}.md`, `/llms/pages.md` | Upcoming events (and every landing page) as Markdown for AI assistants (`llms_feed.py`, see [SEO and blog](seo-and-blog.md)) |
| GET | `/blog`, `/blog/{slug}`, `/blog/{slug}.md`, `/blog/category/{key}`, `/blog/rss.xml` | The magazine: pages, each post as Markdown, RSS |
| GET | `/robots.txt`, `/sitemap.xml`, `/sitemap-{part}.xml` | Crawlers |
| HEAD | Public pages and files | As their GET, without the body (`head_requests.py`). Not for GETs that count or write (`/go/`, `/events`, `/auth/`, `/api/`, `/weather`): a new one goes into its `AS_IS` list |
| GET | `/community/events/{id}`, `/community/uploads/{id}.webp`, `/community/uploads/{id}/{width}.webp` | A posted event's page and pictures |
| GET | `/health` | Liveness and readiness: database, scheduler, per-source freshness, config errors |

### `/events` filters

`source`, `genre`, `artist`, `venue`, `venue_slug`, `city`, `in_target_city`, `abroad` (events
abroad instead of in Israel), `country` (ISO code), `anywhere` (Israel and abroad together), `entry_type` (`free` / `paid` / `free_and_paid`), `free_entry` (free
right now, honouring "free until" times), `sold_out`, `discount`, `day_of_week`, `time_slot`,
`area`, `region`, `weekend`, `date` (one local date), `row` (a home row's key: every event it is about), `open_now` (started and not over yet), `date_from`, `date_to`, `min_price`, `max_price`, `q` (text search),
`upcoming` (default true), `include_duplicates` (every listing instead of one per event). The clauses
come from `build_event_filters` in `api.py`, a module-level function the alert matcher calls too.

`sponsored=true` (the site's own event lists send it) puts up to `api.sponsored_results` (3) paid
placements first on page 1: those with placement `results` or `both`, campaign not over, sponsored
switch on, that pass the very same filters (same `WHERE`). They are ordered by start time, shown as
their duplicate group's primary card and left out of the rest of the list. Later pages start that
many places earlier, so `total` and the paging are those of the plain list. Each paid card carries
`sponsored` = the placement's event id (null on every other card) and must be labelled "Sponsored"
("ממומן"). Without the parameter, or with nothing sponsored for results, the list is unchanged.

`city` abroad matches every name of the city (Hebrew and English, from GeoNames): `city=פריז` and
`city=Paris` return the same events. `q` also reads the seller's own categories and finds cities abroad
by either name.

Times: `start_at` is UTC. `time_zone` is the venue's IANA zone for an event abroad (null in Israel: show it
in Asia/Jerusalem); `local_date`, `day_of_week` and `time_slot` are in that zone. `time_known = false` means
the seller gave a date only: show the day, not a time (`time_slot` is null).

The API never returns a seller's raw URL. Every event's `url` is its `/go/` link.

## Account (signed in)

`/api/me` (profile; `PATCH` to change it, `DELETE` to delete the account), `POST /api/auth/logout`, `/api/me/saved` (saved events), `/api/me/alerts` (alerts and their
previews), `/api/me/bell`, `/api/me/for-you` and `/api/me/push` (web push: `GET` the state and VAPID key, `POST` a browser's
subscription, `DELETE` it or `DELETE /all`, `POST /test`; [alerts](alerts.md)), `/api/me/notifications` (`GET` / `PATCH` the switches `{reminders, prices,
answers}`; [notifications](notifications.md)): see the table in [accounts](accounts.md). They need the
`spotx_session` cookie (401 without it), answer `Cache-Control: private, no-store`, and their writes need the
header `X-Requested-With: spotx` (and our own `Origin` when the browser sends one). Account writes are
limited to 30 a minute per IP.

Also behind sign-in: passkeys (`GET /api/passkeys`, `DELETE /api/passkeys/{id}`,
`POST /api/passkeys/register/options` and `/register/verify`), the user's group plans (`GET /api/me/groups`,
`DELETE /api/me/groups/{plan_id}`), posting events (`GET /api/community/config`, `POST /api/community/uploads`,
`GET/POST /api/community/events`, `GET/PUT/DELETE /api/community/events/{id}`, see
[community events](community-events.md)) and promotion requests (`GET /api/promote-requests/events` to pick
events, `POST /api/promote-requests`).

## Admin

Either a signed-in Google account with role `admin` (its changes, any method but GET and HEAD, also need
`X-Requested-With: spotx` and our own `Origin` when one is sent), or `Authorization: Bearer
<PARTYLINKS_ADMIN__TOKEN>`. With neither, only requests from the same machine are accepted, and proxied
requests never count as local.

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/sources` | Config, running state, next run, last run of each source |
| POST | `/sources/{name}/run` | Run a source now (202; 409 if already running). Never call it in a loop: it runs in the web process, and looping it exhausted the database pool |
| GET | `/runs` | Run history; filter by `source`, `status` |
| GET/POST | `/maintenance/retention` | Retention settings and next run / purge now |
| GET | `/admin/api/overview` | Events, storage, scheduler, warnings |
| GET/PUT | `/admin/api/sponsored` | Paid placements: event, `side`, `until` (campaign end), `placement` (`rails` / `results` / `both`) |
| GET/PUT/DELETE | `/admin/api/sponsored/event/{id}` | One event's placement |
| POST | `/admin/api/sponsored/enabled` | The site-wide sponsored switch (`{"on": true}`) |
| GET | `/admin/api/sponsored/stats?days=N` | Views and clicks per sponsored event; `results_views` / `results_clicks` are the part from the top of the results |
| GET | `/admin/api/clicks?days=N` | Ticket-link clicks: total, today, per day, per seller, per placement, per city, top events |
| GET | `/admin/api/searches?days=N` | Visitors' searches: totals, per day, top searches, searches that found nothing, latest |
| GET | `/admin/api/users?q=&page=` | Google accounts, newest first; `q` searches email or name |
| GET | `/admin/api/users/stats?days=N` | Sign-ups (total, last 7 and 30 days, per day), digest opt-ins, admins, blocked |
| GET | `/admin/api/users/{id}` | One user: profile, role, live sessions, saved events and alerts counted, consent, block and email dates |
| POST | `/admin/api/users/{id}/revoke`, `/block`, `/unblock` | Sign out everywhere; block (also signs out) or unblock |
| POST | `/admin/api/users/{id}/role` | `{"role": "user" \| "admin"}` |
| DELETE | `/admin/api/users/{id}` | Delete the account and everything that belongs to it |
| GET | `/admin/api/email` | Resend ready or not, from address, digest schedule, the three switches, the last 20 email runs |
| POST | `/admin/api/email/switches` | `{"welcome"?, "instant"?, "digest"?}` on or off |
| GET | `/admin/api/email/preview?user_id=&kind=` | A user's `digest` or `welcome` as it would go now (HTML, nothing sent) |
| POST | `/admin/api/email/test?kind=` | Sends one `digest` or `welcome` to the signed-in admin's own address only (needs the Google session) |
| POST | `/admin/api/scheduler/{action}` | Pause or resume the scheduler |
| POST | `/admin/api/jobs/{job_id}/{action}` | Pause or resume one source (kept across deploys; resume also lifts a run-manager pause) or `retention` (until the next restart) |
| POST | `/admin/api/scan` | Run several sources now (trigger `admin`: ahead of every scheduled run) |
| GET/POST | `/admin/api/logging` | Debug logging on or off |
| GET/PUT | `/admin/api/config/overrides` | The config tab: the database overrides (`config_store`), saved as a new version and applied in both processes |
| POST | `/admin/api/config/overrides/validate` | Validate file + overrides |
| DELETE | `/admin/api/config/overrides/key/{path}` | "Back to file" for one key |
| GET | `/admin/api/config/overrides/versions/{id}` | One saved version |
| GET/PUT | `/admin/api/config` | Read or save `settings.yaml` on disk (with backup; a deploy replaces the file) |
| POST | `/admin/api/config/validate`, `/admin/api/config/apply` | Validate, then apply without a restart |
| GET | `/admin/api/config/backups/{name}` | One config backup |
| POST | `/admin/api/maintenance/geocode`, `/areas`, `/regroup` | Geocode missing places (and correct city centres abroad), recompute areas, regroup duplicates |
| POST | `/admin/api/maintenance/artist-links` | How many upcoming artists have MusicBrainz links |
| GET | `/admin/api/insights/features?days=N`, `/admin/api/insights/quality` | The features and quality tabs |
| GET | `/admin/api/bot` | The bot tab: usage counts, what is set up |
| GET, PUT, DELETE, POST | `/admin/api/home-pins` | Home-page pins: list (`GET`), one event's pin (`GET /event/{id}`), pin or change (`PUT /{id}`), unpin (`DELETE /{id}`), reorder (`POST /order`) |
| GET | `/admin/api/run-priority` | Every source's run priority level and the live run queue |
| PUT | `/admin/api/run-priority/{name}` | Set a source's level (`high` / `mid` / `low`): a config override, applied at once in both processes (see [scheduler](scheduler.md)) |
| GET, POST `/{id}/approve`, `/{id}/reject`, DELETE | `/admin/api/community` | Posted events awaiting review |
| GET, PATCH, DELETE | `/admin/api/contact-messages`, `/admin/api/promote-requests` | The requests tab |
| GET | `/admin/api/bans` | Banned IPs and the minutes left on each |
| POST | `/admin/api/bans/lift?ip=` | Lift one ban (every ban without `ip`); see rate limits below |
| POST | `/admin/api/maintenance/orphans` | Artwork files no image row claims: counted (`dry_run=true`, the default) or deleted (`dry_run=false`). Returns `files`, `bytes` |

## Rate limits

Set in `security`. Over the limit the API returns `429`:

| Limit | Value | Setting |
| --- | --- | --- |
| Per IP, whole site (not `/images/`, `/artwork/`, `/assets/`, `/icons/`, `/favicon*`) | 300 requests per minute | `rate_limit_per_minute` |
| Admin API | 30 requests per minute | `admin_rate_limit_per_minute` |
| `/go/` | 20 requests per minute | `go_rate_limit_per_minute` |
| Pages (any `200` HTML answer; search engines verified by reverse DNS are not limited) | 30 a minute and 500 a day | `page_rate_limit_per_minute`, `page_rate_limit_per_day` (code defaults, `page_guard/`) |
| The same for AI and search crawlers with no DNS check (`security.scraper_allowed_agents`: GPTBot, ClaudeBot, CCBot, Amazonbot...) | 120 a minute and 50,000 a day | `welcome_page_rate_limit_per_minute`, `welcome_page_rate_limit_per_day` |
| The JSON data API (`/events`, `/categories`, `/posts`, `/ticket-sites`, `/locate`, `/places/categories`, `/holidays/list`, `/top/list`, `/artists/similar`, `/artists/tags`, `/facets`, `/cities-index`; `security.DATA_PATHS`) | 60 a minute and 1,200 an hour, on top of the site-wide limit | `data_rate_limit_per_minute`, `data_rate_limit_per_hour` |
| `/weather`, `/weather/many` | 120 requests per minute, instead of the site-wide limit | `weather_rate_limit_per_minute` |
| `/images/` (cache misses; Cloudflare serves the cached copies) | 300 a minute and 3,000 an hour, instead of the site-wide limit | `images_rate_limit_per_minute`, `images_rate_limit_per_hour` (code defaults) |
| `/auth/` (sign-in) | 10 requests per minute | in code (`accounts/google.py`) |
| Account writes (`/api/me*`) | 30 requests per minute (alert previews 60) | in code (`accounts/guard.py` callers) |
| `/api/contact` | 3 messages per minute | `accounts.rate_limits.contact` |
| Plans: new plans and compared events / answers | 20 / 60 a minute | `accounts.rate_limits.plans`, `plan_votes` |
| `/api/promote-requests`, community posts / uploads | 5, 10 / 20 a minute | `accounts.rate_limits.promote`, `community`, `community_upload` |

Script clients (`security.blocked_clients`: python-requests, curl, headless browsers...) are refused on the
data API, the app's own JSON, ticket links and `/images/`.

**Bans are off** (`security.bans: false`, since 26.11.2026). When on, repeated strikes (vulnerability probes,
wrong admin tokens, rate-limit hits) ban the IP for `ban_minutes`. Card artwork and the site's own files stay out of the per-minute count: one home
page draws well over a hundred images, and counted there a few reloads banned a visitor's home IP.
Bans live in memory, so a restart (any deploy) lifts them.

Requests with the valid admin token (the owner's scripts) are not rate limited. They are still
refused while their IP is banned, so a ban keeps stopping token guessing, and a wrong token is
still a strike. A `401` counts as a wrong-token strike only when an `Authorization` header was sent: a
signed-out visitor's `GET /api/me` answers 401 too and must not count against their address. `GET /admin/api/bans` lists banned IPs with the minutes left;
`POST /admin/api/bans/lift?ip=…` lifts one (every ban without `ip`). Call it from an address
that is not banned, or inside the server, where localhost is never banned
(`scripts/run_sources.py --bans` / `--unban [ip]`).
