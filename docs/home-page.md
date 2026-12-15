# The home page

How the home page (`/`) works on 1.12.2026, from `web/src/pages/Home.tsx`, `web/src/row_filter/`,
`web/src/pages/Quiz.tsx`, the `/events/rails` route in `src/partylinks/api.py`, `src/partylinks/home_rails/`,
`smartrails/`, `home_pins/`, `railcards/`, `mourning/`, `holiday_pages/` and `config/settings.yaml`.
Values are the settings file's; the admin can change each block in the config tab (below).

The plan for sections, context ordering and personalization (not built): [home-personalization.md](home-personalization.md).

## The hero

- **Headline by the hour** (`site.hero_titles`, `heroTitle()` in `Home.tsx`, checked every 5 minutes, Israel
  time, the first rule that matches; none: "לאן יוצאים?"):

  | When | Hebrew | English |
  | --- | --- | --- |
  | Thursday 05:00 to Saturday 05:00 | סופ״ש! מה התוכניות? | Weekend! What's the plan? |
  | 05:00-12:00 | מה הוייב הבוקר? | What's the vibe this morning? |
  | 12:00-15:00 | מה זורם בצהריים? | What's on at noon? |
  | 15:00-18:00 | מה קורה אחה״צ? | What's on this afternoon? |
  | 18:00-22:00 | מה התוכניות להערב? | What's the plan tonight? |
  | 22:00-05:00 | לאן זורמים הלילה? | Where's the night taking you? |

  Under it, the number of upcoming events and a line of pitch.
- **Two searches side by side** (desktop 60/40): the site search (suggestions of genres, cities, artists
  and venues while typing, `/search/suggest`) and the row search (below). On a phone one box at a time: the
  site search with a small rows button at its end (a badge with the rows left, pink while filtered); a tap
  swaps in the row search, with a back arrow (`c54db5c`).
- **The theme chips** and the row note under the searches (below).
- **The quiz** (`Quiz.tsx`, under the hero while no filter is chosen): when, where, what, budget, or
  "🎲 תפתיעו אותי". On desktop a compact card (the question and its hint on one line, "show all" beside
  them, low tiles); on a phone the dates are a sticky row of chips under the header and the steps open as a
  sheet (`ce4b43e`). Its last step offers "🔔 Save as alert" ([alerts](alerts.md)). Finishing it, or any
  filter, turns the page into the filter bar and the full list ("✨" brings the quiz back).
- **The full list** (`web/src/event_list/`, "show all", a search, a landing page): a bar that stays under the
  header (the count, "סינון" — shown once the filter panel has scrolled away; the phone's filter sheet, a
  desktop scrolls back to the filters —, the sort:
  date / popular (`-group_size`) / price up / price down / recently added, and list / grid, kept on the
  device as `eventView`); by date, a header per day ("היום", "מחר", then the weekday); the list view is a
  line per event (hour, picture, title, venue · city · genre, price, heart), two columns on wide screens,
  with the day over the hour when another sort drops the day headers. The next page loads as the end
  comes near (the "load more" button stays); past the API's 40 pages a note asks to narrow the filters.
  Paid cards stay cards, above the days. The sort lives in this bar, not in the filters (`Filters noSort`).
- **"For you"** (signed in, with alerts): under the quiz only; the full list is the list alone (10.12.2026).

## The rows

