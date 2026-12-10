"""Post-scrape normalization and categorization.

Adds canonical genres, the DJ/performer lineup, local date / weekday / time slot,
free-vs-paid entry, target-city matching and the area of the city. It runs on finished
``ScrapedEvent`` objects only, so it never affects how any source is fetched.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Callable, Iterable
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from difflib import SequenceMatcher
from functools import lru_cache
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from partylinks.config import AreaSettings, CitySettings, EnrichmentSettings, RegionSettings
from partylinks.hebrew_places import HebrewPlaces
from partylinks.models import ONLINE_GENRE, EntryType, ScrapedEvent, TicketKind, TicketTier
from partylinks.parsing import drop_lost_emails, slugify
from partylinks.places import PlaceIndex, all_cities, city_name, city_point, israeli_places, latin_town
from partylinks.spam import is_spam

# Hebrew geresh / gershayim are part of a name ("שבק ס׳", secrettelaviv 2.12.2026 showed "שבק ס"), as ASCII quotes are.
_EDGE_DECOR = re.compile(r"^[^\w'\"(׳״]+|[^\w'\")׳״]+$")
_LEADING_WITH = re.compile(r"^(?:w/|with|feat\.?|ft\.?)\s+", re.IGNORECASE)
_DATE_OR_TIME = re.compile(r"\d{1,2}\s*[./:]\s*\d{1,2}")
_LIST_SPLIT = re.compile(r"\s*(?:,|\||•|/|·)\s*")
# Names on one lineup line ("Remat Siaq · Tina · Orabi"); not "/", which joins a name and its handle.
_LINE_SPLIT = re.compile(r"\s*(?:,|\||•|·)\s*")
# "DJ NAME" written inline in running text: upper-case words on the same line ("DJ Mag" / "DJ Night" are not names).
_DJ_WORD = r"[A-ZÀ-Þ0-9](?:[\w&'’-]|\.(?=\w))*"  # "MR.BLACK" keeps its dot; "Mag." ends the name
_INLINE_DJ = re.compile(rf"\bDJ[^\S\n]+({_DJ_WORD}(?:[^\S\n]+{_DJ_WORD}){{0,2}})")
# Back-to-back sets are separate artists: "LANDAU B2B ANSTY", "NYx × Ansty".
_COLLAB = re.compile(r"\s+(?:b2b|f2f|vs\.?|x|×)\s+|\s+b2b(?=[A-Z])", re.IGNORECASE)
# Notes after a name: "rotemx {Q}", "Ravid Polianski (Birthday)", "distørpya {GERMANY" (closer already stripped).
_ANNOTATION = re.compile(r"\s*[(\[{].*$")
_TBA = re.compile(r"(?:\s+and)?\s*more\s+tba\b.*$|\s*\b(?:tba|t\.b\.a\.?)(?:\s.*)?$", re.IGNORECASE)
# A timetable slot before a name: "23:00 - 00:00 VICTORIA", "20:00 - זיו יחזקאל", "17:30-18:30SEAN KEE".
# A clock in any of the sellers' ways: "23:00", "21h45", "21H00", "12AM", "10PM", "1:30am".
# A bare hour ("2AM", "21h") is a clock only in a range ("1AM–2AM"): "2AM CLUB" is a band.
_CLOCK_FULL = r"\d{1,2}[:.h]\d{2}\s*(?:[ap]\.?m\.?)?"
_CLOCK_SHORT = r"\d{1,2}(?:h|\s*[ap]\.?m\.?)"
_CLOCK_ANY = rf"(?:{_CLOCK_FULL}|{_CLOCK_SHORT})"
_SLOT = re.compile(
    rf"^\W*(?:{_CLOCK_FULL}(?:\s*[-–—~]\s*{_CLOCK_ANY})?|{_CLOCK_SHORT}\s*[-–—~]\s*{_CLOCK_ANY})(?!\d)\s*[-–—:|]?\s*",
    re.IGNORECASE,
)
# List numbering before a name: "01] DJ IAGO", "3) NOA".
_NUMBERING = re.compile(r"^\s*\d{1,2}\s*[\])]\s*")
# Not a name at all: underscores ("______ BLACK", "_music"), "???", a postal code or a street ("16 Rue Saglio
# 67100 Strasbourg", "6 Impasse Philippe Lebon").
_NOT_A_NAME = re.compile(
    r"__|^_|\?\?|\b\d{5}\b|\b\d{1,2}h\b|\b\d{1,2}[h:]\d{2}\b|\b(?:rue|impasse|avenue|boulevard|chemin|allée|straße|strasse|calle|via)\b", re.IGNORECASE
)
_DJ_DASH = re.compile(r"^dj\s*[-–—:]\s*", re.IGNORECASE)
_HEBREW = re.compile(r"[֐-׿].*$")
_SENTENCE_END = (".", "!", "?", "…")


def _words_pattern(words: list[str]) -> str:
    """Regex alternation of whole words (matches nothing for an empty list)."""
    return rf"\b(?:{'|'.join(re.escape(w) for w in words if w.strip()) or '(?!)'})\b"


def _keyword_pattern(keywords: list[str]) -> re.Pattern[str] | None:
    """ASCII keywords match on word boundaries; Hebrew ones as substrings
    (Hebrew attaches prefixes like ה/ב/ל directly to words)."""
    parts = [
        rf"(?<![a-z0-9]){re.escape(k.lower())}(?![a-z0-9])" if k.isascii() else re.escape(k.lower())
        for k in keywords
        if k.strip()
    ]
    return re.compile("|".join(parts)) if parts else None


# Addresses in a description: their words are not genres (an email at bg-house.org, a link to techno-tlv.com).
_LINKS = re.compile(r"\S+@\S+|https?://\S+|www\.\S+|\b[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|co|io|il|info|me|app)\b\S*")

OUTSIDE_AREA = "outside"
# A city name with no country is taken for a city abroad only when that city is this big (no village guesses).
ABROAD_AREA = "abroad"
# ISO 3166 "unknown": an event abroad whose country the source does not give. Any country code
# keeps an event out of the Israeli feed and in the abroad section.
UNKNOWN_COUNTRY = "ZZ"
# A venue's hall word; what follows it may be its town ("היכל התרבות עפולה").
_HALL = re.compile(
    r"(?:היכל\s+ה?(?:תרבות|תיאטרון|תאטרון)|אודיטוריום|משכן\s+(?:ה|ל)?אמנויות\s+הבמה|תיאטר(?:ון|אות)"
    r"|(?:בית|אולם|מרכז)\s+ה?תרבות)\s+(.+)$"
)
_COUNTRY_WORDS = {"ישראל", "israel", "il"}
LOCAL_COUNTRIES = {"IL", "PS", UNKNOWN_COUNTRY}  # an event in one of these is placed by its town


def meters(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Equirectangular distance: plenty accurate inside one city."""
    lat = math.radians((a[0] + b[0]) / 2)
    dx = math.radians(b[1] - a[1]) * math.cos(lat)
    dy = math.radians(b[0] - a[0])
    return 6_371_000 * math.hypot(dx, dy)



def _same_act(a: str, b: str) -> bool:
    """One event's lineup naming one act twice in two spellings ("Yamaguchi" / "YAMAGUCCI"): long names,
    same start, one or two letters apart. Two different artists of one lineup are never this close."""
    a, b = a.casefold(), b.casefold()
    return a == b or (min(len(a), len(b)) >= 6 and a[:3] == b[:3] and SequenceMatcher(None, a, b).ratio() >= 0.88)

