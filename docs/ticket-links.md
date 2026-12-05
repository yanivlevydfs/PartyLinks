# Ticket links: UTM tags and click counting

Every ticket link on the site points to `/go/<code>` (the event's 8-character short-link code; `/go/<listing id>`
still answers for older links), never straight to the seller. This redirect is the only place a seller's URL leaves
the server. On each click it:

1. **Looks up the event.** An unknown event (one that is over is deleted) or a non-http(s) URL returns `410 Gone`, so search engines drop the link.
2. **Counts the click** in the `clicks` table (`clicks.py`), unless the visitor is a crawler (Googlebot checks
   `offers.url`; that is not a click).
3. **Adds UTM tags** to the seller's URL (`utm.py`). For a posted event (`community`) with several ticket
   links, `?link=N` picks one of them (`extra.ticket_links`); else its first.
4. **Redirects (302)** with `Cache-Control: private, no-store` and `X-Robots-Tag: noindex, nofollow`.

`/go/` is rate-limited per IP (`security.go_rate_limit_per_minute`, 20 per minute). `robots.txt` allows it:
Google crawls the JSON-LD `offers.url`, which is this redirect (`seo._ticket_url`); crawlers' visits are not
counted.

## UTM tags

These let sellers see, in their own analytics (GA4 or similar), the visits, clicks and sales that
came from SPOTX, per event.

```
https://seller.example/e/123?ref=x&utm_source=spotx&utm_medium=affiliate
    &utm_campaign=<event slug>&utm_content=buy&utm_term=<city>
```

| Tag | Value |
| --- | --- |
| `utm_source` | `utm.source` in settings (`spotx`) |
| `utm_medium` | `utm.medium` in settings (`affiliate`) |
| `utm_campaign` | The event's slug (or id): one campaign per event |
| `utm_content` | Where on our page it was clicked (see below) |
| `utm_term` | The event's city |

How the seller's URL is handled:

- **Seller parameters stay as they are.** Every other parameter is kept byte for byte.
- **Old UTM tags are replaced.** Any `utm_*` tag already on the URL belonged to whoever linked the
  seller before, so ours replace it.
- **Empty values are left out.**
- **Turning it off.** `utm.enabled: false` disables tagging.

There is no affiliate commission or payment system yet. The tags are for attribution only. A
seller's affiliate ID can be added per source in `utm.py` when there is one.

## Other outbound links (content providers)

Every other link to an outside site that supplies content is tagged in the browser by `outbound()` in
`web/src/utm.ts`: `utm_source=spotx`, `utm_medium=referral`, `utm_campaign` = our page, `utm_content` =
the link.

| Campaign | Content | Link |
| --- | --- | --- |
| `stores` | `site`, `box-office` | Ticket sites' home pages and box offices on /stores |
| `place` | `book`, `site`, `menu`, `instagram` | A restaurant / bar's booking (Ontopo...), site, menu, Instagram |
| `artist` | service name (`spotify`, `youtube`...), `profile` | An artist's pages |
| `venue` | `web`, `facebook`, `instagram` | A venue's own pages |
| `event` | `description` | Links inside an event's description |

Links to our own site, and to tools we only hand off to (maps, Waze, calendars, share buttons,
WhatsApp, Telegram), are not tagged. A new external link to a content provider goes through
`outbound()`. A link whose scheme is not http(s), `mailto:` or `tel:` (a source's `javascript:` / `data:`)
becomes `about:blank`; the place card's links are also kept to http(s) on the server
(`placeinfo/details.py`, security audit 5.12.2026).

## Where the click came from (`?at=`)

| Value | Link |
| --- | --- |
| `buy` | Main "buy" button on the event page |
| `alt` | The same event at another seller ("also at") |
| `bar` | Mobile sticky buy bar |
| `side` | The desktop side card on the event page |
| `seo` | Server-rendered page for crawlers |
| `map` | The event panel on the map |
| `tg` | The Telegram bot's event cards |
| `tg-app` | The site opened inside Telegram |

Any other value is left out of the tags and stored as no placement, shown as `unknown` (the list: `utm.PLACEMENTS`).

## Click counting

Each click stores the event id, seller, event title, city, placement and time.

- **No personal data.** No IP address, cookie or user agent is stored, so no consent banner entry
  is needed.
- **History outlives events.** Clicks are not tied to events by a foreign key, so they stay after
  retention deletes the event.

The numbers are in the admin console's **clicks** tab and at `GET /admin/api/clicks?days=N`.

Counting started with the deploy of 22.10.2026; there is no history before it.
