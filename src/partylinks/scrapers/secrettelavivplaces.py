"""Secret Tel Aviv Places (secrettelaviv.app) - the Secret Tel Aviv app's restaurants, bars, happy hours and places.

The app (a Base44 app, the same one ``secrettelavivapp`` reads events from) is an empty JavaScript shell;
its pages load their data from the public entities API (``/api/apps/<app id>/entities/<Entity>``), read
here the same way, one request per entity (8 a run):

- ``Restaurant`` (~790, /restauranthome, /restaurant/<slug>): Hebrew / English name and description,
  cuisine (``restaurant_category``) and bar kind (``bar_category``), kosher / vegan / breakfast / upscale
  flags, photos, Instagram and booking links; ``status_open`` false = closed for good, skipped.
- ``IndexRestaurant`` (the app's own search index of the same rows): the price level ("$" to "$$$") and
  the current deal ("deal_offer_he").
- ``HappyHour`` (~160, /HappyHoursHome): a restaurant's weekly deal: days (0 = Sunday), start and end
  ("end_time_type: close" with the closing hour as ``end_time``), the deal text.
- ``Place`` (~300, /place/<slug>): landmarks by ``place_category``. Only the categories in
  ``place_categories`` are read: outings open every day (parks, beaches, the port, historic sites,
  squares). With no hours on the site, "open today" is not true of a museum, gallery, market or
  amusement park (closed some days); hospitals, schools, stations, offices, places of worship,
  theatres and cinemas are no outing.
- ``Location`` (every branch of a restaurant / place: address in Hebrew, coordinates, city and
  neighbourhood ids), ``Cities`` and ``Neighborhoods`` (their Hebrew names), ``Categories`` (category
  id -> name).

A restaurant or place has no opening hours on the site: like HappyTLV's places it becomes one all-day
listing (midnight, no end) per day over the next ``place_days`` days, one per branch, flagged as a place
listing (``venues.PLACE_LISTING``: one card per page, see partylinks.placecards). A happy hour becomes one
listing per day it runs over ``happy_hour_days``, under the "happy hour" category, at the restaurant's
first branch. Genres come only from the words declared here (the source is in
``enrichment.declared_genres_only``): a restaurant's text ("live jazz on Thursdays") is not an event.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from pydantic import Field

from partylinks.models import ScrapedEvent
from partylinks.parsing import ParseError, clean_str, to_float, zone
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.venues import PLACE_LISTING

_HEBREW = re.compile(r"[֐-׿]")
_CLOCK = re.compile(r"(\d{1,2}):(\d{2})")
# Declared genre words (enrichment.declared_genres / enrichment.genres).
HAPPY_HOUR = "happy hour"
RESTAURANTS = "restaurants"
BARS = "bars"
KOSHER = "kosher"
FINE_DINING = "fine dining"


class SecretTelAvivPlacesSettings(SourceSettings):
    site_url: str = "https://secrettelaviv.app"
    app_id: str = "698edf27551cfa67a4553353"
    entities_path: str = "/api/apps/{app_id}/entities/{entity}"
    restaurant_path: str = "/restaurant/{slug}"
    place_path: str = "/place/{slug}"
    page_limit: int = 5000
    # A happy hour becomes one listing per day it runs, a restaurant or place one per day, this many days
    # ahead (today included).
    happy_hour_days: int = Field(7, ge=1, le=31)
    place_days: int = Field(7, ge=1, le=31)
    # A kosher place is closed on Shabbat: no "open today" card that day (date.weekday(): 5 = Saturday).
    shabbat_weekday: int = Field(5, ge=0, le=6)
    # Place categories (English name) that are outings -> the genre word they are declared under; the
    # others (hospitals, schools, stations...) are skipped.
    place_categories: dict[str, str] = Field(default_factory=dict)
    # Bar kinds (English name) that are also another genre.
    bar_genres: dict[str, str] = Field(default_factory=dict)
    # Bar kinds open on their event nights only (a club): no daily all-day card, the site has no hours; their
    # parties come as events. A row that is also a restaurant keeps its card, as a restaurant.
    event_night_kinds: list[str] = Field(default_factory=list)
    # Links that are a profile, not the place's website.
    social_hosts: list[str] = Field(
        default_factory=lambda: ["instagram.com", "facebook.com", "fb.me", "linktr.ee", "wa.me", "t.me", "tiktok.com"]
    )


@dataclass
class Lookups:
    categories: dict[str, dict[str, Any]] = field(default_factory=dict)  # id -> Categories row
    cities: dict[str, str] = field(default_factory=dict)  # id -> Hebrew name
    hoods: dict[str, str] = field(default_factory=dict)  # id -> Hebrew name
    locations: dict[str, list[dict[str, Any]]] = field(default_factory=dict)  # entity id -> open branches, first first
    index: dict[str, dict[str, Any]] = field(default_factory=dict)  # restaurant id -> IndexRestaurant row


class SecretTelAvivPlacesScraper(BaseScraper[SecretTelAvivPlacesSettings]):
    name = "secrettelavivplaces"
    settings_model = SecretTelAvivPlacesSettings

    def default_headers(self) -> dict[str, str]:
        return super().default_headers() | {"X-App-Id": self.settings.app_id}

    async def _entities(self, entity: str, query: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        s = self.settings
        params: dict[str, Any] = {"limit": s.page_limit}
        if query:
            params["q"] = json.dumps(query)
        url = s.site_url + s.entities_path.format(app_id=s.app_id, entity=entity)
        rows = await self.get_json(url, params=params)
        if not isinstance(rows, list):
            raise ParseError(f"{entity}: expected a list, got {str(rows)[:120]}")
        return [r for r in rows if isinstance(r, dict) and not r.get("is_sample")]

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        today = datetime.now(zone(self.timezone)).date()
        restaurants = await self._entities("Restaurant", {"status_open": True})
        happy_hours = await self.optional("happy hours", self._entities("HappyHour", {"is_active": True})) or []
        places = await self.optional("places", self._entities("Place", {"status_open": True})) or []
        locations = await self._entities("Location", {"status_open": True})
        lookups = build_lookups(
            locations,
            await self.optional("categories", self._entities("Categories")) or [],
            await self.optional("cities", self._entities("Cities")) or [],
            await self.optional("neighborhoods", self._entities("Neighborhoods")) or [],
            await self.optional("index", self._entities("IndexRestaurant")) or [],
        )
        self.log.debug(
            "listed %d restaurants, %d happy hours, %d places", len(restaurants), len(happy_hours), len(places)
        )
        by_id = {r["id"]: r for r in restaurants if r.get("id")}
        # Today's happy hours first (they have hours), then the all-day places: a cut run holds today.
        for hh in happy_hours:
            restaurant = by_id.get(hh.get("restaurant_id") or "")
            if restaurant is None:
                continue  # a closed restaurant's, or a place's / business's (none on the site yet)
            try:
                events = parse_happy_hour(hh, restaurant, lookups, s, self.timezone, today)
            except Exception as exc:  # noqa: BLE001 - one bad row must not cost the others
                self.record_failure(f"happy hour {hh.get('id')}", exc)
                continue
            for event in events:
                yield event
        for row, parse in [*((r, parse_restaurant) for r in restaurants), *((p, parse_place) for p in places)]:
            try:
                events = parse(row, lookups, s, self.timezone, today)
            except Exception as exc:  # noqa: BLE001 - one bad row must not cost the others
                self.record_failure(f"{parse.__name__.removeprefix('parse_')} {row.get('id')}", exc)
                continue
            for event in events:
                yield event


def build_lookups(
    locations: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    cities: list[dict[str, Any]],
    hoods: list[dict[str, Any]],
    index: list[dict[str, Any]],
) -> Lookups:
    branches: dict[str, list[dict[str, Any]]] = {}
    for loc in sorted(locations, key=lambda r: to_float(r.get("location_number")) or 0):
        if loc.get("entity_id") and loc.get("status_open") is not False:
            branches.setdefault(loc["entity_id"], []).append(loc)
    return Lookups(
        categories={c["id"]: c for c in categories if c.get("id")},
        cities={c["id"]: n for c in cities if c.get("id") and (n := clean_str(c.get("city_name_hebrew")))},
        hoods={h["id"]: n for h in hoods if h.get("id") and (n := clean_str(h.get("neighborhood_name_hebrew")))},
        locations=branches,
        index={r["source_id"]: r for r in index if r.get("source_id")},
    )


def _pick(row: dict[str, Any], hebrew: str, english: str) -> str | None:
    """The Hebrew text when it is written in Hebrew, else the English one."""
    he = clean_str(row.get(hebrew))
    return he if he and _HEBREW.search(he) else clean_str(row.get(english)) or he


def _clock(value: Any) -> time | None:
    match = _CLOCK.fullmatch(str(value or "").strip())
    return time(int(match[1]) % 24, int(match[2])) if match else None


def _website(link: Any, s: SecretTelAvivPlacesSettings) -> str | None:
    link = clean_str(link)
    if not link or not link.startswith("http"):
        return None
    return None if any(h in link for h in s.social_hosts) else link


def _images(row: dict[str, Any]) -> list[str]:
    return [u for k in ("photo_wide", "photo_square") if (u := clean_str(row.get(k))) and u.startswith("http")][:1]


def price_level(index_row: dict[str, Any]) -> int | None:
    """The app's "$" to "$$$$" as 1 to 4; None when not given."""
    return min(str(index_row.get("price") or "").count("$"), 4) or None


