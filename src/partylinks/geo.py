"""Coordinates for events whose source gives only an address, so they can go on the map.

Order per event, first hit wins:
1. a manual pin from ``geocoding.venues`` (venue / address keyword);
2. another stored event at the same venue name or the same street + number;
3. an OpenStreetMap Nominatim answer for the address (cached in ``geo_cache``, hits and misses).

Nominatim answers are only trusted at street / building precision, inside the event's city and,
when the address names a known area of the city, near that area. A city or region centroid
would put a vague "somewhere in the center" party on a fake spot, so those stay off the map.
Events abroad (not on the map) take their city's point instead, for the weather forecast.
"""

from __future__ import annotations

import functools
import logging
import re
import threading
import time
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import cache
from types import SimpleNamespace
from typing import Any

import httpx
from sqlalchemy import delete, select, text

from partylinks.config import CitySettings, GeocodingSettings
from partylinks.db import Database, EventRow, GeoCacheRow, bulk_update_by_id, upcoming_filter, utcnow, with_db_retry
from partylinks.enrichment import UNKNOWN_COUNTRY, AreaMatcher, meters
from partylinks.places import city_point, israeli_places

log = logging.getLogger(__name__)

# Nominatim ``addresstype`` values precise enough for a pin ("place" = a house number).
# geocoding.wrong_city_m / sure_city_population: abroad city centres (see GeocodingSettings).
# ponytail: a population rule; the venue's own address would be exact if a source ever gives it.
GEONAMES_KIND = "geonames"  # GeoCacheRow.kind of a centre taken from GeoNames, not Nominatim
PRECISE = {
    "place", "house", "building", "road", "amenity", "leisure", "tourism", "shop", "office", "club",
    "historic", "craft", "man_made", "industrial", "commercial",
    # A street is "road" or its highway class: "ז'בוטינסקי 15, הרצליה" comes back as "secondary".
    "primary", "secondary", "tertiary", "residential", "unclassified", "living_street", "pedestrian",
}  # fmt: skip
_FLOOR = re.compile(r"קומה\s*-?\s*\d*\s*-?|\bfloor\s*-?\d*|\bfl\.?\s*-?\d+", re.IGNORECASE)
_NOT_TEXT = re.compile(r"[^\w\s,.'\"׳״\-/&]", re.UNICODE)  # emojis, symbols
_STREET_WORDS = re.compile(
    r"^\s*(?:דרך|שדרות|שד'|שד׳|רחוב|רח'|רח׳)\s+|\s+(?:st|st\.|street|rd|rd\.|road|blvd|blvd\.|boulevard|ave|ave\.)\b",
    re.IGNORECASE,
)
_STREET_NUMBER = re.compile(r"^((?:[^\W\d_][\w'׳\-]*\s+){1,4}\d{1,4})(?!\d)")  # "Ben Yehuda 102"
_DASHES = re.compile(r"[\s\-–־_]+")

# One request at a time across every source thread (Nominatim usage policy).
_rate_lock = threading.Lock()
_last_request = 0.0


RELATED_LETTERS = 6  # two venue keys sharing this many letters in a row name one place


