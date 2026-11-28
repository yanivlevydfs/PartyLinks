# Accounts

Signing in is optional. Every page, the search, the map and the ticket links work without an account.
An account adds personal features on top: saved events on every device, alerts for events that match
what you like, a notification bell, a "For you" row and email updates. The full design is in
[accounts-alerts-design.md](accounts-alerts-design.md) and the build plan in
[plans/2026-10-29-accounts-alerts.md](plans/2026-10-29-accounts-alerts.md).

## Signing in

"Continue with Google" is a plain link to `/auth/google/login`. Our server redirects to Google, and
Google sends the visitor back to `/auth/google/callback`. Authlib checks the state, the nonce, PKCE and
the ID token. Only accounts with a verified email are accepted. No Google script loads on our pages, so
the cookie banner needs no extra category.

A new account needs the "I agree to the Terms and the Privacy Policy" box beside the Google / Facebook
buttons (`/auth/google/login?terms=true`, the same for Facebook); without it the account is not created
(`?signin=terms`) and the time of agreement is kept in `users.terms_accepted_at`.

On the first sign-in the user lands on the page they came from with `?welcome=1`. Errors come back as
`?signin=failed|unverified|blocked|taken|terms|noemail`.

### Fingerprint / face (passkeys)

A signed-in user can add a passkey on `/account` ("Add this device"). After that, "Sign in with
fingerprint / face" beside the Google button signs them in on that device: the phone checks the
fingerprint, face or screen lock and signs our challenge with a private key that never leaves it. It
works in the browser and in the installed PWA (Android, iOS 16+), and on a computer through Windows
Hello, Touch ID or a phone's QR code.

- Code: `src/partylinks/passkeys/` (WebAuthn through `py_webauthn`) and `web/src/passkeys/`
  (`@simplewebauthn/browser`). The routes exist only when Google or Facebook sign-in is configured.
- A passkey signs in to an existing account only. New accounts still start with Google or Facebook,
  because the account needs their verified email.
- The relying party is the host of `site.base_url` (`spotx.fun`): a passkey made there works only
  there. User verification is required both when adding and when signing in. Keys are discoverable,
  so no email is typed.
- The challenge goes in the signed `spotx_signin` cookie (10 minutes) and is used once. A signature
  counter that does not move forward is refused (a cloned key).
- An unknown passkey (removed, or its account deleted) answers 401, and the page says to sign in with
  Google and add the device again. A blocked user gets 403.

## Sessions

The `spotx_session` cookie (HttpOnly, Secure on https, SameSite=Lax) holds a random token. The database
keeps only its SHA-256, in `user_sessions`. A session lasts 30 days (`accounts.session_days`) and is
moved forward at most once a day while in use. Signing out deletes the row. Blocking a user deletes all
their rows, and every request re-reads the user, so a block takes effect at once.

## What is stored

