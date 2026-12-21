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
  up to `party_max_start_gap_minutes`, 90, under a near-identical title) and a club night's doors and party hour
  (below, up to `party_doors_max_start_gap_minutes`, 150);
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

4. A club night (below): its doors or party hour at one hall, or one hour at a wrong hall.

5. By hand (`dedup.joined`, 16.12.2026): listing ids checked on the sites to be one event whose titles share nothing
   (OGO's "כל כך טעים" and Secret Tel Aviv's "How delicious?" for the City Museum's "איך טעים"). Their groups join
   whatever the rules say, kinds and hours too; ids on other local dates or gone do nothing. Remove past ones.

**Special cases:**

- **A club night's doors, party hour, wrong halls and two scripts** (4.12.2026): "OMIKI: CROSSOVER • READING 3
  TLV // 28.1" (Reading 3, 28.1.2027) was 25 listings in 6 groups. Muzi and the sites copying it gave the doors,
  20:30; GO-OUT and most others the party, 22:30 (some 23:00): 2-2.5 hours, over `party_max_start_gap_minutes`.
  OGO and Bonire copied both, so each site's two pages were "sessions"; Bonire also copied Zygo's page at
  Moonchild (690 m off) under Zygo's shorter name, two names at one minute, "sessions" again. OGO wrote the hall
  "רדינג3" and its pin is 2.7 km off; Live Israel ("קרוסאובר | CROSSOVER - אומיקי ברידינג 3 תל אביב") and
  Yotzim ("אומיקי ברידינג 3 · CROSSOVER") wrote the name in Hebrew, which no likeness of the Latin title catches.
  Now a **club night** (`_dance_night`) is two listings of electronic dance (`dance_genres`: techno, house,
  trance, edm, electronic, drum_and_bass, bass_dubstep, hardstyle, nightclubs, on any listing of the two groups,
  since a guide's copy often has none; music and no other kind), timed within `party_doors_max_start_gap_minutes`
  (150), in one city, under **one name** (`_same_name`: near-identical titles, or every word of the shorter title
  of 2+ words, one of 5+ letters, in the other, as is or written alike, "reading" / "ברידינג", "omiki" /
  "אומיקי"). A club night is no contradiction by hours, and a guide's two copies of it are no sessions. It is a
  match (`_one_hall_night`, two sites) at one hall: one venue slug, or one hall by name ("רדינג3" / "רידינג" /
  "רידינג-3": `_halls_alike`, every word alike, numbers dropped), or `max_distance_meters`; or at one hour
  (`strong_max_start_gap_minutes`) another hall within `strong_max_distance_meters`, or no hall on one side
  (a city's pin) under a near-identical title. A concert's two shows (20:00 and 22:30) carry no dance genre and
  stay two; another party at the hall that night has another name; OMIKI in another city is another city. Test:
  `test_a_club_nights_doors_and_party_hours_wrong_halls_and_two_scripts_are_one_event` (the six groups before,
  one after). On the labelled pairs (below) it changes nothing, every rule row the same before and after (current
  61 / 74 / 8 grouped alone, weighted 96 / 39 / 8): the sample holds pairs within 90 minutes only, so the
  2-2.5 hour doors gap is checked by the test, not the sample.
- **A Hebrew title that keeps its English one** (5.12.2026): Secret Tel Aviv's app lists "מצעד הגאווה בתל אביב
  2027" with `extra.title_en` "Tel Aviv Pride 2027", secrettelaviv.com the English title: one promenade, one minute,
  two cards. A listing with `extra.title_en` (the app, Fever, epgb) also tries the rules under that title
  (`_Listing.other_title`, `same_event`); without it a Hebrew and an English title still stay apart. Test:
  `test_a_hebrew_title_keeping_its_english_one_joins_the_english_listing`.
- **One letter off in a club night's name** (4.12.2026, after the deploy of 6465cf79): on production's whole day
  OMIKI still made two groups. Zygo, OGO, Popit and Bonire wrote "MIKI: CROSSOVER" at the party hour, and
  "miki" (4 letters) was no "omiki" beside Muzi's doors-hour "OMIKI: CROSSOVER" (`_words_alike` forgives a letter
  in 5+ letters only), so the two groups contradicted. `_same_name` now forgives one word of 4+ letters off by one
  letter, beside an exact word of 5+ letters ("crossover"); a short name alone off by a letter ("OMIKI LIVE" /
  "MIKI LIVE") stays another night. Production's 28.1.2027 (1,949 listings) regrouped in memory: OMIKI one group
  of 25. Test: `test_a_club_nights_name_off_by_a_letter_beside_an_exact_long_word_is_one_night`.

- **A party's morning-hour copy** (76f51ed, 30.11.2026): a music listing in Israel at 05:00-12:00
  (`morning_copy_hours`) beside the same party at night (`night_hours` 18:00-04:00, within
  `morning_copy_max_gap_hours`, 20) that night or its eve groups with the night at the night's hour. Zygo's private
  page of "PETTRA • FRIDAY TEL AVIV • 18.12" said 06:00 on the 19th and OGO, Bonire and Popit copied it, while
  GO-OUT and eight others said 23:00 on the 18th. Only the grouping moves; the row keeps its own hour.
- **A venue's box office sets the hour** (`box_office_sources`: smarticket, barby, grayclub, nikonitai): when it
  lists a show once that day, other sites' copies take its hour (Mevalim's "14:00" for Shablul's 20:30).
- **A guide's copy of one seller listing takes the seller's hour** (`_seller_copies`, 13.12.2026): a guide's
  (`guide_sources`) listing whose link (`extra.purchase_url`) names one other site's (not a guide's) listing's own
  page (its url or `page_aliases`) on the same local date, at that listing's hour or at that hour in UTC written as
  Israel's (2 hours early in winter, 3 in summer), groups at the seller's hour and never fronts the card, so the
  seller's hour and data win; the row keeps its own hour. Only when nothing else parts them: one city (or pins
  within `max_distance_meters`), no other title numbers. Any other gap stays with the usual rules: OGO's 17:00
  copy of "הבן של מושיקו הגדול" links the Cameri's 20:00 seance (7.1.2027), another session. A link the guide's
  other listings share (Bonire's /show/ rows link one seance from every date and town) is no copy (rule 1's shared
  pages). Bonire's "הצ'לו הרומנטי" said 18:00 on 14.1.2027 (its own JSON-LD too) and linked Kupat Bravo's seance
  211327, sold at 20:00: two cards (`max_start_gap_minutes`). Bonire's linked Bravo seances 2-3 hours off were all
  exactly the UTC offset (2 in winter, 3 on 7.8.2027). Kupat Bravo's own listings now keep the seance's buy page
  (`/announce/buy/<seance id>`, robots.txt: never fetched) as a page alias (`kupatbravo.with_seance_page`); before,
  their page was the show's, so no link to a seance ever named them, at any hour. The white labels reading
  `parse_show` (israelshow, kzattarbut, ticketsi) link the seance as `purchase_url`, not as their page. Production
  (13.12.2026, the 196 coming days with a Kupat Bravo listing, regrouped in memory with the alias added): 63 groups
  join (329 listings; fronted by Gray 43, Kupat Bravo 18, GO-OUT 1, Tickchak 1: most are Tarbut's copies of Gray's
  shows 2 hours early, linking Gray's own show page; every pair checked by hand was one seance), 0 new groups
  spanning over 2 hours, 8 groups lose only a guide's UTC-hour copy to its
  seller's group. A first version taking the seller's hour at any gap joined 133 groups, 20 of them newly
  spanning over 2 hours (the 17:00 and 20:00 sessions of one play among them), and changed 64 others; it was
  narrowed to the UTC hour. Tests:
  `test_a_guides_copy_linking_one_sellers_seance_takes_its_hour`,
  `test_a_guides_copy_linking_another_sessions_seance_stays_apart`,
  `test_a_seance_link_a_guides_other_listings_share_merges_nothing`,
  `test_a_guides_seance_link_on_another_day_or_in_another_town_merges_nothing`.
- **A guide's two pages of one Smarticket show, linked by id and by name** (13.12.2026): OGO lists Tamuz's lecture of
  1.2.2027 (kivunimb7 95986) twice at one minute: "הרצאת הקתדרה: "מסך עשן" - ..." at a Herzl street pin linking
  "/<name>?id=95986", and "הרצאה של שחר שקלש: «...»" at the hall, 224 m off, linking "/<name>". Two titles of one
  site at one minute were its sessions, so the seller's group (with that OGO page by name) and Bonire's (with the
  other OGO page) stayed two cards; the same on 8.3.2027 (95989). Each listing now has the Smarticket show page it
  links (`_show_pages`): the link's "<tenant>.smarticket.co.il/event/<id>", or the one show of that tenant that day
  whose name its by-name link gives (`named_link`); one site's two pages at one minute with one show page are no
  sessions (joining still needs a match). Production (13.12.2026, read-only, in memory: the 53 coming days where
  one site has two titles at one minute linking one Smarticket show, 170,794 listings): 9 groups changed, 8 fewer
  cards, each checked by hand as one show (the two Tamuz lectures, Liat Yakir at Even Yehuda, two Nifla'ot
  workshops, Cinderella at Bat Yam, Edison at Hof HaCarmel, a Start-Up seminar in Be'er Sheva with two names that
  one seller page sells); on 20.12 "פותחות" moves Tarbut's copy into the big group and OGO's short-title page stays
  alone (2 cards before and after); no wrong merge. Test:
  `test_a_guides_two_pages_linking_one_box_office_show_by_id_and_by_name_are_one_show`. Left: Makore's copy of
  95988 ("... בראי הקולנוע", 22.2.2027) is filed under its "קולנוע" category, so it is cinema and OGO's copy a
  lecture (other kinds): the title's "הרצאת" is dropped beside a declared cinema (`enrichment._detect_genres`:
  "הרצאת" is no `talk_keywords` word), the only such row in production.