class AreaMatcher:
    """Area of the target city, or region of the country outside it, for an event
    (also used to backfill stored rows)."""

    def __init__(
        self,
        areas: list[AreaSettings],
        regions: list[RegionSettings] | None = None,
        town_point: Callable[[str], tuple[float, float] | None] | None = None,
    ) -> None:
        # The centre of a town by name, for an event outside the target city that has no coordinates.
        self._town_point = town_point
        self._areas = [(area, _keyword_pattern(area.keywords)) for area in areas]
        self._regions = [(r, _place_pattern(r.places)) for r in regions or []]
        # In a venue name or a street address these are rarely the place: "תיאטרון הצפון" (Haifa),
        # "אולם גולן", "אילת 11 תל אביב", "שדרות ויצמן", "אשכול פיס בת ים" - correct points were
        # cleared as contradicting their region every pass (Oct 2026). The city field still counts.
        self._regions_in_names = [
            (r, _place_pattern([p for p in r.places if p not in NOT_A_PLACE_IN_NAMES])) for r in regions or []
        ]
        self.region_keys = {r.key for r in regions or []} | {ABROAD_AREA, OUTSIDE_AREA}

    def match(
        self,
        venue_name: str | None,
        address: str | None,
        latitude: float | None,
        longitude: float | None,
        in_target_city: bool | None,
        city: str | None = None,
        country: str | None = None,
    ) -> str | None:
        if not self._areas:
            return None
        if in_target_city is False or (in_target_city is None and country and country not in LOCAL_COUNTRIES):
            return self.region(city, venue_name, address, latitude, longitude, country)
        if key := self.keyword_area(venue_name, address):
            return key
        if latitude is None or longitude is None:
            return None
        here = (latitude, longitude)
        near = [(meters(here, a.center), a.key) for a, _ in self._areas if a.center]
        best = min(((d, key) for d, key in near if d <= self._radius(key)), default=None)
        return best[1] if best else None

    def region(
        self, city: str | None, venue_name: str | None, address: str | None,
        latitude: float | None, longitude: float | None, country: str | None = None,
    ) -> str:
        """Region of an event outside the target city: a named place (city first), a country abroad,
        then coordinates (the town's centre when the event has none)."""
        if named := self.named_region(city, None, None):
            return named.key
        if country and country not in LOCAL_COUNTRIES:
            return ABROAD_AREA
        # A known town without coordinates: its centre beats a street or venue word ("רחוב לוטם", Harish).
        town = self._town_point(city) if (latitude is None or longitude is None) and city and self._town_point else None
        if not town and (named := self.named_region(None, venue_name, address)):
            return named.key
        latitude, longitude = town or (latitude, longitude)
        if latitude is None or longitude is None or not self._regions:
            # Nothing else to go by: even "צפון" in "מחוז הצפון" is the place.
            last = next((r for text in (address, venue_name) for r, pattern in self._regions
                         if text and pattern and pattern.search(text.lower())), None)  # fmt: skip
            return last.key if last else OUTSIDE_AREA
        for region, _ in self._regions:
            if _in_boxes(region, latitude, longitude):
                return region.key
        return ABROAD_AREA

    def in_israel(self, latitude: float, longitude: float) -> bool:
        """Inside one of the regions' boxes (no boxes configured: anywhere counts)."""
        boxed = [r for r, _ in self._regions if r.boxes]
        return not boxed or any(_in_boxes(r, latitude, longitude) for r in boxed)

    def named_region(self, city: str | None, venue_name: str | None, address: str | None) -> RegionSettings | None:
        """Region of the first place named in the city, address or venue name (in that order); in the
        address and venue name not the words that are usually streets ("שדרות עמק איילון", Shoham)."""
        for text, regions in ((city, self._regions), (address, self._regions_in_names), (venue_name, self._regions_in_names)):
            for region, pattern in regions:
                if text and pattern and pattern.search(text.lower()):
                    return region
        return None

    def contradicts(
        self, city: str | None, venue_name: str | None, address: str | None, latitude: float, longitude: float
    ) -> bool:
        """True when the text names a region whose boxes miss the point ("קיבוץ הגושרים" placed in the Negev)."""
        named = self.named_region(city, None, None) or next(
            (r for text in (address, venue_name) for r, pattern in self._regions_in_names
             if text and pattern and pattern.search(text.lower())),
            None,
        )  # fmt: skip
        return named is not None and bool(named.boxes) and not _in_boxes(named, latitude, longitude)

    def keyword_area(self, venue_name: str | None, address: str | None) -> str | None:
        """Area named by a street / neighbourhood keyword in the text, ignoring coordinates."""
        text = " | ".join(filter(None, [venue_name, address])).lower()
        for area, pattern in self._areas:
            if text and pattern and pattern.search(text):
                return area.key
        return None

    def center(self, key: str) -> tuple[float, float] | None:
        return next((a.center for a, _ in self._areas if a.key == key), None)

    def _radius(self, key: str) -> float:
        return next(a.radius_m for a, _ in self._areas if a.key == key)


# An amount in a tier name ("מזומן בכניסה 180₪", "כרטיס מזומן 120"); never a time like 23:30.
_AMOUNT = re.compile(r"(?<![\d:./])(\d{2,4})(?![\d:./])")


def _amount(text: str) -> Decimal | None:
    match = _AMOUNT.search(re.sub(r"\([^)]*\)", " ", text))  # "(מוגבל 50)" is a quantity, not a price
    return Decimal(match.group(1)) if match else None


def _strip_decor(line: str) -> str:
    return _EDGE_DECOR.sub("", line.strip()).strip()


