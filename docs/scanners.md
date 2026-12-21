# How a scanner works

What happens inside one source's run, from the first request to the stored, grouped, pictured event. When a run
starts, the run queue and scan priority, and resuming after a deploy are in [scheduler](scheduler.md). Adding a
source: [adding a source](adding-a-source.md). The list of sources: [sources](sources.md). In depth: genres in
[categories](categories.md), grouping in [dedup](dedup.md), pictures in [artwork](artwork.md).

The run is `ScrapeService._run` (`src/partylinks/service.py`); the scraper contract and the HTTP transport are
`BaseScraper` (`src/partylinks/scrapers/base.py`).

## 1. Before the first request

The service builds the source's scraper from its `sources.<name>` block and hands it what is already known:

| Field | What it holds | Used for |
| --- | --- | --- |
| `known_images` | Stored artwork URLs per event | Skip a per-event artwork request; keep a picture a listing dropped |
| `linked_urls` | Other sources' ticket links to this site, links to its hosts in their texts (`link_hosts`), and its own upcoming pages; loaded only for a scraper with `reads_linked_urls = True` | Read events the site's lists hide (link-only parties, private pages) |
| `own_pages` | This source's stored upcoming pages (`reads_own_pages`) | Read them again even when discovery fails |
| `fresh_ids` | Events read since the interrupted or blocked run(s) this run follows (at most `scheduler.resume_skip_hours`, 48 h, back) | A source with one request per event may skip those pages; they count as found and still listed |
| `known_artists` | Artist profiles this source saved | Fetch only new profiles |
| `wanted` | Whether enrichment would keep an event | Spend extra requests only on kept events |

## 2. Fetching

Every request goes through `BaseScraper.request` (`get_json`, `get_text`, `post_json`):

- **Own client per source**, built from the global `http` block plus the source's `http:` overrides (timeout,
  `concurrency`, `request_delay_seconds`, headers, `impersonate: chrome` for sites that check the TLS
  fingerprint: curl_cffi).
- **Pace** (`pace.py`): a 429 / 503 halves the requests in flight and doubles the pause (at most
  `http.pace.max_delay_seconds`, 10 s); `pace.up_after` (50) answers in a row without one speed it up again. A
  direct source still throttled at the slowest pace moves to the proxy for the rest of the run
  (`pace.proxy_when_slowest`). The pace lives for one run.
- **Retries:** 408, 425, 429, 500, 502, 503, 504 and Cloudflare's 520-524 and 530 (its 1xxx origin errors: never a refusal of our IP, so never `blocked`) are retried `http.max_retries` (3)
  times with exponential backoff from `http.backoff_seconds` (2 s), or after the site's `Retry-After`. A page
  that answers 200 without its data (`ParseError`) is tried once more.
- **Routes:** by default through `http.source_proxy` (the Evomi pool on Railway), moving to the next proxy when a
  proxy fails or the site refuses its IP (403, 429 / 503, a firewall's non-standard code). `israel_proxy: true`
  puts the free Israeli proxies first; `vpn: true` uses only our Israeli VPN; `municipal_proxy: true` puts the
  paid static Israeli proxy first, the source's own route behind it. Every proxied source ends its pool on the
  VPN. Setup: [deployment](deployment.md), [VPN](vpn.md).
- **Blocked:** a site's block page (`is_blocked`), a refusal of our VPN, or every Israeli proxy dead raises
  `SourceBlockedError`: the run stops at once and keeps what it collected.

## 3. Listing, then detail pages

A scraper's `scrape()` yields `ScrapedEvent`s. Most read a listing (an API, a sitemap, category pages: every
category and menu of the site, see [adding a source](adding-a-source.md)), then each event's page:

- `paginate()` reads every listing page, in parallel when the total is known, else window by window until a
  short page. A failing page is recorded and skipped; the first page must succeed.
- `stream_isolated()` reads detail pages concurrently and yields each event as it completes, so a run cut
  short keeps everything read so far.
- `optional()` wraps a secondary request (prices, artwork, a lookup): on failure the event is still saved with
  what it has.
- `events()` drops titles holding a `skip_title_words` word (the source's classes, courses, rentals;
  `base.skipped_title`: "חוג" drops "חוגים", never "חוגגים", a celebration).
- **The page's text beside its JSON-LD** (4.12.2026): a JSON-LD description is often cut (140 / ~300 characters,
  an excerpt with "[…]") or a one-line summary, so most detail-page scrapers also read the page's body (its about
  text, ages, FAQ, lineup notes, door time, price range) and lay it out with `partylinks.event_text`; the JSON-LD's
  text stays the fallback. Per source: [sources](sources.md).

### Failed, partial, skipped

