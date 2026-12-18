# Images and artwork

Every picture SPOTX shows: where it comes from, how it is downloaded, checked and stored, how the browser gets it,
and the card drawn when an event has none.

**The rule: the browser never gets another site's image URL** (`pictures.py`). Sites refuse visitors abroad or
answer 404 to them (bonire.live, 28.11.2026), so every picture the site, the emails and the bot show is a copy
stored here: event pictures at `/images/`, drawn cards at `/artwork/`, artist photos at `/artist-photos/`, venue
logos at `/venue-logos/`. A picture not stored yet, a failed download, or a site logo / favicon / placeholder
(`parsing.is_site_logo`) counts as no picture. The API's `image_url` is our stored copy only
(`pictures.live_image_url`).

## 1. Where a picture comes from

- **The source:** a scraper puts artwork URLs in `ScrapedEvent.images` / `image_url`: from the site's API,
  JSON-LD `image`, or the page's `og:image` (`parsing.og_image`). Never a placeholder logo; scrapers pass URLs
  only and never download or convert.
- **Kept or borrowed** (`service.fill_artwork`): an event its source sends without a picture keeps its stored one
  (`known_images`), else borrows the picture of another listing of the same show (by title). A source that would
  fetch a linked page only for its artwork first asks for the stored picture of that page (`linked_artwork`).
- **The group:** an event with no stored picture of its own shows a duplicate listing's (`api._group_covers`,
  [dedup](dedup.md)).
- **Profiles:** artist photos and venue logos from the ticket sites' profiles (section 5).

## 2. Download (`media.py`)

- **When:** each batch of saved events starts a download pass in the background while the run goes on, and the
  run's post-processing downloads the rest ([scanners](scanners.md)). A pass takes every not-yet-stored picture of
  that source (`MediaStore.download_pending`), in chunks of 50 (`PERSIST_CHUNK`), at the source's
  `http.concurrency`.