class Enricher:
    def __init__(self, settings: EnrichmentSettings, timezone: str, assumed_hours: float = 3) -> None:
        self.settings = settings
        self.tz = ZoneInfo(timezone)
        self.assumed = timedelta(hours=assumed_hours)  # retention.assumed_duration_hours: a missing end
        self._genres = {
            genre: pattern for genre, words in settings.genres.items() if (pattern := _genre_pattern(_unquoted(words)))
        }
        self._declared = {
            genre: pattern
            for genre, words in settings.declared_genres.items()
            if (pattern := _genre_pattern(_unquoted(words)))  # a declared "organic house" is no "organic" chill
        }
        self._talk = _place_pattern(_unquoted(settings.talk_keywords), prefixes=2)
        self._online_titles = _place_pattern(settings.online_titles, prefixes=0)
        self._fallback = {
            genre: pattern
            for genre, words in settings.fallback_genres.items()
            if (pattern := _place_pattern(_unquoted(words), prefixes=2))
        }
        self._text_ignore = _unquoted([p.lower() for p in settings.text_ignore])
        self._free = _keyword_pattern(settings.free_entry_keywords)
        self._pay_at_door = _keyword_pattern(settings.pay_at_door_keywords)
        self._coupon = _keyword_pattern(settings.coupon_keywords)
        self._free_until = free_until_pattern(settings.free_entry_keywords)
        self._city = _place_pattern(settings.target_city.aliases)
        self._cities = [(c.he, p) for c in settings.cities if (p := _place_pattern([c.he, c.en, *c.aliases]))]
        extra = [CitySettings(key=slugify(he) or he, he=he, en=he, aliases=a) for he, a in settings.city_aliases.items()]
        self._places = PlaceIndex([*all_cities(settings.cities, settings.places_min_population), *extra])
        self._city_prefix = (
            re.compile(rf"^(?:{'|'.join(map(re.escape, settings.city_prefixes))})\s+", re.IGNORECASE)
            if settings.city_prefixes else None
        )  # fmt: skip
        self._not_cities = {c.casefold() for c in settings.not_cities}
        self._lineup_header = _keyword_pattern(settings.lineup.header_keywords)
        self._lineup_ignore = {w.casefold() for w in settings.lineup.ignore}
        self._genre_words = {w.casefold() for words in settings.genres.values() for w in words}
        lineup = settings.lineup
        self._header_filler = {w.casefold() for w in lineup.header_filler}
        past = _keyword_pattern(lineup.past_guest_words)  # matched on the text as written: IGNORECASE
        self._past_guests = re.compile(past.pattern, re.IGNORECASE) if past else None
        self._inline_dj_stop = {w.casefold() for w in lineup.inline_dj_stopwords}
        self._not_a_name = re.compile(_words_pattern(lineup.not_name_words), re.IGNORECASE)
        # "AZVELOS - Birthday Set", "KOSTA retro set", "NARDO WICK — MAIN EVENT", "EPIPHONY LIVE SHOW"
        qualifiers = "|".join(re.escape(w) for w in lineup.set_qualifiers) or "(?!)"
        self._set_suffix = re.compile(
            rf"\s*(?:[-–—]\s*)?(?:(?:{qualifiers})\s+)?{_words_pattern(lineup.set_words)}.*$", re.IGNORECASE
        )
        # Artist dictionary, loaded by the service from artists.py (empty when enriching standalone).
        self._known: set[str] = set()
        self._blocked: set[str] = set()
        self._featured: tuple[re.Pattern[str] | None, dict[str, str]] = (None, {})
        self._weekend = {d.lower() for d in settings.weekend_days}
        # Every GeoNames locality (500+ people) by its Hebrew names: the city field names a town outright,
        # so the small ones that are also words ("הזורע", "כפר שמריהו") are safe here.
        self._town_centers = {
            c.he: c.center for c in [*israeli_places(0), *all_cities(settings.cities, settings.places_min_population)]
            if c.center
        } | {a: c.center for c in israeli_places(0) for a in c.aliases if c.center}
        self.areas = AreaMatcher(settings.areas, settings.regions, self.town_point)
        self._hebrew_places = HebrewPlaces(settings.hebrew_places)

    def town_point(self, city: str) -> tuple[float, float] | None:
        """Centre of the town ``city`` names: an Israeli one (GeoNames), else a big city abroad ("Milan")."""
        return self._town_centers.get(city) or city_point(city, None, min_population=self.settings.town_abroad_min_population)

    def is_dropped(self, event: ScrapedEvent) -> bool:
        """True when enrich() would drop the event (another city while focusing on one)."""
        return self.settings.target_city.drop_other_cities and self.in_target_city(event.city, event.address, event.venue_name) is False

    def genres_of(self, event: ScrapedEvent) -> list[str]:
        """The event's genres: enrich() and the stored events' re-read (ScrapeService.recompute_genres)."""
        genres = self._detect_genres(event)
        if off := self._off_season(event, genres):
            genres = [g for g in genres if g not in off]
        if ONLINE_GENRE not in genres and self._is_online(event):
            genres.append(ONLINE_GENRE)  # Zoom: told apart from events people go out to
        return genres

    def _off_season(self, event: ScrapedEvent, genres: list[str]) -> set[str]:
        """Holiday genres of an event far from that holiday's dates: "טכנו בפורים" on 28 November is a party's
        name, not a Purim party (holiday_genre_days; a holiday with no known dates keeps its genre)."""
        days = self.settings.holiday_genre_days
        holidays = [g for g in genres if g in self.settings.holiday_genres]
        if not holidays or not days or event.start_at is None:
            return set()
        start = event.start_at if event.start_at.tzinfo else event.start_at.replace(tzinfo=self.tz)
        day = start.astimezone(self.tz).date()
        off = set()
        for genre in holidays:
            spans = [_holiday_span(y, self.settings.holiday_genre_keys.get(genre, genre)) for y in (day.year - 1, day.year, day.year + 1)]
            known = [x for x in spans if x]
            if known and not any(a - timedelta(days=days) <= day <= b + timedelta(days=days) for a, b in known):
                off.add(genre)
        return off

    def _is_online(self, event: ScrapedEvent) -> bool:
        """An online-only event (settings ``online_*``): a Zoom place line, or a title that says Zoom."""
        s = self.settings
        venue = (event.venue_name or "").strip().casefold()
        address = (event.address or "").casefold()
        if any(p.casefold() in f"{venue} {address}" for p in s.online_places):
            return True
        if venue in {v.casefold() for v in s.online_venues} and not re.search(r"\d", address):
            return True
        title = event.title.casefold()
        return bool(
            self._online_titles and self._online_titles.search(title) and not any(h.casefold() in title for h in s.online_hybrid)
        )

    def enrich(self, event: ScrapedEvent) -> ScrapedEvent | None:
        """Return the enriched event, or ``None`` if config says to drop it."""
        title = event.title.casefold()
        if any(skip.casefold() in title for skip in self.settings.skip_titles):
            return None
        if is_spam(self.settings.spam, event.title, event.description, event.city):  # a phone line posing as an event
            return None
        # "فندق رمادا" -> "מלון רמדה": before the slug, area, map and dedup read the place.
        for field, kept in (("venue_name", "arabic_venue"), ("address", "arabic_address")):
            original = getattr(event, field)
            setattr(event, field, hebrew := self._hebrew_places(original))
            if original and hebrew is None:  # wholly Arabic, not in hebrew_places.names: kept for the list
                event.extra[kept] = original
        self._slugs(event)
        event.description = drop_lost_emails(event.description)
        self._drop_social_purchase(event)
        event.genres = self.genres_of(event)
        self._afternoon_typo(event)
        event.lineup = self._lineup(event)
        self._mark_free_tiers(event)
        free_for_some = _free_from_text(event)
        event.entry_type = self._entry_type(event, self.settings.free_price_max)
        if free_for_some and event.entry_type in (EntryType.FREE, EntryType.UNKNOWN):
            event.entry_type = EntryType.FREE_AND_PAID  # free for kids / residents only: the others pay
        # Free entry = a free ticket you can still get; a sold-out event offers none.
        all_gone = event.is_sold_out or (bool(event.tickets) and not any(t.is_active for t in event.tickets))
        event.has_free_entry = not all_gone and event.entry_type in (EntryType.FREE, EntryType.FREE_AND_PAID)
        zone = ZoneInfo(event.time_zone) if event.time_zone else self.tz
        event.free_entry_until = self._free_entry_until(event, zone) if event.has_free_entry else None
        event.free_sold_out = not event.has_free_entry and any(
            t.kind is TicketKind.FREE and not t.is_active for t in event.tickets
        )
        event.has_discount = any(
            t.is_active and t.price is not None and t.original_price is not None and t.original_price > t.price
            for t in event.tickets
        ) or bool(self._coupon and self._coupon.search((event.description or "").lower()))
        self._categorize_time(event)
        self._fill_end(event)
        if event.venue_name and len(event.venue_name) > self.settings.venue_name_max_chars:  # Makore's film synopsis
            event.venue_name = None
        event.city = self.canonical_city(event.city, event.address, event.venue_name)
        if event.city and event.country and event.country != UNKNOWN_COUNTRY:  # "ברלין, גרמניה" -> "ברלין"
            event.city = city_name(event.city, event.country)
        event.in_target_city = self.in_target_city(event.city, event.address, event.venue_name)
        event.area = self.areas.match(
            event.venue_name, event.address, event.latitude, event.longitude, event.in_target_city, event.city,
            event.country,
        )
        if event.area == ABROAD_AREA and not event.country:  # coordinates outside Israel (Go-Out abroad)
            event.country = UNKNOWN_COUNTRY
        if event.in_target_city is False and self.settings.target_city.drop_other_cities:
            return None
        return event

    # ------------------------------------------------------------------ slugs
    def _slugs(self, event: ScrapedEvent) -> None:
        """Stable, unique slug: <title>-<local date>-<source>-<short id>."""
        day = event.start_at.astimezone(self.tz).date().isoformat() if event.start_at else None
        digest = hashlib.sha1(event.event_id.encode()).hexdigest()[:8]
        parts = [slugify(event.title, 60), day, event.source, digest]
        event.slug = "-".join(p for p in parts if p)
        event.venue_slug = slugify(event.venue_name) or None

    # ------------------------------------------------------------------ genres
    def _detect_genres(self, event: ScrapedEvent) -> list[str]:
        ignore = tuple(p.lower() for p in self.settings.declared_ignore)
        declared = " | ".join(d for d in (x.lower() for x in [*event.source_genres, *event.event_types]) if not d.startswith(ignore))
        declared = declared.translate(_QUOTES)
        # A talk by its title or by its source's category ("הרצאות והעשרה": a podcast whose guest is "a techno
        # singer" was tagged techno, 2026-11-12).
        talk = self._talk is not None and bool(self._talk.search(event.title.lower().translate(_QUOTES)) or self._talk.search(declared))
        read_text = self.settings.detect_genres_from_text and event.source not in self.settings.declared_genres_only
        # title_genres_only: a page's whole text that is about more than the event (a teacher's bio, a course's ad).
        body = "" if event.source in self.settings.title_genres_only else event.description or ""
        # genre_text_chars: only the text's start (a box office's whole page text: "strictly no children" as kids).
        if (limit := self.settings.genre_text_chars.get(event.source)) is not None:
            body = body[:limit]
        # A talk's description names its subject, not its kind: only its title is read, for the talk genres.
        text = (event.title if talk else f"{event.title}\n{body}").lower() if read_text else ""
        text = _LINKS.sub(" ", text).translate(_QUOTES)  # "info@bg-house.org" is not house music
        for phrase in self._text_ignore:
            text = text.replace(phrase, " ")
        found = {genre for genre, pattern in self._genres.items() if pattern.search(declared)}
        # "tech house" is music, not the declared category "tech".
        found |= {genre for genre, pattern in self._declared.items() if pattern.search(declared.replace("tech house", ""))}
        for genre, beside in self.settings.declared_dropped_beside.items():
            said = _LINKS.sub(" ", f"{event.title}\n{body}".lower()).translate(_QUOTES)
            named = any(p.search(said) for p in (self._genres.get(genre), self._declared.get(genre)) if p)
            if genre in found and not named and found & set(self.settings.expand_genres(beside)):
                found.discard(genre)
        from_text = {genre for genre, pattern in self._genres.items() if pattern.search(text)}
        declared_only = set(self.settings.expand_genres(self.settings.declared_text_genres))
        if not found & declared_only:
            title = event.title.lower().translate(_QUOTES)
            for phrase in self._text_ignore:
                title = title.replace(phrase, " ")
            from_text -= {g for g in declared_only if g not in self._genres or not self._genres[g].search(title)}
        # A tech talk or conference ("Israeli startups", "the music industry's AI") has a subject, not a
        # music genre: its text is read only for the talk genres.
        talk_genres = set(self.settings.expand_genres(self.settings.talk_genres))
        title_only = set(self.settings.title_genres)
        title = event.title.lower().translate(_QUOTES)
        from_text -= {g for g in title_only if g in self._genres and not self._genres[g].search(title)}
        for genre, beside in self.settings.text_dropped_beside.items():
            if (genre in from_text and genre not in found and found & set(self.settings.expand_genres(beside))
                    and not (genre in self._genres and self._genres[genre].search(title))):
                from_text.discard(genre)
        # A title that names its holiday (Hanukkah) is that holiday's: another one only its text mentions ("a
        # festival ahead of Hanukkah and Christmas" in a city's Hanukkah guide) is not (holiday_genres).
        holidays = set(self.settings.holiday_genres)
        if in_title := {g for g in holidays if g in self._genres and self._genres[g].search(title)}:
            from_text -= holidays - in_title
        if talk:  # its title: the talk genres and the title-only ones ("סדנת בישול", "הרצאה על...")
            from_text &= talk_genres | title_only
        elif (found | from_text) & talk_genres:
            from_text &= talk_genres
        # "hard techno, neo-rave, hardcore" is hardstyle; "punk hardcore" is not.
        for genre, rule in self.settings.declared_genres_beside.items():
            near = found | from_text
            without = self.settings.expand_genres(rule.get("without", []))
            if (genre in self._declared and self._declared[genre].search(text)
                    and near & set(self.settings.expand_genres(rule.get("with", [])))
                    and not any(p.search(text) for g in without for p in (self._genres.get(g), self._declared.get(g)) if p)):
                from_text.add(genre)
        genres = found | from_text
        if genres - set(self.settings.extra_genres):
            return sorted(genres)
        whole = _LINKS.sub(" ", f"{event.title}\n{body}".lower()).translate(_QUOTES)
        for phrase in self._text_ignore:
            whole = whole.replace(phrase, " ")
        # The show's own words first ("תזמורת" at a culture hall is a concert), then the source's usual kind.
        if fallback := {g for g, pattern in self._fallback.items() if pattern.search(whole)}:
            return sorted(fallback | genres)
        return sorted({*self.settings.source_default_genres.get(event.source, []), *genres})

    # ------------------------------------------------------------------ lineup
    def _lineup(self, event: ScrapedEvent) -> list[str]:
        names = [*event.artists, *self._lineup_from_text(event.description), *self._featured_in(event)]
        venue = (event.venue_name or "").casefold()
        unique: dict[str, str] = {}
        for raw in names:
            for part in (p for piece in _COLLAB.split(raw) for p in self._unglue(piece)):
                name = self._as_name(part)
                # "Haoman 17" is the venue, not a DJ; one act in two spellings is kept once.
                if name is not None and name.casefold() not in venue and not any(_same_act(name, k) for k in unique.values()):
                    unique[name.casefold()] = name
        return list(unique.values())[: self.settings.lineup.max_names]

    def learn_artists(self, known: Iterable[str], blocked: Iterable[str] = (), featured: Iterable[str] = ()) -> None:
        """Artist dictionary: single-word known names split glued ones; blocked names are never artists;
        featured (curated, e.g. Go-Out's artists) are also spotted anywhere in the title / description."""
        min_len = self.settings.lineup.min_known_length
        self._known = {k.casefold() for k in known if " " not in k.strip() and len(k.strip()) >= min_len}
        self._blocked = {b.casefold() for b in blocked}
        # A name that is also a genre word ("Melodic" in "melodic techno") or very short ("ko") is not spotted,
        # nor a one-word name with no Latin letter: Hebrew has no capitals to tell "חיים" / "כהן" from plain words.
        genre_parts = {part for words in self._genre_words for part in words.split()}
        common = self.settings.lineup.common_word_zipf
        spot = sorted(
            {n.strip() for n in featured
             if len(n.strip()) >= min_len and n.strip().casefold() not in genre_parts | self._blocked
             and (" " in n.strip() or (re.search(r"[A-Za-z]", n) and not _common_word(n.strip(), common)))},
            key=len, reverse=True,
        )  # fmt: skip
        # Multi-word names match in any case; one-word names only as written or in capitals ("Dali" / "DALI").
        parts = [
            rf"(?i:{re.escape(n)})" if " " in n else rf"{re.escape(n)}|{re.escape(n.upper())}" for n in spot
        ]
        self._featured = (
            re.compile(rf"(?<![\w&]){'(?:' + '|'.join(parts) + ')'}(?![\w&])") if parts else None,
            {n.casefold(): n for n in spot},
        )

    def _featured_in(self, event: ScrapedEvent) -> list[str]:
        pattern, spelling = self._featured
        if pattern is None:
            return []
        text = f"{event.title}\n{event.description or ''}"
        if self._past_guests:
            text = self._drop_past_guests(text)
        # (?i) also equates i / ı / İ, whose casefolds differ ("YILDIRIM" for "Yıldırım"): keep it as written.
        return [spelling.get(m.group(0).casefold(), m.group(0)) for m in pattern.finditer(text)]

    def _drop_social_purchase(self, event: ScrapedEvent) -> None:
        """An Instagram post or a Facebook event is no place to buy: purchase links keep real sellers only."""
        link = event.extra.get("purchase_url")
        host = (urlsplit(link).hostname or "").lower() if isinstance(link, str) else ""
        if host and any(host == h or host.endswith("." + h) for h in self.settings.social_hosts):
            event.extra.pop("purchase_url")

    def _drop_past_guests(self, text: str) -> str:
        """Cut the sentences on the promoter's history ("לאורך השנים אירחו את Seth Troxler, Lee Burridge"),
        and the list after one that ends in ":" ("במהלך השנים אירחנו את:\\nMiss Monique, Korolova") up to the
        next blank line: those names are not tonight's."""
        assert self._past_guests is not None
        kept: list[str] = []
        in_list = False
        for line in text.split("\n"):
            if not line.strip():
                in_list = False
            elif in_list:
                continue
            elif hit := self._past_guests.search(line):
                start = max(line.rfind(c, 0, hit.start()) for c in ".!?…") + 1
                ends = [i for c in ".!?…" if (i := line.find(c, hit.end())) >= 0]
                in_list = not ends and line.rstrip().endswith(":")
                line = line[:start] + (line[min(ends) + 1 :] if ends else "")
            kept.append(line)
        return "\n".join(kept)

    def _unglue(self, name: str) -> list[str]:
        """"MOSKOMILLEROADARU" -> MOSKO, MILLERO, ADARU when MILLERO is a known artist.

        ponytail: substring match against known names, so a real name that contains a known one
        gets split; block the wrong pieces in the artists DB. Upgrade path: a per-artist allowlist.
        """
        words = name.split()
        for i, word in enumerate(words):
            pieces = self._split_word(word)
            if len(pieces) > 1:
                pieces[0] = " ".join([*words[:i], pieces[0]])
                pieces[-1] = " ".join([pieces[-1], *words[i + 1 :]])
                return pieces
        return [name]

    def _split_word(self, word: str) -> list[str]:
        low = word.casefold()
        # Glued names are capitals run together ("MOSKOMILLEROADARU"); "Moonlight" / "Protokseed" are one word
        # (they came out as "Moon" + "light" on 114 events, Nov 2026).
        if len(low) < self.settings.lineup.min_glued_length or len(low) != len(word) or not word.isupper():
            return [word]
        if _common_word(low, self.settings.lineup.glued_word_zipf):  # "CROSSOVER": a word, not CROS + SOVER
            return [word]
        for known in sorted(self._known, key=len, reverse=True):
            at = low.find(known) if len(known) < len(low) else -1  # a glued word was often recorded as known itself
            if at < 0:
                continue
            before, hit, after = word[:at], word[at : at + len(known)], word[at + len(known) :]
            if any(0 < len(side) < 3 for side in (before, after)):
                continue
            return [*(self._split_word(before) if before else []), hit, *(self._split_word(after) if after else [])]
        return [word]

    def _lineup_from_text(self, text: str | None) -> list[str]:
        if not text or self._lineup_header is None:
            return []
        lines = text.splitlines()
        names: list[str] = []
        i = 0
        while i < len(lines):
            header = _strip_decor(lines[i])
            if not (header and len(header.split()) <= 4 and self._is_lineup_header(lines[i], header)):
                i += 1
                continue
            # "LINEUP: A, B, C" on one line.
            _, _, inline = header.partition(":")
            names += [n for part in _LIST_SPLIT.split(inline) if (n := self._as_name(part))]
            i += 1
            collected = False
            while i < len(lines):
                candidate = _strip_decor(lines[i])
                if not candidate:
                    # Lists spaced by blank lines ("🔥 OSHI\n\n🔥 ORIGAMI") go on while the next line is a Latin name.
                    # A separator line ("~", "---") ends it: what follows is the next block ("Jeudi 12 novembre").
                    nxt = _strip_decor(lines[i + 1]) if i + 1 < len(lines) else ""
                    if collected and (lines[i].strip() or not (re.search(r"[a-z]", nxt, re.IGNORECASE) and self._as_name(nxt))):
                        break
                elif (
                    lines[i].strip().endswith(":")
                    or (
                        (candidate.startswith("(") and candidate.endswith(")"))  # "(MAINSTREAM, EDM, HARDSTYLE)"
                        or not _TBA.sub("", candidate).strip()  # "TBA LINE UP"
                        or candidate.casefold() in self._genre_words  # "HIP HOP" stage header
                        or self._not_a_name.search(candidate)  # "2ND STAGE – HIP HOP"
                    )
                    or not re.search(r"[^\W\d_]", candidate)
                ):  # stage / sub-header, e.g. "MAIN STAGE:"
                    collected = False
                elif line_names := self._line_names(candidate):
                    names += line_names
                    collected = True
                else:
                    break
                i += 1
        names += [
            f"DJ {m.group(1)}" for m in _INLINE_DJ.finditer(text) if m.group(1).split()[0].casefold() not in self._inline_dj_stop
        ]
        return names

    def _line_names(self, line: str) -> list[str]:
        """One lineup line -> names: "23:00 - 00:30 Cosmic Flow" (a timetable slot), "Remat Siaq · Tina · Orabi"
        and "Pretty Pink, Nat SuPrise, D´Joy und Anija" (a list on one line)."""
        line = _LEADING_WITH.sub("", _strip_decor(_SLOT.sub("", line)))  # "w/ SEAN ALONI" is not a list
        parts = [p for p in _LINE_SPLIT.split(line) if p.strip()]
        if len(parts) > 1 and re.search(r"\d", line):  # "4 quai Claude, 54000 Nancy", "10 € en prévente, 15 €"
            return []
        if len(parts) > 1:
            parts[-1:] = re.split(r"\s+(?:and|und|et|y)\s+", parts[-1], flags=re.IGNORECASE)
        names = [n for p in parts if (n := self._as_name(p))]
        if len(parts) > 1 and len(names) == len(parts):
            return names
        # Not a clean list ("TAL AVIV - מייסד ליין נויז, האיש ש...", "Nocapz (Hot Creations | House, Tech)"):
        # the line is one name with its note, as before.
        return [n] if (n := self._as_name(line)) else []

    def _is_lineup_header(self, raw: str, header: str) -> bool:
        """"LINE UP" / "🎧 הליינאפ" / "Lineup tonight:" - not a promo bullet like "🎶 ליינאפ מטורף"."""
        head = re.sub(r"\(.*?\)", " ", header.partition(":")[0].lower())  # "הליינאפ (לפי א״ב)"
        match = self._lineup_header.search(head) if self._lineup_header else None
        if match is None:
            return False
        rest = [w for w in (head[: match.start()] + " " + head[match.end() :]).split() if w not in self._header_filler]
        # Promo bullets are Hebrew prose ("ליינאפ מטורף"); "LINEUP — LIVE PERFORMANCES" is still a header.
        return not rest or (len(rest) <= 2 and all(w.isascii() for w in rest)) or raw.rstrip().endswith(":")

    def clean_name(self, value: str) -> str | None:
        """A stored lineup name under the current name rule: cleaned, or None (group_fill applies it to stored rows)."""
        return self._as_name(value)

    def title_word(self, name: str, title: str) -> bool:
        """A stored name that is a plain English word of the event's own title ("Winter" from "TECHNO NATURE
        WINTER EDITION"): what title spotting took before the common-word rule, never an act (group_fill drops it)."""
        word, low = name.strip(), title.casefold()
        return (  # cheapest test first: it runs on every stored name, every regroup
            " " not in word
            and word.casefold() in low
            and re.search(rf"(?<!\w){re.escape(word.casefold())}(?!\w)", low) is not None
            and _common_word(word, self.settings.lineup.common_word_zipf)
        )

    def _as_name(self, value: str) -> str | None:
        cfg = self.settings.lineup
        if "??" in value:  # "04] ??? — corrompido": a slot not announced yet
            return None
        name = _DJ_DASH.sub("DJ ", _LEADING_WITH.sub("", _strip_decor(_NUMBERING.sub("", _SLOT.sub("", value.strip())))))
        if re.match(r"[a-z]", name, re.IGNORECASE):
            name = _HEBREW.sub("", name)  # "YAARA RONמיינסטרים עד הבוקר" (source glued the next line)
        for pattern in (_ANNOTATION, _TBA, self._set_suffix):
            name = pattern.sub("", name)
        name = name.strip(" +-–—,.")
        if name and name[0] in "'\"" and name.count(name[0]) == 1:  # "'Seun Kuti & Egypt 80": a quote left open
            name = name[1:].strip()
        if (
            _NOT_A_NAME.search(name)
            or len(name) < 2
            or ":" in name  # "DRESS CODE: SHREK"
            or len(name) > cfg.max_name_length
            or len(name.split()) > cfg.max_name_words
            or (not re.search(r"[a-z]", name, re.IGNORECASE) and len(name.split()) > cfg.max_hebrew_name_words)
            or name.endswith(_SENTENCE_END)
            or "http" in name.lower()
            or re.search(r"\.(?:com|net|org|io|co|il)\b", name.lower())  # "soundcloud.com"
            or _DATE_OR_TIME.search(name)
            or re.search(r"\d{6,}|\w\.\w+/", name)  # a phone number, "shotgun.live/fr/venues/..."
            or re.search(r"\b(?:19|20)\d\d\b", name)  # "22 OCTOBER 2026"
            or self._not_a_name.search(name)
            or name.casefold() in self._lineup_ignore
            or name.casefold() in self._blocked
            or name.casefold() in self._genre_words  # "HIP HOP" / "MAINSTREAM" stage sub-headers
        ):
            return None
        return name

    # ------------------------------------------------------------------ tickets
    def _mark_free_tiers(self, event: ScrapedEvent) -> None:
        for tier in event.tickets:
            text = f"{tier.name} {tier.description or ''}".lower()
            says_free = bool(self._free and self._free.search(text))  # "חינם בכניסה עד 00:00" stays free
            if tier.price in (None, 0) and not says_free and self._pay_at_door and self._pay_at_door.search(text):
                tier.pay_at_door, tier.is_free = True, False
                tier.price = _amount(text)
            elif tier.price is None and says_free:
                tier.is_free = True
            elif tier.price is not None and not tier.price and not says_free and self._coupon and self._coupon.search(text):
                # "קוד למימוש מועדונים" at 0: redeems a club voucher, the price is not 0 for anyone else.
                tier.price, tier.is_free = None, False
        # A ₪1 "ticket" is effectively free (free_price_max): mark it free so entry type, the free filter and the
        # badge all treat it as free. Its real price stays on the tier (buy buttons / seller rows keep showing it).
        if (ceiling := self.settings.free_price_max) > 0:
            for tier in event.tickets:
                if not tier.pay_at_door and tier.price is not None and 0 < tier.price <= ceiling:
                    tier.is_free = True
        priced = [t.price for t in event.tickets if t.price is not None and t.is_active]
        if priced:
            event.min_price, event.max_price = min(priced), max(priced)

    @staticmethod
    def _entry_type(event: ScrapedEvent, free_price_max: Decimal = Decimal(0)) -> EntryType:
        # A sold-out / closed tier is no longer an offer: "free until 00:00 — sold out" + 99 ₪ is a paid event.
        # Fully sold-out events keep their type (the sold_out flag covers them).
        tiers = [t for t in event.tickets if t.is_active] or event.tickets
        kinds = {t.kind for t in tiers if t.kind is not TicketKind.UNKNOWN}
        # Tierless listing (price only, no tier objects to mark free): a price at or below free_price_max is free.
        if not kinds and event.min_price is not None:
            kinds.add(TicketKind.FREE if event.min_price <= free_price_max else TicketKind.PAID)
            if event.max_price is not None and event.max_price > free_price_max:
                kinds.add(TicketKind.PAID)
        if kinds == {TicketKind.FREE}:
            return EntryType.FREE
        if kinds == {TicketKind.PAID}:
            return EntryType.PAID
        return EntryType.FREE_AND_PAID if kinds else EntryType.UNKNOWN

    # ------------------------------------------------------------------ time
    def _categorize_time(self, event: ScrapedEvent) -> None:
        if event.start_at is None:
            return
        if event.country and event.country != UNKNOWN_COUNTRY:
            from partylinks.scrapers.abroad import local_zone  # abroad imports this module

            # A zone the source gives (Posh: each venue's own) beats the country's guess.
            event.time_zone = event.time_zone or local_zone(event.country, self.tz.key, event.city)
        # A date alone is midnight in the zone the source meant: that day, and no time of day. Not
        # midnight there = the source did give an hour: a timed event, never an all-day one.
        if not event.time_known and event.start_at.timetz().replace(tzinfo=None) != time():
            event.time_known = True
        zone = ZoneInfo(event.time_zone) if event.time_zone else self.tz
        local = event.start_at.astimezone(zone) if event.time_known else event.start_at
        event.local_date = local.date()
        event.day_of_week = local.strftime("%A").lower()
        slots = self.settings.time_slots if event.time_known else ()
        event.time_slot = next((s.name for s in slots if s.contains(local.hour)), None)
        event.is_weekend = event.day_of_week in self._weekend

    def _fill_end(self, event: ScrapedEvent) -> None:
        """No event without an end (owner's rule, 10.12.2026): a missing end is the assumed length (3 h) after
        the start, never past the start's own calendar day (23:00 -> 23:59, gone at midnight). A listing with no
        hour (or a 00:00 start) and a place without hours end at 23:59 of their day."""
        if event.start_at is None or event.end_at is not None:
            return
        zone = ZoneInfo(event.time_zone) if event.time_zone else self.tz
        local = event.start_at.astimezone(zone) if event.time_known else event.start_at
        day_end = local.replace(hour=23, minute=59, second=0, microsecond=0)
        all_day = not event.time_known or local.timetz().replace(tzinfo=None) == time() or event.extra.get("happy_hour")
        event.end_at = day_end if all_day else min(event.start_at + self.assumed, day_end)
        event.end_known = False  # an estimate: decides when it is over, never shown, never "on now"

    def _free_entry_until(self, event: ScrapedEvent, zone: ZoneInfo) -> datetime | None:
        return free_entry_until(event, zone, self.settings, self._free_until)

    def _afternoon_typo(self, event: ScrapedEvent) -> None:
        """Kids' / seniors' event at 01:00-05:59: the organizer typed the afternoon on a 12-hour clock
        (settings.daytime_genres): 01:30 is 13:30, and its end moves with it."""
        s = self.settings
        genres = set(event.genres)
        if not event.time_known or event.start_at is None or not genres & set(s.daytime_genres):
            return
        if genres & set(s.daytime_never_genres) or event.country and event.country != UNKNOWN_COUNTRY:
            return  # a party mis-tagged kids keeps its 02:00; abroad, the venue's own clock
        first, until = s.daytime_typo_hours
        if first <= event.start_at.astimezone(self.tz).hour < until:
            event.start_at += timedelta(hours=12)
            if event.end_at is not None:
                event.end_at += timedelta(hours=12)

    # ------------------------------------------------------------------ city
    def canonical_city(self, city: str | None, address: str | None, venue: str | None = None) -> str | None:
        """One spelling per city ("Tel Aviv-Yafo", "תל אביב-יפו" -> "תל אביב"). The city field wins;
        otherwise the city named last in the address (streets are often named after cities:
        "שדרות ירושלים 19, תל אביב"), then in the venue name. Unknown cities are kept; zip codes dropped.
        A prefix ("קיבוץ יגור") goes, a whole Latin field naming a small town gets its Hebrew name."""
        if city and self._city_prefix:
            city = self._city_prefix.sub("", city.strip()) or city
        # A town the venue or address names outright beats the city field: sellers file a hall under their
        # own hub (Eventim: Afula's and Nahariya's culture halls under Haifa) or the organizer's town (Eventer:
        # the Sherover theatre under Tel Aviv), Nov 2026.
        # Only one known town over another: a village under its council ("נווה ירק" in "היכל התרבות דרום
        # השרון") keeps its own name.
        if city and self._places.find(city) and (named := self._named_town(address, venue)):
            return named
        # Per field, a configured city then any other Israeli town (GeoNames); a venue name only for the
        # configured ones ("מגדל המים" is no town). The city field is read whole before the venue: smarticket's
        # "אולם תרבות חריש - כתובת: רח' שוהם 73" with city חריש was filed under Shoham (Nov 2026).
        # An address is read from its last comma part back: the town ends it, a street named after another town
        # comes earlier ("תיאטרון דימונה, כובשי אילת, דימונה" was filed under Eilat, Nov 2026).
        parts = [p for p in reversed((address or "").split(",")) if p.strip()]
        for text, towns in ((city, True), *((p, True) for p in parts), (venue, False)):
            if not text:
                continue
            # A regional council named after a town ("חבל מודיעין", "חבל יבנה", "חוף אשקלון") is not that town:
            # Paykal's Hevel Modi'in shows were filed under Modi'in (29.11.2026). Its villages may still follow.
            if text is city and _COUNCIL.match(text.strip()):
                continue
            hits = [(m.start(), name) for name, p in self._cities for m in p.finditer(text.lower())]
            if not hits and towns:
                hits = self._places.find(text)
            # "שדרות נורדיה" opening a part is a boulevard, not the town Sderot: Basalon's Nordia post office went
            # to Sderot (51 events, 29.11.2026). Sderot itself ends a part or stands alone ("מתנ״ס שדרות").
            hits = [(at, name) for at, name in hits if not _boulevard(text, at, name)]
            if hits:
                return max(hits)[1]
        # A venue that ends with its town ("היכל התרבות עפולה"): the town, so the event gets a forecast and
        # a city filter. Only at the end: "מגדל המים" starts with the town מגדל but is a building.
        if not city and venue and (hits := self._places.find(venue)):
            start, town = max(hits)
            if self._places.is_place(" ".join(venue.split()[start:])):
                return town
        if city is None or city.strip().isdigit() or city.strip().casefold() in self._not_cities:
            return None
        if town := latin_town(city):  # "Ierusalim" -> the configured "ירושלים"; "kfar blum" -> "כפר בלום"
            return max(self._places.find(town[0]) or [(0, town[1])])[1]
        # One spelling of what is left: "קרית חיים" = "קריית חיים", "כרם מהר״ל" = "כרם מהר\"ל".
        return re.sub(r"^קרית ", "קריית ", city.strip().replace("״", '"').replace("׳", "'"))

    def _named_town(self, address: str | None, venue: str | None) -> str | None:
        """The town that is, whole, the last part of the address ("..., תל אביב-יפו, ישראל") or what
        follows a hall word in the venue name ("היכל התרבות עפולה", "תיאטראות אילת"). Whole: "תיאטרון
        הקאמרי" names no town, and a street ("שדה בוקר 10") has a number."""
        parts = [p.strip(" .") for p in (address or "").split(",")]
        while parts and (not parts[-1] or parts[-1].isdigit() or parts[-1].casefold() in _COUNTRY_WORDS):
            parts.pop()
        texts = [parts[-1]] if len(parts) >= 2 else []
        if venue and (hall := _HALL.search(venue)):
            texts.append(hall.group(1))
        for text in texts:
            text = text.strip(" .-–()")
            for name, pattern in self._cities:
                if (m := pattern.search(text.lower())) and m.start() == 0 and m.end() == len(text):
                    return name
            if self._places.is_place(text) and (hits := self._places.find(text)):
                return hits[0][1]
        return None

    def in_target_city(self, city: str | None, address: str | None, venue: str | None) -> bool | None:
        """Whether the event is in the target city. A city or address that names another place means no;
        a bare venue name ("Sarona Park", "Ezra Bar") decides only when it names a street / area of the
        city (yes) or a place in another region (no), and is otherwise unknown (None)."""
        haystack = " | ".join(filter(None, [city, address, venue])).lower()
        if not haystack or self._city is None:
            return None
        # "יפו, ירושלים" is Jaffa Road: a city field naming another region decides before the address.
        if city and not self._city.search(city.lower()) and self.areas.named_region(city, None, None):
            return False
        if self._city.search(haystack):
            return True
        if city or address:
            return False
        if self.areas.keyword_area(venue, None):
            return True
        return False if self.areas.region(None, venue, None, None, None) != OUTSIDE_AREA else None