| Result | When |
| --- | --- |
| Skipped quietly (not a failure) | A page that answers 404 / 410 (the site removed it); answers a source marks as "nothing to read" (a members-only Luma calendar's 401 / 403, BiggerPicture's "not on sale" / virtual-queue 400, Coing's redirect of an ended event) |
| Failure (`record_failure`) | Any other item or listing page that still fails after the retries; listed in the run's `failures` (first 200 kept) |
| `success` | No failures |
| `partial` | Finished with failures, or a post-processing step failed |
| `failed` | An exception stopped the run, the save failed, or no progress for `scheduler.stall_timeout_seconds` (15 min: "stuck"). Any answer from the site, a new event or a stored image counts as progress |
| `blocked` | `SourceBlockedError` |
| `interrupted` | A deploy or shutdown stopped it; the next run resumes (see [scheduler](scheduler.md)) |

## 4. Per event, before saving

1. **Past events are never stored:** an event already over (`retention.is_current`, the same rule as display and
   purge) is dropped.
2. **Enrichment** (`Enricher.enrich`, `enrichment.py`):
   - `enrichment.skip_titles` drops what is not a public event (school-internal, closed, test rows);
   - Arabic venue / address names become their Hebrew names (`hebrew_places`); the slug is made;
   - **genres** ([categories](categories.md)): the site's own categories (`source_genres`) and, with `detect_genres_from_text`, the title and
     text, matched against `enrichment.genres` keywords; `declared_genres_only` sources use their categories
     only, `title_genres_only` sources their title only, `genre_text_chars` reads only a source's text start;
     `title_genres` are read from the title only; a holiday genre far from that holiday's dates is dropped
     (`holiday_genres`, `holiday_genre_days`); online events get the online genre;
   - **times:** a kids' / seniors' event "starting" at 01:00-05:59 is a 12-hour clock's afternoon and moves 12 h on
     (not abroad, not party genres);
   - lineup from the artists and the text; free tiers marked;
   - **entry and prices:** free only when the site says so (a free flag, a tier or text naming it: `free_entry_keywords`);
     a bare 0 is no price. Free entry "until" an hour comes from the free tier's sale end or text
     (`free_until_max_hours`, `free_until_early_hours`); a sold-out event has no free entry; discounts flagged;
   - time slot, canonical city (in Israel, its Hebrew name), the city's area.
3. **Artwork:** an event its source gave no picture keeps its stored one, or borrows another listing's of the same
   show (`fill_artwork`).

## 5. Saving

Events are saved in batches of 200 (`SAVE_BATCH_SIZE`) while the run goes on (`upsert_events`, `db.py`); a batch
the database rejects is saved row by row, a bad row recorded as a failure.

- **Events:** an unchanged event (same `content_hash`) gets only `last_seen_at` and `is_listed`; a new or changed
  one the full upsert. `offers_changed_at` moves only when the offers' fingerprint changed.
- **Ticket tiers:** an upsert per (event, position) that skips unchanged tiers, and a delete of positions past
  the new count.
- **Price history:** before the overwrite, each change is a `deal_changes` row: `new`, `price_down` / `price_up`,
  `free_entry_started` / `ended`, `sold_out` / `back_on_sale`, `tiers_changed`, `relisted`.
- **Images:** `event_images` rows; a picture still listed keeps its downloaded copy. Each batch's pictures are
  downloaded in the background while the scrape goes on.
- Artist names from lineups go to the artist book in the same transaction.

After the scrape: a `success` run that found events marks the source's upcoming events it no longer lists as
unlisted (`is_listed = false`, a `delisted` change), unless the block sets `unlist_missing: false`. A partial,
failed or empty run proves nothing and unlists nothing.

## 6. After the scrape (post-processing)

Each step runs under the same stall watchdog; a failing step only makes the run `partial`.

1. **Pictures** (`media.py`): the rest of the pending downloads, with the source's own client; each stored as WebP
   640 / 960 on our volume. The browser never gets another site's image URL. Details: [artwork](artwork.md).
2. **Grouping across sources** (`dedup.py`, `regroup`; in full: [dedup](dedup.md)): listings of one event (one party on GO-OUT, Eventer and a
   guide) share a `group_id`, one of them `is_primary`. Two listings match on the same local date when one links
   to the other's page, or when titles are similar (`dedup.title_similarity`, 0.85), start times within
   `max_start_gap_minutes` (60) and places within `max_distance_meters` (300); stricter and looser variants
   cover strong titles, subset titles and party nights. The primary is a listing still on sale, by
   `dedup.source_priority`; the group's price is the best one still buyable, and a guide's (`guide_sources`) 0 or
   free never prices an event a seller sells. Every listing is kept as a purchase link.
3. **Geocoding** (`geo.py`): events without coordinates get, in order, a manual pin (`geocoding.venues`), another
   stored event's point at the same venue or street and number, or a Nominatim answer at street precision inside
   the event's city (cached in `geo_cache`). City centres never become a pin. Regroup and geocode are
   coalesced: many finishing sources share one pass.
4. **Artist profiles**, their **photos** (stored as WebP, `artist_photos.py`) and **venue profiles**.

## 7. Judging the run

`runs/health.py`, after every scheduled run:

- **Bad run:** `failed`, `blocked`, 0 events (unless `may_be_empty: true`, where 0 is healthy), under 30% of the usual count, or over
  15% of its items failed. Retried after 15 min, 1 h and 3 h; still bad, the source is paused and the admins are
  emailed. See [admin](admin.md), "Run manager".
- **Empty sites:** a multi-site source (munievents, matnasnet, smarticket tenants...) logs its sites with no
  upcoming events (sites with `sold_by` excepted): a warning, not a bad run.

## 8. Checks

- `scripts/check_source.py <name>`: a read-only dry run with coverage (map, genre, venue, city, artwork, ticket
  link, price, time), categories against genres, past events, cron clashes; `OK` / `FAIL`.
- `scripts/audit_sources.py`: static columns `reg`, `name`, `store`, `alias`, `docs`, `cron`, `test`, `skip`,
  `subs`, `keys`; with `--prod` (production data, read-only) `events`, `genre`, `city`, `map`, `art`, `ctype`,
  `dlerr`, `webp`, `run`, `pins`, `cats`, `tenant`, `sites`.
- `scripts/audit_free_prices.py <name>`: events shown free that their own source prices (`contra` must be 0).