One cached request, `GET /events/rails?compact=true`, brings every row (the page's `<head>` preloads it).
The order: the configured rows of `home_rails.rows` in file order, with the smart rows inserted after
`smart_rails.after` (`tonight`), the coming holiday's row first among them. A row with fewer than 3 cards
not over yet is not drawn, nor a row whose key has no title in `web/src/i18n.ts` (`t.rails`).

**A new order on every visit** (the owner's call, 2.12.2026): the order above is the admin's, and the rows named in
`home_rails.fixed` (default `[trending]`; any key, the smart and holiday rows too; editable in the admin config tab)
keep their place in it (`fixed` in the answer). The web shuffles every other row into the remaining places (a head of
13 fixed rows, trending to the smart rows, read as "always the same order") once per load of the site (`visitOrder` in `web/src/api.ts`, a seed per load),
so a refresh brings another order while moving around the site and back keeps it. The row search lists the
rows in the same order. A visitor's own pinned rows (stage 2 of the personalization plan) will lead the
shuffled part once built.

On 1.12.2026: 107 configured rows, 10 smart rows (the two weather rows only with that weather), and the
holiday row while a holiday is near. `home_rails.exclude_genres: [cinema]` (the owner's rule, 29.11.2026): no
row shows screenings except the two new-films rows.

| # | Key | Title (he) | Selects | Order | Themes |
| --- | --- | --- | --- | --- | --- |
| 1 | `trending` | חם עכשיו | on 2+ ticket sites; 14 days | most ticket sites | hot |
| 2 | `christmas_markets` | 🎄 שווקי חג המולד | genres christmas_markets; holiday christmas | most ticket sites | food, holidays |
| 3 | `christmas` | ✨ חג המולד | genres christmas; not christmas_markets; holiday christmas | most ticket sites | holidays |
| 4 | `tonight` | יוצאים הערב | genres techno, house, trance, hip_hop, rnb, mainstream, pop, reggaeton_latin, afro, dancehall_reggae, mizrahi, israeli, greek, arabic, disco_funk, drum_and_bass, bass_dubstep, hardstyle, edm, electronic, throwback, rock_indie, jazz, world_balkan, dark_wave, live_show, lgbt, stand_up, karaoke, festival, happy_hour, theatre, classical_opera; not kids, lectures, workshops, conference; today; slots evening, night | most ticket sites | soon, parties, live |
| | `holiday` (smart) | (holiday name) | the coming holiday (within 21 days): its page's events | most ticket sites | holidays |
| | `now` (smart) | 🟢 פתוח עכשיו | open now (any event or place on right now) | most ticket sites | soon |
| | `starting_soon` (smart) | ⏰ מתחיל בעוד רגע | starts within 3 h, still selling, time known; no places | most ticket sites | soon |
| | `rainy` (smart) | ☔ יום גשום | tonight, indoor genres, when the 20:00 Tel Aviv forecast has 0.5+ mm rain | most ticket sites | soon |
| | `outside` (smart) | 🌙 ערב מושלם בחוץ | tonight, outdoor genres, when 20:00 in Tel Aviv is dry and 18-32 °C | most ticket sites | soon |
| | `free_now` (smart) | 🎟️ חינם אם מגיעים עכשיו | free entry that ends within 4 h; no places | most ticket sites | soon, budget |
| | `popular` (smart) | 👀 הכי נצפים ב-SPOTX | next 30 days, opened by 2+ distinct visitors in 7 days | most ticket sites | hot |
| | `most_saved` (smart) | ❤️ הכי שמורים | next 30 days, saved (♡) by 1+ person | most ticket sites | hot |
| | `price_down` (smart) | 📉 המחיר ירד | next 30 days, a listing got cheaper in the last 3 days; no places | most ticket sites | budget |
| | `new_today` (smart) | ✨ נחשף היום | next 30 days, first seen in the last 24 h; no places | most ticket sites | hot |
| | `last_tickets` (smart) | 🔥 אחרוני כרטיסים | next 30 days, free tickets gone or another site sold out; no places | most ticket sites | soon |
| 5 | `parties_tonight` | 🪩 מסיבות הלילה | genres g_parties; not kids, lectures, workshops, conference; today | most ticket sites | soon, parties, bars |
| 6 | `live_tonight` | 🎸 הופעות הערב | genres live_show; today | most ticket sites | soon, live |
| 7 | `bars_tonight` | 🍻 ברים הערב | genres happy_hour, open_bar, nightclubs; today | most ticket sites | soon, parties, bars |
| 8 | `clubs_tonight` | 🌃 מועדונים הלילה | genres nightclubs; today; slots night | most ticket sites | soon, parties, bars |
| 9 | `latest_tonight` | 🦉 פתוח הכי מאוחר הלילה | not volunteering, work_spaces; today; places only | latest to end | soon, bars, places |
| 10 | `new_films` | 🍿 חדש בקולנוע | not theatre, live_show, stand_up, lectures, classical_opera, festival, sport, conference, workshops, online, circus_magic, drag_cabaret, karaoke, quiz_games; films released in the last 28 days, one card per film | newest release | cinema |
| 11 | `new_kids_films` | 🧸 חדש בקולנוע לילדים | not theatre, live_show, stand_up, lectures, classical_opera, festival, sport, conference, workshops, online, circus_magic, drag_cabaret, karaoke, quiz_games; kids' films; films released in the last 28 days, one card per film | newest release | cinema, kids |
| 12 | `weekend` | 🎉 הסופ״ש הזה | weekend; 7 days | most ticket sites | soon |
| 13 | `parties_weekend` | 🎉 מסיבות בסופ״ש | genres g_parties; not kids, lectures, workshops, conference; weekend; 7 days | most ticket sites | soon, parties, bars |
| 14 | `live_weekend` | 🎤 הופעות בסופ״ש | genres live_show; weekend; 7 days | most ticket sites | soon, live |
| 15 | `kids_weekend` | 🧸 סופ״ש עם הילדים | genres kids; weekend; 7 days | most ticket sites | soon, kids |
| 16 | `thursday_night` | 🔥 חמישי בלילה | genres g_parties, g_live, g_stage, happy_hour, open_bar; not kids, lectures, workshops, conference; slots evening, night; thursday; 7 days | most ticket sites | soon, parties |
| 17 | `friday_noon` | 🍻 שישי בצהריים | not kids, conference; slots morning, afternoon; friday; 7 days | most ticket sites | soon |
| 18 | `weekend_morning` | ☀️ בוקר של סופ״ש | not nightclubs, conference, kids, parents_babies; slots morning; friday, saturday; 7 days | most ticket sites | soon |
| 19 | `jerusalem` | 🕍 יוצאים בירושלים | genres g_parties, g_live, g_stage, happy_hour, open_bar; not kids, lectures, workshops, conference; regions jerusalem; 30 days | most ticket sites | areas |
| 20 | `north` | ⛰️ בצפון | genres g_parties, g_live, g_stage, happy_hour, open_bar; not kids, lectures, workshops, conference; regions haifa, galilee; 30 days | most ticket sites | areas |
| 21 | `south` | 🏜️ בדרום | genres g_parties, g_live, g_stage, happy_hour, open_bar; not kids, lectures, workshops, conference; regions negev, eilat; 30 days | most ticket sites | areas |
| 22 | `sharon` | 🌊 בשרון | genres g_parties, g_live, g_stage, happy_hour, open_bar; not kids, lectures, workshops, conference; regions sharon; 30 days | most ticket sites | areas |
| 23 | `gush_dan` | 🏙️ בגוש דן | genres g_parties, g_live, g_stage, happy_hour, open_bar; not kids, lectures, workshops, conference; regions gush_dan; 30 days | most ticket sites | areas |
| 24 | `new_year` | 🥂 שנה אזרחית חדשה | not kids, lectures, workshops, conference; holiday new_year | most ticket sites | holidays |
| 25 | `purim` | 🎭 מסיבות פורים | not kids, lectures, workshops, conference; holiday purim | most ticket sites | holidays |
| 26 | `hanukkah_kids` | 🕎 חנוכה לילדים | genres kids; holiday hanukkah | most ticket sites | kids, holidays |
| 27 | `ramadan` | 🌙 לילות רמדאן | genres ramadan; holiday ramadan | most ticket sites | holidays |
| 28 | `pride_month` | 🏳️‍🌈 חודש הגאווה | genres lgbt, drag_cabaret; month 6 | most ticket sites | holidays, community |
| 29 | `electronic` | מוזיקה אלקטרונית | genres techno, house, trance, electronic, edm, drum_and_bass, bass_dubstep, hardstyle; 30 days | most ticket sites | parties |
| 30 | `techno` | טכנו | genres techno; 30 days | most ticket sites | parties |
| 31 | `house` | האוס | genres house; 30 days | most ticket sites | parties |
| 32 | `trance` | 🌀 טראנס וטבע | genres trance, nature_party; 30 days | most ticket sites | parties |
| 33 | `afro_house` | 🌍 אפרו ואמפיאנו | genres afro, amapiano, afro_house, organic_house; 30 days | most ticket sites | parties |
| 34 | `hiphop` | 🎧 היפ הופ ו-R&B | genres hip_hop, rnb; 30 days | most ticket sites | parties |
| 35 | `latin` | 💃 לטיני ואפרו | genres reggaeton_latin, afro, dancehall_reggae, brazilian; 30 days | most ticket sites | parties |
| 36 | `disco` | 🪩 דיסקו ונוסטלגיה | genres disco_funk, throwback; 30 days | most ticket sites | parties |
| 37 | `dark_wave` | 🖤 דארק ווייב | genres dark_wave; 30 days | most ticket sites | parties |
| 38 | `after_hours` | 🌙 עד הבוקר | genres g_parties; not kids, lectures, workshops, conference; slots night; 30 days | most ticket sites | parties, bars |
| 39 | `big_parties` | 🔥 המסיבות הגדולות | genres g_parties; not kids, lectures, workshops, conference; on 2+ ticket sites; 30 days | most ticket sites | hot, parties, bars |
| 40 | `deals` | 💸 מבצעים והנחות | on sale; 30 days | most ticket sites | budget |
| 41 | `cheap` | 🪙 יוצאים בזול | up to ₪50; 30 days | most ticket sites | budget |
| 42 | `free` | בחינם | free entry; 30 days | most ticket sites | budget |
| 43 | `free_parties` | 🆓 מסיבות בחינם | genres g_parties; not kids, lectures, workshops, conference; free entry; 30 days | most ticket sites | parties, bars, budget |
| 44 | `cheap_parties` | 🪙 מסיבות בזול | genres g_parties; not kids, lectures, workshops, conference; up to ₪60; 30 days | most ticket sites | parties, bars, budget |
| 45 | `live_free` | 🎶 הופעות בחינם | genres live_show; free entry; 30 days | most ticket sites | live, budget |
| 46 | `live_cheap` | 🎟️ הופעות בזול | genres live_show; up to ₪80; 30 days | most ticket sites | live, budget |
| 47 | `date_night` | 🍷 ערב דייט | genres jazz, tastings, cooking_class, musicals, sensual, classical_opera, chanson; not kids, conference; slots evening; 30 days | most ticket sites | culture, food |
| 48 | `singles` | 💘 לרווקים ולרווקות | genres singles_dating; 60 days | most ticket sites | community |
| 49 | `age21` | 🔞 21 ומעלה | not kids; 21+; 30 days | most ticket sites | parties, bars |
| 50 | `meetups` | 🤝 מפגשים חברתיים | genres meetups; not conference; 30 days | most ticket sites | community |
| 51 | `adult_parties` | 🔥 מסיבות קינקי וליברליות | genres kink, liberal, sensual; 60 days | most ticket sites | community |
| 52 | `friends` | 🎤 ערב עם החבר׳ה | genres quiz_games, karaoke, gaming, escape_rooms; 30 days | most ticket sites | bars, places |
| 53 | `unusual` | 🦄 הכי לא שגרתי | genres attractions, team_activities; not escape_rooms; places only; 7 days | rating | places |
| 54 | `happy_hour` | 🍹 האפי האוור | genres happy_hour; 30 days | most ticket sites | bars |
| 55 | `open_bar` | 🥂 בר פתוח | genres open_bar; 30 days | most ticket sites | parties, bars |
| 56 | `clubs` | 🌃 מועדונים | genres nightclubs; 30 days | most ticket sites | parties, bars |
| 57 | `karaoke` | 🎤 קריוקי | genres karaoke; 30 days | most ticket sites | parties |
| 58 | `quiz` | 🧠 טריוויה ופאב קוויז | genres quiz_games; 30 days | most ticket sites | bars |
| 59 | `fine_dining` | 🍷 קולינריה וטעימות | genres fine_dining, tastings; 30 days | most ticket sites | food |
| 60 | `coffee_carts` | ☕ עגלות קפה | genres coffee_carts; 30 days | most ticket sites | food |
| 61 | `top_rated` | ⭐ הכי מדורגים | not volunteering, work_spaces; places only; 300+ reviews; 30 days | rating | places |
| 62 | `date_spots` | 💕 מקומות לדייט | places only; tag דייט, קוקטיילים, בר יין; 30 days | rating | places |
| 63 | `dog_friendly` | 🐕 עם הכלב | places only; amenity כלבים מותרים; 30 days | rating | places |
| 64 | `kid_friendly_places` | 👨‍👩‍👧 מקומות לכל המשפחה | places only; amenity מתאים לילדים; 30 days | rating | kids, places |
| 65 | `splurge` | 🥂 מפנקים | genres fine_dining, happy_hour; places only; price level 3+; 30 days | rating | bars, food, places |
| 66 | `abroad_fest` | ✈️ פסטיבלים בחו״ל | genres festival; abroad; 180 days | most ticket sites | parties, areas |
| 67 | `live` | הופעות | genres live_show; 30 days | most ticket sites | live |
| 68 | `israeli` | ישראלי ומזרחית | genres israeli, mizrahi, greek; 30 days | most ticket sites | live |
| 69 | `mainstream` | מיינסטרים והיפ הופ | genres mainstream, hip_hop, rnb, reggaeton_latin, throwback, pop; 30 days | most ticket sites | parties |
| 70 | `rock` | 🎸 רוק ואינדי | genres rock_indie; 30 days | most ticket sites | live |
| 71 | `metal` | 🤘 מטאל ופאנק | genres metal, punk; 30 days | most ticket sites | live |
| 72 | `mediterranean` | 🪕 ים תיכוני | genres mizrahi, greek, arabic; 30 days | most ticket sites | live |
| 73 | `world` | 🌎 מוזיקת עולם | genres world_balkan; 30 days | most ticket sites | live |
| 74 | `jewish_music` | ✡️ מוזיקה יהודית | genres jewish_music; 30 days | most ticket sites | live |
| 75 | `singalong` | 🎵 שירה בציבור | genres singalong; 30 days | most ticket sites | live |
| 76 | `chill` | 🌅 צ׳יל ודאונטמפו | genres downtempo_chill; 30 days | most ticket sites | parties |
| 77 | `salsa` | 💃 ערבי ריקודים | genres latin_dance, salsa, ballroom; 30 days | most ticket sites | culture |
| 78 | `standup` | סטנדאפ | genres stand_up; 30 days | most ticket sites | culture |
| 79 | `festival` | פסטיבלים | genres festival; 30 days | most ticket sites | parties |
| 80 | `theatre` | תיאטרון ומחול | genres theatre, dance; 30 days | most ticket sites | culture |
| 81 | `jazz` | ג׳אז ובלוז | genres jazz; 30 days | most ticket sites | live |
| 82 | `classical` | 🎻 קלאסית ואופרה | genres classical_opera; 30 days | most ticket sites | live, culture |
| 83 | `musicals` | 🎭 מחזות זמר | genres musicals; 30 days | most ticket sites | culture |
| 84 | `circus` | 🎪 קרקס וקסמים | genres circus_magic; 30 days | most ticket sites | culture |
| 85 | `drag` | 👑 דראג וקברט | genres drag_cabaret; 30 days | most ticket sites | culture |
| 86 | `kids` | ילדים ומשפחה | genres kids; 30 days | most ticket sites | kids |
| 87 | `food` | 🍽️ אוכל וטעימות | genres food; 30 days | most ticket sites | food |
| 88 | `wellness` | 🧘 גוף ונפש | genres yoga_wellness, meditation; 30 days | most ticket sites | active |
| 89 | `sports` | 🏟️ ספורט | genres sports_matches, running; 30 days | most ticket sites | active |
| 90 | `active_sport` | 🏃 ספורט ותנועה | genres sport; not sports_matches; 30 days | most ticket sites | active |
| 91 | `lgbt` | 🏳️‍🌈 גאווה | genres lgbt, drag_cabaret; 30 days | most ticket sites | parties, community |
| 92 | `students` | 🎓 סטודנטים | genres students; 30 days | most ticket sites | community |
| 93 | `over40` | 🕺 בני 40 פלוס | genres over_40, eighties, nineties; 30 days | most ticket sites | parties, community |
| 94 | `english` | 🇬🇧 In English | genres english; 30 days | most ticket sites | community |
| 95 | `russian` | 🇷🇺 ברוסית | genres russian; 30 days | most ticket sites | community |
| 96 | `lectures` | הרצאות, סדנאות ותרבות | genres lectures, workshops, culture, exhibitions; 30 days | most ticket sites | culture |
| 97 | `exhibitions` | 🖼️ תערוכות ומוזיאונים | genres exhibitions; 30 days | most ticket sites | culture |
| 98 | `museums` | 🏛️ מוזיאונים | genres museums; 30 days | most ticket sites | culture |
| 99 | `workshops` | 🎨 סדנאות | genres workshops, cooking_class; not kids; 30 days | most ticket sites | culture |
| 100 | `tours` | 🚶 סיורים | genres tours; 30 days | most ticket sites | culture |
| 101 | `markets` | 🛍️ שווקים ויריד | genres markets; 30 days | most ticket sites | culture, food |
| 102 | `escape` | 🔐 חדרי בריחה ואטרקציות | genres escape_rooms, attractions; 30 days | most ticket sites | places |
| 103 | `youth` | 🧑‍🎤 נוער | genres youth; 30 days | most ticket sites | parties, kids |
| 104 | `seniors` | 🌷 גיל הזהב | genres seniors; 30 days | most ticket sites | community |
| 105 | `women` | 👩 לנשים בלבד | genres women_only; 30 days | most ticket sites | community |
| 106 | `volunteering` | 🌱 התנדבות וסביבה | genres volunteering, environment; 30 days | most ticket sites | community |
| 107 | `hitech` | הייטק | genres hi_tech, ai, cyber, software_dev, startups; 30 days | most ticket sites | culture |
"Selects" is the row's own settings; every row also lists only upcoming events in Israel (unless `abroad`),
not over, and no cinema. A row of `days` N lists from now to N days ahead.

Smart rows: `smart_rails` in settings (`smartrails/rails.py`), pool `smart_rails.pool` (30). The weather rows
read the cached forecast for `smart_rails.weather_city` (Tel Aviv) at `weather_hour` (20:00): `rain_mm`
(0.5) or more gives "rainy" (indoor genres: cinema, theatre, stand_up, escape_rooms, exhibitions, lectures,
workshops, classical_opera, jazz, karaoke; cinema is still excluded), dry and 18-32 °C gives "outside"
(nature_party, pool_party, pools, festival, markets, tours, happy_hour, food); otherwise no weather row.

### How a row is built

- **Pool:** each configured row's first `home_rails.pool` (20) events by its order, each smart row's
  `smart_rails.pool` (30). The page shows `site.web.home_row_events` (12) of them, shuffled once per visit
  (the new-films rows keep the server's order), pinned events first.
- **Only what is not over:** an event's end, else its start plus `retention.assumed_duration_hours` (3 h);
  a place without hours ("open today" from 00:00) counts as open the whole day. The page applies the same
  rule again to its stored copy.
- **One card per show:** a title once, its nearest date (`railcards.nearest_show`; lists, search and the map
  keep every date). A place is one card (`placecards.first_opening`). The new-films rows: one card per film
  across chains and versions, dubs included (`home_rails.films.one_per_film`, the `film_titles` table the
  worker refreshes from the chains and Seret), the newest release first.
- **Order:** `trending` (on the most ticket sites first, then the soonest), `latest` (the latest to end
  first) or `rating` (a place's Google rating weighted toward 4.3 by 50 reviews' weight).
- **Cache** (`home_rails.RowCache`): each row's cards are kept `home_rails.row_ttl_seconds` (900 s), apart
  from the whole response. A rebuild refreshes at once the rows that are new, whose settings changed, or that
  list one day and the day changed; then, up to `home_rails.rows_per_build` (10) a build, the rows whose cards
  are mostly over first (at midnight, yesterday's "open today" cards), then the oldest. After a deploy it
  starts from the last response's rows instead of building every row at once. A row that fails to build is
  skipped and logged once. Builds go through the process's `BuildGate`: visitors before crawlers and
  background refreshes.
- **Days of mourning** (`mourning:`: Yom HaShoah, Memorial Day, Tisha B'Av, Yom Kippur, from 18:00 on the
  eve): no row shows a party (`mourning.genres`: g_parties, nightclubs, open_bar, happy_hour) that starts in
  their hours, from `ahead_hours` (24) before. Lists and search stay complete.
- **The holiday row:** the next holiday with a page (`holiday_pages`, at least `min_events` (3) events) that
  starts within `holiday_pages.rail_days` (21) days, titled by its name, with its drawn banner
  (`holiday_pages.art`) when it has one; a configured plain row of the same holiday is then left out. Season
  holidays (Christmas, Ramadan) get no holiday row: their configured rows show them.
- **Pins** (`home_pins`: the admin's 📌 tab, the event page's 📌, a row's ➕): a pinned event leads the rows
  chosen for it, or, with none, 🔥 trending and every row whose filters it matches, until its `until` or its
  end. The page keeps it first instead of shuffling it.

### On the page

- **Lazy drawing:** the first 6 rows draw at once; each later row only when it comes within 800 px of the
  screen (a placeholder of a row's height until then).
- **A row:** title and line, ‹ › buttons that scroll a screen's width, sideways swipe (the row runs right to
  left in Hebrew), the admin's 📌 button, cards with the save heart.
- **The title opens the row's full list** in a new tab (15.12.2026): `/row/<key>` (`web/src/row_page`), every event
  the row is about, with the site's full filter counted within it. The list is `GET /events?row=<key>`: the row's own
  filters from `home_rails.rows` (or `smart_rails`), so an admin's change of a row changes its page. A row of 30 days
  ahead or more ("hi-tech") lists everything ahead; a shorter one ("this weekend", `tonight`) keeps its days. The
  coming holiday's row opens `/holiday/<key>`; "for you" has no page, so no arrow. The pages are noindex and off
  robots.txt: the same events have indexed pages (`/genre/...`).
- **Stored copy:** the last response is kept in the browser (`q:rails2`) and drawn at once on the next
  visit, without the events that ended since.
- **One version from the first paint** (4.12.2026, see [architecture](architecture.md)): the headline comes with
  the page (`<script id="site-data">`, `GET /site`'s answer). With no stored copy (a first visit) the small loader
  holds the theme chips' line and stands in the rows' count badges until `/events/rails` answers; the quiz's counts
  (date tiles, "N waiting", the time-of-day tiles, enabled) show the loader until `/categories` answers.
- **Row filter** (`web/src/row_filter`, 30.11.2026, while the quiz shows):
  - The row search finds rows by title, line, theme name and `themes[].words`, in Hebrew and English,
    forgiving of spelling (final letters, doubled ו / י, one letter off: "טכנוו", "tehcno").
  - The theme chips (`home_rails.themes`, 15, multi-select): ⚡ הערב והסופ״ש, 🔥 הכי חמים, 🎉 מסיבות,
    🎤 הופעות, 🍿 קולנוע, 🧸 ילדים ומשפחה, 🍸 ברים ומועדונים, 🎭 תרבות ותיאטרון, 🍽️ אוכל ושתייה,
    🆓 חינם וזול, 📍 לפי אזור, 🗺️ מקומות לבלות, ✡️ חגים ועונות, 🧘 ספורט ובריאות, 🌈 קהילות. One thin line
    that scrolls sideways: the first 6 and any picked, the rest under "עוד N ▾". A row's themes come from
    its own `theme` list, else from its genres, its settings (`flags`) and the theme's `rows`
    (`home_rails.themes.row_themes`); only themes that have rows are sent.
  - The jump list (an icon at the row search's end): the rows left, with their cards still to come; a pick
    scrolls the row to just under the sticky header.
- **Search results:** typing in the site search replaces the rows with the full list (above); nothing found: a "did you mean" and the trending row.

## What the admin can change

In the config tab (config overrides): `home_rails` (rows, their order, themes, pool, cache), `smart_rails`,
`site.hero_titles`, `site.web.home_row_events`, `holiday_pages`, `mourning`. A `site.*` display setting is in
force at once (`965cd3c`); the rest when the worker applies the version. Unknown genres, duplicate row keys
and unknown themes fail validation. Pins in the 📌 tab.

## History (decisions that still apply)

- 28.11.2026: the home sections plan was built and reverted (`0ea5912`, `6ee55ad`): see the plan doc.
- 28.11.2026: later rows draw lazily; the rows' pool holds only events not over (`17613f0`); places without
  hours count the whole day (`adc0d53`); one build gate for every cache, visitors first (`331a211`).
- 29.11.2026: no cinema in any row except the new-films rows (`home_rails.exclude_genres`, `adef566`);
  mostly-over rows refreshed first (`bd71cd0`).
- 30.11.2026: the new-films rows (`4672535`, `e1c5a46`); the row filter (`1ded6ed`, `3a0d093`, `5b0f710`,
  `c54db5c`; a first, bigger version was reverted at the owner's word, `c888212`, `266c79a`); the headline by
  the hour (`64f1f10`).