def _in_boxes(region: RegionSettings, latitude: float, longitude: float) -> bool:
    return any(a <= latitude <= b and c <= longitude <= d for a, b, c, d in region.boxes)


# Region place words that, inside a venue name or an address, are usually a street, a name or a direction.
# "מגדל" is a tower in a name ("מגדל דוד", "גן לאומי מגדל צדק" in Rosh HaAyin), rarely the town Migdal.
NOT_A_PLACE_IN_NAMES = frozenset({"צפון", "הצפון", "גולן", "אילת", "שדרות", "אשכול", "גלילות", "מגדל"})


# Hebrew geresh / gershayim and curly quotes read as the ASCII ones: "ג׳אז", "ג’אז" and "ג'אז" are one word.
_QUOTES = str.maketrans({"׳": "'", "’": "'", "‘": "'", "`": "'", "״": '"', "“": '"', "”": '"'})


def _unquoted(words: list[str]) -> list[str]:
    return [w.translate(_QUOTES) for w in words]


# A word before "house" names a house sub-genre: "organic house", "chill house" are house only.
_HOUSE_NEXT = r"(?!\s+(?:house|האוס))"


def _genre_pattern(words: list[str]) -> re.Pattern[str] | None:
    """Genre keywords as _place_pattern; a keyword that is not a house one never matches before "house"."""
    plain = [w for w in words if "house" in w.lower() or "האוס" in w]
    guarded = [w for w in words if w not in plain]
    parts = [p.pattern for p in (_place_pattern(plain, 2), _place_pattern(guarded, 2, _HOUSE_NEXT)) if p]
    return re.compile("|".join(parts)) if parts else None


