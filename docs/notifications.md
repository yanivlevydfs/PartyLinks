# Notifications (reminders, price drops, plan answers)

Push notifications other than alert matches (those are in [alerts](alerts.md#push)). The code is its own package,
`src/partylinks/notifications/`, one module per kind; it sends through `partylinks.push` (subscriptions,
encryption, VAPID) and needs push ready (both VAPID keys).

| Kind | Module | When | Text |
|---|---|---|---|
| Reminders | `reminders.py` | A saved event (the heart) starts in 24 h, then in 2 h (`reminder_hours`) | "⏰ מחר: …", "⏰ בעוד 2 שעות: …" + day, hour, venue, picture |
| Price drops | `prices.py` | A saved event's lowest price fell by 5%+ (`min_drop_percent`) from the price the user last heard of | "💸 המחיר ירד: …", "80 ₪ ← 70 ₪ · …" |
| Plan answers | `answers.py` | Friends answered a "who's coming?" plan the user made signed in | "👥 2 תשובות חדשות: <group>", "Noa ✓ · Avi 🤔" |
| "Maybe" nudge | `maybes.py` | A day before the event of a plan the user answered "maybe" (signed in); the plan's decision when it has one. Not when the "maybe" came within that day | "🤔 … מחר. באים?", a tap opens the plan |

**Rules.**
- Only the nearest reminder that came goes. An event saved 3 h before its start gets only the 2 h one; saved under
  2 h before, none. An event with only a date (no hour) gets no reminder under 24 h.
- Price: the first time a saved event is seen, its price is noted, nothing sent. A rise is noted (the next drop
  counts from it); a small drop is not (small steps add up). Sold-out events are skipped.
- Answers: the user's own answer is not news, nor a ride or seats changed, nor the same answer sent again on signing
  in (`plan_votes.answered_at` moves only when in / maybe / no changes), nor a plan whose event is over. A plan met for the first time counts only the last
  `answers_lookback_minutes` (30) of answers, so the first pass after a deploy floods nobody.
- Each notification is marked in `notifications_sent` before it goes: at most once. No daily cap (the owner,
  3.12.2026). Nothing in a day of mourning's hours (`mourning.quiet`).
- Every kind has a switch per user (`notification_prefs`, all on until turned off): `GET` / `PATCH
  /api/me/notifications` `{reminders, prices, answers, maybes}`. Push itself is turned on and off per browser in `/alerts`.

**Job.** `notifications:send` every `interval_minutes` (5), first run 2 minutes after start; the log line:
`notifications: N reminders, N price drops, N answers; N browsers sent, N gone, N failed`. What the push services
answer is kept on the subscriptions as for alerts (`push.jobs.settle`: 404 / 410 drops the browser).

**Settings** (`notifications:` in settings.yaml): `enabled`, `interval_minutes`, `reminder_hours` [24, 2],
`min_drop_percent` 5, `answers_lookback_minutes` 30, `keep_days` 120 (older `notifications_sent` rows deleted).

**Tables.** `notification_prefs` (user, a switch per kind: reminders, prices, answers, maybes); `notifications_sent` (user, kind `remind:24` / `remind:2` /
`price` / `answers` / `maybe`, ref = event or plan id, value = the price last told, at).

**Tests.** `tests/test_notifications.py`: reminders once each, a late save, price drops adding up and rises,
friends' answers (not the owner's, not old ones), each switch, mourning and `enabled: false`.