def distinct_venues(keys: set[str]) -> int:
    """Unrelated venues among the names at one point. One complex has many names - its halls and the
    sellers' spellings ("תיאטרון ירושלים" / "תאטרון ירושלים אולם שרובר", "משכן לאמנויות הבמה אולם 1") -
    and must not look like a placeholder (thousands of real points were cleared every pass, Oct 2026).
    Names that share RELATED_LETTERS in a row, or one inside the other, are one venue."""
    names = sorted(k for k in keys if k)
    grams = [{k[i : i + RELATED_LETTERS] for i in range(len(k) - RELATED_LETTERS + 1)} for k in names]
    parent = list(range(len(names)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(names)):
        for j in range(i):
            if root(i) != root(j) and (names[i] in names[j] or names[j] in names[i] or grams[i] & grams[j]):
                parent[root(i)] = root(j)
    return len({root(i) for i in range(len(names))}) + ("" in keys)


_LEADING_PAREN = re.compile(r"^\s*\([^)]*\)\s*")  # OGO: "(Nagler House) Ben-Zvi Yitzchak St 14, Haifa"


def clean(text: str | None) -> str:
    text = _FLOOR.sub(" ", _LEADING_PAREN.sub("", text or ""))
    text = _NOT_TEXT.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip(" ,-")


def street_key(address: str | None) -> str | None:
    """'דרך קיבוץ גלויות 52, תל אביב-יפו' -> 'קיבוץ גלויות 52': street words + house number,
    cut right after the number so 'אבן גבירול 30 תל אביב' and 'אבן גבירול 30, ...' agree."""
    for part in clean(address).split(","):
        part = _STREET_WORDS.sub(" ", f" {part.strip()} ").strip()
        if m := _STREET_NUMBER.match(part):
            return re.sub(r"\s+", " ", m.group(1)).strip().lower()
    return None


_GENERIC_VENUE_WORDS = re.compile(
    r"מועדון|club|bar|lounge|tlv|tel[\s\-]*aviv(?:[\s\-]*yafo)?|תל[\s\-]*אביב(?:[\s\-]*יפו)?|\bthe\b",
    re.IGNORECASE,
)


def _rounded(point: tuple[float, float]) -> tuple[float, float]:
    return round(point[0] or 0, 5), round(point[1] or 0, 5)


def _point(row: Place) -> tuple[float, float]:
    return _rounded((row.latitude, row.longitude))


def venue_key(name: str | None) -> str | None:
    """'מועדון הבארבי' -> 'בארבי', 'JIMMYWHO? Bar & Lounge' -> 'jimmywho': comparable venue names."""
    key = _GENERIC_VENUE_WORDS.sub(" ", (name or "").lower())
    key = re.sub(r"[\W_]+", "", key)
    key = key[1:] if key.startswith("ה") and len(key) > 4 else key  # Hebrew definite article
    return key if len(key) >= 3 else None


def street_variants(address: str | None) -> list[str]:
    """street_key plus shorter forms keeping only the 2 / 1 words before the number, for addresses
    that start with a venue name. Longest first."""
    key = street_key(address)
    if not key:
        return []
    *words, number = key.split()
    return list(dict.fromkeys(" ".join([*words[-n:], number]) for n in (len(words), 2, 1) if n <= len(words)))


def _city_key(text: str | None) -> str:
    return _DASHES.sub("", (text or "").lower())


def candidates(row: Place) -> list[str]:
    """Queries to try, most specific first."""
    address, venue, city = clean(row.address), clean(row.venue_name), clean(row.city)
    out: list[str] = []
    if address and _city_key(address) not in {"israel", "ישראל"}:  # "(...) Israel" was answered with a village
        out.append(f"{address}, {city}" if city and _city_key(city) not in _city_key(address) else address)
        # "Rothschild St 64, Rishon LeZion": the English city is in it already, and a Hebrew one appended
        # ("..., ראשון לציון") makes Nominatim miss.
        if "," in address:
            out.append(address)
        parts = [p.strip() for p in address.split(",")]
        # "CALLAS TLV, Menakhem Begin Rd 37, Tel Aviv" -> drop the leading venue name.
        if len(parts) > 1 and not re.search(r"\d", parts[0]) and any(re.search(r"\d", p) for p in parts[1:]):
            out.append(", ".join(parts[1:]))
        town = city or ("תל אביב" if row.in_target_city else "")
        # "Abarbanel Street 13, ..." -> "abarbanel 13, Tel Aviv"; "מועדון הדאנג'ן הארבעה 10" -> "הארבעה 10, ..."
        for key in street_variants(address):
            out.append(f"{key}, {town}".rstrip(", "))
    if venue:
        # Tel Aviv only when the event is known to be there: with the city unknown, "היכל התרבות מנשה בגן
        # שמואל, תל אביב" was answered with Tel Aviv's culture hall (~210 smarticket events a pass, Oct 2026).
        town = city or ("תל אביב" if row.in_target_city else "")
        out += [f"{v}, {town}".rstrip(", ") for v in venue_variants(venue)]
        if not street_key(address):  # munievents: the street sits in the venue ("ויצו רחוב ראש פינה 12"), no address
            out += [f"{k}, {town}".rstrip(", ") for k in street_variants(venue)]
        # "מועדון גגרין" -> "גגרין, תל אביב" (OSM names the place without "club" / "מועדון").
        if (bare := re.sub(r"\s+", " ", _GENERIC_VENUE_WORDS.sub(" ", venue)).strip(" -,")) and len(bare) >= 3:
            out.append(f"{bare}, {town}".rstrip(", "))
        # A name that is only the town ("רעננה, רעננה" -> a park there) or only generic words ("היכל התרבות"
        # -> Tel Aviv's) puts every hall of the city on one wrong point; drop_bad_points then clears it and
        # the next pass puts it back, every run (thousands of rewrites, Oct 2026).
        out = [q for q in out if not _vague(q.rsplit(", ", 1)[0], city, town)]
    return list(dict.fromkeys(q for q in out if len(q) >= 4))


# A name made only of one of these would match any hall / theatre / bar in town.
_GENERIC_NAMES = {
    "אולם", "תיאטרון", "מוזיאון", "מרכז", "מועדון", "בר", "היכל", "סטודיו", "אודיטוריום", "קלאב", "גלריה",
    "פאב", "חדר", "במה", "club", "bar", "hall", "center", "centre", "studio", "theater", "theatre", "the",
}  # fmt: skip


# Words that name a kind of place, not a place: a query made only of these (and the town) is not a venue.
_GENERIC_WORDS = {w.lower() for w in _GENERIC_NAMES} | {
    "התרבות", "תרבות", "המוסיקה", "המוזיקה", "מוסיקה", "מוזיקה", "לאמנויות", "ואומנויות", "אמנויות", "האמנויות",
    "לתרבות", "הקהילתי", "קהילתי", "העירוני", "עירוני", "הבמה", "הספורט", "ספורט", "האירועים", "אירועים",
    "המופעים", "מופעים", "ההופעות", "בית", "העם", "מתנ\"ס", "מתנס", "culture", "music", "arts", "art", "cultural", "events",
    # Names every town has ("בית יד לבנים", "הספרייה העירונית", "סינמטק") or no place at all ("ישראל").
    "יד", "לבנים", "ספרייה", "הספרייה", "ספריה", "הספריה", "העירונית", "עירונית", "העירייה", "עירייה", "בניין",
    "העיר", "סינמטק", "אמפי", "ישראל", "israel", "library", "municipality", "cinematheque", "amphitheater",
}  # fmt: skip


# The generic words as they appear inside venue keys (spaces gone, a leading "ה" sometimes dropped).
_GENERIC_PIECES = sorted(
    {v for w in _GENERIC_WORDS for v in (w, w.removeprefix("ה")) if len(v) >= 2}, key=len, reverse=True
)


def _vague(name: str, city: str | None, town: str) -> bool:
    words = [w.strip("-,.()'\"") for w in name.lower().split()]
    places = {_city_key(c) for c in (city, town) if c}
    # Only the town; or only kind-of-place words with the city unknown ("היכל התרבות" + the Tel Aviv default
    # lands every city's hall on Tel Aviv's). "היכל התרבות, רעננה" and "היכל התרבות רעננה" name one hall.
    return _city_key(name) in places or (not city and all(w in _GENERIC_WORDS for w in words if w))


_TRAILING_CITY = re.compile(
    r"[\s,\-]*(?:תל[\s\-]*אביב(?:[\s\-]*יפו)?|ת\"א(?:[\s\-]*יפו)?|ת״א|tel[\s\-]*aviv(?:[\s\-]*yafo)?)$", re.IGNORECASE
)


def venue_variants(venue: str) -> list[str]:
    """'מוזיאון תל אביב, אולם אסיא' -> ['מוזיאון תל אביב, אולם אסיא', 'מוזיאון תל אביב', 'מוזיאון תל', ...]:
    OSM names places shorter than ticket sites do ("הוואנה מיוזיק קלאב" is "האוונה קלאב").
    Every hit is still checked for precision and city before it is used."""
    first = re.split(r"\s*[,|–]\s*|\s+-\s+", venue)[0].strip()
    no_city = _TRAILING_CITY.sub("", first).strip()  # "גריי תל אביב" -> "גריי"
    words = no_city.split()
    shorter = [" ".join(words[:n]) for n in range(len(words) - 1, 0, -1)]
    shorter = [v for v in shorter if v.split()[-1].lower() not in {"תל", "tel"}]  # never cut inside "תל אביב"
    keep = [
        v for v in [venue, first, no_city, *shorter]
        if v.lower() not in _GENERIC_NAMES and (len(v.split()) > 1 or len(v) >= 5)
    ]  # fmt: skip
    return list(dict.fromkeys(keep))


Point = tuple[float, float]


# What placing an event reads: plain rows, not ORM objects held in a write session.
_PLACE_COLUMNS = (
    EventRow.id, EventRow.venue_name, EventRow.address, EventRow.city, EventRow.in_target_city,
    EventRow.latitude, EventRow.longitude,
)  # fmt: skip
# An EventRow or a plain row of _PLACE_COLUMNS: same attribute names; the type checkers model a
# SQLAlchemy Row as a bare tuple, so this stays untyped.
Place = Any
# Known places by key, per city ("" = no city given): "הקאמרי" in Tel Aviv and in Be'er Sheva differ.
Known = dict[str, dict[str, Point]]
# Partial name matches need this many letters ("קאמרי" in "תיאטרוןהקאמרי"); always within one city.
MIN_PARTIAL = 5
# Misses cached before Tel Aviv's street keywords stopped judging answers in other towns (Geocoder._other_town):
# those queries are asked again now, not after retry_failed_days.
KEYWORD_RULE_FIXED = datetime(2026, 11, 29, 20, 0, tzinfo=UTC)


def _in_city(by_city: dict[str, Point] | None, city: str | None) -> Point | None:
    """The place in the event's city; with no city, only a place known in one city."""
    if not by_city:
        return None
    if city:
        return by_city.get(city) or by_city.get("")
    return next(iter(by_city.values())) if len(by_city) == 1 else None


def _venue_match(known: Known, name: str | None, city: str | None = None) -> Point | None:
    """Same venue under another spelling, in the same city: equal keys, or one contains the other."""
    key = venue_key(name)
    if not key:
        return None
    if _generic_key(key):  # "היכל התרבות" in Airport City took Tel Aviv's: only the one known in this city
        return (known.get(key) or {}).get(city) if city else None
    if point := _in_city(known.get(key), city):
        return point
    return next(
        (p for k, cities in known.items()
         if min(len(k), len(key)) >= MIN_PARTIAL and (k in key or key in k) and not _generic_key(min(k, key, key=len))
         and (p := _in_city(cities, city))),
        None,
    )  # fmt: skip


@cache  # pure, called per venue on every pass
def _generic_key(key: str) -> bool:
    """A key made only of kind-of-place words ("יכלהתרבות" = "היכל התרבות"): inside a longer name it
    says nothing about which hall - "היכל התרבות מנשה בגן שמואל" took Tel Aviv's culture hall point."""
    ok = [True] + [False] * len(key)
    for end in range(1, len(key) + 1):
        ok[end] = any(ok[end - len(w)] and key.endswith(w, 0, end) for w in _GENERIC_PIECES if len(w) <= end)
    return ok[-1]


@dataclass
class GeoStats:
    missing: int = 0  # upcoming events without coordinates before this pass
    located: int = 0  # ... placed by this pass
    lookups: int = 0  # Nominatim requests made
    not_found: int = 0  # still unplaced: every query was tried and missed (retried after retry_failed_days)
    no_place: int = 0  # still unplaced: no venue name or address to look up
    unplaced_venues: list[str] = field(default_factory=list)  # most frequent, worth a manual pin

    def as_dict(self) -> dict[str, int]:
        return {"missing": self.missing, "located": self.located, "lookups": self.lookups,
                "not_found": self.not_found, "no_place": self.no_place}  # fmt: skip

    def summary(self) -> str:
        if not self.missing:
            return "every upcoming event has coordinates"
        text = (f"{self.missing} upcoming events without coordinates: {self.located} placed now, "
                f"{self.lookups} new lookups; still unplaced: {self.not_found} not found earlier (cached), "
                f"{self.no_place} without venue/address")  # fmt: skip
        if self.unplaced_venues:
            text += "; pin in geocoding.venues: " + ", ".join(f'"{v}"' for v in self.unplaced_venues)
        return text


class Geocoder:
    def __init__(
        self,
        settings: GeocodingSettings,
        areas: AreaMatcher,
        target_city_aliases: list[str],
        db: Database,
        cities: list[CitySettings] | None = None,
    ) -> None:
        self.settings = settings
        self._cities = {c.he: c for c in cities or [] if c.center}
        if cities is not None:  # small towns too, for the radius check of an event's own city field
            for town in israeli_places(0):
                if town.center and town.he not in self._cities:
                    radius = max(town.radius_m, settings.small_town_radius_m)
                    self._cities[town.he] = town.model_copy(update={"radius_m": radius})
        self.areas = areas
        self.db = db
        self._city_keys = {_city_key(a) for a in target_city_aliases if a.strip()}
        self._target = next((c for c in self._cities.values() if _city_key(c.he) in self._city_keys), None)
        # Every other known town, by its Hebrew / English names (see _other_town).
        self._other_towns = {
            _city_key(name): c
            for c in self._cities.values()
            for name in (c.he, getattr(c, "en", None), *getattr(c, "aliases", []))
            if name and name.strip() and _city_key(name) not in self._city_keys
        }
        self._pins = {k.lower(): v for k, v in settings.venues.items()}
        self._city_pins = {town: {k.lower(): v for k, v in pins.items()} for town, pins in settings.city_venues.items()}
        # One look-up per venue / address / town: a bad-points pass tested ~660 pin names against every placed row
        # (~250k), ~6.5 s of CPU a pass, while rows share venues heavily (1.12.2026). The pins never change here.
        self._pin_lookup = functools.lru_cache(maxsize=100_000)(self._pin_text_match)
        # A building of many venues (Rothschild 24: Jimmy Who, GOAT, John Doe; Holon's Mediatheque and its halls) has
        # one real point under many unrelated names. A pinned point is checked by hand: never a placeholder (511
        # events off the map, Nov 2026).
        self._pin_points = {
            _rounded((float(v[0]), float(v[1])))
            for v in [*settings.venues.values(), *(p for pins in settings.city_venues.values() for p in pins.values())]
        }

    # ------------------------------------------------------------------ public
    def _from_duplicates(self) -> int:
        """An upcoming listing with no point takes its duplicate's (one group: the same event at the same place),
        the group's primary first. 665 such events on 2026-11-12 (the bot's 📍, the map and the weather lacked them).
        Read first, then written by id: one UPDATE over the whole table, under the writer lock, waited on the
        rows the running sources were saving and hit the statement / lock cut-offs (leaan 28.11.2026); most
        passes find none and write nothing."""
        with self.db.long_read() as session:
            rows = session.execute(text("""
                SELECT e.id, g.latitude, g.longitude FROM events e
                JOIN (SELECT DISTINCT ON (group_id) group_id, latitude, longitude FROM events
                      WHERE latitude IS NOT NULL AND group_id IS NOT NULL ORDER BY group_id, is_primary DESC) g
                  ON e.group_id = g.group_id
                WHERE e.latitude IS NULL AND e.start_at > now()
            """)).all()  # fmt: skip
        updates = [{"id": r.id, "latitude": r.latitude, "longitude": r.longitude} for r in rows]
        if updates:
            # ponytail: a row placed or purged meanwhile gets the duplicate's point / is skipped (by id).
            with self.db.session() as session:
                bulk_update_by_id(session, EventRow, updates)
        return len(updates)

    def locate_missing(self, network: bool = True, stop: threading.Event | None = None) -> GeoStats:
        """Fill coordinates of upcoming events that have none. Safe to call any time."""
        stats = GeoStats()
        if not self.settings.enabled:
            return stats
        self.drop_bad_points()
        stats.located += self._from_duplicates()
        if network:
            stats.lookups = self._lookup_new(stop)
        stats.located += self._locate_abroad(network, stop)
        # Matched outside the write lock (after a full scrape ~18k rows, minutes); written in one short session.
        with self.db.long_read() as session:
            known_rows = self._placed_rows(session)
            cache = {c.query: c for c in session.scalars(select(GeoCacheRow).where(GeoCacheRow.found.is_(True)))}
            missing = session.execute(
                select(*_PLACE_COLUMNS).where(
                    upcoming_filter(), EventRow.latitude.is_(None), EventRow.country.is_(None)
                )
            ).all()
            placed = session.execute(
                select(EventRow.venue_name, EventRow.address, EventRow.latitude, EventRow.longitude)
                .where(EventRow.latitude.is_not(None), EventRow.country.is_(None))
            ).all()  # fmt: skip
        known_venue, known_street = self._known(known_rows)
        del known_rows
        stats.missing = len(missing)
        # Only points drop_bad_points would keep: a point it clears was placed again by the next pass, every
        # pass (the same 188 events dropped as "region" and placed back, many times an hour, Oct 2026).
        found = {}
        for row in missing:
            found[row.id] = next(
                (p for p in (
                    self._pin(row),
                    _venue_match(known_venue, row.venue_name, row.city),
                    _in_city(known_street.get(street_key(row.address) or ""), row.city),
                    self._from_cache(row, cache),
                ) if p and self._bad(row, p) is None),
                None,
            )  # fmt: skip
        venues: defaultdict[Point, set[str]] = defaultdict(set)
        for r in placed:
            venues[_point(r)].add(venue_key(r.venue_name) or street_key(r.address) or "")
        for row in missing:
            if p := found[row.id]:
                venues[_rounded(p)].add(venue_key(row.venue_name) or street_key(row.address) or "")
        shared = {
            p for p, keys in venues.items() if distinct_venues(keys) >= self.settings.placeholder_venues
        } - self._pin_points
        unplaced: Counter[str] = Counter()
        updates = []
        for row in missing:
            point = found[row.id]
            if point and _rounded(point) not in shared:
                area = self.areas.match(row.venue_name, row.address, *point, row.in_target_city, row.city)
                updates.append({"id": row.id, "latitude": point[0], "longitude": point[1], "area": area})
            elif candidates(row):
                stats.not_found += 1
                unplaced[row.venue_name or row.address or ""] += 1
            else:
                stats.no_place += 1
        if updates:
            # ponytail: an event a scrape re-saved meanwhile gets this point back; the next pass re-checks it.
            with self.db.session() as session:
                bulk_update_by_id(session, EventRow, updates)
        stats.located += len(updates)
        stats.unplaced_venues = [v for v, _ in unplaced.most_common(5) if v]
        log.debug("geocoding: %s", stats.summary())
        return stats

    def drop_bad_points(self) -> int:
        """Source coordinates are not always real: Go-Out sends the centre of Israel (in the Negev)
        or one fixed Tel Aviv point when it has no location. Clear points far outside the event's
        city and points shared by several different venues; the pass then places those events
        from their venue or address like any other. ponytail: runs after every scrape, so a source
        that re-sends a bad point shows it on the map until that source's geocode step."""
        # A whole-table read (every Israeli point, ~250k rows): the 2-minute statement cut-off cancelled it
        # beside 8 running sources (jerusalemmuni 29.11.2026), so it reads in a long read session.
        with self.db.long_read() as session:  # read and judge outside the write lock
            # Abroad points are city centres shared by every venue there (_locate_abroad): not placeholders.
            rows = session.execute(
                select(*_PLACE_COLUMNS, EventRow.source).where(
                    EventRow.latitude.is_not(None), EventRow.country.is_(None)
                )
            ).all()
        venues: defaultdict[tuple[float, float], set[str]] = defaultdict(set)
        for r in rows:
            venues[_point(r)].add(venue_key(r.venue_name) or street_key(r.address) or "")
        bad = []
        distinct: dict[tuple[float, float], int] = {}
        why: Counter[str] = Counter()  # "source: reason", for the log
        shared: Counter[tuple[float, float]] = Counter()
        for r in rows:
            reason = self._bad(r, (r.latitude, r.longitude))
            placeholder = _point(r) not in self._pin_points and (
                distinct.setdefault(_point(r), distinct_venues(venues[_point(r)])) >= self.settings.placeholder_venues
            )
            if reason or placeholder:
                bad.append({"id": r.id, "latitude": None, "longitude": None})
                why[f"{r.source}: {reason or 'shared'}"] += 1
                if placeholder:
                    shared[_point(r)] += 1
        if bad:
            with self.db.session() as session:
                bulk_update_by_id(session, EventRow, bad)
        dropped = len(bad)
        if dropped:
            log.debug("geocoding: dropped %d source coordinates that are placeholders or outside the city", dropped)
            # Which source sends them and why, and the busiest shared points with a few of their venues.
            log.debug("geocoding: dropped by source: %s", ", ".join(f"{k} {n}" for k, n in why.most_common(12)))
            for point, n in shared.most_common(5):
                log.debug("geocoding: shared point %s x%d: %s", point, n, " | ".join(sorted(venues[point])[:6]))
        return dropped

    def _bad(self, row: Place, point: Point) -> str | None:
        """Why ``point`` is wrong for this event in Israel, or None. One rule for drop_bad_points (clears)
        and locate_missing (places): when they disagreed, every pass cleared what the last one placed."""
        # A manual pin wins over the sellers' points and the city field: Airport City's hall sat on three wrong
        # points, one of them Modi'in's centre from "חבל מודיעין" (Nov 2026). The region check still holds.
        match = self._pin_match(row)
        pin = match[1] if match else None
        if pin and meters(pin, point) > self.settings.max_area_distance_m:
            return "off its pin"
        # An event in Israel (no country) placed abroad: beatradar's "North" sat in Portugal (Oct 2026).
        if (not pin and not self._in_its_city(row, point)) or not self.areas.in_israel(*point):
            return "outside its city"
        if match and match[0] in (row.venue_name or "").lower():
            # The venue itself is a hand-pinned place: its name decides over a seller's city fallback (the Khan
            # theatre's shows at ZOA House, Tel Aviv, came as Jerusalem, Nov 2026). The text still has to agree:
            # "קיבוץ הגושרים" pinned in Tel Aviv by mistake is refused.
            # Within the city field's own town the text's place words are a street or the venue's name, not the
            # place: "בית החזון איש" (Bnei Brak) read as the Galilee's Hazon, Kfar Saba's hall at "ירושלים 33" as
            # Jerusalem - 424 correctly pinned events refused as "region" (Nov 2026). Only away from it the seller's
            # city is dropped for the text. A pin whose key names the city field's town was set for that town:
            # "בית התרבות בנימינה-גבעת עדה" (Omer 4, read as the Negev's Omer) is in Givat Ada, 4.7 km from the
            # merged council's centre.
            if self._at_its_town(row, point) or (row.city and row.city.lower() in match[0]):
                return None
            row = SimpleNamespace(venue_name=row.venue_name, address=row.address, city=None,
                                  in_target_city=row.in_target_city)  # fmt: skip
        # Outside the target city the place in the text wins: "קיבוץ הגושרים" is in the Galilee.
        return "region" if self._contradicts(row, point) else None

    def _contradicts(self, row: Place, point: Point | None = None) -> bool:
        """The text names a region the point is outside of ("...בגן שמואל" placed in Tel Aviv). Outside the
        target city the place in the text wins; rows known to be in it are judged by the city check alone."""
        lat, lon = point or (row.latitude, row.longitude)
        return row.in_target_city is not True and self._text_contradicts(row, (lat, lon))

    def _text_contradicts(self, row: Place, point: Point) -> bool:
        """areas.contradicts, except at the town the city field names: there a place word in the address is
        a street's name. "שוהם 73, חריש" (Shoham Street, Harish) was refused as "not in Shoham", Nov 2026."""
        return not self._at_its_town(row, point) and self.areas.contradicts(
            row.city, row.venue_name, row.address, *point
        )

    def _at_its_town(self, row: Place, point: Point) -> bool:
        """Within the radius of the town the city field names (an unknown or empty city: False)."""
        town = self._cities.get(row.city or "")
        return town is not None and bool(town.center) and meters(town.center, point) <= town.radius_m  # type: ignore[arg-type]

    def _in_its_city(self, row: Place, point: Point) -> bool:
        """Within the radius of the event's city, when that city is a known one. A row with no city but known
        to be in the target city is held to it: secrettelaviv's "Hakaron" (Jaffa) kept Nominatim's bare-name
        answer, "הקרון" in Mateh Binyamin, from before it was marked Tel Aviv (Nov 2026)."""
        city = self._cities.get(row.city or "") or (self._target if row.in_target_city else None)
        return city is None or meters(city.center, point) <= city.radius_m  # type: ignore[arg-type]

    # ------------------------------------------------------------------ sources of coordinates
    def _pin(self, row: Place) -> tuple[float, float] | None:
        """A hand-checked point: one of the event's town first (``city_venues``, names other towns share),
        then one that holds anywhere (``venues``)."""
        match = self._pin_match(row)
        return match[1] if match else None

    def _pin_match(self, row: Place) -> tuple[str, Point] | None:
        """The pin's key and point (see _pin)."""
        return self._pin_lookup(row.venue_name or "", row.address or "", row.city or "")

    def _pin_text_match(self, venue: str, address: str, city: str) -> tuple[str, Point] | None:
        text = f"{venue} | {address}".lower()
        local = self._city_pins.get(city, {})
        return next(((k, tuple(v)) for pins in (local, self._pins) for k, v in pins.items() if k in text), None)  # type: ignore[misc]

    @staticmethod
    def _placed_rows(session: Any) -> Sequence[Any]:
        """Every event with a point (~300k rows): read in the session, judged by ``_known`` after it closes."""
        return session.execute(select(*_PLACE_COLUMNS).where(EventRow.latitude.is_not(None))).all()

    def _known(self, rows: Iterable[Any]) -> tuple[Known, Known]:
        """Placed venues and streets per city; a point outside its own city teaches nothing. Computed outside
        any session: ~5 s over 300k rows, minutes with 8 sources on one core, and a session open that long
        was killed by the idle-in-transaction cut-off (_lookup_new, ganeyyehoshua 29.11.2026)."""
        venues: Known = {}
        streets: Known = {}
        for row in rows:
            name, address, city, lat, lon = row.venue_name, row.address, row.city, row.latitude, row.longitude
            # A point its own text contradicts teaches nothing either: a wrong Tel Aviv point on rows not
            # marked outside Tel Aviv taught "היכל התרבות מנשה בגן שמואל = Tel Aviv's hall" (Oct 2026).
            if self._in_its_city(row, (lat, lon)) and not self._contradicts(row):
                if key := venue_key(name):
                    venues.setdefault(key, {})[city or ""] = (lat, lon)
                if key := street_key(address):
                    streets.setdefault(key, {})[city or ""] = (lat, lon)
        return venues, streets

    def _from_cache(self, row: Place, cache: dict[str, GeoCacheRow]) -> tuple[float, float] | None:
        for query in candidates(row):
            hit = cache.get(query)
            if hit and self._trusted(row, hit):
                return hit.latitude, hit.longitude  # type: ignore[return-value]
        return None

    def _trusted(self, row: Place, hit: GeoCacheRow) -> bool:
        if hit.latitude is None or hit.longitude is None or hit.kind not in PRECISE:
            return False
        if not self._in_its_city(row, (hit.latitude, hit.longitude)):
            return False  # "Gray Club, יהוד" answered with the Gray Club in Modiin
        if row.in_target_city and not any(k in _city_key(hit.city) for k in self._city_keys):
            return False  # e.g. "Kibbutz Galuyot 52" resolved to Bnei Brak
        if row.in_target_city is False and self._text_contradicts(row, (hit.latitude, hit.longitude)):
            return False
        # Area keywords are Tel Aviv streets ("הרצל", "בן יהודה" exist in every town).
        in_tel_aviv = row.in_target_city is not False and not self._other_town(row.city)
        area = self.areas.keyword_area(row.venue_name, row.address) if in_tel_aviv else None
        center = self.areas.center(area) if area else None
        return center is None or meters(center, (hit.latitude, hit.longitude)) <= self.settings.max_area_distance_m

    def _other_town(self, town: str | None) -> bool:
        """A known town other than the target city: Tel Aviv's area keywords (its streets) say nothing there.
        "הרצל 71, רמת גן" and "החשמונאים 13, אילת" were held to Tel Aviv's Herzl / Hashmonaim areas, every
        answer refused and cached as not found, the events off the map for good (29.11.2026)."""
        return bool(town) and _city_key((town or "").strip()) in self._other_towns

    # ------------------------------------------------------------------ network
    def _lookup_new(self, stop: threading.Event | None = None) -> int:
        """Ask Nominatim for events still without a place: per event, candidates in order,
        stopping at the first trusted answer. Misses are cached and retried after a while."""
        retry_before = utcnow() - timedelta(days=self.settings.retry_failed_days)
        # Read only (a write session held the writer lock through the judging), judged after it closes.
        with self.db.long_read() as session:
            placed = self._placed_rows(session)
            cache = {c.query: c for c in session.scalars(select(GeoCacheRow))}
            unplaced = list(
                session.scalars(
                    select(EventRow).where(upcoming_filter(), EventRow.latitude.is_(None), EventRow.country.is_(None))
                )
            )
            session.expunge_all()
        known_venue, known_street = self._known(placed)
        del placed
        pending = [
            row
            for row in unplaced
            # A known point _bad() rejects is no point: asking Nominatim is the only way left (65 of
            # Movieland Afula's shows waited forever behind one, Nov 2026).
            if not any(
                p and self._bad(row, p) is None
                for p in (
                    self._pin(row),
                    _venue_match(known_venue, row.venue_name, row.city),
                    _in_city(known_street.get(street_key(row.address) or ""), row.city),
                )
            )
        ]
        budget = self.settings.max_lookups_per_run
        asked = 0
        with httpx.Client(
            headers={"User-Agent": self.settings.user_agent, "Accept-Language": "he,en"},
            timeout=self.settings.timeout_seconds,
        ) as client:
            for row in pending:
                if stop is not None and stop.is_set():
                    return asked  # shutting down: don't hold the process for minutes of 1 req/s lookups
                for query in candidates(row):
                    hit = cache.get(query)
                    if hit is None or (not hit.found and (
                        hit.looked_up_at < retry_before
                        or (hit.looked_up_at < KEYWORD_RULE_FIXED and self._keyword_refused(query))
                    )):  # fmt: skip
                        if asked >= budget:
                            return asked
                        answer = self._ask(client, query)
                        asked += 1
                        if answer is None:  # Nominatim down or refusing: no point asking more this pass
                            return asked
                        hit = cache[query] = answer
                        with_db_retry("geo cache", lambda hit=hit: self._remember(hit))  # sources save in parallel
                    if hit.found and self._trusted(row, hit):
                        break
        return asked

    def _locate_abroad(self, network: bool, stop: threading.Event | None) -> int:
        """Events abroad: their city's point, enough for the weather (abroad is not on the map).
        One lookup per city, in the same cache, rate limit and budget as the lookups in Israel."""
        unplaced = (
            upcoming_filter(),
            EventRow.latitude.is_(None),
            EventRow.country.is_not(None),
            EventRow.city.is_not(None),
        )

        def key(city: str, country: str) -> str:
            return f"{clean(city)} @{country}"

        def known(city: str, country: str) -> tuple[float, float] | None:
            """GeoNames first for a big city: the largest of that name in the country, no network. Nominatim's
            first hit for a bare name can be a village ("Freiburg", DE: Freiburg on the Elbe, 600 km off).
            A smaller one stays Nominatim's: GeoNames lists only 15,000+ towns, so its "Rosemont" (California,
            22k) is not the Rosemont of the Rosemont Theatre (Illinois, 4k), which Nominatim finds."""
            if country == UNKNOWN_COUNTRY or not clean(city):
                return None
            return city_point(clean(city), country, min_population=self.settings.sure_city_population)

        with self.db.session(write=False) as session:
            cache = {c.query: c for c in session.scalars(select(GeoCacheRow).where(GeoCacheRow.query.like("% @__")))}
        fixed = self._repoint_abroad(cache, key, known)
        with self.db.session(write=False) as session:  # after the repoint: cities it reopened are unplaced again
            places = session.execute(select(EventRow.city, EventRow.country).where(*unplaced).distinct()).all()
        if network:
            retry_before = utcnow() - timedelta(days=self.settings.retry_failed_days)
            todo = list(dict.fromkeys(
                (city, country) for city, country in places
                if city and country and clean(city) and not known(city, country)
                and ((hit := cache.get(key(city, country))) is None or (not hit.found and hit.looked_up_at < retry_before))
            ))[: self.settings.max_lookups_per_run]  # fmt: skip
            if todo:
                with httpx.Client(
                    headers={"User-Agent": self.settings.user_agent, "Accept-Language": "he,en"},
                    timeout=self.settings.timeout_seconds,
                ) as client:
                    for city, country in todo:
                        if stop is not None and stop.is_set():
                            break
                        hit = self._ask(client, clean(city), country)
                        if hit is None:  # Nominatim down or refusing: the next pass asks again
                            break
                        hit.query = key(city, country)
                        cache[hit.query] = hit
                        with_db_retry("geo cache", lambda hit=hit: self._remember(hit))
        with self.db.session(write=False) as session:
            rows = session.execute(select(EventRow.id, EventRow.city, EventRow.country).where(*unplaced)).all()
        updates = []
        for r in rows:
            point = known(r.city or "", r.country or "")
            if point is None and (hit := cache.get(key(r.city or "", r.country or ""))) and hit.found:
                point = (hit.latitude, hit.longitude)
            if point is not None:
                updates.append({"id": r.id, "latitude": point[0], "longitude": point[1]})
        if updates:
            with self.db.session() as session:
                bulk_update_by_id(session, EventRow, updates)
        return len(updates) + fixed

    def _repoint_abroad(self, cache: dict[str, GeoCacheRow], key: Any, known: Any) -> int:
        """Events abroad placed earlier at a wrong city centre (Nominatim's village of the same name): moved
        to the GeoNames city. Only points that are exactly the cached city lookup; a venue's own point
        from the seller (Shotgun, Live Tickets) is never touched."""
        moves: dict[str, tuple[float, float] | None] = {}  # cache key -> the right centre (None: look it up again)
        for query, hit in cache.items():
            city, _, country = query.rpartition(" @")
            if not (hit.found and hit.latitude is not None and hit.longitude is not None):
                continue
            point = known(city, country)
            if point and meters(point, (hit.latitude, hit.longitude)) > self.settings.wrong_city_m:
                moves[query] = point
            elif point is None and hit.kind == GEONAMES_KIND:  # moved here by an older rule the city no longer meets
                moves[query] = None
        if not moves:
            return 0
        with self.db.long_read() as session:  # every placed event abroad: a whole-table read
            rows = session.execute(
                select(EventRow.id, EventRow.city, EventRow.country, EventRow.latitude, EventRow.longitude).where(
                    upcoming_filter(), EventRow.country.is_not(None), EventRow.latitude.is_not(None)
                )
            ).all()
        updates = []
        for r in rows:
            q = key(r.city or "", r.country or "")
            if q in moves and (r.latitude, r.longitude) == (cache[q].latitude, cache[q].longitude):
                point = moves[q]
                updates.append({"id": r.id, "latitude": point and point[0], "longitude": point and point[1]})
        for q, point in moves.items():  # the cache says the same, so later events land right too
            if point is None:
                with_db_retry("geo cache", lambda q=q: self._forget(q))  # Nominatim's turn again (next pass)
                del cache[q]  # and not placed again from this pass's copy of the cache
            else:
                cache[q].latitude, cache[q].longitude, cache[q].kind = point[0], point[1], GEONAMES_KIND
                with_db_retry("geo cache", lambda hit=cache[q]: self._remember(hit))
        if updates:
            with self.db.session() as session:
                bulk_update_by_id(session, EventRow, updates)
            log.debug(
                "geocoding: %d events abroad moved to the right city (%s)", len(updates), ", ".join(sorted(moves))[:300]
            )
        return len(updates)

    def _forget(self, query: str) -> None:
        with self.db.session() as session:
            session.execute(delete(GeoCacheRow).where(GeoCacheRow.query == query))

    def _remember(self, hit: GeoCacheRow) -> None:
        with self.db.session() as session:
            session.merge(hit)

    def _ask(self, client: httpx.Client, query: str, country: str | None = None) -> GeoCacheRow | None:
        """With ``country`` (abroad): a city anywhere in that country, any precision. None when the
        request itself failed (timeout, 429, 5xx, not JSON): that is no answer, so nothing is cached;
        cached as "not found" it kept the address off the map for ``retry_failed_days``."""
        global _last_request
        with _rate_lock:
            wait = _last_request + self.settings.min_interval_seconds - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                params = {
                    "q": query, "format": "jsonv2", "limit": self.settings.results_per_query,
                    "addressdetails": 1, "countrycodes": self.settings.country_codes, "viewbox": self.settings.viewbox,
                }  # fmt: skip
                if country:
                    params.pop("viewbox")
                    if country == UNKNOWN_COUNTRY:
                        params.pop("countrycodes")
                    else:
                        params["countrycodes"] = country.lower()
                results = self._get(client, params)
            except (httpx.HTTPError, ValueError) as exc:
                reason = (
                    f"HTTP {exc.response.status_code}" if isinstance(exc, httpx.HTTPStatusError) else type(exc).__name__
                )
                log.warning("geocoding %r failed (%s); asked again next pass", query, reason)
                return None
            finally:
                _last_request = time.monotonic()
        for r in results:
            address = r.get("address") or {}
            city = address.get("city") or address.get("town") or address.get("village") or address.get("municipality")
            hit = GeoCacheRow(
                query=query, found=True, latitude=float(r["lat"]), longitude=float(r["lon"]),
                kind=r.get("addresstype"), city=city, label=r.get("display_name"), looked_up_at=utcnow(),
            )  # fmt: skip
            # Same street names exist all over the country / city: take the first hit that fits the query.
            if country or self._fits(query, hit):
                return hit
        return GeoCacheRow(query=query, found=False, looked_up_at=utcnow())

    def _get(self, client: httpx.Client, params: dict[str, Any]) -> list[dict[str, Any]]:
        """One search, asked once more after ``retry_wait_seconds`` when Nominatim stumbles (5xx, timeout):
        a single "503 first byte timeout" used to end the whole pass's lookups."""
        for attempt in (1, 2):
            try:
                response = client.get(self.settings.url, params=params)
                response.raise_for_status()
                return response.json()
            except (httpx.TimeoutException, httpx.HTTPStatusError) as exc:
                hiccup = not isinstance(exc, httpx.HTTPStatusError) or exc.response.status_code >= 500
                if attempt == 2 or not hiccup:
                    raise
                time.sleep(self.settings.retry_wait_seconds)
        raise AssertionError("unreachable")

    def _query_town(self, query: str) -> CitySettings | None:
        """candidates() ends a query with the event's town: that town, when it is a known one other than the target city."""
        return self._other_towns.get(_city_key(query.rsplit(",", 1)[1].strip())) if "," in query else None

    def _keyword_refused(self, query: str) -> bool:
        """A query the old rule judged by a Tel Aviv street keyword though it names another town."""
        return self._query_town(query) is not None and self.areas.keyword_area(None, query) is not None

    def _fits(self, query: str, hit: GeoCacheRow) -> bool:
        if hit.kind not in PRECISE:
            return False
        if any(k in _city_key(query) for k in self._city_keys) and not any(
            k in _city_key(hit.city) for k in self._city_keys
        ):
            return False
        if town := self._query_town(query):  # there a Tel Aviv street keyword is that town's own street
            return meters(town.center, (hit.latitude, hit.longitude)) <= town.radius_m  # type: ignore[arg-type]
        area = self.areas.keyword_area(None, query)
        center = self.areas.center(area) if area else None
        return center is None or meters(center, (hit.latitude, hit.longitude)) <= self.settings.max_area_distance_m  # type: ignore[arg-type]