def _place_pattern(names: list[str], prefixes: int = 1, after: str = "") -> re.Pattern[str] | None:
    """Whole-word place names (and genre words). Hebrew names must not match inside other
    words ("יפו" inside "פטיפון" made a Rishon LeZion bar count as Tel Aviv, "טכנו" inside
    "טכנולוגיים" made a lecture techno), but may carry attached Hebrew prefix letters
    ("ביפו", "מתל אביב", "והטכנו")."""
    # One boundary around all the names of a kind, not one per name: a genre has dozens of words and
    # every event's text is searched for each genre.
    latin = "|".join(_spaced(n) for n in names if n.strip() and n.isascii())
    other = "|".join(_spaced(n) for n in names if n.strip() and not n.isascii())
    parts = [
        *([rf"(?<![\w])(?:{latin})(?![\w]){after}"] if latin else []),
        *([rf"(?<![\w])[ובהלמשכ]{{0,{prefixes}}}(?:{other})(?![\w]){after}"] if other else []),
    ]
    return re.compile("|".join(parts)) if parts else None


def _spaced(name: str) -> str:
    """A name's spaces and hyphens match a space, hyphen or maqaf: "hip hop" finds "hip-hop", "תל אביב" "תל-אביב"."""
    return re.sub(r"(?:\\ |\\-)+", lambda _: r"[\s\-־]+", re.escape(name.lower()))


