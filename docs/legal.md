# Legal and privacy

| Page | Basis | Source |
| --- | --- | --- |
| `/accessibility` | Accessibility statement, Israeli standard IS 5568 | `site.accessibility` in settings |
| `/privacy` | Privacy and cookie policy, Privacy Protection Law (Amendment 13) and the Data Security Regulations 2017; sections on the optional account (Google or Facebook), event promotion requests, posting an event (Cloudflare Turnstile, EXIF removed), the contact form and the Telegram bot; dated by `site.privacy.updated` (2026-11-27) | `web/src/pages/Privacy.tsx`, `site.privacy` in settings, and the storage table in `web/src/consent.tsx` |
| `/terms` | Terms of use: SPOTX only aggregates listings sold on other sites and owns no event or ticket; automatic sorting (genres, ages, prices, map, merging) may be wrong; sponsored events; adult events and minors; posting an event (admin approval, the poster's own ticket links, sold only on third-party sites) and the poster's declarations (responsible for the event, indemnity, a display licence); optional accounts (Google or Facebook, 16+, one per person, best-effort alerts, blocking); prohibited use (no bulk harvesting); provided as is, liability capped at ILS 100, covering the site, the Telegram bot, alerts and emails; indemnity; error reports and removal; Israeli law, Tel Aviv-Jaffa courts, Hebrew prevails. Dated by `UPDATED` in the file (2026-11-27) | `web/src/pages/Terms.tsx` |

## Cookies and tracking

- **No advertising cookies.** Google Analytics loads only after consent (the "analytics" category in `consent.tsx`).
- **Necessary browser storage** (settings, consent choice) needs no consent, but it is listed on
  the privacy page.
- **Two optional categories:** `analytics` (Google Analytics) and `external`: OpenFreeMap map tiles
  (`tiles.openfreemap.org`, OpenStreetMap data), which load only after consent. jsDelivr
  (`cdn.jsdelivr.net`) is listed as a necessary request.
- **Fonts are self-hosted.**

The cookie banner and the list of everything stored on the device live in `web/src/consent.tsx`.
Keep that list in sync with the code.

## Optional accounts (personal data, since 2026-10-29)

Signing in with Google or Facebook is optional; browsing, search, the map and ticket links never need it.
Saving an event, an alert or posting an event does. For those who sign in, the `users`
table keeps the Google id or the app-scoped Facebook id, email, name, picture URL, email language, an
optional gender answer (`users.gender` and `plan_votes.gender`: only to count men and women in an outing group), saved events and alerts, when the terms
were accepted (`terms_accepted_at`) and the weekly-digest consent with its time (Communications Law §30A:
the digest is off until the user ticks it). No IP address or user agent is kept with an account. Deleting
the account removes everything at once; removing the SPOTX app in Facebook deletes it too. Processors:
Railway (hosting, DB), Google and Meta (sign-in), Resend (email), Cloudflare Turnstile (the posting form's
check). The privacy page section
"User account (optional)" and the terms section "Accounts, alerts and emails" describe this; the
storage list has `spotx_session`, `spotx_signin` and `spotx-saved` (saved event ids on the device, used only
where Google sign-in is not configured, and moved into the account at sign-in). Emails come from
`SPOTX <events@spotx.fun>` (a sender with no inbox); replies and every request go to contact@spotx.fun, which
the site shows only on a click (never in the HTML or as plain text in `/site`). Each email has a one-click
unsubscribe; the digest goes only to users who ticked it. See [accounts](accounts.md).

## Server-side records with no personal data

- **Ticket-link clicks** store no IP address, cookie or user agent (see [ticket links](ticket-links.md)).
- **Event view counts** (`popularity`): one row per event, visitor and day; the visitor is a hash of IP + user agent with a per-process salt, no IP or cookie kept. The privacy page lists it. Rows older than `popularity.keep_days` (365) are deleted with the hourly retention.
- **Telegram bot:** nothing kept before "I agree"; usage rows carry a hash of the chat id. See [bot](bot.md).
- **UTM tags** go to the seller in the link itself; we set nothing in the visitor's browser.

Adding client-side analytics later would mean updating `consent.tsx` and the privacy page.

## Open items

- [x] **Privacy contact email:** `site.privacy.email` is contact@spotx.fun (also the contact address).
- [ ] **Accessibility coordinator:** `site.accessibility.email` is contact@spotx.fun; the coordinator's name is still empty.
  The law requires a reachable coordinator.
- [ ] Have a lawyer review the privacy policy text, the account and email sections, and the §30A
  consent wording.
- [x] The privacy page's account section names the optional gender and what an outing group keeps (28.11.2026).
- [ ] Privacy Protection (Data Security) Regulations 2017: `users` is a personal-data database. Write
  its definition document and access list, and check which security level applies.
