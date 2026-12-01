# Dedup: one event across many listings

One party is often sold by GO-OUT, Eventer and a box office, and copied by several guides. Every listing is kept
(each is a real purchase link with its own prices), but the listings of one event share a `group_id`, and one of
them is `is_primary`: the site shows one card per group, with every ticket site and the best price.

Code: `src/partylinks/dedup.py` (`Deduplicator`), `src/partylinks/group_fill.py`, `ScrapeService.regroup`
(`service.py`); config: the `dedup` block of `config/settings.yaml` (defaults in `DedupSettings`, `config.py`);
tests: `tests/test_dedup.py`.

## When it runs

After every source's run that saved events ([scanners](scanners.md), step 6), and from the admin's maintenance tab
("Regroup duplicates"). Passes asked for while one runs are coalesced into one re-run. A pass (`_regroup_once`):

1. **Venue spellings** (`venues.venue_updates`): one venue's spellings get one name first, which helps matching.
2. **Read** every listing (id, title, date, start, point, venue, city, URL, purchase link, genres, prices, entry,
   sold out, a link in the text...) in pages of 5,000, sorted by id so every pass gives the same groups. The read
   session gets `database.regroup_idle_timeout_ms` (30 min): the pass computes between reads.
3. **Compute** with no transaction open; then write only the rows whose grouping changed.
4. **Group fill** (`group_fill.plan`): a listing that lacks coordinates, venue, address or city takes them from its
   group (the primary first), else coordinates from other events at the same venue and city; genres, lineup and
   minimum age from its group. Only empty fields are filled, except the place: a city's own event page
   (`dedup.place_sources`: munievents, haifamuni, jerusalemmuni, petahtikvamuni, ramatganmuni, sharepointmuni)
   gives every listing of its event its place, since the city's box office lists a default hall.

## What counts as the same event

Only listings on the same local date are compared (a party's morning-hour copy is moved first, below). Unlisted
listings and ones without a date stand alone. Candidate pairs come from a spatial grid (`_candidate_pairs`); pairs
are joined closest first (hour, then distance), so a 20:00 copy joins the other site's 20:00 session, not its
21:30 one. Groups join only when no pair across them contradicts (`_compatible`): matches never chain 20:00 ~ 20:50
~ 21:40 into one.

**Never the same** (`_contradict`), whatever links or titles say:

- one site's own pages at different hours or under other titles (sessions), except promoter-page sites
  (`promoter_page_sources`) and a guide's copies of one party at one place within the doors gap;
- timed starts more than `max_start_gap_minutes` (60) apart, except a party's doors times across sites (music,
  up to `party_max_start_gap_minutes`, 90, under a near-identical title);
- different numbers in the titles ("בחורים טובים 3");
- different cities more than `max_distance_meters` (300) apart;
- different kinds (`dedup.kinds`: music, kids, talk, stage, cinema, sport, tour, art, food), unless the titles are
  near-identical.

**The same** (`same_event`), first rule that holds:

1. One links to the other's page (`extra.purchase_url`, page aliases), or two sources send to one box-office page,
   or one's text links the other's page. A page several listings share (a site's generic page, a venue's tickets
   page that one site's listings at different hours or names link to) proves nothing; several copies of one event
   on one site linking one page do count (OGO's three "RISING DUST • TEL AVIV" pages to one Eventer page,
   29.11.2026; DARWISH 3.12 and RISING DUST 4.12 each joined 4 listings across guides, 10f9453).
2. Titles: `title_key` lowercases, drops dates, emojis, punctuation and `title_stopwords`, sorts the words, and keeps
   the Hebrew name alone when the Latin words spell the same ("נסרין NASRIN"). Similar at `title_similarity` (0.85)
   or more, and then one of: the same hall, a city page and its box-office copy, the same title and minute, points
   within `max_distance_meters` (300), or within `strong_max_distance_meters` (1,500) when the title is 95%+ alike
   (`strong_title_similarity`) and the starts are within `strong_max_start_gap_minutes` (15; a party:
   90); else the same venue slug; else, with no place on one side, a 95%+ title of 3+ words at the same hour in the
   same city.
3. Under 0.85: a title whose words are all in the other's ("שומרי הדרקונים" / "שומרי הדרקונים - מחזמר
   הרפתקאות"; `title_filler` words such as "מופע", "סטנדאפ", "show" ignored) at the same hour (15 min) and spot,
   with 2+ words of 6+ letters; or a city's own page and another site naming one talk their own way: 3+ shared
   distinctive words, one city, the very same minute (`_shared_name`).

**Special cases:**

- **A party's morning-hour copy** (76f51ed, 30.11.2026): a music listing in Israel at 05:00-12:00
  (`morning_copy_hours`) beside the same party at night (`night_hours` 18:00-04:00, within
  `morning_copy_max_gap_hours`, 20) that night or its eve groups with the night at the night's hour. Zygo's private
  page of "PETTRA • FRIDAY TEL AVIV • 18.12" said 06:00 on the 19th and OGO, Bonire and Popit copied it, while
  GO-OUT and eight others said 23:00 on the 18th. Only the grouping moves; the row keeps its own hour.
- **A venue's box office sets the hour** (`box_office_sources`: smarticket, barby, grayclub, nikonitai): when it
  lists a show once that day, other sites' copies take its hour (Mevalim's "14:00" for Shablul's 20:30).
- **A club's "open today" card joins the night's party** (fb75f69, 29.11.2026): HappyTLV's all-day "Reading 3" card
  on a date with "Sixx Paxx" at "רידינג" (one pin) is that night's party. The party must be at the club's spot and
  name the club in its venue or title; the card joins the one group most sites list. Bars' happy hours never match
  by title, only by links.

## Which listing fronts the card and prices it

`_group_rows` writes to every member: `group_id`, `is_primary`, `group_size`, `group_min_price`, `group_max_price`,
`group_has_free_entry`, `group_free_entry_until`, `group_entry_type`, `best_listing_id`.

- **Primary:** not a place card, not sold out, timed, at the hour most sites agree on (when more than one site
  and a majority agree), then by `_primary_rank`: a sold-out listing, or one whose sale is over (every tier closed,
  sold out or past its sale end), never fronts the event while another sells it (4db6ecf: GO-OUT's FRIDAY GOAT 04.12
  was fronted by a reused page, 30.11.2026); then `source_priority` (goout, eventer, zygo, selector, barby,
  grayclub, chillz, tickchak), more tiers, first seen, id.
- **Price:** the lowest of the listings still on sale. A guide's (`guide_sources`, 40 sources) free entry or ₪0
  never prices an event a seller sells (Funzing's ₪330 workshop free on OGO and Tickster, 29.11.2026). A tierless
  listing's price under `secondhand_price_min_ratio` (30%) of the lowest tiered price is a typo there (Makore's
  "13 ₪" for a show sold at 120).
- **Entry type:** free, paid or both, from what can still be bought; free-entry "until" from the latest free hour,
  not from a morning copy.
- **The card:** the primary's title and page, every member's ticket site (`api._group_sources`), and the group's
  picture when the primary has none stored (`api._group_covers`: a member's stored picture, else the drawn card;
  see [artwork](artwork.md)).

## Addresses

An event page is `/e/<code>`: 8 characters from the first 4 bytes of sha256 of the listing id
(`source:source_event_id`, `shortlinks.py`), so a listing keeps its code even when deleted and scraped again; once
stored a code never changes. `/e/<code>` of a duplicate answers 301 to its group's primary, so each real event has
one address.

## Films

Cinema screenings are not merged by this pass into one card per film. The new-films rows group listings into films
(`films/titles.py`): each chain's title is reduced to a key without the dub and its language, the screening's
language, 3D / IMAX, the cinematheque's "(ה"ק)" and second titles in Arabic or Cyrillic. Two titles are one film when
their keys or English titles are equal, or when one's 3+ words are all in the other and what the other adds is no
number. A live show in a cinema hall is no film; a preview screening ("טרום בכורה") is the film itself.

## Performance

A pass reads every listing (~220k rows on 20-22.11.2026), in pages of 5,000 with short statements, and computes in
Python with no transaction open; only changed rows are written, under the write lock. Other whole-table reads use
`db.long_read()` ([postgres-performance](postgres-performance.md), step 8).

## Debugging a wrong or missing merge

1. Find both listings' rows (`events` by `source` and title): `local_date`, `start_at`, `time_known`, point,
   `venue_slug`, `city`, `genres`, `extra.purchase_url`, `is_listed`, `group_id`.
2. Walk the rules above: a different local date, starts over 60 min apart, other numbers in the title, other cities,
   other kinds, or one site's sessions keep them apart; a missing point or venue needs a 95% title of 3+ words in
   the same city.
3. Reproduce in a test: `tests/test_dedup.py` saves `ScrapedEvent`s into a test database (`upsert_events`) and
   regroups them.
4. A fix in config (`title_stopwords`, `title_filler`, `kinds`, `guide_sources`) applies on the next pass; the admin's
   "Regroup duplicates" runs one now.