def _where(loc: dict[str, Any], lookups: Lookups) -> dict[str, Any]:
    """A branch's ScrapedEvent fields: address (Hebrew), city, coordinates."""
    lat, lng = to_float(loc.get("location_lat")), to_float(loc.get("location_long"))
    return {
        "address": clean_str(loc.get("location_address_hebrew")) or clean_str(loc.get("location_address")),
        "city": lookups.cities.get(loc.get("location_city") or ""),
        "latitude": lat if lat and lng else None,
        "longitude": lng if lat and lng else None,
    }


def _hood(loc: dict[str, Any], lookups: Lookups) -> dict[str, str]:
    hood = lookups.hoods.get(loc.get("location_neighborhood") or "")
    return {"hood": hood} if hood else {}


def _category(row_id: Any, lookups: Lookups) -> dict[str, Any]:
    return lookups.categories.get(row_id or "") or {}


def _all_day(today: date, days: int, timezone: str) -> list[datetime]:
    tz = zone(timezone)
    return [datetime.combine(today + timedelta(days=n), time(), tz) for n in range(days)]


def restaurant_genres(row: dict[str, Any], lookups: Lookups, s: SecretTelAvivPlacesSettings) -> list[str]:
    """The genre words a restaurant / bar is declared under (no cuisine names: "Israeli", "Russian" are genres)."""
    bar = _category(row.get("bar_category"), lookups)
    if clean_str(bar.get("category_name_english")) in s.event_night_kinds:
        bar = {}  # a restaurant-club: listed as the restaurant (its club nights come as events)
    words = [RESTAURANTS] if row.get("restaurant_category") or not bar else []
    if bar:
        words.append(BARS)
        if extra := s.bar_genres.get(clean_str(bar.get("category_name_english")) or ""):
            words.append(extra)
    if row.get("upscale"):
        words.append(FINE_DINING)
    if row.get("kosher"):
        words.append(KOSHER)
    return words


