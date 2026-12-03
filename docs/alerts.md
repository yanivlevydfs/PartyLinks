# Alerts

An alert tells someone when a new event matches what they asked for. There are two separate kinds:

- **Site alerts** (signed-in account, `src/partylinks/alerts/`): saved searches. They show in the header
  bell 🔔, the home page's "For you" row and the weekly email.
- **Bot alerts** (Telegram chat, no account, `src/partylinks/bot/`): a word, or an exact artist / venue
  (⭐ follow). They come as Telegram messages.

The two share only the "what is new" query (`alerts.matcher.new_event_ids`). Values below are from
`config/settings.yaml` on 1.12.2026; the admin can change any of them in the config tab.

## Site alerts

### What an alert is

A row in `event_alerts` (user, name, criteria as JSON, `instant`, `active`). The criteria are a subset of the
site's filters (`alerts/criteria.py` `Criteria`, the same mapping as `filterParams` in `web/src/Filters.tsx`):

| Field | Meaning |
| --- | --- |
| `q` | A word: an artist, a venue or anything in the text (2 letters at least; one letter is dropped) |
| `genres` | Genres (any of them) |
| `regions`, `areas`, `city` | Regions, neighbourhoods, or one city |
| `slots` | Time slots of the day |
| `freeOnly`, `discountOnly` | Free entry only; on sale only |
| `price` | A price band: `u50`, `50_150`, `150_300`, `300p` |
| `when` | `all`, `weekend`, `week`, `month`, or a date range `YYYY-MM-DD~YYYY-MM-DD` |

An alert with no filter at all is refused (422), and so is an unknown genre, region or slot. The same
criteria saved twice are one alert (`criteria_hash`). At most `accounts.max_alerts` (20) per user (409 over).

The site has no exact artist / venue alert: an artist's alert on the site is a word alert (`q` = the
name). Exact following (⭐) is the bot's (below).

### How one is created

"🔔 Save as alert" (`web/src/alerts/SaveAlertButton.tsx`) is offered:

- in the filter bar (home, landing pages) whenever a filter or a search is set;
- on the map's place panel ("alerts here": the filters with that city);
- on the quiz's last step;
- on an event page, one button for every artist in the lineup (since 29.11.2026, `adef566`).

Each opens a confirm step; nothing is saved by one click. Signed out, it opens the sign-in popup and the
criteria travel through Google / Facebook in the address (`?save_alert=<JSON>`); the alert is saved on the
way back. `/alerts` (`AlertsPage.tsx`) lists them with their new matches, and edits, pauses, deletes one or
all, and turns "email me at once" on or off. The form shows a live "N events match now"
(`POST /api/me/alerts/preview`, the first `alerts.preview` (6) events).

### The matcher

`alerts/matcher.py`, worker job `alerts:match` (`alerts/jobs.py`), every `mail.matcher_interval_minutes`
(15), the first pass a minute after the worker starts.

- **What is new:** a duplicate group whose first listing was first seen since the last pass, shown by its
  primary listing. A second listing of a party already announced is not news, nor is a show the same
  source listed before under another id or at another date. An event is matched only once it is
  30 minutes old (`SETTLE`), so its run has committed, duplicates are grouped and places geocoded.
- **Which events match:** `Criteria.params` gives the arguments of `api.build_event_filters`, the function
  `/events` uses, so an alert finds what the same filters show on the site. One query per filter value over
  the new events, combined per alert in Python (AND between fields, any-of inside a list). Alerts with the
  same criteria are matched once.
- Only active alerts of users who are not blocked. The very first pass (no cursor) only sets the cursor.
- A match is a row in `alert_hits` (key: alert, event), so an event is never notified twice. A show listed
  at many dates is one notification, its soonest date.

### Caps and waiting matches

Per user, the soonest events first:

| Setting | Value | |
| --- | --- | --- |
| `accounts.max_hits_per_pass` | 0 | new notifications from one pass (0 = no cap, since 3.12.2026; was 30) |
| `accounts.max_hits_per_day` | 0 | new notifications in any 24 hours (0 = no cap, since 3.12.2026; was 15) |
| `accounts.hold_over_cap` | true | what is over the cap waits instead of being dropped |
| `accounts.max_held_per_user` | 100 | waiting matches kept per user, the soonest |

Waiting matches are rows in `alert_held` (`alerts/held.py`). Each pass puts them beside the new matches,
and the soonest take the room the last 24 hours have freed; the rest keep waiting. A waiting match is
dropped when its event ends, its alert is paused or deleted, or its user is blocked.

