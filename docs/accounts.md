# Accounts

Signing in is optional. Every page, the search, the map and the ticket links work without an account.
An account adds personal features on top: saved events on every device, alerts for events that match
what you like, a notification bell, a "For you" row, email updates, outing groups ("my groups", `/groups`,
code in `src/partylinks/plans/`) and posting an event ([community events](community-events.md)).

## Sign-up and member features

**Who signs up:** anyone 16 or over, with Google or Facebook. There is no separate sign-up form: the first
sign-in creates the account. A fingerprint / face passkey signs in to an existing account only.

**The flow** (details in the sections below):

1. A "Sign in" button in the header (`AccountSlot.tsx`), or any member feature pressed while signed out
   (the save heart, "🔔 Save as alert", `/submit`, `/promote`, `/groups`), opens the sign-in sheet
   (`SignInSheet.tsx`): "Continue with Google", "Continue with Facebook", "Sign in with fingerprint / face"
   when this device has a passkey, and for a new account the box "I agree to the Terms and the Privacy
   Policy".
2. `/auth/google/login` (or `/auth/facebook/login`) sets the short-lived signed `spotx_signin` cookie (state,
   nonce, where to return; 10 minutes) and redirects to the provider; the provider sends the visitor back to
   `/auth/<provider>/callback`.
3. A verified email that is new creates the account (`users`, with `terms_accepted_at`); a known one, or the
   same email from the other provider, signs in to the existing account. A new account lands back on its page
   with `?welcome=1`.
4. The `spotx_session` cookie (HttpOnly, SameSite=Lax) keeps the browser signed in for `accounts.session_days`
   (30) days, moved forward at most once a day while in use.
5. About 2 minutes later the worker sends the welcome email ([email](email.md)). The weekly digest is off
   until the member ticks it on `/account` (Communications Law §30A); nothing else is mailed (instant
   alert emails are off).
6. On a later visit a member without a passkey on this device is offered one (`PasskeyOffer.tsx`); "Not now"
   waits `site.passkey_offer_days` (30) days. The browser remembers this in `spotx-passkey-here` and
   `spotx-passkey-snooze` (localStorage).

**Asked and kept:** the provider's id, email, name and picture URL (stored, never sent to the browser: the avatar is the name's first letter); optionally the email language, the
digest consent and gender (asked only in outing groups and on `/account`). Details: "What is stored" below.

**Sign-out** (`POST /api/auth/logout`) deletes the session row. **Deleting the account** (`/account`, or the
admin) deletes at once the user, sessions, passkeys, saved events, alerts with their matches and waiting
matches, the member's group answers and ownerships, and takes the events they posted off the site.

| | Visitor | Signed-in member |
| --- | --- | --- |
| Browse, search, map, filters, ticket links, the quiz, the magazine | ✓ | ✓ |
| Save an event ♡ | asked to sign in, then saved on return (`?save_event=`); on localhost only, kept on the device | saved on every device, `/saved`, up to 500 |
| Alerts ("🔔 Save as alert") | asked to sign in, then saved on return (`?save_alert=`) | up to 20, the bell, "For you", the digest ([alerts](alerts.md)) |
| The bell 🔔 | – | the newest 30 matches; matches over the daily cap of 15 wait and the bell says from when |
| "For you" row | – | up to 12 events matching any active alert (`GET /api/me/for-you`, cached 10 minutes per user) |
| Weekly digest email | – | opt-in on `/account` |
| ⭐ Follow an artist / a venue | in the Telegram bot only, no account needed | the same (the site has an alert per artist on the event page, a word alert) |
| Telegram bot | ✓ (no link to a site account) | ✓ |
| "Who's coming with me?" outing groups | create and vote by name, no account | also listed in "my groups" (`/groups`) on every device; the creator renames or deletes |
| Post an event (`/submit`) | – | yes, after admin approval ([community events](community-events.md)) |
| Promote an event (`/promote`) | – | send a promotion request |
| Fingerprint / face sign-in | – | add a passkey per device |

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

**Admin by address, Google only.** An address in `accounts.admin_emails` makes the account admin at its Google
sign-in; Facebook never does, and never joins an existing admin by its address. When a Google sign-in makes admin
an account that Facebook created or joined by that address, Facebook is unlinked from it and every earlier session
ends: the address may not have been that Facebook account's (security audit 5.12.2026).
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

Saved searches that notify a signed-in user of new matching events: in the header bell, the home page's
"For you" row and the weekly digest. At most `accounts.max_alerts` (20) per user and 15 new notifications
a day; what is over the day's cap waits (`alert_held`). Everything about them (fields, how they are made,
the matcher, caps, delivery, the bot's alerts, history): [alerts](alerts.md). Code: `src/partylinks/alerts/`,
`web/src/alerts/`.

## Email

Welcome, weekly digest (opt-in) and instant alert emails (off), sent through Resend from
`SPOTX <events@spotx.fun>`, with one-click unsubscribe: everything in [email](email.md). Code:
`src/partylinks/mail/`.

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
| DELETE | `/api/me/alerts` | Delete all of the user's alerts |
| PATCH / DELETE | `/api/me/alerts/{id}` | Edit criteria, name, instant, active / delete |
| GET | `/api/me/alerts/{id}/preview` | What the alert finds now: `{total, items}` |
| POST | `/api/me/alerts/preview` | The same for criteria not saved yet (the form's "N events match now") |
| GET | `/api/me/bell` | `{unseen, items: [{event, alert, matched_at, seen}], held?}` (`held`: matches waiting over the daily cap) |
| POST | `/api/me/bell/seen` | Mark all as seen |
| DELETE | `/api/me/bell?event_id=` | Remove one notification, or all of them without `event_id` (never re-sent: the matcher only looks at new events) |
| GET | `/api/me/for-you` | Up to 12 upcoming events matching any active alert |
| GET / DELETE | `/api/me/groups`, `/api/me/groups/{plan_id}` | The user's outing groups / leave one (the owner deletes it) |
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
  app secret; a blank secret verifies nothing, security audit 5.12.2026): deletes the user with that `facebook_id` (or, when they also sign in with Google, only
  unlinks Facebook) and answers `{url, confirmation_code}`; the url is
  `/privacy?deletion=<code>`, which shows that the request was handled.

Meta app settings: Valid OAuth Redirect URIs `https://spotx.fun/auth/facebook/callback`; App domains
`spotx.fun`; Privacy `https://spotx.fun/privacy`; Terms `https://spotx.fun/terms`; User data deletion
"Data deletion callback URL" `https://spotx.fun/auth/facebook/deletion`. Until the app is switched to
Live, only its admins / testers can sign in with Facebook.
