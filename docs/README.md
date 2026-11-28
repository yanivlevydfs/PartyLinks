# SPOTX documentation

SPOTX collects events from Israeli ticketing sites, venues, city calendars and guides on a schedule
(190 configured sources, 189 on) and shows them on one website. It covers parties, concerts, theatre,
stand-up, cinema, tech meetups, community events, places (bars, cafés, attractions) and shows abroad.
Every ticket link points back to the seller.

| Document | What it covers |
| --- | --- |
| [Architecture](architecture.md) | How a run works, how the parts fit together (home rows, holidays, mourning days, Hebrew venue names), the code layout |
| [Sources](sources.md) | Every site we collect from, its schedule, and the sites we left out |
| [Running locally](running-locally.md) | Install, run, test, build the website |
| [Deployment](deployment.md) | Railway setup, variables, proxy, logs |
| [Israeli VPN](vpn.md) | The `vpn` service: `vpn: true` sources, Railway setup, logs, reconnecting |
| [Configuration](configuration.md) | `config/settings.yaml` and environment overrides |
| [API](api.md) | Public and admin endpoints |
| [Admin console](admin.md) | The `/admin` page, what each tab does, the run manager |
| [Event artwork](artwork.md) | Drawn cards for events with no picture: when, how (concurrent, one transaction per card), where they show |
| [Accounts](accounts.md) | Optional Google sign-in, sessions, what is stored, saved events, alerts, the bell, "For you", email, `/api/me` |
| [Accounts, alerts and email: design](accounts-alerts-design.md) | The design record (implemented 2026-10-29): decisions, and what changed after implementation ([build plan](plans/2026-10-29-accounts-alerts.md), executed) |
| [Telegram bot](bot.md) | The bot: search in chat, event cards, alerts, reminders, digest ([design record](telegram-bot-design.md)) |
| [Community events](community-events.md) | Events signed-in users post on `/submit` (the `community` source) |
| [Ticket links: UTM and clicks](ticket-links.md) | How outbound links are tagged and counted |
| [SEO and blog](seo-and-blog.md) | Server-rendered pages (landing, holiday, top-of-the-week pages), sitemaps, `llms.txt`, IndexNow, the blog |
| [Legal and privacy](legal.md) | Accessibility, privacy, cookies, open items |
| [Adding a source](adding-a-source.md) | Step-by-step guide for a new site |
| [Postgres migration](postgres-migration.md) | How production moved to PostgreSQL (done 2026-10-28), and the planned search index (pg_trgm). In Hebrew |
| [Postgres performance](postgres-performance.md) | Performance plan for the production database: baseline, steps, measurements, rollback. In Hebrew |

## Plans and design drafts (not built, or only in part)

| Document | What it covers |
| --- | --- |
| [Home page personalization](home-personalization.md) | Plan (28.11.2026, awaiting the owner): the home page's sections, context ordering and personalization. In Hebrew |
| [Age filter](age-filter-design.md) | Design draft (2026-11-15), not built. In Hebrew |
| [SEO / GEO / AEO plan](seo-geo-aeo-plan.md) | SEO plan (2026-10-30). In Hebrew |
| [Task list](PENDING-PUSH.md) | The owner's open task list. In Hebrew |