Log lines (INFO / WARNING, logger `partylinks.alerts.matcher`):

- `alerts: user <id> had N new matches in one pass, kept the soonest K, held M (cap: 30 a pass, 15 a day,
  X already in the last 24 h)`: the caps at work, not a bug.
- `alerts: user <id> got N waiting matches now that the day's cap has room`.
- `alerts: N matches wait for room under the daily cap`.
- `alerts held: N users at the 100 waiting matches cap (the soonest kept)`.
- Each pass: `alerts: N new events, A alerts (D distinct), Q queries, H hits`.

### Where they show

- **The bell** (header, signed in; `web/src/alerts/Bell.tsx`, `GET /api/me/bell`): the newest
  `alerts.bell_size` (30) matches with the alert's name, polled once a minute while the tab is visible,
  marked seen when opened. With matches waiting it says so: "עוד N אירועים שמתאימים להתראות שלכם ממתינים:
  הגעתם למגבלה של 15 התראות ביממה. הם יגיעו לכאן החל מ־<time>" (`held: {count, until, per_day}`; `until`
  is when the oldest of the last 24 hours' notifications turns 24 hours old). Removing a notification (one
  or all) stamps it `cleared_at`: it stays out of the bell and "For you" and is never added again.
- **"For you"** (home page, `ForYouRow.tsx`, `GET /api/me/for-you`): up to `alerts.for_you` (12) upcoming
  events matching any active alert, cleared ones left out, cached 10 minutes per user.
- **Weekly digest email** (`mail.digest_cron` `0 10 * * thu`: Thursday 10:00 Israel time), only to users
  who ticked it: saved events of the next `mail.digest_saved_days` (7) days, then alert matches not yet in
  a digest for events in the next `mail.digest_days` (10) days, at most `mail.digest_max_events` (12); in a
  quiet week (under `mail.digest_quiet_below`, 4) the weekend's free events and highlights are added.
- **Instant email: off.** `mail.instant_enabled: false` (the owner's rule since 30.10.2026, `65aaa67`: one
  email a week). When on, an alert set to "email me at once" sends after a pass, at most once an hour per
  user (`mail.instant_min_interval_minutes` 60), up to `mail.instant_max_events` (10) events, only matches
  newer than `mail.instant_max_age_minutes` (180), so switching it on sends no backlog.

Emails, unsubscribe links (digest / instant / all) and the admin's email switches: [email](email.md).

### Push notifications (phone and computer)

`src/partylinks/push/` (since 3.12.2026, the owner's request): standard Web Push, no app, no Firebase, no cost.

- **Turning it on:** the "התראות לטלפון ולמחשב" panel on `/alerts` (`web/src/push/PushPanel.tsx`). The browser
  asks for permission only after that tap; the browser subscribes with `push.vapid_public_key`, `POST
  /api/me/push` stores it (`push_subscriptions`), and a test notification follows. Desktop: Chrome, Edge,
  Firefox, Safari on a Mac. Android: the browser. iPhone / iPad: only the site added to the home screen (iOS
  16.4+); the panel says how.
- **What is sent:** after each matcher pass (`alerts:match`, every 15 minutes), the pass's new matches of alerts
  with `push` on, one notification per user to each of their browsers: one event -> its name, day and time in
  its own clock, venue and our copy of its picture, a tap opens the event; several -> "N אירועים חדשים להתראות
  שלך" and the first three names, a tap opens `/alerts`. A match goes once (`alert_hits.push_sent_at`); one
  older than `push.max_age_hours` (36) never goes.
- **No daily cap** (the owner, 3.12.2026: "why limit?"), and the bell has none either since the same day
  (`accounts.max_hits_per_*: 0`), so every match comes. With a cap set again, matches waiting over it
  (`alert_held`) are not matches yet and come when the bell takes them.
- **Turning it off:** an alert's "התראה לטלפון" switch (`event_alerts.push`, on by default); "כיבוי במכשיר
  הזה"; "כיבוי בכל המכשירים" (`DELETE /api/me/push/all`); the browser's own permission switch (its push
  service then answers 404 / 410 and the subscription is deleted). 20 failed sends in a row also delete it.
- **Days of mourning:** nothing goes in their hours (`mourning.quiet`); the matches wait and go after.
- **Safety:** the browser gives the endpoint, so only https URLs on `push.service_hosts` (Google, Mozilla,
  Apple, Windows) are taken; nothing is posted anywhere else. The payload is encrypted for the browser
  (aes128gcm) and signed with our VAPID key.
