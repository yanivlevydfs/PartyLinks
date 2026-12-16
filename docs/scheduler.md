# Scheduler and run queue

How sources are scanned: when a run is asked for, how it waits for a slot, how it runs and when it is
stopped, and what happens after a deploy. Values are from `config/settings.yaml` and the code defaults in
`src/partylinks/config.py` and `src/partylinks/run_priority/config.py` (1.12.2026). Production overrides
(Railway variables, the admin's config tab) are noted where known.

Code: `scheduler.py` (cron jobs, startup), `run_priority/` (levels, the run queue), `service.py` (one run,
the stall watchdog), `runs/health.py` (retries, pauses), `worker/` (the worker process).

## Where it runs

Production runs two processes in one container (see [architecture](architecture.md), "Processes"):

- **the web process** (`partylinks serve`): pages, the API, the admin. It starts the worker and restarts it
  if it exits. It never scans.
- **the worker** (`partylinks worker`): the APScheduler scheduler, the run queue and every source run, plus the
  other jobs (retention, alerts, mail, artwork, films, place info, artist links, IndexNow, the bot).

They talk through the database: `worker_state` (heartbeat every `scheduler.heartbeat_seconds`, 5) and
`worker_commands` (the admin's pause / resume / run now / apply). The scheduler is off unless
`PARTYLINKS_SCHEDULER__ENABLED=true` (production only); localhost never scans on its own.

## The flow

```
cron time of a source ──► _scheduled_run ──► service.start_source(trigger)
admin "run" / API / CLI ─────────────────────┘        │ source already claimed? -> SourceBusyError (skip, debug line)
                                                      ▼
                                          run queue (PriorityRunQueue)
                                          waits: people first, then high / mid / low,
                                          aging, level caps
                                                      │ a free slot (8 in production)
                                                      ▼
                         scrape -> enrich -> save -> artwork -> regroup -> record the run
                         (stall watchdog: no progress for 900 s = stuck, stopped)
                                                      │
                                                      ▼
                         runs/health.py: bad run? retry after 15 / 60 / 180 min, then pause
```

## Cron: one job per source

Every enabled source has its own cron job (`cron:` in its block, Israel time), `max_instances=1`,
`coalesce=True`, `misfire_grace_seconds` 600. Most sources run twice a day.

**A turn that comes while the source's last run still goes, or still waits for a slot, is skipped.** The job
awaits its run including the wait in the queue, so APScheduler sees the job still running and skips the new
turn ("maximum number of running instances reached"). That is by design (the run reads everything anyway), so
the WARNING is rewritten as an INFO line (`_StillRunningIsNotAWarning`). A turn that finds the source claimed
by another run (an admin run) is skipped with a debug line (`SourceBusyError`).

A source the run manager paused (`paused:<source>` in `flags`) still runs at its cron times, as a `probe`: it
never strikes or emails, and a healthy probe unpauses it.

## The run queue (`run_priority/queue.py`)

At most `scheduler.max_parallel_runs` sources run at once: 6 by default, **8 in production**
(`PARTYLINKS_SCHEDULER__MAX_PARALLEL_RUNS=8`; memory on the 12 GB limit is the bound). Every other run waits in
the queue. When a slot frees (a run ends, a run is submitted, or every `run_priority.check_seconds`, 60), the
waiting runs are sorted and the first one allowed to start takes it:

1. **People first.** Runs whose trigger is in `run_priority.first_triggers` (`admin`, `api`, `cli`, `manual`)
   go before every level.
2. **Then by level**, `high` before `mid` before `low`. A source's level is `run_priority:` in its block,
   default `run_priority.default` (`mid`). A munievents site may set its own level, which orders the sites
   inside that source's run.
3. **Aging.** A waiting run moves up one level for each `aging_minutes` (60) it waits, at most to `aging_top`
   (`mid`), so a low run never starves. It is logged ("waited N min: moved up from low to mid").
4. **Then first come, first served.**

**Level caps** (`run_priority.max_running`): `{low: 3}`. A low run may not start while 3 low sources run; a run
behind it may take the slot instead. The cap counts by the run's own level, not its aged one. A running source
counts at its level **as it is now**: a source set low while it runs counts toward the low cap (fixed
1.12.2026, 13ee0b2: six slow scans set low still counted as mid and held 6 of 8 slots).

**Heavy cap** (`run_priority.max_running_heavy`, `heavy_sources`): at most `2` of the large aggregators /
slow scans run at once, **across all levels** — independent of a source's level, so a heavy source keeps the
priority the owner set it and only may not take the last shared heavy slot. The owner moved `makore`,
`eventbrite` and `eventer` to `mid` (2.12.2026); with no cap on `mid`, those three plus `tiktik` and `chillz`
(mid by default) held all 7 mid slots and ~95 scans waited ~6 h (7.12.2026). The cap keeps 5+ slots for the
quick long tail whatever level the giants sit at. Only **mid**-level heavy sources are listed: a `low` heavy
source is already held by `max_running.low` (3), and being heavy too starved it — it ages only to `mid`
(`aging_top`), so it never outranks the mid pool, and the heavy cap passed it over whenever 2 heavy ran. `posh`
saved nothing 29.11–8.12.2026 this way (its run waited up to 16 h in the queue for a slot, `events_found` 0), so
`posh`, `ogo`, `ogo_us`, `eventimlight`, `shotgun` and `bonire` were taken out (8.12.2026). `heavy_sources`:
`makore`, `eventbrite`, `eventer`, `tiktik`, `chillz`, `tarbut`, `tickchak`, `smarticket`, `munievents`,
`kzattarbut`, `coing`, `cinemacity`, `zygo`, `eventbuzz`. `0`: off.

**A waiting run takes its source's level as it is now** (c7907fa): an admin change applies to runs already in
the queue ("tarbuta waiting: level mid -> high").

**Reserved slots** (`run_priority.reserved_slots`): `{}`, none. A slot kept empty for high sat unused while 68
scans waited (1.12.2026, ec7c2d0). A waiting high source still takes the next free slot before any mid / low.

**Levels now** (settings.yaml):

| Level | Sources |
| --- | --- |
| high | `goout` (the main nightlife source) |
| low | the slow scans capped at 3: `bonire`, `eventimlight`, `ogo`, `ogo_us`, `posh`, `shotgun` |
| mid | every other source; `makore`, `eventbrite`, `eventer` set `mid` by the owner (2.12.2026); `tiktik`, `chillz` are mid by default |

On 1.12.2026 six of the slow scans held 6 of 8 slots and 169 scans waited up to 8.5 h; the low cap of 3 keeps
the quick sources 5 slots. The owner then moved `makore` / `eventbrite` / `eventer` to `mid`, where there is no
level cap, so the heavy cap (above) is what now keeps slots for the quick sources.

**Logs.** At start: `run queue: 8 slots, priority on, caps {'low': 3}, reserved {}, aging 60 min`. Each start:
`starting <source> (level mid, trigger schedule) after N s in the queue; running {high: goout; mid: 5; low: 2},
M waiting`. The levels in `run_priority.name_running_levels` (`[high]`) are named, the others counted. A run
waiting over `warn_wait_minutes` (120) is logged once as a WARNING with the same running summary.

## One run, and when it is stopped (`service.py`)

Each run has its own thread, asyncio loop, HTTP client and lock (one run per source at a time):

```
scrape -> enrich -> save (batches) -> artwork -> regroup duplicates -> record in scrape_runs
```

- **No length limit.** `scheduler.run_timeout_seconds` is 0 (off; above 0 it is an emergency cap for every
  source). The 3 h cap stopped makore and shotgun mid-run while they still found events (10.11.2026).
- **The stall watchdog is the only stop.** Progress pushes it back: a new event, any answer from the site, an
  image chunk stored, a post-processing step started, a site of a multi-site source done; a blocking step in a
  thread counts as alive while its thread works. No progress for `scheduler.stall_timeout_seconds` (900 s):
  the run is stuck, stopped, keeps what it saved, and is recorded as `failed` ("stuck: no progress for 900s").
  A hung query is cut by the database's own `statement_timeout` (2 minutes; whole-table reads use a long read
  session, see [database](database.md)).
- **Statuses:** `success`, `partial`, `failed`, `blocked`, `interrupted` (the process stopped mid-run).

## Bad runs (`runs/health.py`)

A run that failed, was blocked, found no events (unless the source sets `may_be_empty`: then 0 is healthy, not
"under the usual count" either), found under
`low_count_ratio` (0.3) of its usual count (the median of the last `usual_runs`, 5, good runs; only sources
usually finding at least `low_count_min_usual`, 10), or had more than `max_failure_ratio` (0.15) of its items
fail (at least `failure_min`, 5), is bad. It is run again after `retry_after_minutes` 15, 60 and 180; still bad
after the last, the source is paused (`paused:<source>` in `flags`, shown in the admin). Admins are emailed only
with `scheduler.email_on_pause` (off). After every run of a multi-site source, its sites with no upcoming event
are logged as a warning (not a bad run).

## After a restart (every deploy)

A deploy stops the worker: waiting runs are cancelled, running ones get up to 5 s to end
(`scheduler.worker_stop_seconds` 10, less 5), and the worker marks those still running `interrupted` ("service shutting
down", a clean stop) and exits at once. The site is down until the old container ends, and at 30 s every deploy waited
~19 s for the scans alone (16.12.2026). At startup (`build_scheduler`, `retime_startup`):

- **Resume.** A source whose last run was interrupted runs again, unless its last `resume_max_in_a_row` (20)
  runs all died with the process (a deploy's clean stop does not count). 20, not 3, since 29.11.2026: most
  deploys kill the process before its clean stop, and bonire stopped resuming after 2-3 deploys.
- **Skip what was read.** A run after an interrupted or blocked one skips event pages read in the last
  `resume_skip_hours` (48, was 12) of that streak (sources that support it: `BaseScraper.fresh_ids`, now ogo,
  bonire and shotgun). Blocked counts since 13.12.2026: Shotgun's 429 stopped every run from 9.12 after 48 to
  1,030 pages, and each retry began again at the first page, so it was blocked at the same place. A page read during the streak waits up to 2 days for its next read; the skipped events still
  count as listed.
- **Overdue** (`resume_overdue: true`). A source whose cron time passed with no run started since (its run sat
  in the queue when the worker restarted, so it has no run row) runs at startup, oldest first; a source that
  never ran leads. A source the resume rule gave up on is still overdue once its cron time passed, so it never
  loses its scheduled run.
- **Order.** Overdue first, then the resumed ones (the long runs), each ordered by run priority.
- **Timing.** The first startup run starts `startup_delay_seconds` (300) after the scheduler starts, so the
  site's pages build first; the rest `startup_stagger_seconds` apart (20 in settings.yaml; code default 180).
  The slots are set when the scheduler starts, not when it is built: the worker's startup steps took 19+
  minutes on 28.11.2026 and every slot was dropped as missed (882d35d).
- **Whole-table passes** (genres re-read, WebP copies, short codes) wait the same `startup_delay_seconds`, so they
  never read every event and picture beside the pages a deploy left cold (16.12.2026).
- **Missed jobs.** The other jobs' first runs (artist links, place info, artwork, alerts, films) that passed
  during the startup steps are moved to that same first time instead of being dropped as "missed"
  (8d644e4; place info would have waited a day).
- `run_on_startup` (every source at each start) is off: with 6 slots it queued ~10 h of runs after every deploy.

## Admin controls

- **Run now / run all** (`POST /admin/api/scan`, the Sources tab): trigger `admin`, so these runs go before
  every level. A "run all" puts every source ahead of the scheduled runs.
- **Level** (the "priority" tab, `PUT /admin/api/run-priority/{name}`): saved as a config override
  (`sources.<name>.run_priority`) and applied at once in both processes (`run_priority/live.py`), to running
  and waiting runs alike. `GET /admin/api/run-priority` shows every level and the live queue.
- **Pause / resume** the scheduler or one source (`/admin/api/scheduler/{action}`, `/admin/api/jobs/{id}/{action}`).
- **Config changes** (the config tab, `config_overrides`): the worker applies a new version at once. With no
  source running it rebuilds its service and scheduler; with sources running it puts the settings into the live
  service (`ScrapeService.apply_settings`: enrichment, geocoder, dedup and run health rebuilt, run locks and
  queue kept), rebuilds the scheduler and recomputes areas in the background. Running runs use the new settings
  from their next event. `scheduler.max_parallel_runs` and `media` changed while sources run need a restart.
  Until 1.12.2026 the worker refused a version while any source ran, and with 8 slots always busy a change
  waited for the next restart.

## Page builds are separate

The worker never builds pages. The web process builds them on its own core through one build gate, visitors
before crawlers (`api.BuildGate`, see [architecture](architecture.md#page-builds-one-gate-visitors-first-apibuildgate)).
Scans affect pages only through the database (writes make cached pages stale).
