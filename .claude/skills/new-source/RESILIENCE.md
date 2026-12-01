# Scanner robustness and resilience

Reference for the `new-source` skill. Every rule here comes from a real incident; the commit is the example. How a
run works end to end: `docs/scanners.md`.

## Why partial vs failed matters

| Status | Means | Consequence |
| --- | --- | --- |
| `success` | No item failed | Unlists events the site no longer lists (`unlist_missing`) |
| `partial` | Finished, some items recorded as failures | Nothing unlisted; a run over 15% failed items (`max_failure_ratio`, at least 5) counts as bad |
| `failed` | An exception, a failed save, or 15 min without progress ("stuck") | A bad run: retried after 15 min, 1 h, 3 h, then the source is paused and the admins emailed |
| `blocked` | `SourceBlockedError` (a block page, a refusal of our VPN) | A bad run, as failed |

So: a page that is not an event, not public, removed or not on sale is **skipped quietly**, never recorded as a
failure. A run that is `partial` forever hides real breakage and never unlists cancelled events.

## Parsing: tolerate drift

- **Parse JSON, never regex a JSON type.** Popit's event id became a number (`"id":2386`) beside strings; the
  listing regex took only strings and the run failed with 0 of 109 events (7335c84). Read ids as str or int and keep
  them as text.
- **A page that answers 200 without its data** raises `ParseError`; `paginate` / `stream_isolated` try it once more.
- **A removed item is gone, not a failure:** 404 / 410 are skipped by `record_failure`; a site that answers a
  removed page differently needs its own check (GO-OUT's 200 with `pageProps.notFound`, 12d3108; Eventbuzz's deleted
  events redirecting home, 9a423e8; Eventer's 403 via `is_gone`).
- **Undated / template posts are skipped, not failed:** haderamuni's plain-template post with no event block
  (4febfbb); Barby's placeholder show 0 with no date (c6b35dc).
- **An event whose sale has not opened is still an event:** keep it from its own page (music80s, 415d1dd).
- **Required headers sites start demanding:** Meetup's gql2 answered 403 with an empty body without
  `apollographql-client-name` (since 28.11.2026, every run 0 events, ea8b5dc). Send what the site's own pages send.
- **Redirects without `Location`:** Coing answers our XHR header with an `x-redirect` header; follow it (up to 3
  hops) and treat an ended event's redirect to its community as gone (529190d, 53e983a).
- **Auth-walled items:** a members-only Luma calendar (401 / 403) is skipped quietly (44720d3).
- **Vendor busy / not-on-sale answers:** BiggerPicture's 400 "TicketGroupNotActiveInVenueSec" and
  "QueueAdmissionRequired" mean no prices now, not a failure (2a150c3, 6db6177).
- **One bad item never fails the run:** wrap each item in `stream_isolated` / `optional()` / a per-item try that
  calls `record_failure` with a reason; one site's 503 must not fail a multi-site run.

## Size, time and progress

- **Bound every pagination:** Meetup's open-ended weekly series paged past 2029 (1,500+ requests in 30 minutes):
  group lists stop at `group_days_ahead` (365 days, ec694ee). No `max_pages` cap that cuts a real listing, but a stop
  for an endless one.
- **Save as you go:** yield events as they complete (the service saves every 200); a huge source reads in chunks,
  each chunk saved (bonire's pass 3, f1376c4). Stream, never hold the whole site in memory.
- **Timeouts count from the fetch, not from the run:** gototlv's artwork pages queued behind the slowed pace all
  timed out at the same second (17 of 32 on 27.11.2026, 9e33203).
- **Report progress:** any answer from the site is progress (`self.progress()` is called by `request`); a step
  that waits without requests must call it too, or the run is stopped as stuck after 15 min. Eventim Light's
  Common Crawl answers (1c478bd); munievents' blocked sites read back to back at the end, each waiting out its
  timeouts, stopped the run with 0 events: each site done now counts as progress (17bdd20, 42dbede).
- **Resume:** after an interrupted run, pages of events read in the last 48 h (`scheduler.resume_skip_hours`) may be
  skipped via `self.fresh_ids`; count them in `fresh_skipped` (a6f73dc).
- **Priority:** a slow scan (hours a run) is `run_priority: low` (at most 3 low at once, f828d2f). Never several
  blocked munievents sites low together (ccc1f70).

## Routes and politeness

- Cheapest route first: direct, then `israel_proxy`, then `vpn: true`, then `municipal_proxy: true` for a site no
  other route reaches (c3a04a4). Test Israeli-only sites from inside the production container, never from abroad.
- Respect `robots.txt`, Crawl-delay and the site's rate limits: set `http.concurrency` /
  `request_delay_seconds`; the pace halves on 429 / 503 by itself (`pace.py`). No hammering, no Playwright loops
  against production (repeated loads banned the owner's IP for an hour).
- Whole-table reads in your code (every event, every image) go in `db.long_read()`: the 2-minute statement cut-off
  cancels them beside running sources (707d4fc).

## Pictures

Pass artwork URLs only; `media.py` downloads them with the source's client and stores WebP. The browser never gets
another site's image URL (`pictures.py`). A source that speaks as Chrome fetches its pictures as Chrome too.

## Logging

One INFO line per run (the service writes it); details at DEBUG; a skipped item is a WARNING only when it is a real
failure (e2de615). Never log proxy credentials (`redact`).

## Tests

- A fixture per quirk: a recorded real response (blank third-party keys: `key=REDACTED_THIRD_PARTY_KEY`).
- A test for the empty listing and for the changed-schema case (a number where a string was, a missing field).
- A test that a 0 without a free signal is no price.
- After the deploy: `scripts/audit_sources.py <name> --prod`, the run health log (empty sites), `--report 24`.

## When it breaks in production

1. **Read the run:** the admin's **runs** tab (status, failures list) or
   `railway run --service web -- python scripts/run_sources.py --runs <name>`; Railway's log for the source's lines.
2. **Dry run inside the web container** (read-only, through the VPN; one at a time, check memory first: extra scan
   processes ran production out of memory on 29.11.2026):
   `railway ssh --service web -- "PYTHONIOENCODING=utf-8 python - <name> --show 10" < scripts/check_source.py`.
3. **Fix** with a fixture of the new response and a test, ruff, pyrefly, the source's tests.
4. **Commit locally**, only your hunks. **No push without the owner's explicit yes** (each deploy: 10-15 min of
   503s). After the deploy, start one run and check `--runs` and the audit.