- **A seller's page under another address** (13.12.2026): `url_key` reads FRIENDS' Smarticket box office under its
  own host (`tickets.friends-hist.co.il/<name>?id=<n>`, OGO's link) as its `/event/<n>` (the `friendshist`
  listing), as it reads `*.smarticket.co.il`, and an Eventbuzz short link (`eventbuzz.co.il/<slug>`, Bonire's and
  OGO's) as its `/lp/event/<slug>`; `named_link` reads the FRIENDS host too. Before, the guide's link named no
  listing, so OGO's copy of a FRIENDS seance under its own title ("מחפש עוזרת בית — קומדיה" / "דרושה עוזרת - קומדיה
  מטורפת") stood alone. Production (13.12.2026, the 149 coming days with such a link, regrouped in memory): 94
  groups join (81 FRIENDS seances, 13 Eventbuzz ones; 88 at one minute, the others within 30-60 minutes or a group
  that already spanned them; each checked by hand: one seance), 5 groups are reshuffled with the same number of
  cards (OGO's second page of a show now with FRIENDS' seller, its first page with the others). Upcoming groups of
  guides only around FRIENDS: 318 -> 237; around Hasimta: 40 -> 35. What still splits them, measured: Hasimta,
  Bonire's two pages of one seance ("מעגל שני" at JAR's pin, its /show/ copy "\"מעגל שני\" – הצגת אנסמבל" at
  "8 מזל דגים", 90 m off) are its sessions; Clipa, the guides place the company's shows at its theatre in Tel Aviv
  while Smarticket sells them in other halls (Tau, Herzliya: other cities); Gray, Tarbut lists Gray's doors hour
  (20:00, show 22:00) and a second hour on one page, two listings linking one Gray page (a shared page), and Comy
  keeps Gray's page as its own address (two listings are that page); FRIENDS, most other guide-only groups are
  seances FRIENDS does not sell (Bonire's /show/ link names one seance of every town). Tests:
  `test_url_key_a_smarticket_white_labels_show_by_name_and_id_is_its_event_page`,
  `test_url_key_an_eventbuzz_short_link_is_its_event_page`,
  `test_a_guides_link_to_a_white_label_seance_joins_the_venues_listing`.
- **A club's "open today" card joins the night's party** (fb75f69, 29.11.2026): HappyTLV's all-day "Reading 3" card
  on a date with "Sixx Paxx" at "רידינג" (one pin) is that night's party. The party must be at the club's spot and
  name the club in its venue or title; the card joins the one group most sites list. Bars' happy hours never match
  by title, only by links.

## Weighted titles and the poster (off by default)

Two rules wait for the owner's decision (4.12.2026), each behind its own switch in the `dedup` block; both only add
matches in `same_event` and never touch `_contradict`, so a pair they join still has to pass `_compatible`. Both
join only two sites' listings: one site's two pages at one hour are two events (Eventbrite's "AI Education ...
Module: BI Strategy" / "... Module: Scrum for beginners" at one address, 6.12.2026).

- **Weighted titles** (`weighted_titles`): two sites naming one show their own way ("אדום - תיאטרון תמונע" /
  "אדום", "נופר סוויסה" / "נופר סויסה"). Each title word (without filler) weighs its day IDF over places (a venue,
  else a city: one show that ten sites copy counts once), divided by the number of other hours at its venue whose
  names hold it ("תיאטרון הקאמרי", "מדובב", "קומדי בר" weigh little), and a fifth when it is the venue's own name.
  Words match when equal, one Hebrew prefix letter apart, one letter in five apart (5+ letters, edit
  distance) or spelled alike in the two scripts. A match needs one spot (`max_distance_meters` or one venue slug),
  the hour within `strong_max_start_gap_minutes` (a party on two sites: `party_max_start_gap_minutes`), no other kind,
  a shared word of `weighted_title_min_rare` (2.5) or more, and the weighted Dice at `weighted_title_similarity`
  (0.65) or the lighter title's share in the other at `weighted_title_containment` (0.75).
- **The poster** (`poster_match`): each stored picture's pHash (`event_images.poster_hash`, `poster_hash.py`, set
  when stored; `partylinks poster-hashes` backfills older ones in batches). The listings' first pictures within
  `poster_max_distance` (6) bits, one city, the hour within `strong_max_start_gap_minutes`, no other kind, a shared
  word of `weighted_title_min_rare` and `poster_min_title_similarity` (0.7) of the titles' weight. A picture one site
  shows on two of its listings that day under other names (a venue's stock photo) proves nothing. A same picture
  alone is weak: a studio's one photo for its beginners' and advanced courses, a museum's for every session.

## Measuring

`tests/fixtures/dedup_eval/`: 301 pairs of production listings (5-11.12, 18.12.2026, 8.1.2027) at one spot within
90 minutes, a stratified sample labelled by hand (135 one event, 166 two), with each day's word weights
(`day_words.json`). `test_labelled_pairs_weighted_titles_add_true_merges_and_no_false_one` groups each pair alone
and checks the new rules add true merges and no false one.

Results (4.12.2026; "group" = the pair in one group after a whole day's grouping, "pair" = the pair grouped alone):

| rules | group: merged / missed / false | pair: merged / missed / false |
|---|---|---|
| current | 78 / 57 / 2 | 61 / 74 / 7 |
| `weighted_titles` | 94 / 41 / 2 | 97 / 38 / 7 |
| `poster_match` | 82 / 53 / 2 | 67 / 68 / 7 |
| both | 94 / 41 / 2 | 97 / 38 / 7 |
| what-if, both + other kinds ignored when the weighted titles are 0.95 alike | 105 / 30 / 2 | 103 / 32 / 7 |
| what-if, both + one site's two pages at one spot and minute with weighted-alike titles not sessions | 96 / 39 / 2 | 97 / 38 / 7 |
| what-if, both + both changes | 107 / 28 / 2 | 103 / 32 / 7 |

Of 135 pairs that are one event and 166 that are two. The false merges are the same pairs in every row, none from
the new rules: whole day, two Hanukkah camps in Herzliya at one hour (pairs 212, 248); grouped alone, pairs whose
other listings that day keep them apart. The poster rows use the sample's posters only (563 hashed); on this set the
poster adds nothing beyond the weighted titles. The what-ifs change `_contradict` / `_sessions` and are not in the
code: the owner decides on them. The thresholds were tuned on these same pairs, so the gain may be a little high.

On whole days (5-11.12, 18.12.2026, 8.1.2027: 91,661 listed listings), `weighted_titles` takes the cards from
71,845 to 71,394 (-451, 9 to 96 a day). Of 40 random new joins (6.12 and 10.12), 38 were one event, one was
debatable (a jazz series' name and its evening) and one doubtful (two Funzing quilling workshops, joined through a
third listing). Before the rule was kept to two sites' listings, the same check found 7 of 40 wrong, all one site's
two pages. A day's regrouping took about as long with the rule as without (the timing was noisy on a busy machine;
an earlier quiet run measured 10-40% more).

What still splits events, from the misses:

- **One site's two pages of one show** under other titles at one hour are its sessions (`_sessions`), and a
  group holding one of them never joins a group holding the other (`_compatible`). OGO lists "אוזן על פטיפון" twice
  (pins 8 m apart: `_sessions` wants one pin or one venue slug), so Ozen's 18.12 party stays two cards whatever the
  titles; most of the misses with the titles matched are this.
- **Kinds from noisy genres**: "live_show" makes a play music, so "נישואים גרעיניים" (stage) and its copy (music)
  are other kinds unless the plain title likeness is 0.95.
- Titles with nothing in common ("Solstars" / "סולסטארס", a Russian title and its Hebrew one).

The 8.1.2027 "רוני ששון" split is no rule: the other six sites' listings are unlisted (`is_listed` false: their
last complete run did not find them), and an unlisted listing stands alone and is not shown.

## Which listing fronts the card and prices it

`_group_rows` writes to every member: `group_id`, `is_primary`, `group_size`, `group_min_price`, `group_max_price`,
`group_has_free_entry`, `group_free_entry_until`, `group_entry_type`, `best_listing_id`.

- **Primary:** not a place card, not sold out, timed, at the hour most sites agree on (when more than one site
  and a majority agree; only sellers vote while one gives an hour, since guides copy each other: three guides' 22:00
  outvoted GO-OUT's and the producer's 22:30 on JustLoveIt's Minus One NYE party, 21.12.2026), not a guide (`guide_sources`) while a seller is in the group (18.12.2026: OGO's rewritten
  title fronted Makefet's own show at Gula; 5,185 coming cards had a guide's title and link), then by `_primary_rank`: a sold-out listing, or one whose sale is over (every tier closed,
  sold out or past its sale end), never fronts the event while another sells it (4db6ecf: GO-OUT's FRIDAY GOAT 04.12
  was fronted by a reused page, 30.11.2026); then `source_priority` (justloveit: a producer's own site fronts its party over its Go-Out page, 22.12.2026; goout, eventer, zygo, selector, barby,
  grayclub, chillz, tickchak, coing: a community centre's Coing page is where one registers, so it fronts over the
  city's listing and the box offices not listed, 20.12.2026: Tel Aviv's page of "עד חצות בטמפלר" had no link), more
  tiers, first seen, id.
- **Price:** the lowest of the listings still on sale. A guide's (`guide_sources`, 40 sources) free entry or ₪0
  never prices an event a seller sells (Funzing's ₪330 workshop free on OGO and Tickster, 29.11.2026). A tierless
  listing's price under `secondhand_price_min_ratio` (30%) of the lowest tiered price is a typo there (Makore's
  "13 ₪" for a show sold at 120).
- **Entry type:** free, paid or both, from what can still be bought; free-entry "until" from the latest free hour,
  not from a morning copy. A "ticket" at or below `enrichment.free_price_max` (₪1) is effectively free — the
  enricher marks that tier free, so a ₪1 event counts as free entry (it surfaces in the free filter and is badged
  free) while the real ₪1 stays on the tier for the buy button and seller rows. A ₪1 seller beside a ₪49 one is a
  free-and-paid group ("free · from ₪49"); pay-at-door is never made free.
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