- **Keys:** `python -c "from partylinks.push.send import generate_keys; print(generate_keys())"` gives
  (public, private): the public one in `push.vapid_public_key`, the private one only in the Railway variable
  `PARTYLINKS_PUSH__VAPID_PRIVATE_KEY`. Push is off until both are set. A new pair breaks every subscription
  (users turn it on again).

### Retention and deletion

- Matches of events that are over leave `alert_hits` at the start of every pass, and waiting ones leave
  `alert_held`; the event itself goes with retention.
- Deleting an alert deletes its matches (FK cascade). Deleting the account deletes its alerts, matches and
  waiting matches (`ON DELETE CASCADE`).

### Admin

- `GET /admin/api/insights` (`admin_insights/stats.py`), the insights tab: alerts total / active / with
  instant on / new in 7 days, matches in 7 days, instant and digest emails sent, and the matcher's cursor
  with its lag in minutes (how far behind matching is).
- The users tab (`accounts/admin_routes.py`): each user's alerts and saved events counts; blocking a user
  stops their alerts at once.
- The email tab: each run's counts (`email_runs`) and the switches per email kind.

### API

`/api/me/alerts` (GET list with unseen counts, POST create, DELETE all), `/api/me/alerts/{id}` (PATCH,
DELETE), `/api/me/alerts/{id}/preview`, `POST /api/me/alerts/preview`, `/api/me/bell` (GET, DELETE one with
`?event_id=` or all), `POST /api/me/bell/seen`, `GET /api/me/for-you`. Writes need `X-Requested-With: spotx`
and are limited per IP (`accounts.rate_limits.me` 30 a minute, the preview 60).

## Bot alerts (Telegram)

Details of the bot: [bot](bot.md). Its alerts:

- **Kinds** (`bot_alerts.kind`, `bot/core/follow.py`): `q`, a word run through the site's search (🔔);
  `artist`, a whole name of the lineup (`db.lineup_has`, the artist page's match, 🎤); `venue`, the venue's
  name in any case (📍). Artist and venue never match the name in a title or text.
- **Created by:** 🔔 under a search, then a confirm; ⭐ under every card (since 30.11.2026, `7fb4619`),
  which offers the venue and the lineup's first `bot.follow_artists` (3) artists; or typing "עקוב אחרי
  עומר אדם", "תעדכן אותי על הבארבי", "follow Barby" (`bot.follow_words`), which offers matching artists and
  venues of upcoming events plus a word alert. The tap saves. A word alert of the same name becomes the
  exact one. At most `bot.max_alerts` (10) per chat; `/alerts` lists them (🔔 / 🎤 / 📍), a tap deletes.
- **Sent:** job `bot:alerts` every `bot.alert_interval_minutes` (30), at most `bot.alert_max_events` (5)
  cards a message and `bot.alert_max_per_day` a day per chat (0 since 3.12.2026: no daily cap; the user deletes an alert or sends `/stop`), soonest first, an event never twice.
  Unlike the site, the bot does not hold: sending a message marks the rest of that alert's backlog as sent,
  and a match not sent within `bot.alert_stale_hours` (24) is dropped. A chat that blocks the bot loses
  what was waiting.
- **Other notices** under each card (not alerts): ⏰ reminders `bot.reminder_hours` (24 h and 2 h) before
  the start, 👁 price drop / sold out / tickets back; opt-in ☀️ daily tip and 📬 weekly picks.
- **Deletion:** `/stop` or "Decline" deletes the chat with its alerts; a chat silent `bot.inactive_days`
  (365) is deleted with them. The admin's bot tab counts active alerts.

## History (decisions that still apply)

- 30.10.2026: instant alert emails off; one email a week, the Thursday digest (`65aaa67`).
- 30.10.2026: an alert is saved only after a confirm step; alerts saved by the old one-click button were
  switched off on 31.10.2026 (`matcher.retire_unasked`).
- 30.10.2026: clearing the bell also hides the event from "For you" (`9cbb943`).
- 29.11.2026: an alert button for every artist of an event's lineup, not only the first (`adef566`).
- 30.11.2026: bot ⭐ follow, exact artist / venue alerts (`7fb4619`).
- 1.12.2026: the flood-guard log says why matches were held or dropped (`1c57574`).
- 1.12.2026: daily cap 15 (was 10); matches over it wait in `alert_held` instead of being dropped, and
  the bell says how many wait and from when (`eb76411`). A user at the cap that day had lost 5 matches.
- 3.12.2026: no caps at all, bell and bot (the owner: users turn an alert, push or the bot off themselves);
  `0` means none. The matches that were waiting come at the first pass after the deploy.
