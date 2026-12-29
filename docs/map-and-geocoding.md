# Map and geocoding

How an event gets a point on the map, how wrong points are cleared, and how the `/map` page shows them.
How an event's city, region and country are decided: [cities](cities.md).

Code: `src/partylinks/geo.py` (the geocoder), `places.py` and `geonames.py` (towns, cities abroad),
`countries.py`, `hebrew_places.py`, `enrichment.py` (`AreaMatcher`), `service.py` (`geocode`,
`recompute_areas`); the page: `web/src/pages/MapPage.tsx` and `web/src/map/`. Settings: `geocoding:` and
`enrichment:` in `config/settings.yaml`. Values as of 1.12.2026.

## Where a point comes from

In this order; the first that passes the checks below wins:

1. **The source's own point**, when the site gives one (GO-OUT, Shotgun, Live Tickets...). Kept unless it is
   bad (see "Clearing bad points").
2. **A manual pin** (`geocoding.city_venues`, then `geocoding.venues`): a venue-name or address keyword,
   matched inside "venue | address", -> `[lat, lon]`. `city_venues` holds pins valid in one town only, for names
   other towns share ("אולם תרבות", "מרכז הפיס"). 588 pins in `venues` now, hand-checked, for halls OSM doesn't
   know by the sellers' names. A pin also beats a seller's point more than `max_area_distance_m` (2500 m) away.
   A pin also beats a wrong Nominatim street answer: Leaan's "אצטדיון הברפלד | שדרות מרילנד 1" took Minster Blvd,
   1.4 km from the stadium, and its 18.12.2026 game stayed apart from the IFA's (pin added 13.12.2026). A listing
   already placed within 2500 m of a new pin keeps its point until its source saves it again with other content.
3. **A duplicate listing's point**: an upcoming listing with no point takes the point of its duplicate group
   (the primary first): the same event at the same place.
4. **Another stored event** at the same venue name or the same street and house number (`street_key`:
   "דרך קיבוץ גלויות 52, תל אביב-יפו" -> "קיבוץ גלויות 52"), in the same city.
5. **OpenStreetMap Nominatim** (`geocoding.url`), for what is still unplaced (below).

No point: the event is listed everywhere but not on the map (the map counts it as "unplaced"). An online event
(Zoom) never gets a pin.

## Nominatim

- **Policy:** identifying user agent (`SPOTX/0.1 (Israel event listings)`), at least `min_interval_seconds`
  (1.1) between requests, at most `max_lookups_per_run` (120) new lookups per pass, `country_codes: il,ps`
  (Israeli localities OSM files under "ps": Ma'ale Adumim, Ariel, Oranit), a preferred (not exclusive) Tel
  Aviv `viewbox`, `results_per_query` 5.
- **Queries**, most specific first (`candidates`): the address with its town, shorter forms of the street
  (`street_variants`), the venue name and shorter forms of it (`venue_variants`: OSM names places shorter than
  ticket sites do).
- **Trusted answers only:** street or building precision, inside the event's city, and near the area its
  address names when it names one. A city or region centroid is never used: a vague "somewhere in the center"
  stays off the map.
- **Street keywords per town** (3645440, 29.11.2026): Tel Aviv's area keywords are street names (Herzl,
  Hashmonaim...). They judge only addresses in Tel Aviv: "הרצל 71, רמת גן" and "החשמונאים 13, אילת" used to be
  held to Tel Aviv's areas, refused, and cached as not found. Queries the old rule refused are asked again.
- **Cache** (`geo_cache`): every query's answer, hit or miss, so an address is asked once. A miss is asked
  again after `retry_failed_days` (14). A failed request (timeout, 429, 5xx, not JSON) is no answer: nothing is
  cached, and it ends that pass's lookups (a 5xx or a timeout is asked once more after `retry_wait_seconds`, 5).
  `timeout_seconds` 20.

## When it runs

`ScrapeService.geocode` (`geo.Geocoder.locate_missing`), one pass at a time (a lock: Nominatim's rate limit):

- after every source run, as a post-processing step (coalesced: many finishing sources ask for one pass);
- at the worker's start;
- on demand: `POST /admin/api/maintenance/geocode`.

Each pass: clear bad points, copy duplicates' points, look up the new ones, place events abroad, then
`recompute_areas` (city flags, areas and regions of every stored event).

## Clearing bad points (`drop_bad_points`)

Sellers' points are not always real: GO-OUT sends the centre of Israel (in the Negev) or a fixed Tel Aviv point
when it has none. Each pass clears a point that is:

- more than `max_area_distance_m` (2500 m) off the event's manual pin;
- outside its city's radius (a configured city's `radius_m`; GeoNames towns by size: ~9 km Tel Aviv, ~3 km
  Yehud, ~1.5 km a small town; `small_town_radius_m` 3000 for a town under `places_min_population`), or outside
  Israel's region boxes for an event in Israel;