def _common_word(name: str, zipf: float) -> bool:
    """True for a plain English word ("Love", "Winter"), never spotted as an artist in running text."""
    from wordfreq import zipf_frequency  # local: loads its word lists on first use

    return zipf > 0 and zipf_frequency(name, "en") >= zipf


def _free_from_text(event: ScrapedEvent) -> bool:
    """Every source alike, from the title and text. Entry costs nothing for everyone ("הכניסה חופשית", "כניסה
    חינם", "ללא עלות", "free entry") and no paid ticket: a free tier, the event is free. Free for one group only
    ("חינם לילדים", "ילדים עד גיל 12 נכנסים ללא תשלום", "לתושבי העיר"): a free tier named by that phrase, and
    True: the event is free and paid, never all free."""
    from partylinks.scrapers.text_prices import free_for_some, says_free  # local: scrapers import this module

    active = [t for t in event.tickets if t.is_active]
    if event.is_sold_out or (event.tickets and not active) or any(t.kind is TicketKind.FREE for t in active):
        return False  # sold out, or a ticket already says free
    text = f"{event.title}\n{event.description or ''}"
    if group := free_for_some(text):
        event.tickets.append(TicketTier(name=group[:80], is_free=True, currency=event.currency))
        return True
    if any(t.kind is not TicketKind.UNKNOWN for t in active) or event.min_price or not says_free(text):
        return False  # a paid ticket wins over the text
    event.tickets.append(TicketTier(name="כניסה חופשית", price=Decimal(0), is_free=True, currency=event.currency))
    event.min_price = event.max_price = Decimal(0)
    return False


