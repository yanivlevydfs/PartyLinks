# Community coupons

We don't know the discount codes the ticket stores hand out; our visitors do. Anyone shares a code for one event
at one store, **no sign-in needed**, everyone sees it on the event page, cards carry a **🏷️ coupon** tag (like *discount* and
*free*), a **🏷️ יש קופון** filter sits beside **🎟️ הנחה**, and the crowd's "worked / didn't work" votes keep the list honest.

Code: `src/partylinks/coupons/` (backend), `web/src/coupons/` (UI), `tests/test_coupons.py`.

## Contents

- [The model](#the-model)
- [Rules for a code](#rules-for-a-code)
- [Who may do what](#who-may-do-what)
- [Votes and hiding](#votes-and-hiding)
- [API](#api)
- [UI](#ui)
- [The "has coupon" filter](#the-has-coupon-filter)
- [Settings](#settings)
- [Lifecycle and clean-up](#lifecycle-and-clean-up)
- [Wiring outside the package](#wiring-outside-the-package)
- [Tests](#tests)
- [Production checks](#production-checks)
- [Ideas for later](#ideas-for-later)

## The model

A **store** is a ticket site: an event row's `events.source` (`eventer`, `tickchak`, ...). A **listing** is one
store's page of an event: one `events` row (`events.id`). The same show sold on three sites is three listings
in one dedup group (`events.group_id`, see [dedup.md](dedup.md)), so each store has its own codes.

### `event_coupons`

| Column | Type | Notes |
| --- | --- | --- |
| `store` | `varchar(32)` | **PK.** The listing's `events.source`; the server checks it matches the listing |
| `event_id` | `text` | **PK.** The listing's `events.id` |
| `code_key` | `varchar(64)` | **PK.** The code NFKC-normalised and case-folded: `Summer10` = `SUMMER10` |
| `code` | `varchar(64)` | The code as the user typed it (trimmed): what visitors copy |
| `note` | `text` | Optional "what it gives": `10% הנחה`, `1+1 עד 22:00` |
| `user_id` | `varchar(32)`, nullable | Who shared it. FK `users.id`, `ON DELETE CASCADE`. **NULL: a guest** (signed out) |
| `guest_key` | `varchar(32)`, nullable | A guest's address as HMAC-SHA256 with the session secret (32 hex), never the address itself: only for their daily cap |
| `created_at` | timestamp | |
| `works`, `fails` | `int` | Vote counts, recounted from `coupon_votes` on every vote |
| `last_worked_at` | timestamp | The latest "worked" vote |

The primary key **(store, event_id, code_key)** is the uniqueness rule: a code is there once per store and
event. Adding it again (any case) answers `409 duplicate`. The same code at another store of the same event
is a different coupon. Index `ix_event_coupons_event (event_id)` serves the event page and the cards.

No foreign key to `events` (like `saved_events`): `db.delete_events` removes coupons with their event.

### `coupon_votes`

| Column | Notes |
| --- | --- |
| `store`, `event_id`, `code_key` | **PK** + FK to `event_coupons`, `ON DELETE CASCADE` |
| `user_id` | **PK** + FK `users.id`, `ON DELETE CASCADE`: one vote per user per coupon |
| `worked` | `true` worked, `false` didn't |
| `at` | When |

Both tables are created by `Database.create_schema` (on the app's one `Base`); no migration step.

## Rules for a code

`coupons/rules.py`, the owner's rule of 2.12.2026:

- **2 to 16 characters** (`code_min_length`, `code_max_length`).
- **Letters** (upper and lower case, any script: Hebrew codes exist), **digits** and **special characters**:
  `Summer-10`, `חבר20`, `VIP#2026!`, `SAVE@20`, `A/B%1`.
- **No** spaces, control characters or invisible ones (zero-width space, bidi marks): a code must be typeable.
- **No** phone numbers (9+ digits in a row) and **no** links (`http:`, `www.`, `t.me/`, `wa.me/`).
- Full-width / compatibility characters are folded (NFKC): `ＶＩＰ２０` is saved as `VIP20`.

The note: up to 80 characters, one line, no links, `@handles` or phone numbers (spam, scalpers' contacts).

Errors come back as a reason the UI words in Hebrew / English: `code_length`, `code_invalid`, `note_length`,
`note_invalid`, `duplicate`, `limit_user`, `limit_day`, `limit_listing`, `event_gone`, `own_coupon`.

## Who may do what

| | Visitor | Signed-in user | Admin |
| --- | --- | --- | --- |
| See coupons and copy a code | ✓ | ✓ | ✓ (also hidden ones) |
| Add a coupon | **✓, no sign-in** | ✓ | ✓ |
| Vote worked / didn't work | sign-in popup | ✓, not on their own | ✓ |
| Edit (code, note) | ✗ (not even their own) | **own only** | **any**, guests' included |
| Remove | ✗ (not even their own) | **own only** | **any**, guests' included |
| List | | own, in the profile | all, in the admin tab |

Another user's coupon answers "not found" to an edit or remove (it never says whose it is).

**Guests** (the owner, 2.12.2026: "you don't need to be logged in to add a coupon"): a signed-out visitor adds a
coupon with no sign-in. It has no owner (`user_id` NULL), so it is not in any profile and the guest can't edit or
remove it; the form tells them so. The admin manages it like any other (the admin tab shows "Guest" as its
author). A guest's cap: `max_per_guest_day` coupons in 24 hours per address, counted by `guest_key`. Voting
stays for signed-in users (one vote per account). `allow_guests: false` brings back "sign in to add".

Limits per user: `max_per_user` standing coupons, `max_per_user_day` added in 24 hours; per guest address:
`max_per_guest_day`; per listing:
`max_per_listing`. Writes use the account routes' guard: our pages only (`X-Requested-With: spotx`) and the
per-IP `accounts.rate_limits.me`.

### Editing

- A changed **note**, or only the **case** of the code: the coupon keeps its votes.
- A new **code** is a new coupon to the crowd: its votes (for the old code) are deleted and counts restart at 0.
  If the new code is already on that listing: `409 duplicate`.

## Votes and hiding

Each user has one vote per coupon: worked, didn't, or none (tapping the pressed button takes it back). The
counts are recounted from `coupon_votes` under a row lock, never incremented, so they can't drift.

**Hidden** when `fails >= hide_min_fails` (3) **and** `fails >= hide_ratio × works` (2×): 3 fails vs 1 work
hides it; 3 vs 2 stays. A hidden coupon disappears from the event page and the cards' count; its owner still
sees it (marked "hidden") in the profile and on the page, and the admin sees it everywhere.

Order on the event page: net votes (works − fails), then the latest to work, then the newest.

## API

All answers to personal reads are `Cache-Control: private, no-store`. Every 404 is answered as 410 by the
app's handler (site-wide). One coupon's key **(store, event_id, code)** travels in the **query string** on edit
and delete, never in the path: a code may contain `/`, `#`, `%` or `?`.

| Method | Path | Who | What |
| --- | --- | --- | --- |
| `GET` | `/api/coupons/{event_id}` | anyone | The event's coupons over every store of its group, `stores` one can add to, `admin` flag |
| `POST` | `/api/coupons` | **anyone** (guest or user) | `{store, event_id, code, note?}` → 201 the coupon; 409 `duplicate` / limits; 422 rules; 401 only when `allow_guests` is off |
| `POST` | `/api/coupons/vote` | user | `{store, event_id, code, worked: true / false / null}` → the coupon with new counts |
| `GET` | `/api/me/coupons` | user | My coupons with their event (title, date, link) |
| `PATCH` | `/api/me/coupons?store=&event_id=&code=` | user, own | `{code?, note?}` (`note: ""` clears it) |
| `DELETE` | `/api/me/coupons?store=&event_id=&code=` | user, own | 204 |
| `GET` | `/admin/api/coupons?q=&show=all\|shown\|hidden&offset=&limit=` | admin | All coupons, newest first, with event and user; `q` matches code, note, store, event title, user name / email |
| `PATCH` | `/admin/api/coupons?store=&event_id=&code=` | admin | Edit any |
| `DELETE` | `/admin/api/coupons?store=&event_id=&code=` | admin | Remove any |

The cards: every event in `GET /events`, rails and the like carries `coupons: <n>` (shown coupons over its
group), from `routes.group_counts` in `api._summary_extras`: one grouped query per page of cards. Lists are
cached, so a new coupon reaches the cards' tag when the list's cache refreshes; the event page shows it at once.

## UI

All in `web/src/coupons/`:

| File | What |
| --- | --- |
| `EventCoupons.tsx` | The event page's "קופונים מהקהילה" section, under save / share: the codes (tap to copy), store name when there's more than one, the note, 👍 / 👎 votes, "yours" tag, edit / remove for own (any for the admin), the add form (store picker, code, note), errors in words, a disclaimer |
| `MyCoupons.tsx` | The profile's (`/account`) "הקופונים שלי": each coupon with its event link and date, votes, edit / remove |
| `AdminCoupons.tsx` | Admin tab **coupons**: totals, hidden count, search, filter all / shown / hidden, inline edit, remove, paging |
| `CouponTag.tsx` | The cards' amber tag "🏷️ קופון" / "🏷️ 3 קופונים", beside *discount*, not on a sold-out card |
| `useCoupons.ts` | Queries and actions (add, vote, edit, remove); a refused write throws its reason |
| `i18n.ts` | Hebrew / English texts and error wording |
| `coupons.css` | Styles: the code as a dashed "ticket stub" with a copy button, amber accents |

A signed-out visitor adds a coupon straight away (with the guest note); a vote asks them to sign in (the
site's sign-in popup, back to the page). If
the feature is off (`coupons.enabled: false`) the API answers 404 and every part of the UI renders nothing.

## The "has coupon" filter

A toggle chip **🏷️ יש קופון** / **🏷️ Has coupon**, right after **🎟️ הנחה**, on every events list (desktop
toggles, the phone's filter sheet, the "active filters" pills, the empty-result suggestions) and on the map.

| Layer | Where | What |
| --- | --- | --- |
| API | `GET /events?coupon=true` (also `/events/map` and every list sharing `event_filters`) | `true`: events with a shown coupon; `false`: the rest |
| SQL | `coupons/filters.py` → `has_coupon(cfg, wanted)`, called from `api.build_event_filters` | The event's group has a listing with a **shown** coupon (crowd-hidden ones don't count), or the event itself has one when it has no group |
| Off | `coupons.enabled: false` | `true` matches nothing, `false` matches everything |
| State | `web/src/store.ts` `couponOnly` | Default off; cleared by "clear filters" |
| Params | `web/src/Filters.tsx` `filterParams` | `coupon: "true"` when on |
| Map link | `web/src/map/url.ts` | `?coupon=1` in a shared map link |
| Texts | `web/src/i18n.ts` `couponOnly` | `🏷️ יש קופון` / `🏷️ Has coupon` |

Freshness: lists are cached. A coupon's write (any INSERT / UPDATE / DELETE through the session counts,
`db._note_write`) marks every cached list stale, but an entry is never rebuilt before
`api.cache_min_fresh_seconds` (30 s) and a stale copy is served once while it rebuilds behind. So a new
coupon reaches the filter and the cards' tag within about 30-60 s; the event page shows it at once (its
coupon list is not cached).

## Settings

`coupons:` in `config/settings.yaml` (`coupons/config.py`); the admin can change any of it in the config tab.

| Key | Default | |
| --- | --- | --- |
| `enabled` | `true` | Off: no UI, routes 404, no tag |
| `code_min_length` / `code_max_length` | 2 / 16 | |
| `note_max_length` | 80 | |
| `max_per_user` | 50 | Coupons one user has standing |
| `max_per_user_day` | 15 | Added in the last 24 hours |
| `max_per_listing` | 20 | Codes on one store's page of one event |
| `allow_guests` | `true` | Anyone adds, no sign-in; off: sign in to add |
| `max_per_guest_day` | 5 | A guest's coupons in 24 hours, per address |
| `hide_min_fails` / `hide_ratio` | 3 / 2.0 | When the crowd hides a coupon |
| `shown_per_event` | 30 | On the event page, best first |

## Lifecycle and clean-up

- **Event over / deleted** (retention): `db.delete_events` → `coupons.models.delete_coupons` removes its
  coupons and votes. We keep no past events, so no past coupons.
- **Account deleted**: the user's coupons and votes go by `ON DELETE CASCADE`. A guest's coupons have no account:
  they go with their event, or by the admin.
- **Schema change for guests** (no migration step): `create_schema` drops `NOT NULL` from `user_id` and adds
  `guest_key` with its index at the next start.
- **Regrouping** (dedup): a coupon belongs to a listing, whose id never changes, so it follows its listing into
  whatever group it lands in.

## Wiring outside the package

Everything lives in `src/partylinks/coupons/` and `web/src/coupons/`; the rest of the app only connects to it:

| File | Line(s) |
| --- | --- |
| `src/partylinks/api.py` | `install_coupons(app)`; `coupons` on `EventSummaryOut`; the count in `_summary_extras`; the `coupon` filter parameter (`event_filters`, `build_event_filters` → `coupon_filter`) |
| `src/partylinks/db.py` | `import partylinks.coupons.models` (tables); `delete_coupons` in `delete_events` |
| `src/partylinks/config.py` | `coupons: CouponsSettings` |
| `config/settings.yaml` | the `coupons:` block |
| `web/src/pages/EventPage.tsx` | `<EventCoupons eventId={e.id} />` |
| `web/src/ui.tsx` | `<CouponTag n={e.coupons} />` on the card |
| `web/src/types.ts` | `coupons?: number` |
| `web/src/store.ts`, `web/src/Filters.tsx`, `web/src/i18n.ts`, `web/src/map/url.ts` | the "has coupon" filter |
| `web/src/accounts/AccountPage.tsx` | `<MyCoupons />` |
| `web/src/pages/Admin.tsx` | the `coupons` tab |

## Tests

`tests/test_coupons.py`: the code / note rules (16 characters, special characters, phones, links, invisible
characters), add / duplicate (any case) / another store, the wrong store, signed-out and cross-site refusals,
the event page over the group, the cards' count, votes (not one's own, change, take back), the profile list,
removal of one's own only, hiding by votes (owner still sees it), limits, the feature switch, edit (note keeps
votes, new code resets them, duplicate, invalid), the admin's list / search / filter / edit / remove, codes with
`/ # % ? &` end to end, clean-up with the event and with the account, and the filter: `?coupon=true / false`
over the group, a crowd-hidden coupon not counting, an event with no group, the feature switched off; guests:
adding with no sign-in, duplicate, the daily cap, no edit / remove / vote for a guest, the address never kept,
the admin listing ("Guest"), editing and removing a guest's coupon, `allow_guests: false`.

## Production checks

Run inside the production `web` container (`railway ssh --service web`, the script on stdin), against the
app on `127.0.0.1` and the production database. Times are Israel time.

### 2.12.2026, 21:10: first deploy (`cd3937ba`): read-only

The tables exist as designed (both empty):

| Table | Key | Foreign keys | Indexes |
| --- | --- | --- | --- |
| `event_coupons` | `store, event_id, code_key` | `user_id` → `users` (CASCADE) | `ix_event_coupons_event`, `ix_event_coupons_user_id` |
| `coupon_votes` | `store, event_id, code_key, user_id` | → `event_coupons` (CASCADE), `user_id` → `users` (CASCADE) | `ix_coupon_votes_user_id` |

| Check | Result |
| --- | --- |
| `coupons.enabled`, `code_max_length` | `true`, 16 |
| `GET /api/coupons/<event on 3 stores>` | 200, `private, no-store`, 3 stores, 0 coupons |
| `GET /events?coupon=true` | 200, total 0 (none yet) |
| `GET /events`: every card has `coupons` | yes (0) |
| `POST /api/coupons` signed out (then sign-in only) | 401 "sign in": nothing written |
| `GET /api/me/coupons` signed out | 401 |
| The site's JS | has the coupon UI and the filter |

### 2.12.2026, after the guest deploy (`86b110f7`): a guest coupon end to end

One test coupon, added and removed through the real API; the script deletes it in `finally` whatever happens.
Event `ogo:oLwrDD4m8JbrfungqPNG4D` (store `ogo`, sold on more than one store).

| # | Step | Result |
| --- | --- | --- |
| 0 | Schema after the start: `user_id` nullable, `guest_key` added, `allow_guests` on | ✓ (no migration step) |
| 1 | A guest (no sign-in) adds `GUESTTEST6785` | 201, `mine: false` |
| 2 | It shows on the event page | ✓ found |
| 3 | The guest removes it | 401: refused |
| 4 | The guest votes on it | 401: refused (votes need an account) |
| 5 | Its row | `user_id` NULL, `guest_key` set (not the address) |
| 6 | The admin's list | found, author none ("Guest") |
| 7 | The admin removes it | 204 |
| 8 | The event page after | gone |
| 9 | Clean-up | 0 test rows left |

Not run in production: a signed-in user's add / edit / remove and votes (the test can't tell the owner's account
from the other admin's, and votes need two accounts). They are covered by `tests/test_coupons.py`.

## Ideas for later

- A home row "קופונים פעילים" (the filter exists; a row would surface it on the home page).
- **Expiry**: an optional "valid until" per coupon, hidden after it.
- **Trust**: weigh votes by the voter's history; a user whose coupons keep failing gets a lower limit.
- **Alerts / bot**: "a coupon was added for an event you saved".
- **Store-wide codes**: a code valid for every event of a store (needs its own key: store + code).
