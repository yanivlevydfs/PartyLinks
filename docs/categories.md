# Categories: from a site's label to the site's filters

How an event gets its genres, how genres roll up into the top categories the site shows, and where each one shows.
Code: `Enricher.genres_of` / `_detect_genres` (`src/partylinks/enrichment.py`); config: the `enrichment` block of
`config/settings.yaml`. It runs for every event of every run ([scanners](scanners.md), step 4), and again over
stored events when the genre config changes (`ScrapeService.recompute_genres`, at startup).

## 1. What a source hands over

- `source_genres`: the site's own category / tag names, lower case (`event_types` too). A source with category
  pages reads every one of them (the owner's rule, 23.11.2026: every category and menu of the site) and labels
  each page in its config, e.g. `tickchak.categories` (slug -> label; `""` = genres from the music). 92 source
  blocks carry a `# sections:` comment listing each section of the site as read / not read and why.
- The title and description.

## 2. From labels and text to genres

`enrichment.genres` maps each of 122 canonical genres to keywords (Hebrew and English). In order:

1. **Declared** (the source's labels): matched against `enrichment.genres` and against `enrichment.declared_genres`,
   words trusted only as a source's own label ("מלודיק", "דאנס", "happy hour", HappyTLV's place sections).
   `declared_ignore` labels are skipped (Tel Aviv's catch-all "מחול אמנות ומוזיקה"; Makefet's "תיאטראות", its shelf
   for everything in Petah Tikva's theatre halls: stand-up and concerts read `theatre`, 15.12.2026). `declared_dropped_beside`:
   a declared `disco_funk` beside techno / house / trance / hardstyle is dropped when the title and text never
   name it (Go-Out producers tick "דיסקו" on techno nights, 27.11.2026).
2. **Text** (title + description), when `detect_genres_from_text` is on and the source is not in
   `declared_genres_only` (sources whose own categories are precise: tzavta, funzing, ticketeams, tarbuta, davai: theatre + kids by its age mark, choreographers: dance + kids / festival by the title...).
   `text_dropped_beside`: a genre only the description names (not the title, not the source's labels) is dropped
   beside a declared show kind: `sports_matches` beside stand-up, theatre, lectures... ("גיא הוכמן במופע בידור"
   was a sports match for "נמלט מהמונדיאל בקטאר" in its text, 10.12.2026; 142 such events in production then).
   `title_genres_only` sources (`newacropolis`: a teacher's bio, a course's ad; `ramathanadiv`: a page about more than
   the activity; `mots`: a tour's text names the winter fair, 12.12.2026; `ecstaticdance`: a dance night's text read "greek"
   and "psytrance", 12.12.2026; `teva`: an activity's audience note "מתאים למנשאים" read `parents_babies` on 10 dates, 13.12.2026; `showman`: its Russian texts read `conference` on a concert and pop / electronic / rock on a symphonic show, 13.12.2026; `botanic`: a Carmel tour's "חורש ים תיכוני" read `mizrahi`, 13.12.2026; `westgalil`: workshop and dinner texts read `mizrahi`, `cinema`, opera and world music, 13.12.2026; `abtours`: a trip's text read `arabic` on 2 trips (ערי פלישתים אשקלון ואשדוד), 13.12.2026; `bali`: Russian texts like showman's, its category id per show and words of the title give the genre, 13.12.2026; `safari`: the feeding talks' programme "גורילת שפלה מערבית" read `arabic` on every Saturday, 13.12.2026; `technoda`: the tours' "שלוש תערוכות" read `exhibitions` and the package note "בחופשת חנוכה" `hanukkah` on December sessions, 13.12.2026; `blackowl`: Russian play texts like showman's, kids added by the text's "для детей", 13.12.2026; `hansen`: an exhibition page's opening-night note "הופעה חיה" read `live_show` on every open day, 13.12.2026; `elispub`: a guitarist's "Neoclassical Rock" read `classical_opera`, 13.12.2026; `esra`: a lecture on musicals read `classical_opera`, `theatre` and `throwback` from its text, 13.12.2026; `trancefamily`: write-ups of trance nights abroad read `musicals`, `classical_opera`, `pool_party`, dry run 19.12.2026) read only the title;
   `genre_text_chars` reads only a text's start for a source (`tickettailor: 140`, its whole English page names
   "strictly no children", "in-house", "chill").
   Links and `text_ignore` phrases are removed first ("underground comedy", "open house", "pop art", "opera
   house", the evening prayer, Expo Tel Aviv's "לכנסים ותערוכות", the fish ponds ("בריכות הדגים": no pool), a package's "לינה וארוחת בוקר"...). Then:
   - `title_genres` (workshops, kids, theatre, lectures, seniors, museums, circus_magic, running, russian, english,
     festival, youth, christmas_markets) count only when the **title** names them;
   - `declared_text_genres` (hi_tech, pools) come from the description only when the source declares them, else
     from the title;
   - a **talk** (its title or label has a `talk_keywords` word: "הרצאה", "סדנה", "workshop"...) reads only its
     title and keeps only `talk_genres` (hi_tech, conference, cinema) and the title genres: a lecture about techno
     is not techno; an event that is a tech talk or conference keeps only the talk genres from its text;
   - **holidays:** a title that names one of `holiday_genres` (christmas, hanukkah, purim, new_year_eve, ramadan,
     eid_al_adha) drops the other holidays its text mentions (28.11.2026);
   - `declared_genres_beside`: a source-only word read from the text when the text names a "with" genre and no
     "without" one (hardstyle beside electronic, not beside rock_indie).
3. **Fallback**, only when nothing but `extra_genres` (who it is for or a narrower kind: seniors, english, students,
   lgbt, musicals...) was found: `fallback_genres` words in the text (theatre, kids, live_show, stand_up, lectures,
   workshops, tours, dance, exhibitions, sport, food, markets, cinema, festival, yoga_wellness, nightclubs), else
   the source's `source_default_genres` (cuckoo: theatre, issta: live_show, undertheradar: psytrance...).
4. **After:** a holiday genre more than `holiday_genre_days` (45) days from that holiday's dates is dropped ("טכנו
   בפורים" in November is a party's name); a Zoom event gets `online` (`online_places`, `online_venues`,
   `online_titles`, unless `online_hybrid`).

Precedence in short: a source's own label always counts; the text adds genres unless the source is declared-only;
the title-only, talk and holiday rules narrow what the text may add; fallback words and the source default only
fill an empty result. Then a kids' / seniors' event "starting" 01:00-05:59 moves 12 h on (`daytime_genres`, not
with `daytime_never_genres`).

## 3. Families and top categories

- `enrichment.genre_families`: umbrella genres. Picking the parent shows every sub-genre's events (psytrance ->
  trance -> electronic; holidays -> christmas -> christmas_markets). `hip_hop` and `rnb` link both ways.
- `enrichment.genre_groups`: the 10 top categories of the genre filter, in screen order: `g_parties` (Parties &
  Clubs), `g_live` (Live Music), `g_stage` (Stage & Screen), `g_culture` (Culture & Learning), `g_kids` (Kids &
  Family), `g_food` (Food & Drinks), `g_leisure` (Leisure & Sport), `g_tech` (Tech & Business), `g_community`
  (Community & LGBTQ+), `g_holidays` (Holidays). A genre may sit in several; every genre needs one (directly or
  through a family). `EnrichmentSettings.expand_genres` walks groups and families down for filters.

## 4. Where genres show

- **Filters** (`web/src/Filters.tsx`): the top categories and their genres, with counts from `GET /categories`
  (facet counts of the events matching the list's filters; `lists=false` for the counts only). Its read of every
  upcoming event (~300k rows) runs in a long read session (30.11.2026).
- **Landing pages** `/genre/<genre>` and city x genre (`seo.py`): only with at least `seo.genre_page_min` (3)
  upcoming events; a town not in `enrichment.cities` needs `seo.town_page_min` (10). The `/llms/genre/<genre>.md`
  feeds (`llms_feed.py`) use the same keys and thresholds.
- **Home rows:** each `home_rails.rows` entry filters by genres; `home_rails.exclude_genres` (`[cinema]`) never shows
  in any row (films have their own rows). The row filter's **themes** (`home_rails.themes`, 15 chips: tonight &
  weekend, hottest, parties, live, cinema, kids, bars, culture, food, free & cheap, regions, places, holidays,
  sport, communities) take a row from its own `theme` list, else from its genres (a sub-genre on either side
  counts: a trance row is in parties), its flags (`free_entry`, `max_price`, `discount`, `places`, `new_films`...)
  and the theme's `rows` (`home_rails/themes.py`).
- **Places vs events:** a place's "open today" card (`venues.PLACE_LISTING`: HappyTLV's places and happy hours,
  Secret Tel Aviv Places) has the place's genres (`happy_hour`, `restaurants`, `bars`, `escape_rooms`...); lists
  count one card per place (`placecards.first_opening`).
