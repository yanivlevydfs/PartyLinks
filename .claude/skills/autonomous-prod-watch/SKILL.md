---
name: autonomous-prod-watch
description: Run SPOTX production unattended (overnight / "autonomous mode", מצב אוטונומי): keep a permanent Railway prod log tail, and on a new real error measure the cause in production, fix it, verify, commit, and push batched. Use whenever the owner says to watch prod, tail the logs and fix errors, or leaves it running while away.
---

# Autonomous production watch

The owner is away (asleep) and wants production kept healthy on its own. Keep a permanent log tail on the
Railway **web** service; when a genuinely new error appears, find its cause **by measuring in production**,
fix it, verify, commit, and push — batched. Report a short summary when the owner is back.

Project IDs: project `4046aae9-8467-4823-bc5b-8ea3d6555b1c`, web service `056c0f64-fb19-4f8e-a070-7fad62aa1ef7`,
production env `03f3bf38-7b8e-4fb6-9e97-9c2a7290d567`.

## Hard rules (never break these, even unattended)

- **Never guess.** State only what you measured. If a cause is not measured, do not change code — write down the
  measured facts and wait. ([[feedback-never-guess]])
- **Measure in production only** — `railway ssh --service web` (read-only probes, script on stdin) and Railway
  metrics. localhost is in Germany; never probe Israeli sites or "measure" from local. ([[feedback-measure-in-production]], [[prod-dry-run-ssh]])
- **Push is allowed here, but batched.** Log-tail fixes are committed *and* pushed (standing agreement
  [[log-tail-fix-push]] + the owner's overnight "fix everything"). Each deploy = cold cache + ~50 sources restart =
  10–15 min of 503s ([[project-deploy-cold-cache-503]]), so **do not push per fix**: accumulate verified commits and
  push once per batch. Push promptly only for an error that is actively breaking prod and recurring.
- **Each verified fix = its own local commit** ([[feedback-commit-every-fix]]), ruff-clean, docs + `docs/PENDING-PUSH.md`
  updated ([[feedback-update-md-docs]]). End commit messages with the attribution line the session gives.
- **Never kill a pid or restart a service / source without the owner's explicit yes** ([[prod-extra-scan-processes]]).
  Unattended that yes is unavailable: fix through code + a batched deploy, or hold and report. Never spawn extra
  scan processes over ssh (they OOM'd prod, 29.11) — one read-only probe at a time, check memory first.
- **No API mass trigger** — `/sources/{name}/run` runs in the web process; looping it exhausted the DB pool
  ([[feedback-no-api-mass-trigger]]).
- Times in replies and docs in **Israel time** ([[feedback-israel-time]]). Replies terse, Hebrew ([[feedback-short-replies]]).
- Report **only new failures**; known noise stays silent ([[feedback-tail-new-failures-only]]).

## The log tail

One **Monitor**, deduped by timestamp so one line reports once. Re-arm it on every expiry (and after any change to
the filter). Keep exactly one running — if re-arming, `TaskStop` the old one first so duplicates don't pile up.

```bash
cd /c/Aiducation/GitHub/PartyLinks && seen=$(mktemp); while true; do \
  railway logs --service web 2>/dev/null \
  | grep -E "\[ERRO\]|\[CRIT\]|Traceback|Exception|Error:|status='(failed|blocked)'|OOM|Killed" \
  | grep -vE "Telegram webhook|jerusalemarts|proxy failed|bot check|GET /|POST /|mail instant|mail welcome|maximum number of running instances|has waited|scrapers\.munievents|ProxyError|ParseError|ConnectError|ReadError|ReadTimeout|ConnectTimeout|scraper blocked|beatradar|ticketeams|beitberl|timeout graceful shutdown exceeded" \
  | while IFS= read -r line; do ts=$(printf '%s' "$line" | awk '{print $1}'); \
      if ! grep -qF "$ts" "$seen" 2>/dev/null; then printf '%s\n' "$ts" >> "$seen"; printf '%s\n' "$line"; fi; \
    done; \
  sleep 45; done
```

`timeout_ms` 1800000 (30 min max), re-arm each expiry. A fresh monitor starts with an empty `seen`, so it re-emits
whatever one error is still inside the log window on its first read — recognise that as already-seen, not new.

## Known noise (do NOT treat as errors to fix)

- **Deploy shutdown** (your own push, ~10–15 min after it): `Cancel N running task(s), timeout graceful shutdown
  exceeded` (uvicorn) and a burst of `Exception in ASGI application` at the same second — the old container cutting
  in-flight requests. Filtered (`timeout graceful shutdown exceeded`). ASGI exceptions that cluster at a deploy second
  are the same noise; a lone one with no deploy is worth a look.
- **IL-infra blocks, not code** ([[beatradar-vpn-not-static-proxy]], [[beitberl-il-routes-cut]]): beatradar (522 from
  every route we have — VPN and the paid IL proxy both land on Cloudflare Frankfurt, measured 8.12), beitberl, ticketeams.
- **Transient per-source**: `ProxyError`, `ConnectError`, `ReadTimeout`, `scraper blocked`, `pace: throttled`, queue
  `has waited`, `maximum number of running instances`, single `ParseError`s. One-offs recover next run.

## On a new real error

1. **Confirm it is new and real** — a later timestamp than the known one, not deploy noise, not a filtered one-off.
2. **Measure the cause in prod** — read the code it names, then a read-only `railway ssh` probe or Railway metrics.
   For a DB statement-timeout: `EXPLAIN` the query (plain first — it does not run; `ANALYZE` only with
   `SET statement_timeout = 0`, and a parallel `ANALYZE` can hit `/dev/shm` `DiskFull`, so try
   `SET max_parallel_workers_per_gather = 0` to measure the serial time). Whole-table reads belong in `db.long_read()`.
3. **Fix** the measured cause. Smallest change that holds. No guessed mechanism.
4. **Verify** — the relevant test file on the local embedded Postgres (`python -m pytest tests/test_X.py -q`; a single
   file is fine, the full suite stalls ~45 min — [[feedback-full-pytest-stall]]). `ruff check` the changed files.
5. **Commit** locally, update `docs/*.md` + `docs/PENDING-PUSH.md`.
6. **Push batched** — hold the commit with others; push a validated HEAD once per batch (pre-push hook runs
   build/ruff/settings/tests). After the deploy, confirm in the log tail that the error does not return.

## Morning summary

Short, Hebrew, Israel time: what surfaced, what was measured, what was fixed and pushed, what is waiting for the
owner (anything that needed a pid kill / restart / a judgement call). Pointer to the commits.
