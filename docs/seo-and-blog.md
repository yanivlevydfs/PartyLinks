# SEO, social previews, AI visibility and the blog

The website is a React app, but crawlers, link previews and LLM fetchers often don't run
JavaScript. So `seo.py` serves every public page from FastAPI with its own `<head>` and a
plain-HTML copy of the content inside `#root`. React replaces that copy on load.

## Server-rendered pages

`/`, `/e/<code>` (an event; the old `/event/<slug>` answers 301 to it, see below), `/v/<code>` (a venue; the old `/venue/<name>` answers 301 to it), `/venues`, `/a/<code>` (an artist; the old `/artist/<name>` answers 301 to it), `/artists`, `/map`, `/abroad`,
`/abroad/<country>`, `/abroad/<country>/<city>` (and `/<sub>`), `/plan/<id>` (a "who's coming?" link's WhatsApp preview, `noindex`),
`/now`, `/tonight`, `/weekend`, `/genre/<genre>`, `/genre/<genre>/<when>`, `/city/<city>`, `/city/<city>/<sub>`,
`/region/<region>`, `/price/<band>`, `/places`, `/cities`, `/top` (this week's top), `/holidays`, `/holiday/<key>`,
`/accessibility` (`/accessibility-statement` answers 301 to it), `/privacy`, `/terms`, and the blog pages
(routes in `seo.register`; the landing paths in one loop there).

**Holiday pages** (`holiday_pages/pages.py`): `/holiday/<key>` lists the events from the holiday's eve to its
last day (a season holiday: its genre's events only), with a FAQ (`FAQPage` JSON-LD), an `ItemList` and
breadcrumbs; its sharing picture is the drawn `web/public/holidays/<art>-og.webp` when `holiday_pages.art`
names one, else the first event's artwork. A holiday with fewer than `holiday_pages.min_events` events has no
page yet. `/holidays` lists the coming ones; both are in the sitemap.
Each holiday page answers "when is it?" with its dates (the season's, for a season holiday), links its holiday
genres' pages (`enrichment.genre_groups.g_holidays` named after it: Christmas -> `/genre/christmas`,
`/genre/christmas_markets`, their city pages) and the other holidays, and its `ItemList` holds the events
themselves (`seo._event_item_list`: date, place, offers, image, organizer), not their links alone. A holiday
genre's landing page (`/genre/christmas`, `/city/jerusalem/christmas`) gets the same "when" question, the
same full `ItemList`, and a link to its holiday's page (`holiday_pages.pages.for_genre`). `/holidays` has an
intro, an `ItemList` of the holiday pages, a FAQ (the next holiday, each one's dates) and the genres' pages.

**The home page's rows** are not in the HTML, but its `<head>` preloads them
(`<link rel="preload" href="/events/rails?compact=true" as="fetch">`, `seo.HOME_RAILS_URL`): the download
starts with the page, and the app's own fetch of the same URL takes that copy.

Event pages live at a short link, `/e/<code>` (`partylinks.shortlinks`): 8 characters made by Sqids (`sqids`, with its blocklist) over `23456789bcdfghjkmnpqrstvwxz` (no 0/o/1/l/i, no vowels, one case), encoding 4 bytes of sha256 of the listing id and stored in `events.code`. It is the one canonical address of the event: `<link rel=canonical>`, `og:url`, the JSON-LD `url` / `@id`, the sitemap, llms.txt, the share buttons, emails and the Telegram bot all use it. `/event/<slug>` or `/event/<id>`, a code in capitals or with a tail (`/e/<code>/<words>`), and a duplicate listing's code all answer `301` to the group primary's `/e/<code>` (`Cache-Control: max-age=86400`: a regroup may change the primary); an event that is over, or an unknown code, `410`.

Venue and artist pages live at short links too, `/v/<code>` and `/a/<code>` (`partylinks.page_codes`): the same 8-character Sqids codes, made from `venue:<name>` / `artist:<name>` (lower case) and stored in `venue_codes` / `artist_codes` (code and name both unique; on a clash the next candidate). Codes are given by the worker, at its start and every ~15 minutes, to every venue with an upcoming event and every artist the index lists, never while a page is served. `/venue/<name>` and `/artist/<name>` answer `301` to the short link once there is one (before that, they are still served), as do a code in capitals or with a tail; an unknown code `410`. Every venue and artist link on the server's pages (the event page's lineup, its JSON-LD performers and organizer), the canonical and the sitemap use the short link; the web app moves an old address to it (`/landing-info` returns the name and short path).

A person's own pages, `/account`, `/saved`, `/alerts` and `/groups`, answer `200` with a bare `noindex` shell (a title
only) that the React app draws; they are in no sitemap.

Each page has:

- **Head tags:** `<title>`, description, canonical URL, and hreflang for Hebrew and English
  (`?lang=en`).
- **Body text:** an event's page holds its whole description in paragraphs, headings and lists
  (`partylinks.event_text`, the same blocks the app shows); JSON-LD and meta descriptions stay short.
- **Social previews:** Open Graph and Twitter card tags (the event artwork, or `og-default.png`)
  and local geo tags.
- **Structured data:** schema.org JSON-LD: `MusicEvent` / `Event` with offers, place, performers
  and dates, plus `BreadcrumbList`, `ItemList`, `WebSite`, `Organization`, `MusicVenue` and `Person`.
  Every field Google recommends is filled from what we know, nothing made up:
  - dates in the venue's own zone (Israel, or the venue abroad); a date-only event gets a date-only
    `startDate`; `endDate` is the seller's end, else the event's day
  - `offers.validFrom`: the seller's sale start, else when we first saw the event on sale
  - `organizer` (with `url`): the organizer the seller names, else the venue (its page here), else
    the selling site, always linked through `/go/` (no seller address in the page)
  - `performer`: the lineup, else the organizer
  - `location.address.addressCountry`: the event's own country (abroad), not always Israel

Unknown pages, and pages of events that are over (deleted), return `410 Gone` everywhere (api.py `_gone`), so search engines drop them instead of retrying a `404`. Filters on the site move the URL to their landing page
(`/genre/...`, `/city/...`), so filtered views are indexable.

## Crawl files

| File | Contents |
| --- | --- |
| `/sitemap.xml` | A sitemap index, with parts of up to 10,000 URLs at `/sitemap-<part>.xml`: upcoming events, venues, artists, landing pages and posts, with hreflang alternates |
| `/robots.txt` | Search engines and AI crawlers allowed. Private paths disallowed (`seo.ROBOTS_PRIVATE`: `/admin`, `/admin/api/`, `/health`, `/runs`, `/sources`, `/maintenance`, `/changes`, API docs, and the account paths `/account`, `/alerts`, `/saved`, `/groups`, `/auth/`, `/api/me`), plus the trap link (`security.trap_path`, `partylinks.page_guard`). `/go/` stays allowed: Google must crawl `offers.url`, and crawlers' visits are not counted as clicks. Data harvesters disallowed and also refused by the server |
| `/llms.txt` | A site summary, how to cite an event (its `/e/<code>` page), the holiday pages with their dates and genres' pages, the API, and the next 400 events (`seo.llms_limit`) |
| `/llms-full.txt` | Every upcoming event, in Israel and abroad (`llms_feed.py`): an index of days, cities and genres with their counts, each day at `/llms/events/<YYYY-MM-DD>.md`, each city with a `/city/<key>` page at `/llms/city/<key>.md` and each genre with a `/genre/<genre>` page at `/llms/genre/<genre>.md` (in Israel, linking that landing page; 1,000 events a page, `?page=2`), a line per event with its page, time, venue, city, country, price, lineup, genres and ticket link. Its own cache (an hour, 32 MB); days beyond 3 years and past pages answer 404 uncached |

The sitemap's URL list takes ~30 s at production size, so it is built once and reused for an hour
(`seo.sitemap_ttl_seconds`), rebuilt in the background while the old list is served; parts hold
`seo.sitemap_part_urls` (10,000) URLs.

**IndexNow** (`indexnow.py`, `site.indexnow`): new pages (events, venues, artists, landing pages) are sent to
Bing, Yandex, Seznam and Naver as soon as they exist, by a worker job; the URLs already sent are remembered in
`site.indexnow.state_file`. The key is public by design, served at `/<key>.txt`. Only for a public https
`base_url`, never from localhost.

Set `site.base_url` to the public domain: canonical links, the sitemap, JSON-LD and share
previews use it. Favicons and the web manifest are in `web/public/`. Their URLs carry a version
(`?v=spotx2`, in `index.html`, the manifest, `sw.js`, `offline.html`): after changing an icon, bump
it everywhere, or phones keep the old one (Android re-fetches a home-screen icon only when the
manifest's icon URLs change; iOS never updates one already added, it must be re-added).

## Blog (`blog.py`)

Evergreen guides that rank for what people search ("מסיבות חנוכה", "חיי לילה בתל אביב") and stay
fresh with live event lists.

Each post is a file `content/blog/<slug>.html`: a YAML header between `---` lines, then an HTML body.

- **Live event lists.** A comment such as
  `<!--events genre=techno when=weekend city=tel-aviv limit=6-->` in the body is replaced by
  matching upcoming events. `venue=`, `artist=` and `free=true` also work.
  `from=2026-12-01 to=2026-12-31` (local days, both included) keeps a month's roundup to its month.
- **Dated passages.** `<!--until 2027-01-01-->...<!--/until-->` around a sentence about a festival or a holiday
  takes it out of the post on that day, so a guide doesn't keep advertising what is over.
- **Weekly post.** A file in `content/blog/weekly/` (English in `weekly/en/`) is this week's post,
  Sunday to Saturday: dated this week's Sunday, so it is the newest post every week, with `{from}` /
  `{to}` (15.11) and `{from_iso}` / `{to_iso}` (for `from=` / `to=`) filled in. `this-week-in-israel` is one.
- **Pictures.** A post without `image:` shows the first event of its first live list. That lookup is kept
  per list and redone in the background after `blog.image_refresh_minutes`, so the magazine's list (`/posts`)
  builds without querying events.
- **Scheduled posts.** A post dated in the future, or marked `draft: true`, stays hidden until its
  date.
- **English version.** Every post also gets `content/blog/en/<slug>.html`: the same shape, with
  only `title`, `description` and `faq` in the header (date, category and the rest come from the
  Hebrew file) and the same `<!--events-->` comments. `?lang=en` serves it, with hreflang and
  sitemap alternates. A post without one is shown in Hebrew to English readers too.

Posts include `party-alerts-weekly-email` (Hebrew and English): saved events, party alerts and the weekly
email.

Posts are served three ways:

- **For crawlers:** server-rendered pages (`/blog`, `/blog/category/<key>`, `/blog/<slug>`).
- **For the React site:** JSON (`/posts`, `/posts/<slug>`).
- **For feed readers:** RSS (`/blog/rss.xml`).