- in a region the text contradicts ("...בגן שמואל" placed in Tel Aviv), except that inside the town the city
  field names, a place word in the address is a street ("שוהם 73, חריש" is Shoham Street, Harish);
- one point shared by `placeholder_venues` (4) or more unrelated venues: a source's fallback, not a place (the
  halls of one complex count as one venue).

The same rule (`_bad`) decides what a pass clears and what it places, so a pass never re-places what the last
one cleared. A cleared event is then placed from its pin, venue or address like any other.

**Long reads.** The pass reads every placed event (~300k rows) to judge them. With 8 sources on one core that
read ran past the 2-minute statement cut-off, so it runs in a long read session (`Database.long_read`, 788c43e,
fdf238d); the judging happens after the session closes, and only changed rows are written, by id. See
[database](database.md#timeouts-and-the-long-read-rule).

## Events abroad

Abroad is not on the map. An event abroad still gets its city's centre, for the weather: the GeoNames city of
that name in that country when it has 50,000+ people (`geocoding.sure_city_population`; `places.city_point`,
no network), else Nominatim (any precision, inside that country). One lookup per city.

**Repoint** (`_repoint_abroad`): a city centre found earlier that is more than `wrong_city_m` (25 km) from the
GeoNames city of that name (Nominatim's village of the same name: "Freiburg" on the Elbe) is moved to the
GeoNames city. Only points that are exactly the cached city lookup; a venue's own point from the seller is never
touched. Also a long read.

## Hebrew place names

Some sites send venue names and addresses in Arabic script. `hebrew_places.py` (`enrichment.hebrew_places`)
makes them Hebrew before the slug, area, map and dedup read them: whole Arabic names or words in `names` become
their Hebrew name; Arabic beside the site's own Hebrew or Latin text is dropped (`drop_beside_other`); a wholly
Arabic name not in `names` is not shown (kept in `extra["arabic_venue"]` / `extra["arabic_address"]` to add
later). Titles and descriptions are never translated.

Venue spellings of the same place merge by location (`venues.py`: the same spot, or the same street and
number), not by alias lists. Two house numbers of one street are two places: an address in a name ("התנופה 3")
never joins a venue at another number, and a bare street name ("התנופה") ties nothing together. A place whose
sources give only its address gets its name from `enrichment.address_venues` (city -> street + number -> name).
A club with a number in its own name ("Reading 3") is no address, and two clubs at one address stay apart when they
are in `enrichment.own_venues` (city -> venue -> its other spellings).

## The map page (`/map`)

- **Data:** `GET /events/map` with the same filters as the lists (the store's filters, sorted by start), every
  matching event with a point at once, no paging (`items`), plus `unplaced`. Every date by default: ~17k pins,
  ~1 MB gzipped. The loader shows the real share received.
- **Tiles:** OpenFreeMap vector tiles (`tiles.openfreemap.org`, style `liberty`) through MapLibre
  (`@maplibre/maplibre-gl-leaflet`), darkened in CSS, labels in the site's language; the RTL plugin shapes
  Hebrew. Tiles load only with the visitor's consent for external content (cookie settings, or "this visit"
  on the map).
- **Credit:** the OpenStreetMap / OpenMapTiles credit is a small "i" left of the Telegram button; a tap opens
  the full line, without Leaflet's prefix (a91e338).
- **First view** (`FitTo`, on each filter change only, not on background refetches):
  - a phone fits the Tel Aviv pins (within 0.2° of Tel Aviv), else Israel's;
  - a wider screen fits Israel's pins. When that needs a zoom under 9 (a wide, short map: zoom 7 showed Cairo
    to Iraq), it shows the coastal plain around Tel Aviv instead, centred at 32.05, 34.9, with its east edge at
    the Jordan River (35.55) at most (e8dbde4, 7004860);
  - a shared link's own view wins (`?at=lat,lng,zoom&spot=lat,lng` plus its filters, `map/url.ts`).
- **Pins:** one pin per location (a venue usually hosts many events). Nearby pins merge into a numbered bubble
  (`supercluster`, sized for 256 px tiles); a click zooms at least two levels deeper until they split. Colours:
  gold my saved event, green (pulsing) on now, cyan today, pink later; a white ring the open place.
- **Panels:** a place's events open in a modal (a bottom sheet on phones); "list" shows every event in view in
  a side panel. Rows fill in from `GET /events/cards`, a page at a time (`site.web.map_popup_events`).
- **On top of the filter:** category buttons (one genre family at a time), "my saved events only", the
  evening's hour bar (18:00 to 04:00, drag or play: only what starts in those two hours stays lit), a heat view
  (events per ~1 km cell), "near me" and "tonight near me" (the browser's position), share this view, and the
  legend. "Plan the evening" pins (`map/EveningPins.tsx`) show happy hour, dinner and late bar stops around an
  open place.
- **"Now"** in the date filter sends `open_now=true`: started and not over yet. Places listed all day (no
  hours) are left out. A place (a bar's happy hour, a café) is one card, not one per day (`placecards/`).
