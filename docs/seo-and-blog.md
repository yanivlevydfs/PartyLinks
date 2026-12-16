# SEO, social previews, AI visibility and the blog

The website is a React app, but crawlers, link previews and LLM fetchers often don't run
JavaScript. So `seo.py` serves every public page from FastAPI with its own `<head>` and a
plain-HTML copy of the content inside `#root`. React replaces that copy on load.

## Server-rendered pages

`/`, `/e/<code>` (an event; the old `/event/<slug>` answers 301 to it, see below), `/v/<code>` (a venue; the old `/venue/<name>` answers 301 to it), `/venues`, `/a/<code>` (an artist; the old `/artist/<name>` answers 301 to it), `/artists`, `/map`, `/abroad`,
`/abroad/<country>`, `/abroad/<country>/<city>` (and `/<sub>`), `/plan/<id>` (a "who's coming?" link's WhatsApp preview, `noindex`),
`/now`, `/tonight`, `/weekend`, `/genre/<genre>`, `/genre/<genre>/<when>`, `/city/<city>`, `/city/<city>/<sub>`,
`/region/<region>`, `/price/<band>`, `/places`, `/cities`, `/top` (this week's top), `/holidays`, `/holiday/<key>`,
`/accessibility` (`/accessibility-statement` answers 301 to it), `/privacy`, `/terms`, the info pages
(`seo.INFO_PAGES`: `/about`, `/faq`, `/contact`, `/stores`, `/partners`, `/submit`, `/promote`) and the blog
pages (routes in `seo.register`; the landing paths in one loop there).

## Landing pages

Built by `seo._landing_paths` (the sitemap's list) and `seo.resolve_landing`; a page exists only while it has
enough upcoming events, so no link points to an empty page. Thresholds: `seo.genre_page_min` (3) and, for a
town without its own entry in `enrichment.cities`, `seo.town_page_min` (10).

| URL | What | Exists when |
| --- | --- | --- |
| `/now`, `/tonight`, `/weekend`, `/places`, `/cities` | Open now, tonight, this weekend (Thursday to Saturday night), places, the city index | always |
| `/genre/<genre>`, `/genre/<genre>/tonight`, `/genre/<genre>/weekend` | A genre in Israel | 3+ events (in that window) |
| `/city/<key>`, `/city/<key>/tonight`, `/city/<key>/weekend` | A city | 3+ events for a configured city, 10+ for another town |
| `/city/<key>/<genre>` | A genre in a city | the city has a page and 3+ events of the genre there |
| `/city/<key>/<genre>/tonight`, `/city/<key>/<genre>/weekend` | A genre in a city in that window ("טכנו בתל אביב בסופ״ש") | the city has a page and 3+ events of the genre there in that window |
| `/region/<region>` | A region (`-` for `_`: `gush-dan`) | 3+ events |
| `/price/<band>` | `under-50`, `50-150`, `150-300`, `300-plus` | 3+ events |
| `/abroad`, `/abroad/<country>`, `/abroad/<country>/<city>`, `.../<city>/<tonight / weekend / genre>` | Events abroad | 3+ events |
| `/holidays`, `/holiday/<key>` | Holidays (below) | 3+ events (`holiday_pages.min_events`) |
| `/top` | The week's most wanted (`weekly_top`) | always |

Each landing page has an `<h1>` that is also the title, a meta description, an intro paragraph and a FAQ
built from the live data, in Hebrew and English (`seo._landing_text`; for example `/city/tel-aviv`: "מה
עושים בתל אביב? אירועים ומסיבות בתל אביב"; `/genre/techno`: "טכנו: אירועים ומסיבות קרובים בישראל"). A city
also gets the intro from `content/city_intros.yaml`. The list shows up to `seo.landing_rows` (500) events,
dated events first and the places open every day after them. The page opens with an answer ("נכון ל-16/12/2026 יש N
אירועים...", with the next ones), and that line and the FAQ are counted in the database over every event of the page
(`seo.landing_facts`), not over the rows listed: search tools quoted "500 events" and a wrong cheapest price (16.12.2026).
City and genre pages link their full list, `/llms/city/<key>.md` or `/llms/genre/<genre>.md`, in the `<head>`. `/about`
and `/faq` are served with their whole text, from the app's own file (`web/src/pages/infoText.json`). Filters on the site move the address to the matching
landing page, so filtered views are indexable.

**Adding a landing page:** a new genre, city or region needs no code: once it has enough events it gets its
page, its sitemap entry and its llms feed (a city needs an `enrichment.cities` entry with a key, a genre an
`enrichment.genres` label). A new kind of page is code in `seo.py` (`_landing_paths`, `resolve_landing`,
`_landing_text`) and must reach the filter, the quiz, the map, the blog embeds, i18n and llms.txt too.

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

## Home page: search intent, site name and sitelinks

The home page targets the generic searches people make before they know any site ("אירועים", "מסיבות",
"לאן יוצאים הערב", "מה עושים בסופ״ש"), not the brand alone (6.12.2026).

| Element | Hebrew | English | Where |
| --- | --- | --- | --- |
| `<title>` | אירועים ומסיבות בישראל: לאן יוצאים הערב? · SPOTX | Events and parties in Israel: what's on tonight? · SPOTX | `seo.TEXT["site_title"]`; the same string in `web/index.html` and `Home.tsx` (`document.title`), so the title never changes after load |
| Meta description | כל האירועים והמסיבות בישראל במקום אחד: לאן לצאת לבלות הערב ובסופ״ש, הופעות, סטנדאפ, תיאטרון ומסיבות בכל עיר... | Every event, party and show in Israel in one place... | `seo.TEXT["site_desc"]` |

**Site name** (`WebSite` and `Organization` in the home page's `@graph`): `name` is `SPOTX`; `alternateName` lists
`site.alternate_names` and then the domain. Every name people may type is listed in Hebrew and in English
(the owner, 6.12.2026):

| Hebrew | English |
| --- | --- |
| ספוטאקס, ספוט אקס | Spot X, spotx.fun |
| ספוקס | SPOX |

Google picks the site name from `WebSite.name` / `alternateName`, the title and the headings
([Site names](https://developers.google.com/search/docs/appearance/site-names)); a new name is shown only
after the home page is crawled again. "spotx" on its own is shared with unrelated products (a Spotify patcher,
an ad platform), so brand queries are won by mentions and links to spotx.fun (plan, L3 / L4), not by markup
alone.

**Sitelinks** are chosen by Google, never declared. They follow the links the home page gives most weight to:
the first links of its server-rendered menu (`seo.SECTIONS`). The menu therefore opens with the intent pages
and the main cities and genres, in this order: `/tonight`, `/weekend`, `/genre/g_parties`, `/genre/g_live`,
`/genre/stand_up`, `/genre/theatre`, `/genre/g_kids`, `/city/tel-aviv`, `/city/jerusalem`, `/city/haifa`,
`/city/beer-sheva`, `/city/eilat`, then venues, artists, map, abroad, cities, magazine and the info pages.
Each link's text is the page's short name in the page's language. `tests/test_site_structure.py` checks that every
menu link is in the Hebrew and the English page and leads to a page that exists (a genre by its configured key).
Before adding a city or genre to the menu, check in production that its page answers 200 all year: a landing page
with too few events answers 410, and a menu link to it would be a broken link.

**Checking a change:** [Rich Results Test](https://search.google.com/test/rich-results) on `/` (WebSite,
Organization, no errors), then URL Inspection > Request indexing in Search Console. Sitelinks and the site
name follow within days to weeks; track them by searching "spotx.fun", "ספוטאקס" and "SPOX".

**The home page's rows** are not in the HTML, but its `<head>` preloads them
(`<link rel="preload" href="/events/rails?compact=true" as="fetch">`, `seo.HOME_RAILS_URL`): the download
starts with the page, and the app's own fetch of the same URL takes that copy.

Event pages live at a short link, `/e/<code>` (`partylinks.shortlinks`): 8 characters made by Sqids (`sqids`, with its blocklist) over `23456789bcdfghjkmnpqrstvwxz` (no 0/o/1/l/i, no vowels, one case), encoding 4 bytes of sha256 of the listing id and stored in `events.code`. It is the one canonical address of the event: `<link rel=canonical>`, `og:url`, the JSON-LD `url` / `@id`, the sitemap, llms.txt, the share buttons, emails and the Telegram bot all use it. `/event/<slug>` or `/event/<id>`, a code in capitals or with a tail (`/e/<code>/<words>`), and a duplicate listing's code all answer `301` to the group primary's `/e/<code>` (`Cache-Control: max-age=86400`: a regroup may change the primary); an event that is over, or an unknown code, `410`. An old `/event/<slug>` no row has any more (`seo.successor`) finds the event by the same title and date under a new id, else by the same date, source and id hash under a new title (Fever's titles became Hebrew, 4.12.2026).

Venue and artist pages live at short links too, `/v/<code>` and `/a/<code>` (`partylinks.page_codes`): the same 8-character Sqids codes, made from `venue:<name>` / `artist:<name>` (lower case) and stored in `venue_codes` / `artist_codes` (code and name both unique; on a clash the next candidate). Codes are given by the worker, at its start and every ~15 minutes, to every venue with an upcoming event and every artist the index lists, never while a page is served. `/venue/<name>` and `/artist/<name>` answer `301` to the short link once there is one (before that, they are still served), as do a code in capitals or with a tail; an unknown code `410`. Every venue and artist link on the server's pages (the event page's lineup, its JSON-LD performers and organizer), the canonical and the sitemap use the short link; the web app moves an old address to it (`/landing-info` returns the name and short path).

A person's own pages, `/account`, `/saved`, `/alerts` and `/groups`, answer `200` with a bare `noindex` shell (a title
only) that the React app draws; they are in no sitemap.

**Event pages in the site's hierarchy** (`partylinks.event_hubs`, 28.11.2026): an event page links by name to
every landing page that lists it and exists now (genre in its city, its city, genre in Israel, region,
country and city abroad, holiday), carries a `BreadcrumbList` by place and category (city > genre in the
city; abroad: country > city > genre), the most specific schema.org `Event` subtype by category
(`event_hubs.EVENT_TYPES`: `Festival`, `ComedyEvent`, `ChildrensEvent`, `TheaterEvent`, `ScreeningEvent`,
... music last, else `Event`), the town in the title, and one answer sentence (what, where, when, how much)
at the top of the page and in the description. A place listing ("open today": a bar, a lake, an escape
room) gets the place's own markup instead and is left out of the sitemap.

Each page has:

- **Head tags:** `<title>`, description, canonical URL, and hreflang for Hebrew, English (`?lang=en`) and
  `x-default`. An event page's title carries its town; descriptions are cut at `seo.description_chars`
  (300), an event's at `seo.event_description_chars` (160).
- **Body text:** an event's page holds its whole description in paragraphs, headings and lists
  (`partylinks.event_text`, the same blocks the app shows); JSON-LD and meta descriptions stay short.
- **Social previews:** Open Graph and Twitter card tags (the event artwork, or `og-default.png`)
  and local geo tags.
- **Structured data:** schema.org JSON-LD: the event's subtype (above) with offers, place, performers
  and dates, plus `BreadcrumbList`, `ItemList`, `WebSite`, `Organization`, `MusicVenue` and `Person`.
  Every field Google recommends is filled from what we know, nothing made up:
  - dates in the venue's own zone (Israel, or the venue abroad); a date-only event gets a date-only
    `startDate`; `endDate` is the seller's end, else the event's day
  - `offers.validFrom`: the seller's sale start, else when we first saw the event on sale
  - `organizer` (with `url`): the organizer the seller names, else the venue (its page here), else
    the selling site, always linked through `/go/` (no seller address in the page)
  - `performer`: the lineup, else the organizer
  - `location.address.addressCountry`: the event's own country (abroad), not always Israel

**JSON-LD by page:**

| Page | Types |
| --- | --- |
| `/` | one `@graph`: `Organization` and `WebSite` (with `alternateName`, above), `WebPage`, its event list, `FAQPage` |
| `/e/<code>` | the event's subtype (`MusicEvent`, `TheaterEvent`...) with `Offer`s, `Place`, `Person` performers, `Organization`; `BreadcrumbList`; `FAQPage` from its own fields. A place listing: the place's markup instead |
| Landing pages | `ItemList` of the events, `BreadcrumbList`, `FAQPage`; a city also `City` (abroad: in its `Country`) |
| `/holiday/<key>`, `/holidays` | `ItemList` of full events (date, place, offers, image), `FAQPage`, `BreadcrumbList` |
| `/v/<code>` | `MusicVenue` / place with `sameAs` from the venue's profile, its events |
| `/a/<code>` | `Person` with `sameAs` (Spotify, YouTube, Instagram... from `artist_links`), its events |
| `/blog/<slug>` | `BlogPosting` (below), `FAQPage` when the post has a `faq` |

Google shows no FAQ rich result since May 2026 and no event rich results in Israel or in Hebrew; the markup
is kept for Bing and the AI engines.

Pages are kept `seo.html_ttl_seconds` (300 s) in the server's cache.

Unknown pages, and pages of events that are over (deleted), return `410 Gone` everywhere (api.py `_gone`), so search engines drop them instead of retrying a `404`. Filters on the site move the URL to their landing page
(`/genre/...`, `/city/...`), so filtered views are indexable.

## Crawl files

| File | Contents |
| --- | --- |
| `/sitemap.xml` | A sitemap index, with parts of up to 10,000 URLs, each with the official schema's four tags, `<loc>`, `<lastmod>`, `<changefreq>` and `<priority>` (`seo.PAGE_RANKS`; Google and Bing say they ignore the last two), and the index with a `<lastmod>` per part (sitemaps.org; `<lastmod>`: an event's, venue's or artist's last reading, today for lists, the edit date for texts: `seo.TEXT_PAGES_CHANGED`, `seo.INFO_CHANGED`; no `<xhtml:link>` hreflang tags since 16.12.2026: the schema rejects them and a browser shows the file as bare text, and every page names its other language in its own `<head>`), in this order (`seo.sitemap_sections`, each page in one): `/sitemap-pages-<n>.xml` (Israel's landing pages, information pages, posts), `/sitemap-soon-<n>.xml` (events in Israel in the coming `seo.sitemap_soon_days`, 14), `/sitemap-<n>.xml` (everything else: later events, abroad, venues, artists). Apart since 15.12.2026: 22k coming events in Israel were listed among 256k, 184k of them abroad, while Googlebot asked for 37 addresses in 4.8 hours. Search Console reports each file's indexing on its own. `/sitemap-1.xml` and `/sitemap-2.xml`, submitted there before the split (15.12.2026), still answer, now with the start of "everything else": pages abroad, then the soonest events abroad |
| `/robots.txt` | Search engines and AI crawlers allowed (`seo.AI_CRAWLERS` named: OAI-SearchBot, ChatGPT-User, GPTBot, Claude-SearchBot, Claude-User, ClaudeBot, PerplexityBot, Perplexity-User, Google-Extended, Applebot-Extended, Bingbot), and a comment pointing AI assistants to `/llms.txt` and `/llms-full.txt`. Private paths disallowed (`seo.ROBOTS_PRIVATE`: `/admin`, `/admin/api/`, `/health`, `/runs`, `/sources`, `/maintenance`, `/changes`, API docs, and the account paths `/account`, `/alerts`, `/saved`, `/groups`, `/auth/`, `/api/me`), plus the trap link (`security.trap_path`, `partylinks.page_guard`). `/go/` (the ticket redirect) is closed to every crawler since 16.12.2026 (the owner: crawlers read our site, not the sellers'): it took 449 of Googlebot's 1,183 visits in four days, all to other sites. The links stay in the pages and the llms files, for people and for assistants to hand on. The cost: Google cannot follow `offers.url`, which matters for event rich results only, and it shows none in Israel. Crawlers that come anyway are not counted as clicks. Data harvesters disallowed and also refused by the server |
| `/llms.txt` | A site summary, how to cite an event (its `/e/<code>` page), the holiday pages with their dates and genres' pages, the magazine (every post's `.md`), where the city and genre feeds are, the main pages (all of them, with each city's genres and the cities abroad: `/llms/pages.md`, 5,000 a page), the API, and the next 400 events (`seo.llms_limit`) |
| `/llms-full.txt` | Every upcoming event, in Israel and abroad (`llms_feed.py`): an index of days, cities and genres with their counts and a link to every page of each (`?page=2`...), each day at `/llms/events/<YYYY-MM-DD>.md`, each city with a `/city/<key>` page at `/llms/city/<key>.md` and each genre with a `/genre/<genre>` page at `/llms/genre/<genre>.md` (in Israel, linking that landing page; 1,000 events a page, `?page=2`), a line per event with its page, time, venue, city, country, price, lineup, genres and ticket link. Its own cache (an hour, 32 MB); days beyond 3 years and past pages answer 404 uncached |

The sitemap lists every upcoming event in Israel and abroad (group primaries, no place listings), every
venue and artist with a page, the landing pages, the info pages and the posts, each in Hebrew and English.
`lastmod`: an event's `last_seen_at` day (Israel time), a landing page's today. The list takes ~30 s at
production size, so it is built once and reused for an hour (`seo.sitemap_ttl_seconds`), rebuilt in the
background while the old list is served (at most `seo.sitemap_max_stale_seconds`, a day); parts hold
`seo.sitemap_part_urls` (10,000) URLs. The whole-table reads run in a long read session, outside the
2-minute statement cut-off (30.11.2026, `9e9e224`).

**IndexNow** (`indexnow.py`, `site.indexnow`): new pages (events, venues, artists, landing pages) are sent to
Bing, Yandex, Seznam and Naver as soon as they exist, by a worker job at `site.indexnow.cron` (`40 * * * *`: every hour at :40, Israel time), up to 10,000 URLs a
request, read from the sitemap's list; the URLs already sent are remembered in
`site.indexnow.state_file`. The key is public by design, served at `/<key>.txt`. Only for a public https
`base_url`, never from localhost.

**AI crawlers when the site is busy** (`api.search_agents`, `api.ai_search_agents`, `api.visitor_agents` in settings):
a page not yet cached is built on a limited number of slots, visitors first. Googlebot, Bingbot and Applebot
build on the search engines' own slot; the AI assistants' search indexes (OAI-SearchBot, Claude-SearchBot, PerplexityBot,
meta-webindexer, Amzn-SearchBot, MistralAI-Index) on another (`api.ai_search_build_slots`, 16.12.2026), and wait
`api.ai_wait_seconds` for JSON too; a person's request through an assistant (ChatGPT-User, Claude-User, Perplexity-User,
MistralAI-User, meta-externalfetcher, DuckAssistBot, Amzn-User, Google-Agent, Google-GeminiNotebook) is built like a
visitor's; the other AI crawlers (`security.scraper_allowed_agents`: GPTBot, ClaudeBot, CCBot, Amazonbot,
meta-externalagent...) wait up to `api.ai_wait_seconds` (4), a few at a time, and any other bot gets a quick 503
when the slots are busy. The JSON a page asks for while Googlebot renders it waits up to
`api.google_json_wait_seconds` (5).
**Open to every search engine and AI** (the owner, 15.12.2026): AI crawlers have a page limit of their own (50,000 a
day per address, a person's is 500), and CCBot, Bytespider, PetalBot and Timpibot are no longer refused; only SEO
tools and data harvesters are (`security.blocked_bots`). Gemini reads Google's index (Googlebot).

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
  matching upcoming events. `venue=`, `artist=` and `free=true` also work, and abroad
  `country=DE place=Berlin` (the ISO code and the city as the abroad pages name it).
  `from=2026-12-01 to=2026-12-31` (local days, both included) keeps a month's roundup to its month.
  `GET /posts/{slug}` gives each list's `shown` (how many cards it has now, the same query that writes it into the
  server page): the React page holds that many skeleton cards while it loads, none for an empty list.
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

On 1.12.2026 there are 90 posts, each in Hebrew and English (`content/blog/*.html`, `content/blog/en/`),
plus the weekly post; 37 of them (Time Out-style, light and holiday guides on real listings) were added on
29.11.2026.

**For AI search** (29.11.2026): a post page opens with an answer-first lede (its description) and shows an
"Updated" date when its header has `updated`; its `BlogPosting` has `speakable` (the title and the
lede), `isPartOf` and `keywords`.

Posts are served four ways:

- **For crawlers:** server-rendered pages (`/blog`, `/blog/category/<key>`, `/blog/<slug>`).
- **For the React site:** JSON (`/posts`, `/posts/<slug>`).
- **For feed readers:** RSS (`/blog/rss.xml`).
- **For AI assistants:** Markdown at `/blog/<slug>.md` (`?lang=en` for English), the live lists written out
  as events; linked from `/llms.txt`, the page head (`<link rel="alternate" type="text/markdown">`) and the
  JSON-LD.

**Adding a post:** write `content/blog/<slug>.html` (header: `title`, `description`, `date`, `category` one of
`blog.CATEGORIES`, optional `updated`, `expires`, `image`, `author`, `keywords`, `faq`, `draft`) and `content/blog/en/<slug>.html`, with
`<!--events ...-->` lists (`limit=` up to `blog.embed_max`, 24; default `blog.embed_default`, 6). It is
listed, in the sitemap, the RSS and llms.txt on its date, no deploy step beyond shipping the files.