The `users` table holds the Google `sub` and / or the app-scoped Facebook id, email, name, picture URL,
email language, an optional gender answer (`male` / `female` / `none`, asked when joining a group; the
site's wording follows it), role, block time, digest consent with its time, when the terms were accepted,
and sign-in dates. No IP address or user agent is stored with an account.
Deleting an account (from `/account`, or from the admin) removes the user, and everything that belongs
to it goes with it (`ON DELETE CASCADE`).

Logs carry the user id only. A filter on every log handler (`accounts/redact.py`) replaces any email
address and any `code=`, `state=`, `t=` or `token=` value as a safety net.

## Saved events (the save heart)

Every event card (the grid and the home page's scrolling rows), the event page and the map pins have a save
heart (♡, filled when saved; the bell 🔔 is only for alerts). Saving needs an account: a signed-out visitor who presses it gets a sign-in popup
(`accounts/SignInSheet.tsx`), and Google brings them back to the same page with `?save_event=<id>`, where the
header's "Saved" button (`saved/SavedLink.tsx`) saves it and says so. That button, with the count, opens
`/saved`; the header's plain bell is alert news. Saved events live in `saved_events`, are removed with their
event when it ends (never past events), and always show each group's primary listing, so a regrouped event
stays. At most `accounts.max_saved` (500) per user. Only when Google sign-in is not configured (localhost)
does the bell keep the ids on the device (localStorage `spotx-saved`, shown through `GET /events/cards`);
anything kept there is merged into the account at the next sign-in. Code: `src/partylinks/saved/`,
`web/src/saved/`.

## Alerts ("save search"), the bell and "For you"

An alert is a saved search: the site's own filters (genres, regions, neighbourhoods or city, time slots,
free only, discount only, when as "any time / weekend / 7 days / 30 days" or a date range, and a word such
as an artist or venue). "🔔 Save as alert" appears in the filter bar (home, landing pages, map) whenever a
filter or search is set, on the quiz's last step, and on an event page for its first artist. Signed out, it
opens the same sign-in popup as the save heart and saves the alert on the way back: the criteria travel in the
address as `?save_alert=<criteria as JSON>` (the page's filters don't survive the trip to Google), and the
header bell saves them on arrival. A one-letter word is no filter (the site searches 2+ letters); an alert with
nothing else set is refused. `/alerts` lists them
(new matches, "email me at once", pause, see events, delete) and makes new ones. At most
`accounts.max_alerts` (20) per user; the same search saved twice is one alert.

The worker matches new events every `mail.matcher_interval_minutes` (15) (`alerts/matcher.py`, job
`alerts:match`) (first pass a minute after the worker starts, so deploys don't delay it), against every active alert of a user who is not blocked, through
`api.build_event_filters`, the same function `/events` uses, so an alert finds exactly what the same
filters show on the site.

- **What is new:** a duplicate *group* whose first listing was first seen since the last pass, shown by its
  primary listing. A second listing of a party already announced is not news. An event is matched only
  once it is 30 minutes old (`SETTLE`): by then its run has committed, duplicates are regrouped and places
  geocoded (the area and region filters need them).
- **How:** one query per single filter value (each genre, region, area, time slot, word, date window) over
  the new events, combined per alert in Python (AND between filters, any-of inside a list). Matches go in
  with `COPY` into a temporary table and one `INSERT ... ON CONFLICT DO NOTHING`. Measured with
  `scripts/time_matcher.py` at production size (28k events, 50k alerts): 27.3 s for 500 new events.
- A match is a row in `alert_hits`; its key (alert, event) keeps an event from being sent twice. The first
  pass after a deploy only sets the cursor, so existing events never flood anyone.

Matches of events that are over are neither shown nor counted, and each matcher pass deletes them from `alert_hits` (before retention deletes the event). The header bell (signed in) shows the newest 30 matches, polls once a minute while the tab is visible, and
marks them seen when opened. "For you" on the home page shows up to 12 upcoming events matching any active
alert (cached 10 minutes per user). Matches go with their event when it ends. Code: `src/partylinks/alerts/`,
`web/src/alerts/`.

## Email (Resend)

Sent by the worker through Resend's batch API (100 a request, at most two requests a second, an
idempotency key per request, made from the run's name and the chunk's users) from `mail.from_address`
(`SPOTX <events@spotx.fun>`, a sender only with no inbox; the domain is verified at Resend). Replies go to
the site's contact address, `contact@spotx.fun` (`site.contact_email`). Nothing is sent without `PARTYLINKS_MAIL__RESEND_API_KEY`
(a send-only key is enough), and each kind has an admin switch (email tab).

| Email | When | To whom |
| --- | --- | --- |
| Welcome | Every 5 minutes, for accounts made 2+ minutes ago | Every new account, once |
| Instant | After each matcher pass | Alerts set to "email me at once"; at most one email per user per `mail.instant_min_interval_minutes` (60), up to 10 events |
| Weekly digest | `mail.digest_cron` (Thursday 10:00, Israel time) | Only users who ticked it (off by default: it carries ticket links, so it is advertising under the Communications Law §30A; the tick's time is kept). Saved events this week first, then new matches (next 10 days), then this weekend's free events and highlights in a quiet week. Once a week. |

Every email with events (digest, instant) also carries them as schema.org `Event` JSON-LD in its head (Gmail's event markup) and as one calendar attachment (`spotx-week.ics` / `spotx-events.ics`, one VEVENT per event, built by `bot/core/calendar.ics_many`). Resend's batch endpoint takes no attachments, so these emails go one request each (`resend.Emails.send`, idempotency key `<run>:<user>`, ≤2 a second: ~10 minutes for 1,000 users); `mail.calendar_attachment: false` goes back to 100-per-batch without the file.

Every email (Hebrew right to left or English, by the account's email language) has its events as cards
with picture, day and time, place, weather (from the site's forecast cache) and price, links tagged
`utm_source=email`, a footer with why it came (manage alerts, settings, unsubscribe, contact), and an unsubscribe
link plus the RFC 8058 one-click headers. Layout: one 600px column of tables with inline styles, dark by design and
declared `color-scheme: dark` (nothing for a dark mode to invert). Pictures are real `<img>` tags pointing at JPEG crops
cut to their frame (`/images/{id}/mail-1104x552.jpg` for a section's lead card, `mail-224x168.jpg` for rows; the same
under `/artwork/{id}/` for drawn cards), because Gmail and Outlook drop CSS backgrounds, don't crop, and don't reliably
draw WebP. Only pictures we store are used, never the source's own URL (a brand-new event's may not be downloaded
yet): no stored picture and no drawn card means a card without a picture.
The link is a signed `{user, kind}` token that never expires: `GET /api/email/unsubscribe?t=` shows a confirm
page (link scanners open links), `POST` unsubscribes (`digest`: digest off; `instant`: every alert's instant
off; `all`, in the welcome: both). Each run is recorded in `email_runs` (counts and the first error only). The admin's test send goes only to
the signed-in admin's own address.
A Resend account problem (key, quota, billing) stops the run and shows in the admin. Code: `src/partylinks/mail/`.

## API

| Method | Path | |
| --- | --- | --- |
| GET | `/api/me` | The signed-in user, or 401 (`Cache-Control: private, no-store`) |
| PATCH | `/api/me` | Name, email language, weekly digest consent, gender |
| DELETE | `/api/me` | Delete the account |
| POST | `/api/auth/logout` | Sign out |
| GET | `/api/me/saved` | Saved events as cards, upcoming, soonest first |
| PUT / DELETE | `/api/me/saved/{event_id}` | Save on / off (410 for an unknown or ended event, 409 over the limit) |
| POST | `/api/me/saved/merge` | `{ids: [...]}` from the browser after sign-in |
| GET | `/events/cards?ids=` | Public: cards for a signed-out browser's saved events |
| GET / POST | `/api/me/alerts` | List (with unseen counts) / create (422 for no filter or an unknown genre / region / slot, 409 over the limit) |
| PATCH / DELETE | `/api/me/alerts/{id}` | Edit criteria, name, instant, active / delete |
| GET | `/api/me/alerts/{id}/preview` | What the alert finds now: `{total, items}` |
| POST | `/api/me/alerts/preview` | The same for criteria not saved yet (the form's "N events match now") |
| GET | `/api/me/bell` | `{unseen, items: [{event, alert, matched_at, seen}]}` |
| POST | `/api/me/bell/seen` | Mark all as seen |
| DELETE | `/api/me/bell?event_id=` | Remove one notification, or all of them without `event_id` (never re-sent: the matcher only looks at new events) |
| GET | `/api/me/for-you` | Up to 12 upcoming events matching any active alert |
| GET | `/api/passkeys` | The user's passkeys: `[{id, name, created_at, last_used_at}]` |
| POST | `/api/passkeys/register/options` · `/register/verify` | Add this device's passkey (`{credential, name}`; 400 not verified, 409 already added) |
| DELETE | `/api/passkeys/{id}` | Remove one of the user's passkeys |
| POST | `/api/passkeys/login/options` · `/login/verify` | Sign in with a passkey (`{credential}`; 204 + session cookie, 401 unknown, 403 blocked) |

Writes need the header `X-Requested-With: spotx` and, when the browser sends one, an `Origin` matching
`site.base_url`. Sign-in is limited to 10 requests a minute per IP, and account writes to 30.

## Configuration

`accounts:` in `config/settings.yaml` (see [configuration](configuration.md)). Secrets come from the
environment only:

| Variable | |
| --- | --- |
| `PARTYLINKS_ACCOUNTS__GOOGLE_CLIENT_ID` | The OAuth client (Google Cloud project `spotx-513112`, "SPOTX web") |
| `PARTYLINKS_ACCOUNTS__GOOGLE_CLIENT_SECRET` | Its secret |
| `PARTYLINKS_ACCOUNTS__FACEBOOK_APP_ID` | The Meta app "SPOTX" (developers.facebook.com, app id 3919551428187761) |
| `PARTYLINKS_ACCOUNTS__FACEBOOK_APP_SECRET` | Its secret |
| `PARTYLINKS_ACCOUNTS__SESSION_SECRET` | A long random string: signs the sign-in state cookie and unsubscribe links |
| `PARTYLINKS_ACCOUNTS__ADMIN_EMAILS` | JSON list of emails promoted to admin on sign-in |

Sign-in is on with the session secret and Google's two values, Facebook's two, or both. Without any,
`/site` reports `"accounts": false` and the site shows no account UI; `/site`'s `providers` lists the
buttons shown (`["google", "facebook"]`). The Google OAuth client's redirect URIs are
`https://spotx.fun/auth/google/callback` and `http://localhost:8000/auth/google/callback`.

### Facebook Login

`accounts/facebook.py`: `/auth/facebook/login` -> Facebook's dialog (scope `email public_profile`) ->
`/auth/facebook/callback`, which reads Graph API `/me?fields=id,name,email,picture.type(large)` and signs
in through the same `finish` as Google. Unversioned Graph URLs: the app's own API version.

- **No email** (an account opened with a phone number, or the permission declined): refused with
  `?signin=noemail`; alerts and updates go by email.
- **One account, two providers:** a first sign-in whose verified email we already know links to that user
  (`users.google_sub` and `users.facebook_id` on one row). A second Facebook (or Google) account with
  that address is refused (`?signin=taken`).
- **Data deletion callback** `POST /auth/facebook/deletion` (Meta's `signed_request`, HMAC-SHA256 with the
  app secret): deletes the user with that `facebook_id` (or, when they also sign in with Google, only
  unlinks Facebook) and answers `{url, confirmation_code}`; the url is
  `/privacy?deletion=<code>`, which shows that the request was handled.

Meta app settings: Valid OAuth Redirect URIs `https://spotx.fun/auth/facebook/callback`; App domains
`spotx.fun`; Privacy `https://spotx.fun/privacy`; Terms `https://spotx.fun/terms`; User data deletion
"Data deletion callback URL" `https://spotx.fun/auth/facebook/deletion`. Until the app is switched to
Live, only its admins / testers can sign in with Facebook.