- **Client:** the source's own (`MediaStore.client`): its proxy or VPN and User-Agent; a source that speaks as
  Chrome (`http.impersonate`) fetches its pictures as Chrome too (Eventim Light's Akamai). A 403 / 407 / 502, a
  proxy error, or PRES's mislabelled "Content-Encoding: base64" is tried once more with a plain direct client
  (img.makore.app refused the proxy's addresses, 29.11.2026).
- **Public hosts only:** both clients check every request, redirects included (`media._public_host`): an address
  that resolves to loopback, the private network (Railway's `*.railway.internal`) or link-local is refused, so a
  source's picture link cannot make the worker call our own services (security audit 5.12.2026). An address that
  does not resolve here is left to the request (the proxy may still reach it).
- **Checks:** at most `media.max_bytes` (15,000,000); the type is read from the bytes (JPEG, PNG, GIF, WebP magic),
  else the declared one, and must be in `media.allowed_content_types` (JPEG, PNG, WebP, GIF, AVIF, HEIC, HEIF;
  never SVG / HTML, which would run on our origin). An unreadable (cut-off) file is not stored.
- **Failures:** recorded on the row (`error`, `error_at`) and retried after `media.retry_failed_after_hours` (6).
  A 429 from the image host stops the pass; the rest wait for the next one.

## 3. Storage and WebP

- `media.storage: filesystem` (production): files on the volume under `media.directory` (`data/media`), at
  `<source>/<sha1(url)>.<ext>`; the row in `event_images` keeps `local_path`, `content_type`, `size_bytes`,
  `downloaded_at`. (`database` keeps the bytes in `event_images.data`; artwork still there moves to files at
  startup.)
- Each stored file becomes two WebP copies made with Pillow (`pillow_heif` opens HEIC): **640** wide for cards and
  **960** for the event page (`VARIANT_WIDTHS`), quality `media.webp_quality` (78); an animation becomes an animated
  WebP. The original is then deleted. A picture over `media.max_pixels` (50,000,000) or unreadable keeps its
  original. Old 1280 copies (made before 23.11.2026) are shrunk to 960. A copy follows the EXIF orientation; a
  broken EXIF block (no TIFF header: mugics / tarbut screenshots, 18.12.2026) is ignored, the picture as stored.
- Files are named by URL, so the same flyer for several events is stored once; writes are atomic (a temp file,
  then rename).
- **Poster fingerprint** (4.12.2026, step 2 of the owner's dedup plan): `MediaStore._store` hashes the 640 copy as
  it stores it into `event_images.poster_hash` (pHash, 64 bits; `""` when unreadable; `database` storage hashes the
  bytes), so one flyer on two sites can tell their listings are one event. `partylinks.poster_hash` computes
  `imagehash.phash`'s value without numpy / scipy (they would add ~100 MB to the image); `imagehash` is a dev
  dependency for the tests only. Pictures stored before: `partylinks poster-hashes --batch 200 --limit N --pause 1`
  (small batches, a pause between; not run on production on 4.12.2026). Nothing reads the hashes yet.

## 4. How the browser and others get them

| Path | What | Cache |
| --- | --- | --- |
| `/images/<id>/<640\|960>.webp` | A stored picture's copy (a 1280 ask gets the 960) | `public, max-age=31536000, immutable` (an id's picture never changes; a new URL is a new row); the original, served while no copy exists, 1 hour |
| `/images/<id>` | The picture (its 960 copy) | as above |
| `/artwork/<id>`, `/artwork/<id>/<640\|960\|1280>.webp` | A drawn card (960 serves the 1280) | 1 hour |
| `/images/<id>/mail-<w>x<h>.jpg`, `/artwork/<id>/mail-<w>x<h>.jpg` | JPEG crops for emails and the Telegram bot (mail apps don't crop and don't reliably draw WebP; chat apps fetch JPEG reliably): 1104x552 (the lead card at 2x) or 224x168 (a row's thumbnail at 2x), quality `mail.image_quality` (82), made on the first request and kept under `<media>/_mail/` (`mail/images.py`) | `mail.image_cache_seconds` (7 days) |
| `/artist-photos/<key>.webp` | An artist's photo | 1 day, ETag |
| `/venue-logos/<key>.webp` | A venue's logo | 1 day, ETag |

These paths are static for the rate limit (`security.STATIC_PATHS`). The site asks for the 640 copy on cards and
the 960 on the event page (`web/src/ui.tsx` `sized`); `Img` shows the title on the site's gradient when there is no
picture or it fails to load. Google's event data (JSON-LD) carries real pictures only; link previews (og:image)
may use the drawn card.

## 5. Artist photos and venue logos

- **Artist photos** (`artist_photos.py`, since 28.11.2026: Israeli sites refused browsers abroad, and the artists
  index drew letters for ASTRIX and Asher Swissa): after each source's run, its artist profiles' photos are
  downloaded with that source's client, at most `media.artist_photos_per_run` (400), by default only for artists
  with an upcoming event in Israel (`media.artist_photos_israel_only`), and stored as one WebP
  `media.artist_photo_width` (640) wide in `artist_profiles.photo`. A profile without a stored photo shows none, and
  the artists index shows one of the artist's event pictures instead (`artistdb.shown_image`).
- **Venue logos** (`venue_profiles/`, Eventer's ~80 clubs and halls): one WebP in the row; a profile with no stored
  logo has none.

## 6. Upkeep and cleanup

- **Variant check** (`build_missing_variants`), in the background at each start: converts originals still on disk
  (`media.variant_threads`, 2, at a time), shrinks old 1280 copies, and downloads again stored rows whose files
  are gone.
- **Retention:** deleting a past event deletes its pictures' files and copies unless another row still uses them
  (`MediaStore.delete_files`), and its drawn card.
- **Orphan sweep** (`sweep_orphans`), after each retention run and from the admin's maintenance tab (count /
  delete): deletes files no image row or user upload claims; files younger than an hour are kept, and nothing is
  deleted when the table returns no stored file at all.
- The sweep and the variant check read every stored image row (~330k) in a **long read session**
  (`db.long_read()`, 707d4fc): the normal 2-minute statement cut-off cancelled the sweep beside the running sources
  (1.12.2026 15:07).

## 7. Drawn cards for events with no picture

An event none of whose listings (its whole duplicate group) has a picture, stored or still downloading, gets a
drawn card instead: the event's name as the largest text, up to 4 ticket sites selling it as pills (`MAX_STORES`),
day, time and city, and SPOTX, on one of about 200 backgrounds (8 palettes, glow positions and 3 texture motifs)
chosen by the event's id, so an event always looks the same. Cards are 1280x960 (4:3).

### Rules

- **Only with no picture.** A picture a scraper found but has not stored yet means wait. A real picture
  always wins: once one is stored, the card is deleted on the next pass, and the save step itself re-checks
  (a picture that arrives while a card is being drawn means the card is not written).
- **Always the event's name**, plus the stores, the date and the place.
- **Gone with the event.** Retention deletes the card with its event (`db.delete_events` ->
  `artwork.models.delete_artwork`); a pass also deletes cards whose event ended or is no longer its group's
  primary listing.
- **In the database**, as the event's picture: table `event_artwork` (its own table: the scrapers rewrite
  `event_images` on every run).

### How it runs

A worker job, `artwork:draw`, two minutes after start and then every `artwork.interval_minutes` (15) (`artwork/jobs.py`):

1. **Plan:** a read-only `Database.long_read` finds the events that need a card (`service.needing`, a whole-table
   anti-join, serial plan), outside the write lock; a short write then deletes the cards no longer needed (in
   one write session the read held every source's save and met the 2-minute timeout under load, 10.12.2026); the events to draw (new, or changed since their card was drawn: name, stores,
   date, city) are copied into plain `Job` objects. At most `artwork.per_pass` (1,500) a pass (production had 4,284 events with no picture on 2026-10-29: three passes).
2. **Draw, concurrently:** asyncio tasks, 4 at a time (`CONCURRENCY`, bounded by the CPUs), each in a thread.
   Pillow's blur, resize and WebP encoding run outside the GIL. No transaction is open while drawing.
3. **Save, one transaction per card:** re-check that the event still has no picture, then one upsert writes
   both sizes (WebP 1280 and 640) and the signature. The bytes live only in that row, so card and database
   succeed or fail together. One card's failure never stops the others; it is tried again next pass.

Measured locally on 28,000 events: finding them 1.5 s; drawing 104 ms a card with 4 at a time (320 ms one at a
time).

### Where it shows

`/artwork/{id}` (1280) and `/artwork/{id}/{640|960|1280}.webp` (960, what the event page asks for, serves
the 1280 card: `artwork/routes.py` `SIZES`), cached an hour; `/artwork/{id}/mail-<w>x<h>.jpg` for emails. It is the event's `cover_url` only
when neither the event nor its group has a picture (`api._summary_extras`): cards, the event page, saved
events, the bell, emails. Link previews (og:image) use it too; Google's event data (JSON-LD) keeps real
pictures only (`seo._cover(..., drawn=False)`). `/artwork/` counts as static for the rate limit, like
`/images/`.

### Drawing

`artwork/draw.py`: Pillow, the Heebo font (`artwork/fonts/Heebo.ttf`, OFL) and `python-bidi` for Hebrew
(Pillow here has no bidi engine; a character with no bidi class, such as an emoji newer than the server's
Unicode, is left out of the drawing, since python-bidi asserts on it). Store names come from `web/src/sourceNames.json`, the same file the website
builds in (the Docker image copies it beside the code). A new source needs its name there.

## 8. Debugging a missing picture

1. The event's rows in `event_images`: is there a URL at all (the scraper found none, or only a logo)?
   `downloaded_at` empty and `error` set: the download failed (`error` says why: a 403, not an image, too big);
   it is retried after 6 hours. Neither: the run's download pass has not reached it yet.
2. A stored row: does `local_path` exist on the volume with its `.640.webp` / `.960.webp`? A missing file is
   fetched again by the variant check at the next start.
3. No picture in the whole group: the drawn card shows within one `artwork:draw` pass (15 minutes).
4. Production: `curl -s -o /dev/null -w "%{http_code} %{content_type}" -A "Mozilla/5.0"
   https://spotx.fun/images/<id>/640.webp` must give `200 image/webp`; `scripts/audit_sources.py --prod` reports
   `art`, `ctype`, `dlerr` and `webp` per source.
