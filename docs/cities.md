# Cities, regions and countries

How an event's city, area, region and country are decided, in Israel and abroad, and which landing pages they
get. Points on the map: [map and geocoding](map-and-geocoding.md).

Code: `enrichment.py` (`canonical_city`, `in_target_city`, `AreaMatcher`), `places.py` (Israeli localities and
cities abroad), `geonames.py` (the GeoNames data), `countries.py`, `hebrew_places.py`, `scrapers/abroad.py`
(time zones), `service.recompute_areas`, `seo.py` (landing pages). Settings: `enrichment:` in
`config/settings.yaml`. Values as of 1.12.2026.

## Rules for names

- **Displayed names are Hebrew.** A town's official name stays even when it is Arabic (אום אל-פחם), never an
  unofficial one.
- **Canonical city names are never renamed** (not even to the official CBS spelling): the name is the key of
  stored events, `/city/<key>` pages, alerts and saved searches. Add an alias instead.

## The city of an event in Israel

At enrichment (each event, each run) and again for every stored event by `recompute_areas` (after each
geocoding pass and a config change), `canonical_city` picks one spelling:

1. **Prefixes go:** "קיבוץ", "מושב", "מועצה אזורית", "מועצה מקומית"... (`enrichment.city_prefixes`).
2. **A town the venue or address names outright beats the city field**: sellers file a hall under their hub
   (Eventim: Afula's and Nahariya's culture halls under Haifa).
3. **Then per field, in order:** the city field (read whole), the address from its last comma part back (the
   town ends an address; a street named after another town comes earlier), then the venue name. In each, a
   configured city (`enrichment.cities`, by its aliases) first, then any other Israeli locality (GeoNames; not
   for the venue name). Names match as whole words, with Hebrew prefix letters allowed ("ביפו", "מתל אביב").
4. **Exceptions:** a regional council named after a town ("חבל מודיעין", "חבל יבנה", "חוף אשקלון": the whole
   city field) is not that town (1a70fbe); "שדרות" opening a part with more words after it is a boulevard, not
   Sderot.
5. **A venue ending with its town** ("היכל התרבות עפולה") gives that town when there is no city field.
6. **A whole Latin city field** naming an Israeli locality (GeoNames, 500+ people) takes its Hebrew name
   ("kfar blum" -> "כפר בלום"). Numbers and `not_cities` ("ישראל") are no city. Anything else is kept as
   written, in one spelling ("קרית" = "קריית").

**Known places.** The 27 cities in `enrichment.cities` (key, Hebrew and English name, aliases, centre,
radius), every other Israeli locality of at least `places_min_population` (2,000) people from GeoNames
(`places.py`), and `enrichment.city_aliases` for spellings GeoNames lacks (West Bank towns, short names:
"פרדס חנה-כרכור", "יקנעם עילית", "זכרון יעקב", "איירפורט סיטי", "אורנית", "מעלה אדומים"...).

**A town in an English free text** (`localities.py`, `town_in`, 16.12.2026): "Bnei Brak (meeting point provided
upon registration)". Knows every locality of the Central Bureau of Statistics (`localities.json`, 1,302, from
data.gov.il), by its official Latin name, GeoNames' spellings, and then its sound ("Petach Tikva" = "PETAH TIQWA").
A one-word name of a place under 2,000 people counts only as a whole part of the text ("Moshav Nov, Golan"): many are
words or first names. Scrapers whose site writes places freely call it after their own list (`esra`).

