# Search

The site search: what a typed query becomes, how matches are found and ranked, suggestions while typing, the
home page's row search, alerts made from a search, search logging, and how to debug a miss. Code:
`src/partylinks/search.py`, `search_index.py`, `searches.py`, the `/events` and `/search/suggest` routes in
`api.py`, `web/src/pages/Home.tsx`, `web/src/Filters.tsx`, `web/src/row_filter/`. Settings: `search:` in
`config/settings.yaml` (defaults in `config.py SearchSettings`). Checked against the code on 1.12.2026.

Caching, threads and the build gate are in [performance and concurrency](performance-and-concurrency.md).

## The request

The search box sends `GET /events?q=<text>&sponsored=true&sort=start_at&...` plus the page's other filters
(`Filters.tsx filterParams`). `q` is 2-100 characters (`MAX_TEXT_PARAM`); the box sends nothing for a single
letter. Pages hold at most `api.max_page_size` (50 in settings.yaml), up to page `api.max_page` (40).

**Injection-safe (security audit 5.12.2026):** `q` reaches PostgreSQL only as a bound parameter (`to_tsquery`'s
string is bound; `norm()` strips its metacharacters first), and every LIKE takes `%`, `_` and `\` as letters
(`db.like_pattern`, `api._contains`, `escape="\\"`): `?genre=%` no longer matches every listing, nor `%` in the
admin's user or coupon search. At most 8 free words are matched (`search.MAX_FREE_WORDS`): a Hebrew word is ~20
OR'd lexemes, and a 100-character `q` of 33 words made a ~1,000-lexeme tsquery.

The same search code serves `/events/map`, `/categories` (the filters' counts), the Telegram bot
(`bot/core/find.py`) and alerts (`alerts/matcher.py`), all through `api.build_event_filters`.

## What a query becomes (`search.smart_filters`)

The text is case-folded and read phrase by phrase. Recognised phrases become filters and are removed; the
remaining words must appear in the event's text. In order:

1. **Price**: "עד 100", "under 80", "100 ₪", "100 שח" → the group's cheapest ticket ≤ that amount.
2. **Free**: "חינם", "בחינם", "כניסה חופשית", "free"... → the group has a free entry.
3. **Abroad**: "חו״ל", "בחו״ל", "abroad" → events abroad only.
4. **Dates**: "סופ״ש", "weekend" (the coming weekend, within 7 days); "היום", "הערב", "הלילה", "tonight",
   "מחר", "tomorrow"; a day by number, Israeli order ("7.11", "ב-7/11", "07/11/2026"; without a year, the
   next one); "השבוע", "שבוע הבא", "החודש", "חודש הבא" and their English forms; months ("בדצמבר", "חודש יולי",
   "december"; bare "מאי", "יוני", "יולי" and English "march" / "may" are taken only with "ב" / "in");
   weekdays ("ביום שישי", "friday"; bare "ראשון" is Rishon LeZion, so only with "יום"); holidays by their
   names in `holiday_pages.names` (Jewish dates from the Hebrew calendar, Muslim and Christian ones from
   `holiday_dates.json`). Seasons in `holiday_pages.seasons` (Christmas) are not dates: "כריסמס" finds
   Christmas events, not all of December.
5. **Known names** (`_vocabulary`), in Hebrew with prefixes ("בתל אביב", "לחיפה") and in English:
   - cities in `enrichment.cities` (and their aliases) → that city (a city wins over a country or a genre of
     the same name);
   - countries (`partylinks.countries`) → that country; "ישראל" / "israel" → events in Israel;
   - regions (`seo.REGION_NAMES` plus `search.region_aliases`) → that area;
   - genres by their Hebrew and English labels, keys, and `search.synonyms` ("מסיבה", "הופעה", "סרט",
     "סטנד אפ"...) → events of those genres (with their sub-genres);
   - ticket sites by key and `search.source_aliases` → everything that site sells (any listing of the group).

   Each name is ORed with the same word as a whole word in the text: "Jordan" the DJ still matches.
6. **Cities abroad** (GeoNames, population ≥ `search.city_min_population`, 100,000): a city named in either
   language finds both spellings ("ברצלונה" finds "Barcelona").
7. **Other words**: chat words are dropped (`FILLER`: "מה יש", "בא לי", "find me", "events"...). Each word left
   (2+ letters) must match the event's text. A Hebrew word of 4+ letters starting with ב ל מ ה ו also matches
   without that letter ("ברומא" → "רומא"). A word of 4+ letters within `search.typo_cutoff` (0.85, about one
   letter off) of a known name also finds what that name finds ("טכנוו" → techno).

All of these are ANDed. Lineup and venue names that **sound like** the query (below) are ORed with the whole
set: "אינפקטד מאשרום" finds Infected Mushroom.

### Combined with the page's filters

`build_event_filters` ANDs the search with every other filter: genre, source, city, region, area, time slot,
free entry, discount, sold out, price band (`min_price` / `max_price` against the group's prices), date,
weekend, `date_from` / `date_to`, `open_now`. Always added: upcoming (and still listed by its source), primary
listings only, a place listed once rather than once per opening day.

- **Abroad**: without a search the list is Israel only. With `q` (or an artist / venue page) the list covers
  Israel **and** abroad unless `abroad=` is given; results in Israel come first.
- With `q`, events with no date from the sources in `retention.undated_sources` are included too.
- On the home page, typing a new search resets the other filters to their defaults (`Home.tsx`: leftover
  filters must not hide what was searched for); filters chosen after that narrow the search.

## Matching: the full-text index (`search_index.py`)

Each event has a stored `tsvector` in `events.search_v1`, indexed with GIN (`ix_events_search_v1`), built from
the title, the original English title (`extra.title_en`: Fever, epgb, Secret Tel Aviv; recipe 2, 4.12.2026), lineup, venue, city, address, organizer, the site's own categories (`event_types`,
`source_genres`) and the first 2000 characters of the description. Genres are matched through a GIN index on
`genres` (`ix_events_genres_gin`), not through the text.

Normalisation (`norm` in Python, `spotx_norm` in SQL, the same character table): lower case, Latin accents
removed, Hebrew final letters as plain ones (ך→כ, ם→מ, ן→נ, ף→פ, ץ→צ), niqqud and cantillation removed,
geresh / gershayim and quotes removed ("ג'אז" is "גאז"), punctuation and symbols as spaces.

A word matches **as the start of a word** in the text ("עומ" finds "עומר", "infect" finds "Infected"),
also behind Hebrew prefix letters ("בארבי" finds "בבארבי"; prefixes: ב ל מ ה ו כ ש and two-letter forms).
Known names, and words of one or two letters, match whole words only.

**Recipes**: a change that alters only some rows' vectors raises `RECIPE` instead of `VERSION`: at startup `ensure` recomputes those rows in place (`RECIPE_ROWS`, one pass over the table, then 2000-row batches) and marks the column's comment (`recipe 2`); the index stays in use meanwhile. A `VERSION` bump drops the old column and refills every row, with the slow `ILIKE` search until it ends (and the old version's trigger must be dropped too: it is not tied to the column).

**Upkeep**: a trigger fills the vector on insert and when one of its columns changes (a rescan that only
marks an event seen costs nothing). At startup (`Database.create_schema` → `search_index.ensure`) the
functions, column and trigger are created if missing; rows stored before the trigger are filled in batches of
2000 by id, 0.2 s apart, in a background thread, then the indexes are built `CONCURRENTLY`, under an advisory
lock (one process builds; the other waits). A table under 20,000 rows is done synchronously. Until it is all in
place, `search_index.ready()` is false and the search falls back to `ILIKE` over the same columns (whole-word
regex for known names and words of up to `search.short_word_chars`, 3, letters). To change the recipe, bump
`VERSION`: a new column, trigger and index are built and the old column is dropped.

## Hebrew, English and spelling

- **Sound-alike names** (`search.skeleton`): a name's consonants in one alphabet, so "אינפקטד מאשרום" and
  "Infected Mushroom" are both `npktdmsrm`. The index of every primary event's lineup and venue names by
  skeleton (`NameIndex`) is built at startup (before the first search) and rebuilt at most every
  `api.sound_index_ttl_seconds` (3600 s), in a background thread. The database gives each lineup / venue name
  and each title token once (`api._build_name_index`, `NameIndex.of_parts`: 91k names and 132k tokens instead of
  260k rows): it took ~6 s of the process's one core every 10 minutes, and every request in the process waited
  meanwhile (searches at "96%", production 4.12.2026); now ~1.7 s an hour. A three-consonant skeleton counts only when few names share it.
- **Typos of known names**: `typo_cutoff` 0.85 (step 7 above).
- **Nothing found**:
  1. Spelling fix (`correct_spelling`): each word that no title or name has is replaced by the closest stored
     word with the same first letter and a length within 2, at `typo_cutoff` ("omer adm" → "omer adam").
     If that finds events, they are shown with `widened: "spelling"`.
  2. Widening, as the bot does: the search without its date words, then without its place words
     (`widened: "date"` / `"place"`, `widened_q` the query used).
  3. Still nothing: a "did you mean" (`did_you_mean`, cutoff `search.did_you_mean_cutoff` 0.75) against genres,
     cities, regions, ticket sites and the sound index's names, offered only if it finds something with the
     page's other filters. The log gets `search miss: '<q>'`.

## Ranking (`search.relevance`)

Only with the default sort (`sort=start_at`). Up to `RANK_MAX` (3000) matches are ranked; a search matching
more ("מסיבה") is listed by date, because ranking reads every match (~0.1 ms a row).

- **Tier 0**: the event is of a searched genre, a searched word is a whole word of its title, the whole search
  is a lineup or venue name, or a sound-alike name matches.
- **Tier 1**: a word is inside the title, lineup or venue.
- **Tier 2**: the words are only elsewhere (description, address, city...).

Within a tier, events matching more parts come first: each genre searched and each other word in the title is
one part; the words together in a title, lineup or venue add 2, and at the title's start 1 more; a listing filed
under more than `search.umbrella_genres` (4) genres loses 1 when a genre was searched. City, region and
ticket-site names, dates, prices and "free" are filters, not title words, and do not rank. Ties: Israel before
abroad, then date, then id.

When the search is names only (no place, date, price or free words), tier-2 results get `in_text: true` and
the card says the words are only in the text.

Paid placements matching the filters (`sponsored=true`, up to `api.sponsored_results`, 3) lead page 1 and are
marked; the total and the paging stay those of the plain list.

## Suggestions while typing

- Artists and venues: `GET /search/suggest?q=<text>&limit=5` (limit up to 10). Matched in memory
  (`SuggestIndex`) against the artist and venue lists of `/categories?anywhere=true` (taken from the JSON cache,
  rebuilt when that body changes): the name itself, its start, the start of its words, the same behind a Hebrew
  prefix letter (from 3 typed letters), anywhere inside (from 4: "סט" is inside "מיינסטרים"), or for 4+ consonants
  the same sound in the other alphabet ("omer adam" → עומר אדם). Busiest first within each kind of match. At least 2 normalised characters. Only names holding the
  longest typed word (or starting with its sound) are scored: a C-level `in` first (scoring all 70k names took
  ~120 ms a keystroke, now 3-12 ms, production 4.12.2026). Each name's normalised form and sound are kept
  between rebuilds (`search._name_forms`; a rebuild computed all 70k again, 1.1 s).
  `Cache-Control: public, max-age=60`.
- The browser (`api.ts useSuggest`) asks 120 ms after typing stops, cancels an overtaken request, and keeps
  answers 5 minutes. The list (`Home.tsx Suggestions`) shows up to 2 genres (from the page's `/categories`),
  3 city pages (`/cities-index` and the built-in city list, either spelling), 4 artists and 3 venues; each
  links to its page. Genres, cities and (on `/abroad`) countries are matched in the browser by the same rules
  (`web/src/suggest_match.ts`), the closest match first, then the busiest. While the list is open the hero is above
  the results' sticky bar (`styles.css .hero:has(.suggest)`).
- The search itself is sent `site.web.home_search_debounce_ms` (200 ms) after typing stops on the home page,
  `search_debounce_ms` (300 ms) on `/abroad`, Browse and the plan and promote pickers.

## The home page's row search (not the site search)

Under the quiz, the home page has a second box that searches its ~100 rows (`web/src/row_filter`). It runs only
in the browser, on the already loaded `/events/rails`: no request. It matches a row by its title, subtitle,
names in both languages, key and theme words; if no row name matches, it lists the rows with the most live
events whose title, venue or city match. Matching (`match.ts`): lower case, no niqqud, accents or
punctuation, final letters as plain ones, doubled ו / י as one, a word's start behind Hebrew prefixes, one edit
of tolerance for words of 4+ letters ("tehcno"), and "hip hop" equal to "hiphop". On a phone the two boxes take
turns (a rows button at the end of the site search).

## Saved search → alert

An alert's criteria (`alerts/criteria.py`) hold the same filters as the page, including `q` (2-100 characters;
one letter is dropped). The matcher runs `build_event_filters` over new events, so an alert's `q` is read
exactly as the site reads it, dates relative to the matching day. It does not pass sound-alike names, so a
query that finds events only through the sound index (another alphabet's spelling of a lineup name) does not
fire an alert. See [alerts](alerts.md).

## Performance

- The full-text index answers word matches in milliseconds where the `ILIKE` scan took 1.5-6 s on production.
- `/events` answers come from the JSON response cache, keyed by path and exact query string: fresh 30-60 s,
  stale ones served for up to 6 h while rebuilt behind; browsers and Cloudflare reuse an answer 30 s
  (`stale-while-revalidate` 60). An uncached search builds on a visitor's build slot.
- A slow search is almost always the one web process's core busy with other builds, not the SQL (28.11.2026:
  SQL 0.04-0.2 s, the request 6 s). See [performance and concurrency](performance-and-concurrency.md).

## Search logging and privacy (`searches.py`)

- One `searches` row per counted search: `at`, `q` (spaces collapsed, case-folded, cut to 100 characters),
  `results`. **No IP, cookie, user agent or account.** Written after the response, in a background task, so a
  search never waits on it; a failed write is only logged.
- Counted: `GET /events` with `q`, page 1, `sponsored=true` (the results grid), without an `Authorization`
  header (not the admin's own). Not counted: later pages, the filters' side counts, the map.
- Admin tab "searches" (`GET /admin/api/searches?days=30`, 1-365 days): totals, per day (Israel days), top
  searches, top searches with no results, the latest. `typed()` drops a search that a longer one starting with
  it follows within 30 s (someone still typing).
- No retention job deletes `searches` rows; they are kept.
- A miss is also logged as `search miss: '<q>'` (INFO), once per cached answer.

## Debugging "search didn't find X"

1. **Is X listable?** Upcoming, still listed by its source, the primary listing of its group, and not a public
   events filter drop (`enrichment.skip_titles`). Open `/events/<ref>`; if it 410s, the search can't find it.
2. **Is it there without the search?** Ask `/events` with the same filters and no `q`, or with `anywhere=true`.
   A filter chosen before the search, a price or date word in the query, or "abroad" may be what excludes it.
3. **What did the query become?** Run `smart_filters(q, settings)` in a Python shell. A word that is a city,
   country, region, genre or ticket-site name became that filter (ORed with the whole word in the text); a date
   or price word became a date or price filter; filler words were dropped.
4. **Is the index ready?** Look for `search index: not set up` / `not built` in the log. Check that the event's
   vector holds the word: `SELECT search_v1 FROM events WHERE id = '<source>:<id>'`, and test
   `search_v1 @@ to_tsquery('simple', '<normalised word>:*')`. Words match as a word's start only: "mushroom"
   does not match inside "infectedmushroom", and only the first 2000 characters of the description are indexed.
5. **Is it a spelling?** A Hebrew spelling of a foreign name finds it only through the sound index (lineup and
   venue names, refreshed every 10 minutes); a misspelled word is corrected only when the search found
   nothing at all.
6. **Is it on page 1?** Over 3000 matches are listed by date, not rank. Within the rank, abroad comes after
   Israel.
7. **Is it the cache?** An answer can be up to 60 s old, or older while a stale copy is rebuilt (up to 6 h).
   A new event shows after the next rebuild.
8. **What do people miss?** The admin "searches" tab's no-result list and the `search miss` log lines.
