# SPOTX documentation

SPOTX collects events from Israeli ticketing sites, venues, city calendars and guides on a schedule
(201 configured sources, 200 on) and shows them on one website. It covers parties, concerts, theatre,
stand-up, cinema, tech meetups, community events, places (bars, cafés, attractions) and shows abroad.
Every ticket link points back to the seller.

## How it works

| Document | What it covers |
| --- | --- |
| [Architecture](architecture.md) | The two processes, a source run, the build gate, home rows, holidays, films, dedup, retention, artwork, the code layout |
| [Home page and rows](home-page.md) | The hero, every row (key, title, what it selects, themes), how rows are built and cached, the row filter |
| [Categories and genres](categories.md) | From a site's own label to our genres and top categories, where they show, every genre |
| [Dedup](dedup.md) | One card per event across sources: what counts as the same event, which listing fronts the card |
| [Scheduler and run queue](scheduler.md) | Cron per source, the run queue (slots, high / mid / low, caps, aging), stuck runs, retries, what happens after a deploy |
| [Database](database.md) | Every table, how the schema grows at startup, the long-read rule, the local PostgreSQL for tests |
| [Performance and concurrency](performance-and-concurrency.md) | Caches, pools, timeouts, threads and slots, the incidents and the rules they left |
| [Search](search.md) | The site search: index, ranking, filters, suggestions, the home row search, search logging |
| [Map and geocoding](map-and-geocoding.md) | Where a point comes from, Nominatim, clearing bad points, the `/map` page |
| [Cities, regions and countries](cities.md) | How an event's city, area, region and country are decided; landing-page thresholds |
| [Configuration](configuration.md) | `config/settings.yaml`, the admin's database overrides, environment variables |
| [API](api.md) | Public, account and admin endpoints; rate limits |

## Sources

| Document | What it covers |
| --- | --- |
| [Sources](sources.md) | Every site we collect from: how it is read, schedule, queue level, route, multi-site sources, known quirks, the sites we left out |
| [Scanners](scanners.md) | Inside one run: fetching, routes, listing and detail pages, skipped / partial / failed, saving, enrichment, pictures, run health |
| [Adding a source](adding-a-source.md) | Step-by-step guide for a new site (with the `new-source` skill and its [resilience rules](../.claude/skills/new-source/RESILIENCE.md)) |

## Running it

| Document | What it covers |
| --- | --- |
| [Running locally](running-locally.md) | Install, run, test, build the website, scripts |
| [Deployment](deployment.md) | Railway setup, variables, after a deploy, the proxies and Israeli exits (evomi, free Israeli proxies, VPN, the paid municipal proxy) |
| [Israeli VPN](vpn.md) | The `vpn` service: `vpn: true` sources, Railway setup, logs, reconnecting |
| [Network routes](network-routes.md) | Who goes out through what: direct, USA proxy, VPN, the free and the paid Israeli proxy, per source and per site (generated) |
| [Postgres performance](postgres-performance.md) | The production database's measurement log: baseline, steps, measurements, rollback. In Hebrew |
| [Admin console](admin.md) | The `/admin` page, what each tab does, the run manager |

## Features

| Document | What it covers |
| --- | --- |
| [Images and artwork](artwork.md) | Where pictures come from, download, WebP, image routes, artist photos, drawn cards for events with no picture |
| [Accounts](accounts.md) | Google / Facebook sign-in, passkeys, sessions, saved events, alerts, the bell, "For you", email, `/api/me` |
| [Coupons](coupons.md) | Community discount codes per store and event: add / edit / remove your own, votes, the cards' tag, the admin tab |
| [Notifications](notifications.md) | Push reminders before saved events, price drops, plan answers; a switch per kind |
| [Alerts](alerts.md) | Site and bot alerts, ⭐ follow, the matcher, daily cap 15 and held alerts, the bell, "For you" |
| [Email](email.md) | Resend, every email type, the weekly digest, unsubscribe |
| [Telegram bot](bot.md) | The bot: search in chat, event cards, alerts, reminders, digest |
| [Community events](community-events.md) | Events signed-in users post on `/submit` (the `community` source) |
| [Ticket links: UTM and clicks](ticket-links.md) | How outbound links are tagged and counted |
| [SEO and blog](seo-and-blog.md) | Server-rendered pages, sitemaps, `llms.txt` and the llms feeds, IndexNow, the blog |
| [Legal and privacy](legal.md) | Accessibility, privacy, cookies, open items |

## Plans and design drafts (not built, or only in part)

| Document | What it covers |
| --- | --- |
| [Personalization](home-personalization.md) | Plan (updated 1.12.2026, awaiting the owner): taste profile, ordering by taste and context, "For you" v2, sign-up at the right moment. In Hebrew |
| [Age filter](age-filter-design.md) | Design draft (15.11.2026), not built. In Hebrew |
| [SEO / GEO / AEO plan](seo-geo-aeo-plan.md) | SEO plan (30.10.2026). In Hebrew |
| [Task list](PENDING-PUSH.md) | The owner's open task list. In Hebrew |
