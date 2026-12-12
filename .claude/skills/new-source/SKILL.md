---
name: new-source
description: Add a new SPOTX source / scraper / scanner (סורק, סקאנר) for an events site, end to end - site recon, scraper module, categories, map, stores, tests, deploy and production check. Use whenever the user gives a site URL to add, asks for a "smart scanner" like Chillz, or asks to fix how a new source was added.
---

# New source (scanner)

Follow `docs/adding-a-source.md` step by step. It is the procedure; this skill only says how to run it.
Read first: `docs/scanners.md` (what a run does: fetching, routes, listing -> detail, partial / failed / skipped,
saving, enrichment, geocoding, dedup, pictures, run health), `docs/categories.md` (site label -> our genres) and
`docs/dedup.md` (how listings across sources merge).

## Robustness checklist (detail and the incident behind each rule: `RESILIENCE.md` beside this file)

- [ ] JSON parsed, never a regex that assumes a JSON type (ids as str or int, 7335c84)
- [ ] Removed / undated / not-public / not-on-sale / members-only / vendor-busy answers skipped quietly, not failures
- [ ] Headers the site's own pages send (Meetup's Apollo client name, ea8b5dc); redirects without `Location` followed
- [ ] Every item isolated (`stream_isolated`, `optional()`, per-item try + `record_failure` with a reason)
- [ ] Pagination bounded for endless series; events yielded as read; big catalogues in saved chunks
- [ ] Timeouts per fetch; progress reported in long waits (else "stuck" after 15 min)
- [ ] Resume: `fresh_ids` used where there is one request per event
- [ ] `run_priority` (low for hours-long scans), cheapest route, polite pace, `robots.txt`
- [ ] Whole-table reads in `db.long_read()`; artwork URLs only (stored here as WebP)
- [ ] Fixtures per quirk, a test for the empty and the changed-schema case; post-deploy audit and run health

## Mandatory for every source (none may be skipped)

