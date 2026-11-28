# Home personalization: work status (28.11.2026)

The plan is [home-personalization.md](home-personalization.md). Phases 1, 2 and 4 were built in the
working tree and are **not committed or pushed** (the owner's call, 28.11.2026). This file records what
exists so the work can be picked up later.

## Built

- **Phase 1, sections:** a `home_layout:` block in `config/settings.yaml` with 15 sections plus `more`.
  Every row key (106 home_rails rows, 10 smart rows, `holiday`) is in exactly one section; a test
  checks it. `layout` is sent in RailsOut / RailsCompactOut, the same for every visitor, and is None when
  the switch is off. `/events/rails` takes no new parameter. Browser: a sticky jump bar (arrows by page
  direction, `aria-current`), "עוד N שורות כאלה" with `aria-expanded` and focus moving to the opened
  row, `LazyRow` kept, an empty section hidden. Section titles come from config, with i18n as the
  fallback.
- **Phase 2, context:** Israel time, including a rule that crosses midnight (night hours count toward the
  previous day). A holiday that is near lifts the `holidays` section right after `hot`. Region is used
  only when location permission is already `granted` (the page never asks). A late result is applied only
  while the section is still below the fold, and is kept for the next visit in localStorage
  `spotx-region` (listed in the STORAGE table in `consent.tsx`).
- **Phase 4, row counters:** table `rail_stats` (rail, day, views, clicks).
  `POST /events/rails/hits` writes in a background thread (no SessionDep); an unknown key is dropped;
  rate limit `rail_hits` (60/min, because many mobile users share an IP). `GET /admin/api/insights/rows`
  and an admin tab "שורות" (7 / 30 days, CTR, sort, "weak" mark). Counters are deleted after `keep_days`
  with retention. A line in Privacy.tsx (he + en).

## Files

New:
- `src/partylinks/home_layout/{__init__.py, config.py}`
- `src/partylinks/rail_stats/{__init__.py, models.py, routes.py}`
- `tests/test_home_layout.py`
- `web/src/home_layout/{arrange.ts, context.ts, hits.ts, i18n.ts, JumpBar.tsx, SectionedRails.tsx, AdminRows.tsx, home_layout.css}`

Changed:
- `src/partylinks/config.py`: `home_layout` registered, with its validator
- `src/partylinks/api.py`: `layout` and the two routers
- `src/partylinks/db.py`: import of `rail_stats.models`
- `src/partylinks/service.py`: deleting old counters
- `src/partylinks/accounts/config.py`: `rail_hits`
- `src/partylinks/smartrails/config.py`: `SMART_ROWS`
- `config/settings.yaml`: the `home_layout` block and `accounts.rate_limits.rail_hits`
- `web/src/pages/Home.tsx`, `web/src/api.ts`, `web/src/pages/Admin.tsx`, `web/src/pages/Privacy.tsx`, `web/src/consent.tsx`

## Checks done (28.11.2026)

- ruff, pyrefly, `npx tsc`, eslint and `npm run build` are clean.
- `tests/test_home_layout.py`: 12 passed.
- The holiday, home rails, smart rails and mourning tests with these files in the tree: 59 passed.
- Local E2E (embedded Postgres, uvicorn, Playwright), desktop 1280 and mobile 390, with no console
  errors: the jump bar, "more", the beacon writing rail_stats, and the evening rule (19:35) lifting
  tonight / live / out.

## Open before it can ship

- Both switches (`home_layout.enabled`, `home_layout.stats`) are **on**. Decide before pushing; with
  them off the page falls back to the flat list.
- The layout payload is 4.65KB (the test allows 5KB).
- The weather rows are `rainy` and `outside` in code; both sit in the tonight section instead of
  `weather`.
- There are no unit tests for `arrange.ts`, because vitest (decision D4) is not installed.
- Privacy says "400 יום" and STORAGE says "24 שעות" as fixed text. They repeat `keep_days` and
  `region_keep_hours` and must be updated by hand.
- Phases 3, 5 and 6 are not built. `personal`, `profile` and `taste_quiz` exist in config but are not
  wired to anything.
- Run the full pytest before pushing.
