# Email

Every email SPOTX sends, from `src/partylinks/mail/`, `src/partylinks/alerts/jobs.py`,
`src/partylinks/runs/health.py` and the `mail:` block of `config/settings.yaml` (values of 1.12.2026; the
admin can change them in the config tab). Hours are Israel time.

## Provider and sender

- **Resend** (resend.com), through its Python SDK. Off until `PARTYLINKS_MAIL__RESEND_API_KEY` is set
  (environment only; a send-only key is enough). Without it no email goes and the admin's email tab says so.
- **From** `mail.from_address`: `SPOTX <events@spotx.fun>`, a sender with no inbox; the domain is verified at
  Resend. Replies go to `site.contact_email` (contact@spotx.fun).
- **Unsubscribe links** are signed with `mail.unsubscribe_secret`, else `accounts.session_secret`. Links never
  expire, so when rotating the secret the old one goes in `mail.unsubscribe_old_secrets`.

## The emails

| Email | When | To whom | Switch |
| --- | --- | --- | --- |
| Welcome | job `mail:welcome` every 5 minutes, for accounts made `mail.welcome_delay_minutes` (2) ago or more and at most `mail.welcome_max_age_days` (2 days) ago, up to `mail.welcome_batch` (500) a pass | every new account, once (`users.welcome_sent_at`), not blocked users | admin switch `welcome` |
| Weekly digest | job `mail:digest` at `mail.digest_cron` `0 10 * * thu`: **Thursday 10:00**; a deploy at that hour still sends it (6 hours' grace) | only users who ticked it (`users.digest_opt_in`, off by default), not blocked, at most once in 6 days | admin switch `digest` |
| Instant alert | after each alert matcher pass (every 15 minutes) | alerts set to "email me at once" | **off**: `mail.instant_enabled: false`, plus admin switch `instant` |
| Source paused (admins) | when a source is paused after repeated bad runs | `accounts.admin_emails` | **off**: `scheduler.email_on_pause: false` (the owner asked for none) |

The contact form, promotion requests and posted events send no email: they wait in the admin's tabs.

### Welcome

What the account gives (saved events, alerts, the weekly email) and a button to the events. Hebrew or
English by the account's email language. Its unsubscribe link is `all` (digest and instant off).

### Weekly digest

Built per user by `mail.jobs.digest_parts`:

1. **Your saved events** in the next `mail.digest_saved_days` (7) days.
2. **New matches of your alerts**: matches (`alert_hits`) not yet in a digest and not cleared from the bell,
   of events in the next `mail.digest_days` (10) days, soonest first, without the saved ones, at most
   `mail.digest_max_events` (12). Matches waiting over the bell's daily cap (`alert_held`) are not in the
   digest until they are released into the bell ([alerts](alerts.md)).
3. **A quiet week** (fewer than `mail.digest_quiet_below` (4) events in 1 and 2): this weekend's free
   events, then the weekend's highlights (on the most ticket sites), `mail.digest_filler` (6) each.

Nothing in any section: no email (counted as skipped). The matches shown are stamped `digest_sent_at`, so
the next digest does not repeat them. One run per ISO week (`digest:<year>-W<week>` idempotency key).
The digest carries ticket links, so it is advertising under the Communications Law §30A: opt-in only, the
time of the tick is kept, and the admin's test send goes only to the admin's own address.

### Instant alert (off)

When `mail.instant_enabled` is true and the admin switch is on: one email per user at most every
`mail.instant_min_interval_minutes` (60), up to `mail.instant_max_events` (10) events, only matches from the
last `mail.instant_max_age_minutes` (180), so switching it on sends no backlog. Off since 30.10.2026 by the
owner's rule (one email a week); the matches still show in the bell.

## Layout

Templates: `mail/templates/email.html` and `email.txt` (Jinja2, autoescaped), texts in `mail/render.py`
(Hebrew right to left, English). One 600 px column of tables with inline styles, dark by design and declared
`color-scheme: dark`. Each event is a card with picture, day and time, place, weather (the site's forecast
cache) and price; links carry `utm_source=email`. The footer says why the email came and links to the alerts,
the settings, unsubscribe and contact.

- **Pictures** are JPEG crops served by our own server (`mail/images.py`): `/images/{id}/mail-1104x552.jpg`
  for a section's lead card and `mail-224x168.jpg` for rows (the same under `/artwork/{id}/` for drawn cards),
  quality `mail.image_quality` (82), cached `mail.image_cache_seconds` (7 days). Gmail and Outlook drop CSS
  backgrounds and don't reliably draw WebP. Only pictures we store are used, never a seller's URL; no stored
  picture means a card without one.
- **Calendar and markup:** a digest or instant email also carries its events as schema.org `Event` JSON-LD
  (Gmail) and as one `.ics` attachment (`spotx-week.ics` / `spotx-events.ics`, `mail.calendar_attachment:
  true`).

## Sending

- Resend's batch endpoint takes 100 messages a request but no attachments, so with the calendar attachment
  each email goes as its own request (`resend.Emails.send`), `mail.send_pause_seconds` (0.6 s) apart, under
  Resend's 2 a second: about 10 minutes for 1,000 users. Each request has an idempotency key from the run
  and the user, so a retried run does not send twice.
- An account problem at Resend (HTTP 401 / 402 / 403 / 429, a missing, invalid or restricted key, the daily
  quota, the rate limit) stops the run and shows in the admin; a single message's error is counted as failed.
- No bounce or complaint handling: there is no Resend webhook. Resend's own suppression list applies.
- Every run is a row in `email_runs` (kind, start, end, sent, failed, skipped, the first error only).

## Unsubscribe

Every email has an unsubscribe link and the RFC 8058 one-click headers (`List-Unsubscribe`,
`List-Unsubscribe-Post: List-Unsubscribe=One-Click`). The link is a signed `{user, kind}` token:
`GET /api/email/unsubscribe?t=` shows a confirm page (link scanners open links), `POST` unsubscribes:
`digest` turns the digest off, `instant` every alert's instant email, `all` (the welcome's) both. The account
page (`/account`) turns the digest on and off too.

## Admin

The admin's email tab (`GET /admin/api/email`): whether email is ready, the sender, the digest schedule, the
three switches (`POST /admin/api/email/switches`), and the last `mail.admin_runs_shown` (20) runs.
`GET /admin/api/email/preview?user_id=&kind=` shows an email as that user would get it now, nothing sent
(in a sandboxed frame); `POST /admin/api/email/test?kind=` sends one to the signed-in admin's own address.

## Locally

Nothing is sent without the Resend key. The worker's scheduler is off locally, so the jobs do not run; use
the admin's preview to see an email, or a test send with a key of your own.

## Privacy

Resend (USA) receives the address and the email's content only. Logs carry user ids, never addresses
(`accounts/redact.py`). The privacy page's account section and the terms describe the emails
([legal](legal.md)).