- **Full coverage: every category and every menu (the owner's rule, 23.11.2026).** List every
  section the site has: the main menu and its sub-menus, every category / genre / tag page (try the
  ids or slugs around the known ones, e.g. `/category/1..60`), the footer links, the sitemap, the
  calendar and any events API. The scanner reads all of them, and every section that holds events is
  read. Write the list (section → read / not read and why) in the source's config comment. "Not
  read" only for what truly is no event (a blog, a shop, a gift card, past archive). Tzavta's
  Short Theatre Festival (`/category/17`) was missing because only some categories were read. This
  applies to existing scanners too: when touching one, check its site's sections again.
- **Every event in every section is extracted.** Pagination runs to the last page (no `max_pages` / limit
  caps that cut it off; "load more" / infinite-scroll APIs followed to the end); no fixed N-day horizon
  when the site lists further ahead (planet / ravhen read only 14 days); every date / performance of an
  event is read, not only the first. Where the site shows a count per category, the scanner's count
  matches it: write both numbers in the report.
- **Every slug, not only the listed ones (the owner's rule, 24.11.2026).** Events / products that no
  category or menu lists still have a page: collect their slugs from every place that names one, and
  read each: the XML sitemaps (every entry of the index; one that answers HTML is broken, say so), the
  HTML site map page (`/sitemap/`, `/site-map/`), landing pages (every page of the page / post sitemaps),
  the home page, sibling subdomains and their sitemaps (`app.`, `tickets.`, `shop.`), the box office's
  own lists (an Eventer profile `/user/<u>/getData`, a Smarticket tenant), sequential ids in the backing
  API (scan 1, 2, 3... to a gap of misses past the highest known id), the Wayback index when the site
  has none of these. Count what each one adds over the categories and write it in the config comment.
  toMix: 132 of 540 products were in no category (only `/sitemap/` named them, Anafaza among them), and
  BiggerPicture master 30 (a February show) has no app page (only the id scan finds it).
  **Links from other sources too:** a box office / ticket site whose events can be link-only (a
  link-in-bio party, a private Eventbuzz / Go-Out / Ticket Tailor page) reads `self.linked_urls` (other
  sources' `purchase_url`s + its own stored pages) and sets `link_hosts = ("<its host>", ...)` on the
  scraper class, so links to it inside other sources' descriptions (a municipality's page) are read too.
  A link the owner sends that nothing names goes in the source's `extra_slugs` / `event_pages` config
  with its date (eventbuzz `rainn26`, `dmrt66`). The stored `url` is the page the owner knows (iwant's
  `/<slug>`, not `event.php?id=N`) when the site has one.
- **Categories:** every site category / chip mapped to our genres (`enrichment.genres` keywords, or
  `declared_genres_only` when the site's own categories are precise; the whole pipeline: `docs/categories.md`).
  `check_source.py` shows no `NO GENRE`.
- **Public events only:** no school-internal, closed, private or cancelled listings; titles that are none go in the
  global `enrichment.skip_titles`, a source's classes / courses in its `skip_title_words`.
- **Pictures stored here, never hotlinked:** pass artwork URLs only; the browser never gets another site's image
  URL (`pictures.py`). A picture that fails to download shows the group's or the drawn card (`docs/artwork.md`).
- **Skip quietly what is not a failure:** 404 / 410 pages are skipped by `record_failure` already; a site's
  answer that means "nothing to read" (a members-only page's 401 / 403, a "not on sale" or virtual-queue 400, a
  redirect of an ended event) is skipped in the scraper, not recorded, or every run is `partial`.
- **WebP:** artwork URLs passed through; in production `https://spotx.fun/images/<id>/640.webp` answers
  `200 image/webp`, and `event_images.content_type` is set in the DB.
- **Scheduler:** its own `cron:` twice a day on a free minute (`check_source.py` shows no `CRON CLASH`).
- **Scan priority (the owner's rule, 1.12.2026):** every new block sets `run_priority: high | mid | low`
  (`partylinks/run_priority`: which waiting scan takes a free slot first). Ask the owner which level when
  the request does not say; `mid` is the default for an ordinary source, `high` only for a main source
  people wait on (goout), `low` for a slow scan (hours a run: at most 3 low scans run at once,
  `run_priority.max_running`). A munievents site may set its own level (high sites read first). Never put
  several blocked sites low together: read back to back at the run's end, each waiting out its timeouts,
  they stopped the run as stuck with 0 events (1.12.2026). Name the level in the report.
- **Municipal sites:** a site whose every event links to a box office another source reads gets
  `sold_by: [<host>]` on its `munievents` site (the stores page counts that box office's events; the empty-site
  checks skip it). A site no route reaches (VPN 502, no answer) may get `municipal_proxy: true`: the paid
  static Israeli proxy (`http.municipal_proxy`, Railway only) first, the VPN behind it.
- **JSON + shops:** a display name in `web/src/sourceNames.json`, an entry in `STORES` in
  `web/src/pages/Stores.tsx` (shop URL + kind: tickets / venue / culture / cinema / abroad / guide / city), so it
  appears on `/stores` (`GET /ticket-sites`) and in the source filter; `search.source_aliases`; the `SCRAPERS`
  registry; the `docs/sources.md` row (with its queue / route column) and count. If the DB schema changed,
  update `docs/database.md`.
- **Existing coverage checked first:** `git grep -n -i -E "<domain>|<venue name>" -- config src`
  (eventer `users:`, arenas venue slugs, Smarticket / PRES / Tickchak tenants). Name any overlap in the
  config comment; dedup merges it.
- **Audit before it is called finished (mandatory, both runs):**
  1. Static, before the commit: `python scripts/audit_sources.py <name>` shows `PASS` in every column
     (registry, sourceNames.json, STORES, alias, docs row and its times, free cron, test file, no key in its fixtures,
     skip_title_words, tenants with a city or venue).
  2. Production, after the deploy and the source's first finished run (read-only):
     `railway ssh --service web -- "PYTHONIOENCODING=utf-8 python - --db --json" < scripts/audit_sources.py > prod.txt`,
     then `python scripts/audit_sources.py <name> --prod prod.txt`. No `FAIL` for the source: genres,
     city, map, artwork stored, `content_type`, failed downloads, the 640 / 960 WebP copies, the run,
     unpinned venues, unmapped categories, tenants, sites with no upcoming event (`sites`: `FAIL` above 25%,
     `sold_by` sites skipped). A `WARN` gets a fix or a line in the report. A low
     city / map coverage the site itself causes (secret spots, region-only listings) goes into the
     script's `REASONS` with the evidence; a pinned venue without a city is our gap, never a reason.
- **Rules the source audit of 23.11.2026 found missing (each one broke a live source):**
  - An alias is never an everyday word ("לאן", "מה קורה", "יוצאים", "פרס", "הבמה"): an alias in a query
    turns the whole search into "sold on that site".
  - A category that is a genre only as the site's own label ("מלודיק", "דאנס", "טברנה") goes into
    `enrichment.declared_genres`, not `enrichment.genres` (which also reads titles and texts).
  - A tenant / host whose halls are all in one town gets `city:`: hall names that name a village
    under `places_min_population` never give a city. A council or company playing in several towns
    gets none.
  - One tenant, site or listing page that fails costs only its own events: wrap each one in
    `optional()` / `stream_isolated` (one site's 503 failed a whole eventpro run).
  - Every yielded event passes `is_current`, today's past hours too (not only `date < today`).
  - Artwork URLs must download: after the first run `art` and `dlerr` are clean (a listing's other
    picture path answered 404 for every Barak event; an S3 header broke curl for the cinematheque).
  - An event abroad has a city: when the site has no city field, the venue address's town.
  - A site that is empty between editions or parties (a festival, a two-week guide, a one-party
    page, an app with test rows only) sets `may_be_empty: true`, or 0-event runs get it paused.
  - Pages saved as test fixtures carry the site's third-party keys and tokens (a Google Maps `AIza...`
    embed key, analytics IDs with secrets, any `key=` / `token=` value). Blank each one
    (`key=REDACTED_THIRD_PARTY_KEY`) before the commit: GitHub secret scanning flagged tarbut.events'
    Maps key (`6c06079`). The audit's `keys` column greps `tests/fixtures` for them.
- **Prices: a 0 is not "free" (the owner's rule, 29.11.2026).** A paid ₪330 Funzing workshop showed as
  free: Funzing's own page says `"price": "0"`, and Tickster, OGO, Makore copied it. The same "0 = no
  price" was found in Bonire, Airdrop, HappyTLV parties, Bar Giyora's store, Leaan, Eventbrite, a
  Tickchak page (seller_page) and a Shotgun tier named "10 £ ON THE DOOR". So:
  - Never `is_free=price == 0` on a bare 0. Free only when the site says so: `isAccessibleForFree`, its own
    flag (`priceIsFree`, `isFree`, `is_free`, `pricing.kind == "free"`), or the tier / text naming it
    ("חינם", "כניסה חופשית", "ללא עלות", "free"). Otherwise the price is `None` (unknown), never 0.
  - A 0 tier whose name carries a price ("$15 GA", "10 £ ON THE DOOR") is that price, `pay_at_door`.
  - A store / guide that lists a show it does not sell (a venue's WooCommerce at ₪0, a guide's "0") is
    "no price"; the seller's own listing sets it.
  - A guide (a site that repeats other sites' events: the stores page's `guide` kind) goes into
    `dedup.guide_sources`: its free / ₪0 never makes an event free while a seller in the group sells it.
  - Check after the first production run: `railway ssh --service web -- "PYTHONIOENCODING=utf-8 python -
    <name>" < scripts/audit_free_prices.py`: `contra` must be 0, or each case a stated reason (a members'
    free tier, a Meetup RSVP).
  - A test per source: a 0 without the free signal gives no price; with it, free.
- **Place cards ("open today", one per day: `venues.PLACE_LISTING`) must be true on that day:**
  - Only with the place's real hours, or for what is open every day (parks, beaches, streets). A museum,
    gallery, market or amusement park without hours is not listed (the Tel Aviv Museum is closed on
    Sundays; markets on Saturdays): read the hours from the site (tamuseum reads its visit page) or skip.
  - A club is open on its party nights only: no daily card without hours (happytlv `hours_only`,
    secrettelavivplaces `event_night_kinds`); its parties come as events.
  - A kosher place has no Saturday card (secrettelavivplaces `shabbat_weekday`).
  - Never a party's poster as a place's picture: the Art Club card wore the "6+1=12" poster and read as
    that party on another date. No picture is better than another event's.
- **Home rows:** genres in `home_rails.exclude_genres` (now `[cinema]`, the owner's rule) never show in any
  home row. A new source of movies needs no change; a new genre the owner bans goes in that list.
- **Config valid before every push (and after every rebase):**
  `python -c "import yaml; yaml.safe_load(open('config/settings.yaml',encoding='utf-8'))"` and
  `python -c "from partylinks.config import get_settings; get_settings()"`. A broken settings.yaml
  stops prod from deploying. Files are CRLF: keep each line inside its own source's block.
- **Types:** `python -m pyrefly check <your files>` shows no ERROR (the owner's IDE shows them; a None
  attribute access is a crash waiting).

1. Read `docs/adding-a-source.md` in full before touching code.
2. Recon (section 1): robots.txt, the data the page itself loads, platform already covered?, access
   (plain / `impersonate: chrome` / `israel_proxy` / `vpn: true` when even the free Israeli proxies fail /
   `municipal_proxy: true` when even the VPN fails). If the auto-mode classifier denies probing,
   stop, explain, and ask the user for a narrow `autoMode.allow` rule in `.claude/settings.local.json`.
   **Access test, in this order, cheapest first:** 1) direct (plain request) 2) via proxy
   (`israel_proxy: true`) only if direct fails 3) VPN (`vpn: true`) only if both fail. Configure the
   first that works and report it (direct / proxy / vpn).
   **Israeli-only sites:** the local machine may be abroad, so a local request proves nothing.
   Run the dry run inside the production container, through the Israeli VPN (it writes nothing):
   `railway ssh --service web -- "PYTHONIOENCODING=utf-8 python - <name> --show 10" < scripts/check_source.py`. The image has no `scripts/`, so the script goes in on stdin. `railway run` would run
   locally, not in Railway. Needs this machine's SSH key registered (`railway.cmd ssh keys add`)
   and ssh.railway.com in `~/.ssh/known_hosts`.
   **A source not deployed yet** is not in the image (`KeyError: '<name>'`): build a bundle that carries the new
   module(s) and settings block, then run it the same way:
   `python scripts/predeploy_bundle.py <name> <module> > bundle.py` and
   `railway ssh --service web -- "PYTHONIOENCODING=utf-8 python - <name> --show 10" < bundle.py`
   (prints the run's counts: events, end given / missing, hour known, priced / free / none).
3. Build in a new file only (`src/partylinks/scrapers/<name>.py` + `tests/test_<name>.py`);
   existing files get the hook lines of section 4 and nothing else. Never edit another source to
   make room.
4. **Every event fully placed and categorised:** site categories mapped to our genres (no `NO GENRE`;
   a category that maps to nothing gets keywords or a new genre, section 3), ISO `country` + venue
   `time_zone` for every event abroad, `city` on every event, and a location: coordinates or a
   geocodable venue + address (never a city centre as the venue's pin). Read the coverage lines:
   city below 100% or map below ~90% needs a fix or a stated reason.
   Run `python scripts/check_source.py <name> --show 10` until it says `OK`; fix every `NO GENRE`,
   `PAST` and `CRON CLASH` line. Then ruff on every file as written, the new test file and the tests of the
   files touched, and `npx tsc` in `web/` if web changed. The full pytest (~45 min) only in the background,
   output to a file, never beside live scans.
5. Commit only your hunks (other sessions share master; check `git diff --cached` first), one local commit per
   source. **Never push without the owner's explicit yes:** each deploy restarts every source and gives
   10-15 minutes of 503s, so pushes are batched. After the deploy `SUCCESS` (checked once, not polled in the
   foreground), verify in production (section 8): run, `--runs`, read-only DB counts, `640.webp` is
   `image/webp`, event page 200.
6. Audit it (the mandatory step above): `scripts/audit_sources.py <name>` static before the commit,
   the production `--db` run after its first run. Fix every `FAIL` before calling it finished.
7. **After the first production run, measure it yourself (never wait to be asked):** the run's row
   (`scrape_runs`: status, found / saved / failed), and per source from the DB (read-only, `is_listed` rows,
   upcoming): events, **0 without a genre** and the genre spread (a stray genre = noise from the text: see
   12.12 below), **map share and the venues without a pin**, cities, prices. Every `FAIL` and `WARN`
   (`pins`, `cats`) fixed in a new commit, or a measured reason written down.
8. Report to the user in Hebrew: counts from production (events, map, genres), what the site lacks,
   the audit line, commits. Tick every box of section 9; a source with an unticked box is not finished.

## Every place a new source must appear (check each one; `audit_sources.py` covers the first six)

1. `SCRAPERS` registry (`src/partylinks/scrapers/__init__.py`) and its `config/settings.yaml` block
   (cron, `run_priority`, route, the sections comment, `labels` / categories for **every** site category).
2. `web/src/sourceNames.json`: the Hebrew display name.
3. `web/src/pages/Stores.tsx` `STORES`: shop URL + kind (it shows on `/stores` and in the source filter).
4. `search.source_aliases` (never an everyday word).
5. `docs/sources.md`: its row (with queue / route) **and the source count in the first line**.
6. `tests/test_<name>.py` + `tests/fixtures/<name>/` (third-party keys blanked).
7. `README.md`: the "N configured sources" count (it said 201 while there were 213, 12.12.2026).
8. `docs/network-routes.md`: regenerate with `python scripts/routes_doc.py` (its counts went stale for days).
9. `docs/categories.md`: when the source joins `title_genres_only`, `declared_genres_only` or
   `declared_genres`, name it there.
10. `docs/PENDING-PUSH.md`: a line under "ממתין לדחיפה".
11. Saved site pages as fixtures trip the design hook (impeccable): suppress per file and rule with
    `impeccable hooks ignore-value <rule> "*" --file tests/fixtures/<name>/<page>.html --reason "..."`,
    never a folder-wide ignore without the owner.

## Lessons of 12.12.2026 (each one broke or nearly broke a new source that day)

- **Israel's date, never UTC's:** a "today" / sitemap cut-off / date window must be
  `datetime.now(zone(self.timezone)).date()` (`partylinks.parsing.zone`). `datetime.now(UTC).date()` and
  `date.today()` (the container is UTC) give yesterday between 00:00 and 02:00 Israel time (mots, eventati,
  eventbrite, tarbuta fixed). Before the commit: `git grep -n -E "now\(UTC\)\.date\(\)|date\.today\(\)" -- <your files>`
  must be empty.
- **A pin for every venue with many events, and the official locality as its city:** eilat.city's 65 Timna Park
  cards had no Waze point and city Eilat; the prod audit failed `pins`. The park lies in the Eilot regional
  council (OSM, measured from production): a place outside a town takes its regional council, even when the
  site writes "`<place> - <nearby city>`". Coordinates only from OSM / the site, measured from production; a venue
  OSM does not know and the site gives no address for stays off the map (bgu's Be'er Sheva pubs), never guessed.
- **Every site category mapped:** after the first run the prod audit's `cats` lists site categories that map to
  nothing ('משפחתי', 'הפנינג', 'שחייה' on eilat.city): map each (the source's `labels` / declared genres).
- **Genres from the text can be noise:** a tour's text that names the museum's winter fair gave it `markets`;
  a concert's page gave `exhibitions`. Read the genre spread in production; when the body talks about more
  than the event, put the source in `enrichment.title_genres_only` (and in docs/categories.md).
- **A series package is not one date's price:** "40 ש״ח למפגש או 200 ש״ח לשישה מפגשים" showed ₪200 for one
  meeting. Split a price line on "או" only when every side has its own price ("50 ₪ מה-17.12 או בדלת" stays
  whole), and drop offers for several meetings / a subscription / a punch card (hamiffal `_PACKAGE`).
- **A bare 0 is never free** (the 29.11 rule) also in old shared code: `is_free=price == 0` was still in
  `tribe.py` (gagarin, babebar). Grep the modules you reuse: `git grep -n "is_free=.*== 0"`.
- **No year on the site:** a year may come only from a full date written on the page, a weekday that must match,
  or the dates' own order anchored on the page's `dateModified`; say so in the report (ramathanadiv). Prose like
  "סודות פך השמן" with the year only in a URL is not a date.
- **No end on the site:** the end rule (start + 3 h, capped 23:59) applies; count those events in the report.
  When the page lists a programme past that end (a 12:30 session, end rule 11:30), say so as an open item.
- **Duplicates check:** two rows of one source at one hour and place where one has `is_listed = false` are an
  old copy the site dropped, not a dedup bug (dedup leaves unlisted rows alone; the site does not show them).