- **Free & cheap** is not a genre: it is the entry type (free, paid, free and paid) and prices, from the free-entry
  rules ([scanners](scanners.md), step 4).
- **Films:** a live show in a cinema hall (Cinema City's `extra.live_show`) is no film, and a preview screening
  ("טרום בכורה") is the film itself (`films/`).

## 5. Adding a mapping for a new source

1. Read every category of the site and pass its names as `source_genres` (category pages: a label per page in the
   source's config); list the sections in the block's `# sections:` comment.
2. `python scripts/check_source.py <name>` prints the declared categories against our genres and every event with
   `NO GENRE`.
3. A label that maps to nothing: add it to the right genre's keywords in `enrichment.genres`; a word that is a genre
   only as this site's label goes in `enrichment.declared_genres`; a site whose categories are precise and whose
   texts mislead goes in `declared_genres_only`; a source that sells one kind gets `source_default_genres`.
4. A kind no genre covers: a new genre in `enrichment.genres`, in a family or a `genre_groups` entry, a Hebrew label
   in `seo.GENRES_HE` and the site's i18n, then every surface (filter, quiz, map, SEO pages).
5. After the deploy, stored events are re-read with the new config at startup (`recompute_genres`).

## 6. All genres

142 genres: the 122 keys of `enrichment.genres`, then 20 that exist only as declared labels (`declared_genres`).
"Under" = the families above it; "Top category" = its `genre_groups`. Labels: `seo.GENRES_HE` / `seo.genre_label`.

| Genre | Hebrew | English | Under | Top category |
| --- | --- | --- | --- | --- |
| `online` | אונליין / זום | Online |  | g_culture |
| `techno` | טכנו | Techno | electronic | g_parties |
| `hard_techno` | הארד טכנו | Hard Techno | electronic, techno | g_parties |
| `melodic_techno` | מלודיק טכנו / האוס | Melodic House & Techno | electronic, house, techno | g_parties |
| `minimal_deep_tech` | מינימל / דיפ טק | Minimal / Deep Tech | electronic, house, techno | g_parties |
| `house` | האוס | House | electronic | g_parties |
| `deep_house` | דיפ האוס | Deep House | electronic, house | g_parties |
| `tech_house` | טק האוס | Tech House | electronic, house | g_parties |
| `progressive_house` | פרוגרסיב האוס | Progressive House | electronic, house | g_parties |
| `organic_house` | אורגניק האוס | Organic House | electronic, house | g_parties |
| `afro_house` | אפרו האוס | Afro House | electronic, house | g_parties |
| `trance` | טראנס | Trance | electronic | g_parties |
| `psytrance` | פסיי טראנס | Psytrance | electronic, trance | g_parties |
| `hip_hop` | היפ הופ | Hip Hop | hip_hop, rnb | g_parties |
| `rnb` | R&B | R&B | hip_hop, rnb | g_parties |
| `mainstream` | מיינסטרים | Mainstream |  | g_parties |
| `pop` | פופ | Pop |  | g_parties |
| `kpop` | K-Pop | K-Pop | pop | g_parties |
| `reggaeton_latin` | רגאטון / לטיני | Reggaeton / Latin |  | g_parties |
| `brazilian` | מוזיקה ברזילאית | Brazilian | reggaeton_latin | g_parties |
| `afro` | אפרו | Afro | electronic | g_parties |
| `amapiano` | אמאפיאנו | Amapiano | afro, electronic, house | g_parties |
| `dancehall_reggae` | דאנסהול / רגאיי | Dancehall Reggae |  | g_parties |
| `mizrahi` | מזרחית | Mizrahi | israeli | g_live |
| `israeli` | מוזיקה ישראלית | Israeli |  | g_live |
| `singalong` | שירה בציבור | Sing-along | israeli | g_live |
| `greek` | יוונית | Greek |  | g_live |
| `arabic` | ערבית | Arabic |  | g_live |
| `disco_funk` | דיסקו / פאנק | Disco Funk |  | g_parties |
| `drum_and_bass` | דראם אנד בייס | Drum And Bass | electronic | g_parties |
| `bass_dubstep` | בייס / דאבסטפ | Bass Dubstep | electronic | g_parties |
| `hardstyle` | הארדסטייל | Hardstyle | electronic | g_parties |
| `edm` | EDM | EDM | electronic | g_parties |
| `electronic` | מוזיקה אלקטרונית | Electronic |  | g_parties |
| `indie_dance` | אינדי דאנס | Indie Dance | electronic | g_parties |
| `downtempo_chill` | צ׳יל | Downtempo Chill | electronic | g_parties |
| `ambient` | אמביינט | Ambient | downtempo_chill, electronic | g_parties |
| `throwback` | נוסטלגיה | Throwback |  | g_parties |
| `eighties` | אייטיז / שנות ה־80 | 80s | throwback | g_parties |
| `nineties` | ניינטיז / שנות ה־90 | 90s | throwback | g_parties |
| `rock_indie` | רוק / אינדי | Rock Indie |  | g_live |
| `metal` | מטאל | Metal | rock_indie | g_live |
| `punk` | פאנק רוק | Punk | rock_indie | g_live |
| `dark_wave` | דארק ווייב / סינת׳ | Dark Wave / Synth |  | g_parties |
| `jazz` | ג׳אז | Jazz |  | g_live |
| `blues` | בלוז | Blues | jazz | g_live |
| `world_balkan` | בלקן / וורלד | World Balkan |  | g_live |
| `country` | קאנטרי | Country | world_balkan | g_live |
| `flamenco` | פלמנקו | Flamenco | world_balkan | g_live |
| `chanson` | שאנסון | Chanson | world_balkan | g_live |
| `jewish_music` | מוזיקה יהודית | Jewish Music |  | g_live, g_culture |
| `hasidic` | מוזיקה חסידית | Hasidic Music | jewish_music | g_live, g_culture |
| `piyut` | פיוט | Piyut | jewish_music | g_live, g_culture |
| `klezmer` | כליזמר | Klezmer | jewish_music | g_live, g_culture |
| `live_show` | הופעות חיות | Live music |  | g_live |
| `lgbt` | גאווה | LGBTQ+ |  | g_community |
| `stand_up` | סטנדאפ | Stand-up comedy |  | g_stage |
| `karaoke` | קריוקי | Karaoke |  | g_parties |
| `yoga_wellness` | יוגה ורוחניות | Yoga & Wellness |  | g_leisure |
| `liberal` | ליברלי / חילופי זוגות | Liberal / Swingers |  | g_community |
| `kink` | בדסמ / פטיש | BDSM / Fetish |  | g_community |
| `sensual` | טנטרה וחושניות | Tantra & Sensual |  | g_community |
| `gender_balance` | איזון מגדרי | Gender balanced |  | g_community |
| `hi_tech` | הייטק | Hi-tech |  | g_tech |
| `ai` | AI ובינה מלאכותית | AI | hi_tech | g_tech |
| `cyber` | סייבר | Cyber | hi_tech | g_tech |
| `software_dev` | פיתוח תוכנה | Software development | hi_tech | g_tech |
| `data` | דאטה | Data | hi_tech | g_tech |
| `cloud_devops` | ענן ו-DevOps | Cloud & DevOps | hi_tech | g_tech |
| `startups` | סטארטאפים ויזמות | Startups | hi_tech | g_tech |
| `product` | ניהול מוצר | Product | hi_tech | g_tech |
| `gaming` | גיימינג | Gaming | hi_tech | g_tech |
| `web3` | בלוקצ׳יין ו-Web3 | Web3 & Blockchain | hi_tech | g_tech |
| `conference` | כנסים | Conference |  | g_culture |
| `classical_opera` | קלאסית / אופרה | Classical / Opera |  | g_live |
| `cinema` | קולנוע וסרטים | Cinema & Movies |  | g_stage |
| `ballroom` | ריקודים סלוניים | Ballroom Dancing | dance | g_stage |
| `folk_dance` | ריקודי עם | Folk Dancing | dance | g_stage |
| `latin_dance` | ריקודים לטיניים | Latin Dancing | dance | g_stage |
| `salsa` | סלסה | Salsa | dance, latin_dance | g_stage |
| `pools` | בריכות ופארקי מים | Pools & Water parks |  | g_kids, g_leisure |
| `tours` | סיורים וטיולים | Tours & Trips |  | g_culture |
| `pool_party` | מסיבות בריכה | Pool parties |  | g_parties |
| `nature_party` | מסיבות טבע | Nature parties |  | g_parties |
| `open_bar` | אלכוהול חופשי | Open bar |  | g_parties, g_food |
| `over_40` | מסיבות 40 פלוס | 40+ parties |  | g_parties |
| `youth` | מסיבות נוער | Teen parties |  | g_parties |
| `workshops` | סדנאות | Workshops |  | g_culture |
| `photography` | צילום | Photography |  | g_culture |
| `kids` | ילדים ומשפחה | Kids & Family |  | g_kids |
| `theatre` | תיאטרון | Theatre |  | g_stage |
| `lectures` | הרצאות והעשרה | Lectures & Talks |  | g_culture |
| `festival` | פסטיבלים | Festival |  | g_parties |
| `musicals` | מחזמרים | Musicals | theatre | g_stage |
| `russian` | ברוסית | In Russian |  | g_community |
| `parents_babies` | הורים ותינוקות | Parents & Babies | kids | g_kids |
| `seniors` | אזרחים ותיקים | Seniors |  | g_community |
| `english` | באנגלית ולעולים | In English & Olim |  | g_community |
| `literature` | ספרות ושירה | Books & Poetry |  | g_culture |
| `museums` | מוזיאונים | Museums | exhibitions | g_culture |
| `circus_magic` | קרקס וקוסמות | Circus & Magic |  | g_stage |
| `meditation` | מדיטציה ורוחניות | Meditation & Spirituality | yoga_wellness | g_leisure |
| `sports_matches` | משחקי ספורט | Sports Matches | sport | g_leisure |
| `running` | ריצה ומרוצים | Running & Races | sport | g_leisure |
| `tastings` | טעימות יין ובירה | Wine & Beer Tastings | food | g_food |
| `cooking_class` | סדנאות בישול | Cooking Classes | food | g_food |
| `singles_dating` | רווקים והיכרויות | Singles & Dating |  | g_community |
| `women_only` | לנשים | For Women |  | g_community |
| `accessible` | מונגש ונגיש | Accessible |  | g_community |
| `quiz_games` | טריוויה ומשחקי קופסה | Trivia & Board Games |  | g_leisure |
| `students` | סטודנטים | Students |  | g_community |
| `drag_cabaret` | דראג וקברט | Drag & Cabaret |  | g_stage |
| `improv` | אימפרוביזציה | Improv | stand_up | g_stage |
| `escape_rooms` | חדרי בריחה | Escape Rooms |  | g_kids, g_leisure |
| `volunteering` | התנדבות | Volunteering |  | g_leisure |
| `christmas` | חג המולד | Christmas | holidays | g_culture, g_holidays |
| `christmas_markets` | שווקי חג המולד | Christmas markets | christmas, holidays, markets | g_culture, g_holidays |
| `hanukkah` | חנוכה | Hanukkah | holidays | g_culture, g_holidays |
| `purim` | פורים | Purim | holidays | g_culture, g_holidays |
| `new_year_eve` | סילבסטר | New Year's Eve | holidays | g_culture, g_holidays |
| `ramadan` | רמדאן | Ramadan | holidays | g_culture, g_holidays |
| `eid_al_adha` | חג הקורבן | Eid al-Adha | holidays | g_culture, g_holidays |
| `happy_hour` | האפי האוור | Happy hour |  | g_food |
| `attractions` | אטרקציות | Attractions |  | g_kids, g_leisure |
| `coffee_carts` | עגלות קפה | Coffee Carts |  | g_food |
| `fine_dining` | מסעדות שף | Fine Dining |  | g_food |
| `work_spaces` | חללי עבודה | Work Spaces |  | g_tech |
| `restaurants` | מסעדות | Restaurants |  | g_food |
| `bars` | ברים | Bars |  | g_food |
| `team_activities` | פעילויות לצוות | Team activities |  | g_leisure |
| `kosher` | מקומות כשרים | Kosher |  | g_food |
| `nightclubs` | מועדונים | Clubs |  | g_parties |
| `meetups` | מפגשים | Meetups |  | g_tech, g_community |
| `culture` | תרבות | Culture |  | g_culture |
| `exhibitions` | תערוכות | Exhibitions |  | g_culture |
| `markets` | שווקים וקניות | Markets |  | g_culture |
| `food` | אוכל | Food |  | g_food |
| `environment` | סביבה | Environment |  | g_leisure |
| `religious` | דת ומסורת | Religious |  | g_culture |
| `holidays` | חגים | Holidays |  | g_culture, g_holidays |
| `sport` | ספורט | Sport |  | g_leisure |
| `dance` | מחול | Dance |  | g_stage |
