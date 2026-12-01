# SPOTX

SPOTX collects events from 201 configured sources (200 on) on a schedule (Israeli ticketing sites, clubs and venues, city and
community-centre calendars, event guides, and sellers of shows abroad) and shows them on one website in
Hebrew and English. It covers parties, concerts, theatre, stand-up, cinema, tech meetups, community
events and shows abroad.

For every event it keeps:

- every ticket tier, with price, booking fee, status, and whether entry is free or paid
- the artwork and the lineup
- genres, local date, weekday, time slot, venue, city and map location
- price changes over time

Each ticket link sends the visitor to the seller through a UTM-tagged, counted redirect. Friends plan
together with "who's coming with me?": a poll per event (or between up to four), shared in WhatsApp.

The home page is a set of rows (`home_rails.rows` in `config/settings.yaml`, 107 now, with a row search and theme
chips to find one): tonight, the weekend, regions, genres, deals, places, new films, and the coming Israeli holiday (Hanukkah, Purim, Christmas, Ramadan...), which also
gets its own page at `/holiday/<key>`.

Browsing never needs an account. An optional sign-in (Google, Facebook, or a passkey) adds saved events (the ♡ save heart), alerts
for new events that match a saved search, a notification bell, a "For you" row and email: a weekly digest on Thursday morning, only for those who ask for it (instant alert emails
exist but are off, `mail.instant_enabled: false`; alerts show in the bell).

The backend is Python (FastAPI, SQLAlchemy, PostgreSQL) and the website is React + TypeScript (Vite).
Production runs on Railway (a web process and a scraping worker in one container, PostgreSQL, an Israeli VPN
service) and deploys on every push to `master`.

## Quick start

```bash
pip install -r requirements.txt
set PYTHONPATH=src                     # PowerShell: $env:PYTHONPATH="src"
python -m partylinks serve             # http://localhost:8000 (the scheduler is off locally)
python -m partylinks scrape issta      # run one source once
python -m pytest tests/test_<area>.py    # the full suite takes ~45 min
```

The website: `cd web && npm install && npm run build`, or run `start.bat`.

## Documentation

All docs are in [docs/](docs/README.md):

- [Architecture](docs/architecture.md)
- [Home page and rows](docs/home-page.md)
- [Categories and genres](docs/categories.md)
- [Dedup](docs/dedup.md)
- [Scheduler and run queue](docs/scheduler.md)
- [Database](docs/database.md)
- [Performance and concurrency](docs/performance-and-concurrency.md)
- [Search](docs/search.md)
- [Map and geocoding](docs/map-and-geocoding.md)
- [Cities, regions and countries](docs/cities.md)
- [Configuration](docs/configuration.md)
- [API](docs/api.md)
- [Sources](docs/sources.md)
- [Scanners](docs/scanners.md)
- [Adding a source](docs/adding-a-source.md)
- [Running locally](docs/running-locally.md)
- [Deployment](docs/deployment.md) (Railway, variables, proxies and Israeli exits)
- [Israeli VPN](docs/vpn.md)
- [Postgres performance](docs/postgres-performance.md)
- [Admin console](docs/admin.md)
- [Images and artwork](docs/artwork.md)
- [Accounts, saved events, alerts and email](docs/accounts.md)
- [Alerts](docs/alerts.md)
- [Email](docs/email.md)
- [Telegram bot](docs/bot.md)
- [Community events](docs/community-events.md)
- [Ticket links: UTM and clicks](docs/ticket-links.md)
- [SEO and blog](docs/seo-and-blog.md)
- [Legal and privacy](docs/legal.md)
- Plans: [personalization](docs/home-personalization.md), [age filter](docs/age-filter-design.md),
  [SEO / GEO / AEO](docs/seo-geo-aeo-plan.md), [task list](docs/PENDING-PUSH.md)