def free_entry_until(
    event: ScrapedEvent, tz: ZoneInfo, settings: EnrichmentSettings, pattern: re.Pattern[str] | None
) -> datetime | None:
    """When free entry stops: the latest sale end of the active free tiers ("free until 23:30").

    None when any active free tier has no end (free all night) or none is known. A sale end at or after the
    event's end, or more than settings.free_until_max_hours after its start, is the platform's "on sale until the end"
    and no deadline: there the tier's own name says when free entry stops ("הרשמה חינם בהגעה עד 23:30" ending
    with the night on Zygo; GO-OUT's FRIDAY GOAT 04.12 free "until" 25.12 14:00; 30.11.2026), else none is known.
    So is a sale end a paid tier shares: the whole sale closing, not free entry (FRIDAY GOAT 04.12 on GO-OUT:
    every tier ends 04:30, the free one's name says 23:30; 30.11.2026).
    """
    paid_ends = {t.sale_end for t in event.tickets if t.kind is not TicketKind.FREE and t.is_active and t.sale_end}
    ends = []
    for tier in (t for t in event.tickets if t.kind is TicketKind.FREE and t.is_active):
        end = tier.sale_end
        if end is not None and (end in paid_ends or not _deadline(end, event, settings.free_until_max_hours)):
            text = f"{tier.name or ''} {tier.description or ''}"
            end = free_until_text(text, event, tz, settings, pattern) if pattern else None
        ends.append(end)
    if not ends or any(end is None for end in ends):
        return None
    return max(e for e in ends if e is not None)