**Venue names in Arabic script** are made Hebrew first (`hebrew_places.py`, see
[map and geocoding](map-and-geocoding.md#hebrew-place-names)).

**From the point** (`pin_city.py`, `enrichment.pin_city`, 2.12.2026). An event in Israel (no country, not an
`abroad_only` source) whose text names no town takes the town of its point, in `recompute_areas` (after every
geocoding pass, so only points `drop_bad_points` kept): the town whose centre is nearest among those the point
lies within. When nearly all listings at that very point (~10 m; `point_share` 0.9, at least `point_min` 5) name
another city, theirs wins (`cities_by_point`: Menora Arena, Tel Aviv, is nearer Givatayim's centre). Towns: the configured cities (their `radius_m`) and the GeoNames towns of `places_min_population`+
(their size radius, at least `min_radius_m`, 3 km). Never: a smaller village's point (GeoNames 500+, within its
own radius: Kibbutz Yifat is not the town next door), `skip_towns` (neighbourhoods GeoNames lists as towns: יפא,
אבו תור, בית כרם; an unofficial name), a GeoNames spelling of a configured city, open country (no town in
reach). Inside `no_city_areas` (approximate polygons: the West Bank beyond the Green Line, Aqaba, Taba) only
`no_city_area_towns` count (Jerusalem within 4 km: the Old City yes, Abu Dis and Bethlehem no). Once filled, the
city stays like a seller's; a re-scrape that changes the event resets it. ticket4u, barak, eventati and shimur
also name a town from their point at scrape time (`town_at`). The point also decides the target-city flag of an
event that names no place and its region when no place is named (below).

## Tel Aviv and its areas

Tel Aviv is the target city (`enrichment.target_city`: name, aliases). `in_target_city` is true when the city
or address names Tel Aviv, false when it names another place, and for a bare venue name decided by a Tel Aviv
street or area it names, else by the venue's other events, else by the point (within Tel Aviv's 9 km radius).
`drop_other_cities: false`: every city in Israel is imported.

Areas of Tel Aviv (`enrichment.areas`: street and place keywords, a centre and radius each): `jaffa` (1,100 m),
`south` (1,300), `rothschild` (900), `business` (900), `beach` (700), `center` (1,300), `north` (2,000).

## Regions

An event outside Tel Aviv gets a region (`enrichment.regions`, `AreaMatcher.region`): the first place named in
the city field, address or venue name (in that order; in the address and venue name not words that are
usually streets), then the country for an event abroad, then the point (or its town's centre) inside the
regions' boxes. A text naming a region whose boxes miss the point makes the point wrong (it is cleared).

| Region | Places named (examples; the full list is `enrichment.regions` in settings.yaml) |
| --- | --- |
| `gush_dan` | רמת גן, גבעתיים, בני ברק, חולון, בת ים, פתח תקווה, קריית אונו, יהוד, אור יהודה, ראש העין, שוהם, ראשון לציון, נס ציונה, רחובות, יבנה, לוד, רמלה, מודיעין, איירפורט סיטי, גדרה, אלעד (74 names) |
| `sharon` | רעננה, כפר סבא, הרצליה, נתניה, כפר יונה, קדימה, אבן יהודה, חדרה, פרדס חנה, קיסריה, אור עקיבא, בנימינה, עמק חפר (43) |
| `haifa` | חיפה, הקריות, נשר, טירת כרמל, קריית טבעון, חוף הכרמל, עתלית, זכרון יעקב (39) |
| `galilee` | עכו, נהריה, כרמיאל, טבריה, עפולה, צפת, ראש פינה, נוף הגליל, נצרת, יקנעם, מגדל העמק, בית שאן, קצרין, מטולה (67) |
| `jerusalem` | ירושלים, בית שמש, מעלה אדומים, מבשרת ציון, אבו גוש, גוש עציון, אפרת (17) |
| `negev` | אשדוד, אשקלון, באר שבע, קריית גת, נתיבות, אופקים, שדרות, דימונה, ערד, מצפה רמון, עומר, ערבה (42) |
| `eilat` | אילת (3) |
| `abroad` | Words for abroad and some countries / cities ("חו\"ל", יוון, גרמניה...; 51), no boxes |

## Countries and cities abroad

- **An event abroad has a country** (ISO alpha-2 in `events.country`); an event in Israel has none. Any country
  keeps the event out of the Israeli feed and puts it in `/abroad` (`?abroad=true`). `ZZ` is "abroad, country
  unknown" (coordinates outside Israel with no country, or an `abroad_only` source that gives none).
- **Country names** (Hebrew or English, codes, aliases) map to the code through `countries.py` (pycountry, one
  index per process).
- **The city** is the seller's city without the extras ("ברלין, גרמניה" -> "ברלין", `places.city_name`), in its
  own script. GeoNames knows every city abroad of 15,000+ people by its English and Hebrew names; the city
  filter and the search match both ("פריז" finds "Paris"). A bare town name that is not Israeli is placed abroad
  only for a city of at least `town_abroad_min_population` (100,000).
- **Time:** the venue's IANA zone (`time_zone`): the GeoNames city, then an airport's city, then the country's
  main zone (`scrapers/abroad.py`). Every time shown is Israel time, abroad too (the owner's call,
  2.12.2026): cards, the event page and its date tile, "today / tomorrow", the map's hour bar, free entry
  (`web/src/ui.tsx` `when`), the bot (`bot/core/card.py`), the emails (`mail/render.py`) and the SEO text
  (`seo.py` `_when`). An event abroad with an hour carries a small "🇮🇱 שעון ישראל" balloon beside it
  (`IsraelTime`, the full sentence on hover / tap) or "(שעון ישראל)" in text; its venue-clock slot label
  (evening / night) is hidden. The venue's zone stays for what is about the place: the weather forecast's
  hour and the JSON-LD dates (the same moment, with the venue's offset). A date-only event shows the day only.
- **Sources.** `abroad_only` sources (every event abroad): dice, issta, kishreyteufa, livetickets, livevents,
  megaevents, ogo_abroad (`ogo_us`, `ogo_de`), skiddle, takeabreak, ticketeams, tickethouse, ticketingo,
  ticketplace, tiktik, xceed, xplorer. Mixed sources give a country per event: eventbrite (its
  `sources.eventbrite.cities` list, ~150 cities in the US, Germany, France, the UK, Spain, Italy...), posh,
  shotgun, luma, meetup and others.

Which countries and cities have events changes with every run; the live list is the `/abroad` page and
`GET /categories?abroad=true`.

## Landing pages and thresholds

| Page | When it exists (`seo` settings) |
| --- | --- |
| `/city/<key>` (and `/city/<key>/<genre>` with `genre_page_min` events of that genre) | A configured city with at least `genre_page_min` (3) upcoming events; any other town with at least `town_page_min` (10) |
| `/city/<key>/tonight`, `/city/<key>/weekend` | The same thresholds as `/city/<key>`, counted in that window |
| `/city/<key>/<genre>/tonight`, `/city/<key>/<genre>/weekend` | The city has a page and `genre_page_min` (3) events of that genre in that window |
| Region pages | `genre_page_min` (3) events |
| `/abroad/<country>` | A real country with `genre_page_min` (3) upcoming events |
| `/abroad/<country>/<city>` and `/<genre>` | `genre_page_min` (3) events |
| `/llms/city/<key>.md` | The same keys and thresholds as `/city/<key>` |

The city bar on a city page (`web/src/city/CityBar.tsx`) shows the forecast at the city's centre and quick
links, from `/landing-info`. Blog posts embed live lists with `<!--events ...-->`; abroad:
`<!--events country=DE place=Berlin-->` (see [SEO and blog](seo-and-blog.md)).