def _tags(row: dict[str, Any], lookups: Lookups) -> list[str]:
    """Hebrew card tags: the cuisine and bar kind, and the flags the site shows."""
    tags = [
        n
        for k in ("restaurant_category", "bar_category")
        if (n := clean_str(_category(row.get(k), lookups).get("category_name_hebrew")))
    ]
    flags = {"vegan": "טבעוני", "breakfast": "ארוחת בוקר", "street_food": "אוכל רחוב", "kosher": "כשר"}
    return list(dict.fromkeys([*tags, *(word for k, word in flags.items() if row.get(k))]))


def _restaurant_extra(row: dict[str, Any], lookups: Lookups, s: SecretTelAvivPlacesSettings) -> dict[str, Any]:
    index = lookups.index.get(row.get("id") or "") or {}
    deal = clean_str(index.get("deal_offer_he")) if index.get("has_deal") else None
    return {
        PLACE_LISTING: True,
        **({"deal": deal} if deal else {}),
        **({"price_level": level} if (level := price_level(index)) else {}),
        **({"tags": tags} if (tags := _tags(row, lookups)) else {}),
        **({"website": w} if (w := _website(row.get("book_a_table_link"), s)) else {}),
        "title_en": clean_str(row.get("restaurant_name")),
    }


def parse_restaurant(
    row: dict[str, Any], lookups: Lookups, s: SecretTelAvivPlacesSettings, timezone: str, today: date
) -> list[ScrapedEvent]:
    """One all-day listing per branch per day over ``place_days``; [] without a slug, a name or a branch."""
    slug, name = clean_str(row.get("slug")), _pick(row, "restaurant_name_hebrew", "restaurant_name")
    branches = lookups.locations.get(row.get("id") or "") or []
    if not slug or not name or not branches:
        return []
    bar_kind = clean_str(_category(row.get("bar_category"), lookups).get("category_name_english"))
    if bar_kind in s.event_night_kinds and not row.get("restaurant_category"):
        return []  # a club is not open every day: "open today" every night was false (29.11.2026)
    genres = restaurant_genres(row, lookups, s)
    url = s.site_url + s.restaurant_path.format(slug=slug)
    extra = _restaurant_extra(row, lookups, s)
    return [
        ScrapedEvent(
            source=SecretTelAvivPlacesScraper.name,
            source_event_id=f"r-{loc['id']}-{start.date().isoformat()}",
            # One page per branch: a card is one page (placecards.first_opening), so a chain's branches each
            # get their own card and pin.
            url=url if n == 0 else f"{url}#{loc['id']}",
            title=name,
            description=_pick(row, "description_hebrew", "description"),
            start_at=start,
            venue_name=name,
            **_where(loc, lookups),
            images=_images(row),
            source_genres=genres,
            event_types=[RESTAURANTS if RESTAURANTS in genres else BARS],
            extra=extra | _hood(loc, lookups),
        )
        for n, loc in enumerate(branches)
        for start in _all_day(today, s.place_days, timezone)
        if not (row.get("kosher") and start.weekday() == s.shabbat_weekday)
    ]