# "עד" / "until" and an hour after a free-entry word (settings.free_entry_keywords): "הרשמה חינם בהגעה עד 23:30",
# "רשימה עד 00:30", "free until 11:30 PM". The clock's words (until, AM / PM, the Hebrew parts of the day) are the
# language's, like parsing.read_clock's AM / PM: kept here, not in the settings.
_UNTIL_CLOCK = (
    r"\D{0,25}?(?<!\w)(?:עד|until|till|before)\s+(?:ה?שעה\s+|ל?שעה\s+)?(\d{1,2})(?:[:.](\d{2}))?(?![\d:./])"
    r"(?:\s*(?:([AaPp])\.?[Mm]\.?|(בלילה|בערב|בבוקר|לפנות\s+בוקר|אחה[\"״]צ|בצהריים)))?"
)
_PM_WORDS = ("בלילה", "בערב", "אחה", "בצהריים")


def free_until_pattern(keywords: Iterable[str]) -> re.Pattern[str] | None:
    """A free-entry word, then "עד <hour>": see ``free_until_text``. None without keywords."""
    words = "|".join(_spaced(k) for k in sorted({k.strip() for k in keywords if k.strip()}, key=len, reverse=True))
    return re.compile(rf"(?:{words}){_UNTIL_CLOCK}", re.IGNORECASE) if words else None


def _deadline(end: datetime, event: ScrapedEvent, max_hours: int) -> bool:
    """A free tier's sale end that is a real cut-off: before the event's end and soon after its start."""
    if event.end_at is not None and end >= event.end_at:
        return False
    return not (
        event.start_at is not None and event.time_known and end > event.start_at + timedelta(hours=max_hours)
    )


def free_until_text(
    text: str, event: ScrapedEvent, tz: ZoneInfo, settings: EnrichmentSettings, pattern: re.Pattern[str]
) -> datetime | None:
    """The hour free entry stops at, from a text ("חינם עד 23:30", "free until 11:30 PM", "כניסה חופשית עד 12"),
    on the event's own night. A bare 12-hour hour reads as the one in that night: "עד 11" for a 22:00 party is
    23:00, "עד 12:30" for a 23:00 one is 00:30, "עד 1" 01:00 the next day; "בלילה" / "PM" say so outright."""
    found = pattern.search(text)
    if not found or event.start_at is None:
        return None
    hour, minute = int(found[1]), int(found[2] or 0)
    half, words = (found[3] or "").lower(), found[4] or ""
    if hour > 24 or minute > 59 or (half or words) and hour > 12:
        return None
    if half or words:
        pm = half == "p" or any(w in words for w in _PM_WORDS) and not (words == "בלילה" and hour < 6)
        hours = [hour % 12 + (12 if pm else 0)]
    else:
        hours = [hour % 24] if hour > 12 else [hour % 12, hour % 12 + 12]
    start = event.start_at.astimezone(tz) if event.time_known else event.start_at
    if not event.time_known:  # a date alone: that day's hour, after midnight the next day's
        h = hours[0] if len(hours) == 1 else hour % 24
        day = start.date() + timedelta(days=1 if h < 6 else 0)
        return datetime.combine(day, time(h, minute), tz)
    low = start - timedelta(hours=settings.free_until_early_hours)
    high = start + timedelta(hours=settings.free_until_max_hours)
    candidates = sorted(
        at
        for offset in (-1, 0, 1)
        for h in hours
        if low <= (at := datetime.combine(start.date() + timedelta(days=offset), time(h, minute), tz)) <= high
    )
    return candidates[0] if candidates else None


@lru_cache(maxsize=512)
def _holiday_span(year: int, key: str) -> tuple[date, date] | None:
    """A holiday's dates in a year (the search's calendar), or None when they are not known."""
    from partylinks.search import _holiday  # local: search imports the API's models

    try:
        return _holiday(year, key)
    except (LookupError, AttributeError, ValueError):
        return None


_COUNCIL = re.compile(r"^(?:חבל|חוף)\s+\S+$")  # a council named after a town, the whole city field


def _boulevard(text: str, at: int, town: str) -> bool:
    """The town "שדרות" (Sderot) named at the start of ``text`` with more words after it: a boulevard
    ("שדרות נורדיה", "שדרות בן גוריון 5"), not the town."""
    rest = text.strip()
    return town == "שדרות" and at <= len(text) - len(text.lstrip()) and rest.startswith("שדרות ") and len(rest.split()) > 1