def happy_hour_days(hh: dict[str, Any], today: date, days: int, timezone: str) -> list[tuple[datetime, datetime]]:
    """(start, end) of each day the happy hour runs, ``days`` days from ``today``. The site's weekdays are
    0 = Sunday ... 6 = Saturday; an end at or before the start is after midnight."""
    opens, closes = _clock(hh.get("start_time")), _clock(hh.get("end_time"))
    if opens is None or closes is None:
        return []
    weekdays = {int(d) for d in hh.get("days_of_week") or [] if isinstance(d, int | float)}
    tz = zone(timezone)
    out = []
    for day in (today + timedelta(days=n) for n in range(days)):
        if (day.weekday() + 1) % 7 in weekdays:  # date.weekday(): 0 = Monday
            end_day = day + timedelta(days=1) if closes <= opens else day
            out.append((datetime.combine(day, opens, tz), datetime.combine(end_day, closes, tz)))
    return out


def parse_happy_hour(
    hh: dict[str, Any],
    restaurant: dict[str, Any],
    lookups: Lookups,
    s: SecretTelAvivPlacesSettings,
    timezone: str,
    today: date,
) -> list[ScrapedEvent]:
    """One listing per day the happy hour runs, at the restaurant's first branch; past ones dropped."""
    slug, name = clean_str(restaurant.get("slug")), _pick(restaurant, "restaurant_name_hebrew", "restaurant_name")
    branches = lookups.locations.get(restaurant.get("id") or "") or []
    if not slug or not name or not branches:
        return []
    deal = _pick(hh, "description_he", "description_en")
    kosher = [KOSHER] if restaurant.get("kosher") else []
    loc = branches[0]
    now = datetime.now(zone(timezone))
    extra = _restaurant_extra(restaurant, lookups, s) | _hood(loc, lookups) | ({"deal": deal} if deal else {})
    return [
        ScrapedEvent(
            source=SecretTelAvivPlacesScraper.name,
            source_event_id=f"hh-{hh['id']}-{start.date().isoformat()}",
            # Not the restaurant's own page: its all-day card and its happy hour are two cards.
            url=s.site_url + s.restaurant_path.format(slug=slug) + "#happy-hour",
            title=f"האפי האוור ב{name}",
            description=deal,
            start_at=start,
            end_at=end,
            venue_name=name,
            **_where(loc, lookups),
            images=_images(restaurant),
            source_genres=[HAPPY_HOUR, *kosher],
            event_types=[HAPPY_HOUR],
            extra=extra,
        )
        for start, end in happy_hour_days(hh, today, s.happy_hour_days, timezone)
        if end > now  # today's happy hour already over is past (retention)
    ]


def parse_place(
    row: dict[str, Any], lookups: Lookups, s: SecretTelAvivPlacesSettings, timezone: str, today: date
) -> list[ScrapedEvent]:
    """One all-day listing per day over ``place_days``; [] for a category that is not an outing."""
    category = _category(row.get("place_category"), lookups)
    genre = s.place_categories.get(clean_str(category.get("category_name_english")) or "")
    slug, name = clean_str(row.get("slug")), _pick(row, "place_name_hebrew", "place_name")
    branches = lookups.locations.get(row.get("id") or "") or []
    if not genre or not slug or not name or not branches:
        return []
    loc = branches[0]
    label = clean_str(category.get("category_name_hebrew"))
    return [
        ScrapedEvent(
            source=SecretTelAvivPlacesScraper.name,
            source_event_id=f"p-{row['id']}-{start.date().isoformat()}",
            url=s.site_url + s.place_path.format(slug=slug),
            title=name,
            description=_pick(row, "description_hebrew", "description"),
            start_at=start,
            venue_name=name,
            **_where(loc, lookups),
            images=_images(row),
            source_genres=[genre],
            event_types=[genre],
            extra={
                PLACE_LISTING: True,
                **({"tags": [label]} if label else {}),
                **({"website": w} if (w := _website(row.get("website_link"), s)) else {}),
                "title_en": clean_str(row.get("place_name")),
            }
            | _hood(loc, lookups),
        )
        for start in _all_day(today, s.place_days, timezone)
    ]
