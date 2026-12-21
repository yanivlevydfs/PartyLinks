"""Cross-listing de-duplication.

The same party is often listed several times: one source has a page per promoter
(GO-OUT) or per entry time (ZYGO), and the party is sold on several platforms
(Eventer + GO-OUT, Tickchak linking to the seller). Every listing is kept - each
is a real purchase link with its own prices - but listings of one event share a
``group_id`` and exactly one of them is ``is_primary``. The API shows primaries
by default and exposes the rest as alternatives.

Two listings match when they are on the same local date and either one links to
the other's page, or all of these hold: similar normalized titles, start times
within ``max_start_gap_minutes`` and compatible locations. Titles alike once filler words go
("דרור קרן במופע סטנדאפ" / "דרור קרן") count as identical; a title whose words are all in the other's
("שומרי הדרקונים" / "שומרי הדרקונים - מחזמר הרפתקאות") matches only at the same hour and place.
"""

from __future__ import annotations

import logging
import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from decimal import Decimal
from difflib import SequenceMatcher
from itertools import combinations, product
from typing import Any
from urllib.parse import parse_qsl, unquote, urlparse
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from partylinks.config import DedupSettings
from partylinks.db import EventRow, ImageRow, TicketRow, bulk_update_by_id, utcnow
from partylinks.models import PAGE_ALIASES
from partylinks.parsing import is_site_logo
from partylinks.poster_hash import distance as poster_distance
from partylinks.venues import PLACE_LISTING

log = logging.getLogger(__name__)

_GROUP_FIELDS = (
    "group_id", "is_primary", "group_size", "group_min_price", "group_max_price",
    "group_has_free_entry", "group_entry_type", "best_listing_id", "group_free_entry_until",
)  # fmt: skip


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) else None


_KINDS = {"free": ("free",), "paid": ("paid",), "free_and_paid": ("free", "paid")}
_DATE_TOKEN = re.compile(r"\b\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?\b")
_NON_WORD = re.compile(r"[\W_]+", re.UNICODE)
_TIME_TOKEN = re.compile(r"\b\d{1,2}:\d{2}\b")
_YEAR = re.compile(r"^(?:19|20)\d\d$")
_BRAVO_SEANCE = re.compile(r"^/announce/buy/(\d+)$")
_SMARTICKET_SHOW = re.compile(r"^[^/]+\.smarticket\.co\.il/event/\d+$")  # a url_key of one Smarticket show

_NUMBER = re.compile(r"\d+")
_TEXT_LINK = r"https?://[^\s\"'<>)\]]+"  # PostgreSQL regex: the first link in a description


@dataclass
class _Listing:
    id: str
    source: str
    title_key: str
    start: datetime | None
    lat: float | None
    lng: float | None
    venue_slug: str | None
    city: str | None
    kinds: frozenset[str]
    numbers: frozenset[str]
    url_key: str
    links_to: str | None
    tiers: int
    first_seen: datetime
    min_price: Decimal | None
    max_price: Decimal | None
    entry_type: str
    has_free_entry: bool
    free_entry_until: datetime | None = None
    sold_out: bool = False
    closed: bool = False  # tiers, none on sale now (every one closed or past its sale end): a stale copy
    core: frozenset[str] = frozenset()  # title words without filler ("מופע", "חנוכה")
    timed: bool = True  # False: the source gave only the date
    abroad: bool = False
    house_numbers: frozenset[str] = frozenset()
    named_link: tuple[str, str] | None = None  # (box office host, title_key) of a link to a show by its name
    aliases: frozenset[str] = frozenset()  # url_keys of its other addresses on its site (models.PAGE_ALIASES)
    refers: str | None = None  # the first link in its text: "למידע מלא: https://www.herzliya.muni.il/events/14246/"  # numbers in the address ("Ben Gurion Blvd 32" / "בן גוריון 32")
    place: bool = False  # a place's daily card (venues.PLACE_LISTING): never fronts a group
    club: tuple[str, ...] = ()  # a club's daily card: its name's words ("Reading 3" -> ("reading",))
    night: tuple[str, ...] = ()  # a music event: its venue's and title's words in order, to find a club's name in
    morning_copy: bool = False  # its morning hour is another listing's night (Deduplicator._morning_copies)
    poster: str | None = None  # its artwork's pHash (poster_hash.py), when dedup.poster_match is on
    dance: bool = False  # electronic dance (dedup.dance_genres): a club night, whose sites give doors or party hour
    other_title: str = ""  # title_key of its title in another language (extra.title_en), when it differs
    seller_copy: bool = False  # a guide's copy of one seller listing it links (Deduplicator._seller_copies)
    show_page: str = ""  # the Smarticket show page it links, by id or by name (Deduplicator._show_pages)


def _pages(item: _Listing) -> frozenset[str]:
    """Every url_key of the listing's own page: its url and its aliases."""
    return item.aliases | {item.url_key} if item.url_key else item.aliases


def title_key(title: str | None, stopwords: set[str]) -> str:
    """Title reduced to its words: no dates (22.10), emojis, punctuation or stopwords; sorted. A name followed
    by its own Latin spelling ("נסרין NASRIN") is the Hebrew name alone: another site writes only that."""
    text = _DATE_TOKEN.sub(" ", (title or "").lower())
    words = [w for w in _NON_WORD.sub(" ", text).split() if w not in stopwords and not w.isdigit()]
    hebrew = [w for w in words if _HEBREW_WORD.match(w)]
    latin = [w for w in words if _LATIN_WORD.match(w)]
    if hebrew and latin and len(hebrew) + len(latin) == len(words) and _spell_alike(hebrew, latin):
        words = hebrew
    return " ".join(sorted(set(words)))


_HEBREW_WORD = re.compile(r"^[א-ת]+$")
_LATIN_WORD = re.compile(r"^[a-z]+$")
# One consonant skeleton for both scripts: vowel letters (אהוי"ע, a e i o u y w h) go, and what one sound is
# written as in either folds into one letter (כ ק ח "ch" "kh" "c" "q" -> k, צ ז "tz" "ts" -> z, פ "f" "ph" -> p).
_HEBREW_SOUNDS = str.maketrans("אהויעבגדזחטכךלמםנןסצץפףקרשת", "_____bgdzktkklmmnnszzppkrst")
_LATIN_DIGRAPHS = (("sh", "s"), ("ch", "k"), ("kh", "k"), ("ck", "k"), ("ph", "p"), ("th", "t"), ("tz", "z"), ("ts", "z"))  # fmt: skip
_LATIN_SOUNDS = str.maketrans("aeiouywhvcqfjx", "________bkkpgk")
_REPEATS = re.compile(r"(.)\1+")
_SPELLING_LIKENESS = 0.8  # a 5-letter skeleton may differ in one letter; shorter ones must be equal


def _skeletons(hebrew: str, latin: str) -> tuple[str, str]:
    """The consonant skeletons of a Hebrew and a Latin spelling (_HEBREW_SOUNDS, _LATIN_SOUNDS)."""
    he = hebrew.translate(_HEBREW_SOUNDS).replace("_", "")
    la = latin
    for digraph, sound in _LATIN_DIGRAPHS:
        la = la.replace(digraph, sound)
    la = la.translate(_LATIN_SOUNDS).replace("_", "")
    return _REPEATS.sub(r"\1", he), _REPEATS.sub(r"\1", la)


def _spell_alike(hebrew: list[str], latin: list[str]) -> bool:
    """The Latin words are the Hebrew ones spelled out ("נסרין" / "nasrin": n-s-r-n both), not a translation."""
    he, la = _skeletons("".join(hebrew), "".join(latin))
    return min(len(he), len(la)) >= 3 and SequenceMatcher(None, he, la).ratio() >= _SPELLING_LIKENESS


def _sounds_alike(x: str, y: str) -> bool:
    """A short name in two scripts with the very same consonants ("omiki" / "אומיקי": m-k both): 4+ letters each.
    Only beside other matched words (Deduplicator._same_name); _spell_alike wants 3+ consonants alone."""
    he, la = (x, y) if _HEBREW_WORD.match(x) else (y, x)
    if not (_HEBREW_WORD.match(he) and _LATIN_WORD.match(la)) or min(len(he), len(la)) < 4:
        return False
    a, b = _skeletons(he, la)
    return len(a) >= 2 and a == b


def _hall_words(slug: str | None) -> set[str]:
    """A venue slug's words without numbers: "רידינג-3" -> {"רידינג"}, "רדינג3" -> {"רדינג"}."""
    return {w for w in (re.sub(r"\d", "", part) for part in (slug or "").split("-")) if w}


def _halls_alike(a: str | None, b: str | None) -> bool:
    """One hall by name in two spellings: every word of each alike a word of the other (_words_alike): "רדינג3",
    "רידינג", "רידינג-3" and "reading-3" are one hall; "moonchild-מון-צ-ילד" is another."""
    x, y = _hall_words(a), _hall_words(b)
    return (
        bool(x and y)
        and all(any(_words_alike(w, v) for v in y) for w in x)
        and all(any(_words_alike(v, w) for w in x) for v in y)
    )


_HEBREW_PREFIXES = frozenset("הבולמשכ")


def _edits_within(x: str, y: str, limit: int) -> bool:
    """Whether x becomes y in at most ``limit`` one-letter edits (Levenshtein; title words are short)."""
    if abs(len(x) - len(y)) > limit:
        return False
    previous = list(range(len(y) + 1))
    for i, cx in enumerate(x, 1):
        current = [i]
        for j, cy in enumerate(y, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (cx != cy)))
        if min(current) > limit:
            return False
        previous = current
    return previous[-1] <= limit


def _words_alike(x: str, y: str) -> bool:
    """One title word written two ways: a Hebrew prefix letter ("הנוסטלגיה" / "נוסטלגיה"), one letter in five
    ("סוויסה" / "סויסה"), or one name in two scripts ("asael" / "אסאל", _spell_alike)."""
    if x == y:
        return True
    short, long_ = (x, y) if len(x) <= len(y) else (y, x)
    if len(long_) == len(short) + 1 and long_[0] in _HEBREW_PREFIXES and long_[1:] == short and len(short) >= 3:
        return True
    if len(short) >= 5 and _edits_within(x, y, len(long_) // 5):
        return True
    he, la = (x, y) if _HEBREW_WORD.match(x) else (y, x)
    return bool(_HEBREW_WORD.match(he) and _LATIN_WORD.match(la)) and _spell_alike([he], [la])


def title_numbers(title: str | None) -> frozenset[str]:
    """Numbers that tell variants apart ("גילאי 4-6" / "7-9", "Part 1" / "Part 2"); not dates, hours or years."""
    text = _TIME_TOKEN.sub(" ", _DATE_TOKEN.sub(" ", (title or "").lower()))
    return frozenset(w for w in _NON_WORD.sub(" ", text).split() if w.isdigit() and not _YEAR.match(w))


_EVENTER_EVENT = re.compile(r"/events?/([^/]+)")
_EVENTBUZZ_SHORT = re.compile(r"/([a-z0-9][a-z0-9_-]*)")
# Smarticket box offices under a venue's own host: "tickets.friends-hist.co.il/<name>?id=19990" (OGO's link) is its
# "/event/19990" (the `friendshist` listing, 13.12.2026).
_SMARTICKET_WHITE_LABELS = frozenset({"tickets.friends-hist.co.il"})


def _smarticket(host: str) -> bool:
    """A Smarticket box office's host: "<tenant>.smarticket.co.il" or a venue's own white label."""
    return host.endswith(".smarticket.co.il") or host in _SMARTICKET_WHITE_LABELS


def url_key(url: str | None) -> str:
    if not url:
        return ""
    try:
        parsed = urlparse(url)
    except ValueError:  # "https://[..." in a description's text: no page at all
        return ""
    # Id params name the page on query-routed sites (MainItemPage.aspx?ItemID=...): without them every
    # tel-aviv.gov.il item shares one key and a link to one of them merges the whole day. Tracking params go.
    ids = sorted(
        f"{k.lower()}={v}" for k, v in parse_qsl(parsed.query)
        if k.lower().endswith("id") and not k.lower().endswith(("clid", "clkid")) and not k.lower().startswith("utm_")
    )  # fmt: skip
    query = "?" + "&".join(ids) if ids else ""
    host, path = parsed.netloc.lower().removeprefix("www."), parsed.path.rstrip("/").lower()
    # One page under other spellings: a Smarticket show is "/event/4833" and "/<name>?id=4833"; Bravo's
    # white labels (ru.kupatbravo.co.il, makore.kartisim.co.il) sell one seance id under their own hosts.
    if _smarticket(host) and (show := dict(parse_qsl(parsed.query)).get("id", "")).isdigit():
        return f"{host}/event/{show}"
    # An Eventbuzz page is "/lp/event/<slug>" and its short link "/<slug>" (Bonire's and OGO's links to Hasimta's
    # "מעגל שני" seances, 13.12.2026).
    if host == "eventbuzz.co.il" and (short := _EVENTBUZZ_SHORT.fullmatch(path)):
        return f"{host}/lp/event/{short.group(1)}"
    # An Eventer event is "eventer.co.il/<code>" and "eventer.co.il/events/<code>" (OGO's link to RISING DUST's
    # "yxs4f", 29.11.2026).
    if host == "eventer.co.il" and (eventer := _EVENTER_EVENT.match(path)):
        return f"{host}/{eventer.group(1)}"
    if bravo := _BRAVO_SEANCE.match(path):
        return f"kupatbravo.co.il/announce/buy/{bravo.group(1)}"
    # A PRES presentation: Kupat's own link "/booking/features/<show>?prsntId=<id>" is its "/order/<id>".
    if path.startswith("/booking/features/") and (prsnt := dict(parse_qsl(parsed.query)).get("prsntId", "")).isdigit():
        return f"{host}/order/{prsnt}"
    return f"{host}{path}{query}"


_LANGUAGE_PREFIX = re.compile(r"(?:en|he|ar|ru)/")


def page_key(url: str | None) -> str:
    """``url_key`` without a language prefix on the path: chillz.com/en/<slug> and chillz.com/he/<slug> are one
    page (gototlv's guide links the English page, Nov 2026)."""
    key = url_key(url)
    host, slash, path = key.partition("/")
    return f"{host}/{path[3:]}" if slash and _LANGUAGE_PREFIX.match(path) else key


def named_link(url: str | None, stopwords: set[str]) -> tuple[str, str] | None:
    """A link to a Smarticket show by its name, not its id: OGO's "tlv-citymuseum.smarticket.co.il/סיור_עיר_על_פני_מים_סוערים"
    for the museum's "/event/7888". (host, title_key of the name), so it can find the show it names."""
    try:
        parsed = urlparse(url or "")
    except ValueError:
        return None
    host, path = parsed.netloc.lower().removeprefix("www."), unquote(parsed.path).strip("/")
    if not _smarticket(host) or not path or "/" in path or "id" in dict(parse_qsl(parsed.query)):
        return None
    name = title_key(path.replace("_", " "), stopwords)
    return (host, name) if len(name.split()) >= 3 else None


_EARTH_M = 6_371_000  # the haversine's radius


def _distance_m(a: _Listing, b: _Listing) -> float | None:
    if None in (a.lat, a.lng, b.lat, b.lng):
        return None
    lat1, lng1, lat2, lng2 = map(math.radians, (a.lat, a.lng, b.lat, b.lng))  # type: ignore[arg-type]
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return _EARTH_M * 2 * math.asin(math.sqrt(h))


class Deduplicator:
    def __init__(self, settings: DedupSettings, timezone: str = "Asia/Jerusalem") -> None:
        self.settings = settings
        self._tz = ZoneInfo(timezone)
        self._stopwords = {w.lower() for w in settings.title_stopwords}
        self._priority = {name: rank for rank, name in enumerate(settings.source_priority)}
        self._promoter_pages = set(settings.promoter_page_sources)
        self._kind = {g: kind for kind, genres in settings.kinds.items() for g in genres}
        self._filler = {w.lower() for w in settings.title_filler}
        self._box_offices = set(settings.box_office_sources)
        self._guides = set(settings.guide_sources)
        self._city_pages = set(settings.place_sources)
        self._tenants = set(settings.tenant_sources)
        self._kind_pairs = [tuple(p) for p in settings.compatible_kinds if len(p) == 2]
        self._club_genres = set(settings.club_genres)
        self._dance_genres = set(settings.dance_genres)
        # Never a one-word name on its own: kinds of event and the genres' names ("techno" in "techno party").
        self._one_name_stop = {w.lower() for w in settings.one_name_stopwords} | {
            g.replace("_", " ") for genres in settings.kinds.values() for g in genres
        }
        # The day's word weights (_day_weights), for the weighted titles and the poster rule.
        self._idf: dict[str, float] = {}
        self._venue_df: dict[tuple[str, str], int] = {}
        self._generic_posters: frozenset[str] = frozenset()

    def _distinctive(self, core: frozenset[str]) -> bool:
        """Enough of a name to match on alone: "דרור קרן", not "techno"."""
        s = self.settings
        return len(core) >= s.subset_min_words and sum(map(len, core)) >= s.subset_min_chars

    def _ratio(self, a: _Listing, b: _Listing, floor: float = 0.0) -> float:
        """Title likeness; 1.0 when the titles differ only in filler words. Below ``floor``: 0.0, cheaply."""
        if a.core == b.core and self._distinctive(a.core):
            return 1.0
        la, lb = len(a.title_key), len(b.title_key)
        if 2 * min(la, lb) < floor * (la + lb):  # real_quick_ratio without building the matcher's index
            return 0.0
        m = SequenceMatcher(None, a.title_key, b.title_key)
        if m.quick_ratio() < floor:
            return 0.0
        return m.ratio()

    def _subset(self, a: _Listing, b: _Listing) -> bool:
        """One box office adds words to the name ("שומרי הדרקונים" / "+ מחזמר הרפתקאות"): one event only at
        the same hour (or date, untimed), at the same spot or venue, of a shared kind. A multi-hall venue's
        other shows at that hour have other names, so they never pass."""
        small, big = (a.core, b.core) if len(a.core) <= len(b.core) else (b.core, a.core)
        if not small < big or (a.kinds and b.kinds and not a.kinds & b.kinds):
            return False
        if not self._distinctive(small):
            return self._one_name(a, b, small)
        s = self.settings
        if a.timed and b.timed and a.start and b.start and abs((a.start - b.start).total_seconds()) > s.subset_max_start_gap_minutes * 60:
            return False
        distance = _distance_m(a, b)
        if distance is not None:
            return distance <= s.max_distance_meters
        return bool(a.venue_slug) and a.venue_slug == b.venue_slug

    def _one_name(self, a: _Listing, b: _Listing, small: frozenset[str]) -> bool:
        """A one-word name ("DARWISH") inside a guide's long title ("DARWISH – THURSDAY MOON במונצ׳יילד נמל תל
        אביב – 3.12", Plus Party, 29.11.2026): one event only at the very same minute, at one spot (or one hall by
        name when a pin is off), in one city, both with a kind and one shared; never films, never a kind's word."""
        s = self.settings
        word = next(iter(small), "")
        if len(small) != 1 or len(word) < s.one_name_min_chars or word in self._one_name_stop:
            return False
        if not (a.timed and b.timed and a.start is not None and b.start is not None):
            return False
        same_hall = bool(a.venue_slug) and a.venue_slug == b.venue_slug
        if a.start != b.start:
            # One party at one hall by name on two sites, one giving the doors and the other the set ("Darco" at
            # 21:00 / "DARCO • OFF GRID • WED 02.12" at 22:00, Kuli Alma, bonire and Eventer, 2.12.2026).
            gap = abs((a.start - b.start).total_seconds())
            if not (same_hall and a.source != b.source and "music" in a.kinds & b.kinds and gap <= s.party_max_start_gap_minutes * 60):
                return False
        if not a.city or a.city != b.city or "cinema" in a.kinds | b.kinds:
            return False
        if not (a.kinds and b.kinds):
            # A venue's own listing often has no kind ("nightclubs" only): one night still when both name the same
            # hall and the same number ("INSOMNIA #26" / "INSOMNIA #26 WE FIGHT FIRE WITH FIRE / GAGARIN TLV", Gagarin
            # and Selector, 1.12.2026: two cards, one without a picture).
            return same_hall and bool(a.numbers & b.numbers)
        distance = _distance_m(a, b)
        return distance is not None and distance <= s.max_distance_meters or bool(a.venue_slug) and a.venue_slug == b.venue_slug

    def same_event(self, a: _Listing, b: _Listing, shared_urls: frozenset[str] = frozenset()) -> bool:
        """Name, date, hour, place and kind must all agree; in doubt two listings stay apart."""
        if self._contradict(a, b, kinds=False):
            return False
        if self._by_rules(a, b, shared_urls) or self._one_hall_night(a, b):
            return True
        # One site's Hebrew title, another's English one, the first site keeping the English too (Secret Tel Aviv's
        # app "מצעד הגאווה בתל אביב 2027", extra.title_en "Tel Aviv Pride 2027", and secrettelaviv.com's page; 5.12.2026).
        if a.other_title and self._by_rules(self._titled(a), b, shared_urls):
            return True
        if b.other_title and self._by_rules(a, self._titled(b), shared_urls):
            return True
        # Off by default (dedup.weighted_titles, dedup.poster_match): measured, then the owner decides.
        return self._weighted_title_match(a, b) or self._poster_match(a, b)

    def _titled(self, item: _Listing) -> _Listing:
        """The listing under its title in the other language (other_title)."""
        return replace(item, title_key=item.other_title, core=frozenset(item.other_title.split()) - self._filler, other_title="")

    def _by_rules(self, a: _Listing, b: _Listing, shared_urls: frozenset[str]) -> bool:
        """same_event's rules (links, then titles), for two listings nothing contradicts."""
        if self._night_typo(a, b):
            return True
        # A page several listings share (a site's generic "central" page) is not one event's page.
        # Tzkrti's "/en/checkout/5017" is also its "/en/event/1012-krysmas-markt-hyfa", the page OGO links.
        if a.links_to and a.links_to in _pages(b) and a.links_to not in shared_urls:
            return True
        if b.links_to and b.links_to in _pages(a) and b.links_to not in shared_urls:
            return True
        # Two guides sending to one box office page ("Eric Clapton Special" / "מחווה לאריק קלפטון"): one show.
        if a.links_to and a.links_to == b.links_to and a.source != b.source and a.links_to not in shared_urls:
            return True
        # Its text sends readers to the other's page (Herzliya's community centres: "מדע על הבר" at 19:30,
        # its text linking the city's page of the 20:00 talk): one event.
        if a.refers and a.refers == b.url_key and b.url_key not in shared_urls and self._site(a) != self._site(b):
            return True
        if b.refers and b.refers == a.url_key and a.url_key not in shared_urls and self._site(a) != self._site(b):
            return True
        if (a.named_link or b.named_link) and (self._names_the_show(a, b) or self._names_the_show(b, a)):
            return True
        if not a.title_key or not b.title_key:
            return False
        ratio = self._ratio(a, b, self.settings.title_similarity)
        if ratio < self.settings.title_similarity:
            return self._subset(a, b) or self._shared_name(a, b)
        if self._other_kind(a, b, ratio):
            return False
        if self._same_hall(a, b, ratio) or self._city_page(a, b, ratio) or self._same_title_and_minute(a, b):
            return True
        distance = _distance_m(a, b)
        if distance is not None:
            if distance <= self.settings.max_distance_meters:
                return True
            s = self.settings
            gap = abs((a.start - b.start).total_seconds()) if a.start and b.start else None
            window = s.party_max_start_gap_minutes if self._party(a, b, ratio) else s.strong_max_start_gap_minutes
            return (
                gap is not None
                and gap <= window * 60
                and ratio >= s.strong_title_similarity
                and distance <= s.strong_max_distance_meters
            )
        if a.venue_slug and b.venue_slug:
            return a.venue_slug == b.venue_slug
        # No coordinates or venue on one side: a city is too coarse for "שעת סיפור" at two libraries, so
        # only a near-identical title of 3+ words at the same hour, in the same city or as a promoter
        # site's own copies (GO-OUT's page per promoter often has no place at all).
        s = self.settings
        return (
            (bool(a.city and a.city == b.city) or a.source == b.source and a.source in self._promoter_pages)
            and ratio >= s.strong_title_similarity and len(a.title_key.split()) >= 3
            and a.start is not None and b.start is not None
            and abs((a.start - b.start).total_seconds()) <= s.strong_max_start_gap_minutes * 60
        )  # fmt: skip

    def _same_name(self, a: _Listing, b: _Listing) -> bool:
        """One name, maybe in two scripts: near-identical titles (strong_title_similarity), or every word of the
        shorter title alike a word of the other (_words_alike, or a short name's consonants: "omiki" / "אומיקי"),
        2+ words, one of 5+ letters. "OMIKI: CROSSOVER • READING 3 TLV" is "קרוסאובר | CROSSOVER - אומיקי
        ברידינג 3 תל אביב" and "אומיקי ברידינג 3 · CROSSOVER"; "OMIKI: SOLO" is not."""
        s = self.settings
        if a.title_key and b.title_key and self._ratio(a, b, s.strong_title_similarity) >= s.strong_title_similarity:
            return True
        small, big = (a.core, b.core) if len(a.core) <= len(b.core) else (b.core, a.core)
        if len(small) < 2 or max(map(len, small)) < 5:
            return False
        left, typo, exact_long = set(big), None, False
        for word in sorted(small):
            other = word if word in left else next(
                (w for w in sorted(left) if _words_alike(word, w) or _sounds_alike(word, w)), None
            )  # fmt: skip
            if other is None and typo is None and len(word) >= 4:
                # One short name off by a letter beside an exact long word: "MIKI: CROSSOVER" on Zygo and its copies
                # for "OMIKI: CROSSOVER" (production, 4.12.2026). _words_alike wants 5+ letters for that alone.
                typo = other = next((w for w in sorted(left) if len(w) >= 4 and _edits_within(word, w, 1)), None)
            if other is None:
                return False
            exact_long = exact_long or (word == other and len(word) >= 5)
            left.discard(other)
        return typo is None or exact_long

    def _dance_night(self, a: _Listing, b: _Listing, dance: bool) -> bool:
        """One club night on two listings up to party_doors_max_start_gap_minutes apart: one site gives the doors
        (Muzi's 20:30), another the party (GO-OUT's 22:30; OMIKI at Reading 3, 28.1.2027). Music and nothing else,
        electronic dance (``dance``: dance_genres on a listing of the two groups), one city, one name. Only no
        contradiction: joining still needs a match (_one_hall_night, or the place rules)."""
        s = self.settings
        if not dance or a.abroad or b.abroad or a.place or b.place:
            return False
        if not (a.timed and b.timed and a.start is not None and b.start is not None):
            return False
        if (a.kinds | b.kinds) - {"music"}:  # a guide's copy may have no kind: ``dance`` comes from its group
            return False
        if abs((a.start - b.start).total_seconds()) > s.party_doors_max_start_gap_minutes * 60:
            return False
        return bool(a.city) and a.city == b.city and self._same_name(a, b)

    def _one_hall_night(self, a: _Listing, b: _Listing) -> bool:
        """Two sites' listings of one club night (_dance_night): at one hall, one venue by name ("רדינג3" / "רידינג
        3", OGO's pin 2.7 km off) or one spot (max_distance_meters), doors or party hour; or at one hour
        (strong_max_start_gap_minutes) where one site put the wrong hall: another hall within
        strong_max_distance_meters (Zygo's Moonchild page for Reading's party, 690 m), or no hall and a city's pin
        under a near-identical title."""
        s = self.settings
        if self._site(a) == self._site(b) or not self._dance_night(a, b, a.dance or b.dance):
            return False
        if a.venue_slug and (a.venue_slug == b.venue_slug or _halls_alike(a.venue_slug, b.venue_slug)):
            return True
        distance = _distance_m(a, b)
        if distance is not None and distance <= s.max_distance_meters:
            return True
        sa, sb = a.start, b.start  # set: _dance_night wants both timed
        if sa is None or sb is None or abs((sa - sb).total_seconds()) > s.strong_max_start_gap_minutes * 60:
            return False
        if distance is not None and distance <= s.strong_max_distance_meters:
            return True
        return not (a.venue_slug and b.venue_slug) and self._ratio(a, b) >= s.strong_title_similarity

    def _one_spot_and_hour(self, a: _Listing, b: _Listing) -> bool:
        """One spot (max_distance_meters, or one venue by name whatever the pins say) and one hour: within
        strong_max_start_gap_minutes, a party on two sites within party_max_start_gap_minutes."""
        s = self.settings
        if not (a.timed and b.timed and a.start is not None and b.start is not None) or a.place or b.place:
            return False
        party = a.source != b.source and "music" in a.kinds & b.kinds
        window = s.party_max_start_gap_minutes if party else s.strong_max_start_gap_minutes
        if abs((a.start - b.start).total_seconds()) > window * 60:
            return False
        if a.venue_slug and a.venue_slug == b.venue_slug:
            return True
        distance = _distance_m(a, b)
        return distance is not None and distance <= s.max_distance_meters

    def _weighted_title_match(self, a: _Listing, b: _Listing) -> bool:
        """Two sites naming one show their own way, at one spot and hour (dedup.weighted_titles)."""
        s = self.settings
        if not s.weighted_titles or not (a.core and b.core) or self._site(a) == self._site(b):
            return False  # one site's two pages at one hour are two events: "Module: BI Strategy" / "Module: Scrum"
        if not self._one_spot_and_hour(a, b):
            return False
        dice, inside, rare = self.title_weights(a, b)
        if rare < s.weighted_title_min_rare:
            return False
        # Other kinds part them as _contradict does (by the plain likeness): groups would not join anyway.
        if self._other_kind(a, b):
            return False
        return dice >= s.weighted_title_similarity or inside >= s.weighted_title_containment

    def _poster_match(self, a: _Listing, b: _Listing) -> bool:
        """One flyer, one date, one city, one hour and half the name's weight shared (dedup.poster_match)."""
        s = self.settings
        if not s.poster_match or not (a.poster and b.poster) or a.place or b.place or self._site(a) == self._site(b):
            return False
        if a.poster in self._generic_posters or b.poster in self._generic_posters:
            return False
        if not (a.city and a.city == b.city and a.timed and b.timed and a.start is not None and b.start is not None):
            return False
        if abs((a.start - b.start).total_seconds()) > s.strong_max_start_gap_minutes * 60:
            return False
        if poster_distance(a.poster, b.poster) > s.poster_max_distance:
            return False
        dice, inside, rare = self.title_weights(a, b)
        if rare < s.weighted_title_min_rare or max(dice, inside) < s.poster_min_title_similarity:
            return False
        return not self._other_kind(a, b)

    def _day_weights(self, listings: list[_Listing]) -> None:
        """The day's word weights: a word found at few of the day's places weighs much (IDF over places, a venue
        or else a city: one show that ten sites copy, each naming it its own way, counts once), and less again
        for each other hour at its venue whose name holds it ("תיאטרון הקאמרי", "מדובב", "קומדי בר"). And the
        day's generic posters: one site's one picture on two of its listings under other names (a venue's stock
        picture)."""
        places: defaultdict[str, set[str]] = defaultdict(set)  # word -> places
        hours: defaultdict[tuple[str, str], set[datetime | None]] = defaultdict(set)  # (venue, word) -> hours
        for item in listings:
            place = item.venue_slug or item.city or ""
            for word in item.core:
                places[word].add(place)
                if item.venue_slug:
                    hours[item.venue_slug, word].add(item.start)
        total = len({item.venue_slug or item.city or "" for item in listings if item.core})
        self._idf = {w: math.log(1 + total / len(p)) for w, p in places.items()}
        self._venue_df = {key: len(h) for key, h in hours.items() if len(h) > 1}
        names: defaultdict[tuple[str, str], set[str]] = defaultdict(set)
        for item in listings:
            if item.poster and item.title_key:
                names[self._site(item), item.poster].add(item.title_key)
        self._generic_posters = frozenset(poster for (_, poster), titles in names.items() if len(titles) > 1)

    def _weight(self, item: _Listing, word: str) -> float:
        """A title word's weight for this listing: its day IDF, shared among its venue's names; its venue's own
        name in the title ("אדום - תיאטרון תמונע" at "תיאטרון-תמונע") weighs a fifth."""
        weight = self._idf.get(word, 1.0)
        if item.venue_slug:
            weight /= self._venue_df.get((item.venue_slug, word), 1)
            if word in item.venue_slug.split("-"):
                weight /= 5
        return weight

    def title_weights(self, a: _Listing, b: _Listing) -> tuple[float, float, float]:
        """(weighted Dice, the lighter title's share found in the other, the heaviest shared word's weight) of
        two titles' words without filler. Words match when equal, when one is the other with a Hebrew prefix
        letter ("הנוסטלגיה" / "נוסטלגיה"), when 5+ letters long and one letter in five apart ("סוויסה" /
        "סויסה"), or when one spells the other in the other script ("rose" / "רוז")."""
        wa = {w: self._weight(a, w) for w in a.core}
        wb = {w: self._weight(b, w) for w in b.core}
        total_a, total_b = sum(wa.values()), sum(wb.values())
        if not total_a or not total_b:
            return 0.0, 0.0, 0.0
        left = dict(wb)
        shared, rare = 0.0, 0.0
        for word, weight in sorted(wa.items(), key=lambda kv: -kv[1]):
            other = word if word in left else next((w for w in left if _words_alike(word, w)), None)
            if other is None:
                continue
            matched = min(weight, left.pop(other))
            shared += matched
            rare = max(rare, matched)
        return 2 * shared / (total_a + total_b), shared / min(total_a, total_b), rare

    @staticmethod
    def _names_the_show(a: _Listing, b: _Listing) -> bool:
        """A links to B's box office by B's very name, at B's very minute: one show whatever A's pin says (OGO
        put the City Museum's tours at the Tel Aviv Museum of Art, 1.6 km off, Nov 2026). The minute tells
        one name's sessions apart (the opening at 09:00 and at 10:00)."""
        return (
            a.named_link is not None and b.url_key.startswith(a.named_link[0] + "/")
            and a.named_link[1] == b.title_key
            and a.timed and b.timed and a.start is not None and a.start == b.start
        )  # fmt: skip

    def _same_hall(self, a: _Listing, b: _Listing, ratio: float) -> bool:
        """One venue by name, at the same hour, under a near-identical title: one show whatever a site's map
        pin says (a pin 96 km off kept "דרים סטייג'" in Holon apart from its other sites)."""
        s = self.settings
        return (
            bool(a.venue_slug) and a.venue_slug == b.venue_slug and ratio >= s.strong_title_similarity
            and a.timed and b.timed and a.start is not None and b.start is not None
            and abs((a.start - b.start).total_seconds()) <= s.strong_max_start_gap_minutes * 60
        )  # fmt: skip

    def _city_page(self, a: _Listing, b: _Listing, ratio: float) -> bool:
        """The city's own page of its event and a box office's copy: one event whatever the places say. The
        box office names the unit's default hall (Herzliya's Smarticket: "מרכז הקיימות" for a talk at a cafe
        1.5 km away), so only the name, city and hour must agree."""
        s = self.settings
        return (
            (a.source in self._city_pages) != (b.source in self._city_pages)
            and bool(a.city) and a.city == b.city
            and ratio >= s.strong_title_similarity and len(a.title_key.split()) >= 3
            and a.timed and b.timed and a.start is not None and b.start is not None
            and abs((a.start - b.start).total_seconds()) <= s.strong_max_start_gap_minutes * 60
        )  # fmt: skip

    def _compatible(self, a: list[_Listing], b: list[_Listing]) -> bool:
        """Matches chain (20:00 ~ 20:50 ~ 21:40): two groups join only if no pair across them contradicts."""
        # A club night by the two groups' genres: a guide's copy often has none (OMIKI on Live Israel, 28.1.2027).
        dance = any(m.dance for m in a) or any(m.dance for m in b)
        return not any(self._contradict(x, y, dance=dance) for x in a for y in b)

    def _contradict(self, a: _Listing, b: _Listing, kinds: bool = True, dance: bool | None = None) -> bool:
        """Two listings that cannot be one event whatever links or titles say: separate sessions, hours
        apart, other numbers in the title, another city, or another kind of event. ``dance``: the two listings'
        groups are a club night (_dance_night); None: the two listings alone."""
        s = self.settings
        if dance is None:
            dance = a.dance or b.dance
        if self._sessions(a, b, dance):
            return True
        # A date-only listing (no hour) may be any of that day's sessions; _compatible keeps those apart.
        if a.timed and b.timed and a.start and b.start and abs((a.start - b.start).total_seconds()) > s.max_start_gap_minutes * 60:
            # A party's listings carry its doors / entry times (20:00 on one site, 21:30 on another); a
            # show's listings hours apart are its sessions.
            gap = abs((a.start - b.start).total_seconds())
            promoter_pages = a.source == b.source and a.source in self._promoter_pages and "music" in a.kinds | b.kinds
            if (
                (gap > s.party_max_start_gap_minutes * 60 or not (promoter_pages or self._party(a, b)))
                and not self._night_typo(a, b) and not self._dance_night(a, b, dance)
            ):  # fmt: skip
                return True
        if a.numbers and b.numbers and not a.numbers & b.numbers:
            return True
        if self._elsewhere(a, b):
            return True
        return kinds and self._other_kind(a, b)

    def _night_typo(self, a: _Listing, b: _Listing) -> bool:
        """One party on one date, one site at "00:50" and the others at "23:50": only an hour just after
        midnight and one just before the next can lie this far apart within a date. The name must match."""
        if a.source == b.source or not (a.timed and b.timed and a.start and b.start) or "music" not in a.kinds | b.kinds:
            return False
        if a.abroad or b.abroad:  # "Pub Crawl" and "Pub Crawl in Malta": a tour's names are too loose
            return False
        if abs((a.start - b.start).total_seconds()) < self.settings.night_typo_min_gap_hours * 3600:
            return False
        small, big = (a.core, b.core) if len(a.core) <= len(b.core) else (b.core, a.core)
        return self._distinctive(small) and small <= big

    def _party(self, a: _Listing, b: _Listing, ratio: float | None = None) -> bool:
        """Music on two sites under a near-identical title: one party whose sites give other entry times."""
        if a.source == b.source or "music" not in a.kinds | b.kinds or self._other_kind(a, b, 0.0):
            return False
        if ratio is None:
            ratio = self._ratio(a, b)
        return ratio >= self.settings.strong_title_similarity

    def _site(self, item: _Listing) -> str:
        """The site a listing is from: a tenant's own box office for Smarticket and the like
        ("smarticket:lotus" and "smarticket:rehovot" are two venues, not one site's pages)."""
        if item.source in self._tenants:
            return item.id.split(":", 2)[1] if item.id.count(":") >= 2 else item.source
        return item.source

    def _same_title_and_minute(self, a: _Listing, b: _Listing) -> bool:
        """The same name of 3+ words, in one city, at the very same minute: one event though one site's pin is
        missing or off (OGO's "Jerusalem Blvd 19" for Bronfman) or the halls are written apart ("נאפופו" /
        "נאפופו בר אשדוד"). Not films: one film plays at one hour in two cinemas of a city."""
        return (
            a.title_key == b.title_key and len(a.title_key.split()) >= 3 and self._distinctive(a.core)
            and bool(a.city) and a.city == b.city
            and a.timed and b.timed and a.start is not None and a.start == b.start
            and "cinema" not in a.kinds | b.kinds
            and (_distance_m(a, b) is None or self._halls_agree(a, b))
        )  # fmt: skip

    def _shared_name(self, a: _Listing, b: _Listing) -> bool:
        """The city's own page and another site name one talk their own way around one name ("מדע על הבר:
        התחדשות עירונית כהזדמנות" / "הרצאה של בני פירסט: «התחדשות עירונית כהזדמנות»", Herzliya, Nov 2026):
        3+ shared distinctive words, one city, the very same minute. Two halls that are plainly two places
        ("שעת סיפור" at two libraries) stay apart unless their addresses share a house number."""
        s = self.settings
        if (a.source in self._city_pages) == (b.source in self._city_pages) or not a.city or a.city != b.city:
            return False
        shared = a.core & b.core
        if len(shared) < max(3, s.subset_min_words) or not self._distinctive(shared):
            return False
        if not (a.timed and b.timed and a.start is not None and a.start == b.start):
            return False
        if a.kinds and b.kinds and not a.kinds & b.kinds:
            return False
        two_halls = bool(a.venue_slug and b.venue_slug) and a.venue_slug != b.venue_slug and not self._halls_agree(a, b)
        return not two_halls or bool(a.house_numbers & b.house_numbers)

    @staticmethod
    def _halls_agree(a: _Listing, b: _Listing) -> bool:
        """One hall's name in the other's ("נאפופו" / "נאפופו-בר-אשדוד"), or one is only a street address
        ("jerusalem-blvd-19-tel-aviv-yafo"): nothing says these are two places."""
        x, y = set((a.venue_slug or "").split("-")) - {""}, set((b.venue_slug or "").split("-")) - {""}
        address = any(any(w.isdigit() for w in words) for words in (x, y))
        return bool(x and y) and (x <= y or y <= x or address)

    def _contains(self, a: _Listing, b: _Listing) -> bool:
        """One title's distinctive words all in the other's."""
        small, big = (a.core, b.core) if len(a.core) <= len(b.core) else (b.core, a.core)
        return self._distinctive(small) and small <= big

    def _other_kind(self, a: _Listing, b: _Listing, ratio: float | None = None) -> bool:
        """A kids' show and a lecture: genre tags are noisy, so a near-identical title still wins. A kids'
        play is a play: kinds paired in ``compatible_kinds`` never part two listings."""
        if not (a.kinds and b.kinds) or a.kinds & b.kinds:
            return False
        if any(x in a.kinds and y in b.kinds or y in a.kinds and x in b.kinds for x, y in self._kind_pairs):
            return False
        if ratio is None:
            ratio = self._ratio(a, b)
        return ratio < self.settings.strong_title_similarity

    def _sessions(self, a: _Listing, b: _Listing, dance: bool = False) -> bool:
        """One site's own pages at different hours (sessions of a workshop / show) or under other titles at
        the same hour ("לידה עד גיל שנה" / "גילאי שנה עד שלוש"): separate events. A promoter site has a page per
        promoter, so only its hours count, and only with the party window (see _contradict)."""
        if self._site(a) != self._site(b) or a.source in self._promoter_pages:
            return False
        distance = _distance_m(a, b)
        same_place = bool(a.venue_slug) and a.venue_slug == b.venue_slug or distance is not None and distance <= 1
        # A guide copies a party from each promoter page that sells it, each with its own doors time: Bonire's
        # "Darwish | Tel Aviv | 03.12" at 22:00 and 22:30 (two GO-OUT pages), Makore's at 22:30 and 23:00 under a
        # Hebrew name (29.11.2026). Music at one place within doors_gap_minutes is not sessions (a show's sessions lie an hour+ apart:
        # High LIGHT JLM at 18:30 and 19:30); joining still needs a match.
        if (
            a.source in self._guides and same_place and "music" in a.kinds | b.kinds
            and a.timed and b.timed and a.start is not None and b.start is not None
            and abs((a.start - b.start).total_seconds()) <= self.settings.doors_gap_minutes * 60
        ):  # fmt: skip
            return False
        # Its copies of one club night from each seller, with the seller's hour and hall: OGO's "OMIKI: CROSSOVER •
        # READING 3 TLV // 28.1" at 20:30 (from Muzi, at "רדינג3") and at 22:30 (from GO-OUT), Bonire's at Reading
        # and at Moonchild (28.1.2027).
        if a.source in self._guides and self._dance_night(a, b, dance):
            return False
        if a.start is not None and b.start is not None and a.start != b.start:
            # Sessions, except an evening's doors and its talk at one place under other names: OGO's "מדע על הבר"
            # at 19:30 and "מדע על הבר: התחדשות עירונית כהזדמנות" / "הרצאה של בני פירסט" at 20:00 (Nov 2026).
            # Only no contradiction: joining still needs a match. The same name at two hours stays two
            # sessions (a workshop at 14:00 and at 15:00).
            gap = abs((a.start - b.start).total_seconds())
            return not (
                same_place and a.timed and b.timed and a.core != b.core and gap <= self.settings.doors_gap_minutes * 60
            )
        # A guide's two pages of one show, one per seller, at one hour and hall: "מדיאה - תיאטרון הקאמרי" and
        # "מדיאה - עם עמוס תמם וכנרת לימוני - תיאטרון הקאמרי" (Makore, Nov 2026). One name holds the other.
        # Or its two pages of one talk under two names around one name ("מדע על הבר: התחדשות עירונית כהזדמנות" /
        # "הרצאה של בני פירסט: «התחדשות עירונית כהזדמנות»", OGO, Nov 2026): 3+ shared distinctive words.
        shared = a.core & b.core
        if same_place and a.timed and b.timed and (
            self._contains(a, b) or len(shared) >= 3 and self._distinctive(shared)
        ):
            return False
        # Its two pages of one show linking one box office page by name ("סיור עיר על פני מים סוערים" and
        # "מוזיאון העיר: עיר על פני מים סוערים", OGO, Nov 2026, under two pins): one show.
        if a.named_link is not None and a.named_link == b.named_link and a.timed and b.timed:
            return False
        # Or one page linking the show by id, the other by its name (_show_pages), at one minute: OGO's "הרצאת
        # הקתדרה: "מסך עשן" - ..." at Herzl street (".../<name>?id=95986") and "הרצאה של שחר שקלש: «..»" at Tamuz
        # ("/<name>"), 224 m apart, for Tamuz's one lecture of 1.2.2027 (kivunimb7 95986, 13.12.2026).
        if a.show_page and a.show_page == b.show_page and a.timed and b.timed:
            return False
        return a.title_key != b.title_key

    def _morning_copies(self, by_day: dict[Any, list[_Listing]]) -> None:
        """A party's copy at a morning hour beside the same party at night, that night or the one before (its local
        date's eve): a wrong hour, not a morning party (settings.morning_copy_hours). Zygo's private page of
        "PETTRA • FRIDAY TEL AVIV • 18.12" says 06:00 on the 19th, and OGO, Bonire and Popit copy it, while GO-OUT and
        eight other sites say 23:00 on the 18th (30.11.2026). The copy groups on the night's date at the night's
        hour (grouping only: the row keeps the hour its site gives), so the night's hour fronts the card."""
        s = self.settings
        for day in sorted(by_day, reverse=True):  # a copy moved to the eve is not looked at again there
            eve = day - timedelta(days=1)
            for item in [i for i in by_day[day] if self._at_hours(i, s.morning_copy_hours)]:
                nights = [
                    n for n in (*by_day.get(eve, ()), *by_day[day]) if n is not item and self._night_of(n, item)
                ]  # fmt: skip
                if not nights:
                    continue
                hour = Counter(n.start for n in nights).most_common(1)[0][0]
                night = next(n for n in nights if n.start == hour)
                item.start, item.morning_copy = hour, True
                if night in by_day.get(eve, ()):
                    by_day[day].remove(item)
                    by_day[eve].append(item)

    def _at_hours(self, item: _Listing, hours: tuple[int, int]) -> bool:
        """A timed music listing in Israel whose local hour is within ``hours`` (from, until; may wrap midnight)."""
        if not (item.timed and item.start and "music" in item.kinds) or item.abroad or item.place:
            return False
        hour, (first, until) = item.start.astimezone(self._tz).hour, hours
        return first <= hour < until if first < until else hour >= first or hour < until

    def _night_of(self, night: _Listing, copy: _Listing) -> bool:
        """``night`` is the party ``copy`` copies with a morning hour: a night hour within the gap, the same name, one
        place, no other numbers or kind."""
        s = self.settings
        if not self._at_hours(night, s.night_hours) or night.start is None or copy.start is None:
            return False
        if abs((copy.start - night.start).total_seconds()) > s.morning_copy_max_gap_hours * 3600:
            return False
        if copy.numbers and night.numbers and not copy.numbers & night.numbers or self._other_kind(copy, night):
            return False
        if self._ratio(copy, night, s.strong_title_similarity) < s.strong_title_similarity:
            return False
        distance = _distance_m(copy, night)
        if distance is not None:
            return distance <= s.strong_max_distance_meters
        same_venue = bool(copy.venue_slug) and copy.venue_slug == night.venue_slug
        return same_venue or bool(copy.city) and copy.city == night.city

    def _box_office_hours(self, listings: list[_Listing]) -> None:
        """A venue's own box office with one session of a show that day sets its hour: a guide's "14:00" for
        Shablul's 20:30 "ספיישל קלפטון" is the guide's typo, not a matinee (the venue would sell it too)."""
        sessions: dict[tuple[str, frozenset[str]], list[_Listing]] = defaultdict(list)
        for item in listings:
            if item.source in self._box_offices and item.venue_slug and item.timed and self._distinctive(item.core):
                sessions[item.venue_slug, item.core].append(item)
        for item in listings:
            own = sessions.get((item.venue_slug or "", item.core)) if item.source not in self._box_offices else None
            if own and len(own) == 1 and item.timed:
                item.start = own[0].start  # grouping only: the row keeps the hour its site gives

    def _seller_copies(self, listings: list[_Listing], shared: frozenset[str]) -> None:
        """A guide's listing linking one seller listing's own page that day (a link none of the guide's other
        listings shares), at the seller's hour or that hour in UTC, is that seller's copy: it groups at the seller's
        hour (grouping only: the row keeps the hour its site gives) and never fronts the event. Bonire's "הצ'לו
        הרומנטי" says 18:00 on 14.1.2027 and links Kupat Bravo's seance 211327, sold at 20:00 (13.12.2026): the
        guide wrote the UTC hour as Israel's."""
        pages: defaultdict[str, list[_Listing]] = defaultdict(list)
        for item in listings:
            if item.source not in self._guides:
                for key in _pages(item):
                    pages[key].append(item)
        for item in listings:
            if item.source not in self._guides or not item.links_to or item.links_to in shared:
                continue
            sellers = [s for s in pages.get(item.links_to, ()) if self._site(s) != self._site(item)]
            if len(sellers) != 1 or not item.timed:
                continue
            seller = sellers[0]
            if not seller.timed or seller.start is None or self._elsewhere(item, seller):
                continue  # a show page's one seance link names another town's seance (Bonire's /show/ rows)
            if item.numbers and seller.numbers and not item.numbers & seller.numbers or item.start is None:
                continue
            # Its hour is the seller's, or the seller's in UTC written as Israel's (2 hours early in winter, 3 in
            # summer). Any other gap may be another session the guide's link names (OGO's 17:00 copy of a play
            # linking the 20:00 seance) or doors: left to the usual rules.
            offset = seller.start.astimezone(self._tz).utcoffset()
            if item.start == seller.start or offset and seller.start - item.start == offset:
                item.start, item.seller_copy = seller.start, True

    @staticmethod
    def _show_pages(listings: list[_Listing]) -> None:
        """The Smarticket show page each listing links that day: its link's "<host>/event/<id>", or the one show of
        that host whose name its by-name link gives (named_link), when that day has exactly one."""
        by_name: defaultdict[tuple[str, str], set[str]] = defaultdict(set)
        for item in listings:
            if _SMARTICKET_SHOW.match(item.url_key) and item.title_key:
                by_name[item.url_key.split("/", 1)[0], item.title_key].add(item.url_key)
        for item in listings:
            if item.links_to and _SMARTICKET_SHOW.match(item.links_to):
                item.show_page = item.links_to
            elif item.named_link is not None and len(pages := by_name.get(item.named_link, set())) == 1:
                item.show_page = next(iter(pages))

    def _elsewhere(self, a: _Listing, b: _Listing) -> bool:
        """Other cities, not pinned within max_distance_meters (as _contradict)."""
        if not (a.city and b.city) or a.city == b.city:
            return False
        distance = _distance_m(a, b)
        return distance is None or distance > self.settings.max_distance_meters

    def _words(self, text: str) -> tuple[str, ...]:
        """Words in order, without stopwords and numbers: "Reading 3" -> ("reading",)."""
        return tuple(w for w in _NON_WORD.sub(" ", text.lower()).split() if w not in self._stopwords and not w.isdigit())

    def _club_words(self, item: _Listing, title: str | None, genres: Sequence[str] | None, venue: str | None) -> None:
        """A club's daily card gets its name's words (``club``); a music event its venue's and title's (``night``)."""
        if not self._club_genres:
            return
        if item.place:
            if self._club_genres & set(genres or []):
                item.club = self._words(title or "")
        elif "music" in item.kinds or self._club_genres & set(genres or []):
            item.night = self._words(f"{(venue or '').replace('-', ' ')} {title or ''}")

    @staticmethod
    def _names_club(club: tuple[str, ...], words: tuple[str, ...]) -> bool:
        """The club's name among the event's venue / title words: all its words ("art club" in "Art Club"), or
        the same name in the other script ("reading" / "רידינג", "ozen bar" / "אוזן בר": _spell_alike)."""
        if not club or not words:
            return False
        if set(club) <= set(words):
            return True
        latin, hebrew = all(_LATIN_WORD.match(w) for w in club), all(_HEBREW_WORD.match(w) for w in club)
        if not (latin or hebrew):
            return False
        for size in range(1, len(club) + 2):
            for i in range(len(words) - size + 1):
                window = list(words[i : i + size])
                if latin and all(_HEBREW_WORD.match(w) for w in window) and _spell_alike(window, list(club)):
                    return True
                if hebrew and all(_LATIN_WORD.match(w) for w in window) and _spell_alike(list(club), window):
                    return True
        return False

    def _club_nights(
        self, listings: list[_Listing], find: Callable[[str], str], members_of: dict[str, list[_Listing]]
    ) -> list[tuple[_Listing, str]]:
        """(club card, group root) pairs: a club's "open today" card (HappyTLV's "Reading 3", all day) on a date
        with a party at the club ("Sixx Paxx" at "רידינג", one pin) is that night's party, not one more event.
        The party must be at the club's spot (max_distance_meters, or its venue by name) and name the club in
        its venue or title: "Boiler Six" shares Reading's pin, but Reading's parties are not Boiler Six's. One
        group per card, the one most sites list (a club's two halls' parties never chain through its card)."""
        out: list[tuple[_Listing, str]] = []
        nights = [item for item in listings if item.night and item.timed]
        for club in (item for item in listings if item.club):
            if find(club.id) != club.id or len(members_of[club.id]) != 1:
                continue
            roots: set[str] = set()
            for item in nights:
                distance = _distance_m(club, item)
                at_club = (
                    distance <= self.settings.max_distance_meters
                    if distance is not None
                    else bool(club.venue_slug) and club.venue_slug == item.venue_slug
                )
                if at_club and self._names_club(club.club, item.night):
                    roots.add(find(item.id))
            if roots:
                best = min(roots, key=lambda r: (-len(members_of[r]), r))
                out.append((club, best))
        return out

    def _primary_rank(self, item: _Listing) -> tuple[Any, ...]:
        # A sold-out copy, or one whose sale is over (a page GO-OUT reuses week to week, its tiers on sale until a
        # past date), never fronts the event while another listing still sells it (FRIDAY GOAT 04.12, 30.11.2026).
        return (item.sold_out or item.closed, self._priority.get(item.source, len(self._priority)), -item.tiers, item.first_seen, item.id)

    def _group_rows(self, members: list[_Listing]) -> list[dict[str, Any]]:
        """Group id, primary flag and the best deal across all members, written to every member."""
        # The hour most of the sites agree on fronts the event, not one site's typo.
        # Only the sellers vote while one in the group gives an hour: guides copy each other, and three guides'
        # 22:00 outvoted Go-Out's and the producer's own 22:30 (JustLoveIt's Minus One NYE party, 21.12.2026).
        timed = [m for m in members if m.timed and not m.place]
        voters = [m for m in timed if m.source not in self._guides] or timed
        hours = Counter(start for _, start in {(m.source, m.start) for m in voters})
        top, votes = hours.most_common(1)[0] if hours else (None, 0)
        agreed = votes > 1 and votes * 2 > hours.total()
        # A club's "open today" card that joined the night's party never fronts it (_club_nights), nor a guide's
        # copy of a seller listing (_seller_copies: its own hour may be wrong). Nor any guide while a seller is in
        # the group: OGO's rewrite "מופע מנטליזם עם שלושה אמני מנטליזם" fronted Makefet's own "כששלושה מוחות
        # נפגשים" (18.12.2026; 5,185 coming cards had a guide's title and link over a seller's).
        primary = min(
            members,
            key=lambda m: (
                m.place, m.seller_copy, m.sold_out, not m.timed, agreed and m.start != top,
                m.source in self._guides, *self._primary_rank(m),
            ),
        )  # fmt: skip
        # A guide's free entry or ₪0 is no price while a seller in the group sells it: guides repeat other sites,
        # and a "0" there is often "no price" (Funzing's ₪330 workshop free on OGO and Tickster, 29.11.2026).
        sold = any(m.source not in self._guides and m.min_price and not m.has_free_entry for m in members)
        prices = [
            m for m in members if not (sold and m.source in self._guides and (m.has_free_entry or m.min_price == 0))
        ] or members
        # Prices and entry type of what can still be bought; a fully sold-out event keeps its own.
        selling = [m for m in prices if not (m.sold_out or m.closed)] or prices
        priced = [m for m in selling if m.min_price is not None] or [m for m in prices if m.min_price is not None]
        # A tierless listing's price far under the box office's own is a typo there, not a deal (0 = free: kept).
        tiered = [m.min_price for m in priced if m.tiers and m.min_price]
        floor = min(tiered) * Decimal(str(self.settings.secondhand_price_min_ratio)) if tiered else 0
        priced = [m for m in priced if m.tiers or not m.min_price or m.min_price >= floor] or priced
        best = min(priced, key=lambda m: (m.min_price, self._primary_rank(m))) if priced else primary
        kinds = {k for m in selling for k in _KINDS.get(m.entry_type, ())} or {
            k for m in prices for k in _KINDS.get(m.entry_type, ())
        }
        entry_type = (
            "free_and_paid" if kinds == {"free", "paid"} else next(iter(kinds)) if kinds else "unknown"
        )
        maxima = [m.max_price for m in selling if m.max_price is not None] or [
            m.max_price for m in prices if m.max_price is not None
        ]
        shared = {
            "group_id": primary.id,
            "group_size": len(members),
            "group_min_price": best.min_price,
            "group_max_price": max(maxima) if maxima else None,
            "group_has_free_entry": any(m.has_free_entry for m in prices),
            # A copy with a wrong hour has a wrong free-entry hour too.
            "group_free_entry_until": _latest_free_until([m for m in prices if not m.morning_copy] or prices),
            "group_entry_type": entry_type,
            "best_listing_id": best.id,
        }
        return [{"id": m.id, "is_primary": m.id == primary.id, **shared} for m in members]

    def regroup(self, session: Session) -> int:
        """Recompute group_id / is_primary for all events. Returns the number of merged groups."""
        merged, changed = self.plan(session)
        bulk_update_by_id(session, EventRow, changed)
        return merged

    def plan(self, session: Session) -> tuple[int, list[dict[str, Any]]]:
        """(merged groups, rows whose grouping changed): reads only, so it can run outside the write lock."""
        return self.compute(self.read(session))

    def read(self, session: Session) -> Snapshot:
        """All the grouping needs, so the caller can end the transaction before ``compute``: a pass computes for
        minutes, and a transaction idle for 30 was cut, retried and cut again, so nothing was grouped (Nov 2026)."""
        # Same input order, same groups on every pass, on any database: sorted here by code point (the
        # database's own order of text depends on its collation). Read in pages (each fetch its own short
        # statement): read whole, the busy worker took its ~220k rows slower than the 120 s statement timeout
        # (QueryCanceled, "regroup failed" in ~18 runs, 2026-11-20..22).
        rows = sorted(session.execute(
            select(
                EventRow.id, EventRow.source, EventRow.title, EventRow.local_date, EventRow.start_at,
                EventRow.latitude, EventRow.longitude, EventRow.venue_slug, EventRow.city, EventRow.url, EventRow.extra,
                EventRow.genres, EventRow.first_seen_at, EventRow.min_price, EventRow.max_price, EventRow.entry_type,
                EventRow.has_free_entry, EventRow.free_entry_until, EventRow.is_listed, EventRow.is_sold_out,
                EventRow.time_known, EventRow.country, EventRow.address,
                func.substring(EventRow.description, _TEXT_LINK).label("text_link"),  # in the database: no whole texts read
            ).execution_options(yield_per=5000)
        ), key=lambda r: r.id)  # fmt: skip
        current = {
            r.id: tuple(r[1:])
            for r in session.execute(
                select(EventRow.id, *(getattr(EventRow, c) for c in _GROUP_FIELDS)).execution_options(yield_per=5000)
            )
        }
        posters = _posters(session, self._tz) if self.settings.poster_match else {}
        return Snapshot(rows, _tier_counts(session), current, _closed(session), posters)

    def compute(self, snapshot: Snapshot) -> tuple[int, list[dict[str, Any]]]:
        """(merged groups, rows whose grouping changed) from ``read``'s snapshot; no database needed."""
        merged, updates = self.group(snapshot.rows, snapshot.tier_counts, snapshot.closed, snapshot.posters)
        # Write only rows whose grouping changed: short writer lock, no churn, no deadlocks.
        changed = [
            u for u in updates
            if (now := snapshot.current.get(u["id"])) is not None and now != tuple(u[c] for c in _GROUP_FIELDS)
        ]  # fmt: skip
        log.debug("dedup: %d listings, %d merged groups, %d rows changed", len(snapshot.rows), merged, len(changed))
        return merged, changed

    def group(
        self,
        rows: Sequence[Any],
        tier_counts: dict[str, int],
        closed: frozenset[str] = frozenset(),
        posters: dict[str, str] | None = None,
    ) -> tuple[int, list[dict[str, Any]]]:
        """(merged groups, every row's grouping) of the rows ``read`` gives; ``posters``: listing id -> its
        artwork's pHash (dedup.poster_match)."""
        by_day: dict[Any, list[_Listing]] = defaultdict(list)
        updates: list[dict[str, Any]] = []
        for r in rows:
            extra = r.extra if isinstance(r.extra, dict) else {}
            # Bars' happy hours share a title pattern and a street: only links can join them, never titles.
            title = "" if extra.get(PLACE_LISTING) else title_key(r.title, self._stopwords)
            other = title_key(en, self._stopwords) if title and (en := _str(extra.get("title_en"))) else ""
            listing = _Listing(
                id=r.id, source=r.source, title_key=title, start=r.start_at,
                lat=r.latitude, lng=r.longitude, venue_slug=r.venue_slug, city=r.city, url_key=url_key(r.url),
                kinds=frozenset(self._kind[g] for g in r.genres or [] if g in self._kind),
                numbers=frozenset() if extra.get(PLACE_LISTING) else title_numbers(r.title),
                links_to=url_key(_str(extra.get("purchase_url"))) or None,
                tiers=tier_counts.get(r.id, 0), first_seen=r.first_seen_at,
                min_price=r.min_price, max_price=r.max_price, entry_type=r.entry_type,
                has_free_entry=r.has_free_entry, free_entry_until=r.free_entry_until, sold_out=bool(r.is_sold_out), closed=r.id in closed,
                core=frozenset(title.split()) - self._filler, timed=r.time_known is not False, abroad=bool(r.country),
                house_numbers=frozenset(_NUMBER.findall(r.address or "")),
                refers=url_key(r.text_link) or None,
                aliases=frozenset(
                    k for u in extra.get(PAGE_ALIASES) or [] if isinstance(u, str) and (k := url_key(u))
                ),
                named_link=named_link(_str(extra.get("purchase_url")), self._stopwords),
                place=bool(extra.get(PLACE_LISTING)),
                poster=posters.get(r.id) if posters else None,
                dance=bool(self._dance_genres & set(r.genres or [])),
                other_title="" if other == title else other,
            )  # fmt: skip
            self._club_words(listing, r.title, r.genres, r.venue_slug)
            # An unlisted row stands alone: as a group's primary it would hide its listed copies.
            if r.local_date is None or r.is_listed is False:
                updates += self._group_rows([listing])
            else:
                by_day[r.local_date].append(listing)

        # A page is no one event's page when several listings are that page (a site's generic "central"
        # page), or several listings of one site link to it (a venue's tickets page).
        everyone = [item for day in by_day.values() for item in day]
        keys = Counter(key for item in everyone for key in _pages(item))
        # Several copies of one event on one site (OGO's three "RISING DUST • TEL AVIV" pages at 22:30, each sending
        # to one Eventer page, 29.11.2026) are one event's copies, not a venue page: only listings that differ in
        # hour or name make a page shared.
        linkers: defaultdict[tuple[str, str], set[tuple[datetime | None, str]]] = defaultdict(set)
        for item in everyone:
            if item.links_to and item.source not in self._promoter_pages:
                linkers[item.links_to, item.source].add((item.start, item.title_key))
            if item.refers:
                linkers[item.refers, item.source].add((item.start, item.title_key))
        shared = frozenset(k for k, n in keys.items() if n > 1) | frozenset(k for (k, _), v in linkers.items() if len(v) > 1)
        self._morning_copies(by_day)
        merged = 0
        weighted = self.settings.weighted_titles or self.settings.poster_match
        for listings in by_day.values():
            self._box_office_hours(listings)
            self._seller_copies(listings, shared)
            self._show_pages(listings)
            if weighted:
                self._day_weights(listings)
            parent = {item.id: item.id for item in listings}
            members_of = {item.id: [item] for item in listings}

            def find(x: str, parent: dict[str, str] = parent) -> str:
                while parent[x] != x:
                    parent[x] = parent[parent[x]]
                    x = parent[x]
                return x

            # Closest matches first (hour, then distance): a site's 20:00 copy joins the other site's 20:00
            # session, not its 21:30 one.
            pairs = sorted(
                (_closeness(listings[i], listings[j]), i, j)
                for i, j in _candidate_pairs(listings, self.settings.max_distance_meters)
                if self.same_event(listings[i], listings[j], shared)
            )  # fmt: skip
            for _, i, j in pairs:
                ra, rb = find(listings[i].id), find(listings[j].id)
                if ra != rb and self._compatible(members_of[ra], members_of[rb]):
                    parent[ra] = rb
                    members_of[rb] += members_of.pop(ra)
            for club, root in self._club_nights(listings, find, members_of):
                parent[club.id] = root
                members_of[root] += members_of.pop(club.id)
            for ids in self.settings.joined:  # one event by hand, whatever the rules say
                roots = list(dict.fromkeys(find(i) for i in ids if i in parent))
                for root in roots[1:]:
                    parent[root] = roots[0]
                    members_of[roots[0]] += members_of.pop(root)
            groups: dict[str, list[_Listing]] = defaultdict(list)
            for item in listings:
                groups[find(item.id)].append(item)
            for members in groups.values():
                merged += len(members) > 1
                updates += self._group_rows(members)
        return merged, updates


@dataclass(frozen=True)
class Snapshot:
    """What ``Deduplicator.read`` reads: the listings' rows, their ticket tier counts, the stored groupings."""

    rows: list[Any]
    tier_counts: dict[str, int]
    current: dict[str, tuple[Any, ...]]  # id -> the _GROUP_FIELDS values stored now
    closed: frozenset[str] = frozenset()  # listings with tiers, none on sale now (_closed)
    posters: dict[str, str] = field(default_factory=dict)  # listing id -> its first picture's pHash (_posters)


def _candidate_pairs(listings: list[_Listing], max_distance_m: float) -> Iterator[tuple[int, int]]:
    """Every index pair (i < j) that place alone does not part: _contradict parts two cities' listings unless both
    are pinned within ``max_distance_m``. So: same city, no city on one side, or two cities pinned in neighbouring
    cells of a grid that size (a few of those a bit further off: _contradict parts them). All pairs of a day were 325M a pass, ~9 in 10 of two cities, and
    the pass outran the 30-minute transaction cut-off (Nov 2026); this is ~30M, with the same groups."""
    by_city: dict[str, list[int]] = defaultdict(list)
    placeless: list[int] = []
    cells: dict[tuple[int, int, int], list[int]] = defaultdict(list)
    size = max_distance_m + 1  # a metre to spare: float error never puts two close pins two cells apart
    for i, item in enumerate(listings):
        if not item.city:
            placeless.append(i)
            continue
        by_city[item.city].append(i)
        if item.lat is not None and item.lng is not None:
            cells[_cell(item.lat, item.lng, size)].append(i)
    for members in by_city.values():
        yield from combinations(members, 2)  # ascending indexes: i < j
    is_placeless = [False] * len(listings)
    for i in placeless:
        is_placeless[i] = True
    for i in placeless:
        for j in range(len(listings)):
            if j != i and not (is_placeless[j] and j < i):  # two placeless ones: once, from the first
                yield (i, j) if i < j else (j, i)
    for cell, members in cells.items():
        for near in _neighbour_cells(cell):
            if near < cell or near not in cells:  # each pair of cells once
                continue
            for i in members:
                for j in cells[near]:
                    if (near != cell or i < j) and listings[i].city != listings[j].city:
                        yield (i, j) if i < j else (j, i)


def _cell(lat: float, lng: float, size: float) -> tuple[int, int, int]:
    """The pin's cell of a grid in space (metres): two pins ``size`` apart on the ground (haversine) are at most
    that far apart in a straight line, so their cells are next to each other on every axis."""
    la, ln = math.radians(lat), math.radians(lng)
    x, y, z = math.cos(la) * math.cos(ln), math.cos(la) * math.sin(ln), math.sin(la)
    return math.floor(_EARTH_M * x / size), math.floor(_EARTH_M * y / size), math.floor(_EARTH_M * z / size)


def _neighbour_cells(cell: tuple[int, int, int]) -> Iterator[tuple[int, int, int]]:
    x, y, z = cell
    for dx, dy, dz in product((-1, 0, 1), repeat=3):
        yield x + dx, y + dy, z + dz


def agreed_listing(session: Session, row: EventRow, settings: DedupSettings) -> EventRow:
    """The listing an event's page shows: a page whose hour is one site's "00:50" for the group's "23:50"
    shows the group's own listing, so no link leads to the wrong hour."""
    if row.is_primary or not row.group_id or row.group_id == row.id:
        return row
    primary = session.get(EventRow, row.group_id)
    start, own = (primary.start_at if primary else None), row.start_at
    gap = abs((start - own).total_seconds()) if start and own else 0  # an undated listing: no gap, no crash
    return primary if primary and gap >= settings.night_typo_min_gap_hours * 3600 else row


def primary_listing(session: Session, row: EventRow) -> EventRow:
    """The listing that stands for the real event (its group's primary): one page, one address, per event.
    The other listings of the group are its alternatives on that page."""
    if row.is_primary or not row.group_id or row.group_id == row.id:
        return row
    return session.get(EventRow, row.group_id) or row


def _closeness(a: _Listing, b: _Listing) -> tuple[float, float]:
    sa, sb = a.start, b.start  # locals: the type checker narrows these, not attributes
    gap = abs((sa - sb).total_seconds()) if sa and sb else 0.0
    distance = _distance_m(a, b)
    return gap, distance if distance is not None else 0.0


def _closed(session: Session) -> frozenset[str]:
    """Listings with ticket tiers, none of them on sale now: each closed, sold out or past its sale end."""
    now = utcnow()
    open_now = TicketRow.is_active.is_(True) & (TicketRow.sale_end.is_(None) | (TicketRow.sale_end > now))
    rows = session.execute(
        select(TicketRow.event_id).group_by(TicketRow.event_id).having(func.bool_or(open_now).is_(False))
    )
    return frozenset(r[0] for r in rows)


def _posters(session: Session, tz: ZoneInfo) -> dict[str, str]:
    """Each coming listing's first stored picture's pHash (event_images.poster_hash; "" = no fingerprint), as
    the event page shows it (EventRow.image_url): downloaded, not a site's logo. Past days are grouped already
    (undated listings are read)."""
    since = datetime.now(tz).date() - timedelta(days=1)
    rows = session.execute(
        select(ImageRow.event_id, ImageRow.url, ImageRow.poster_hash)
        .join(EventRow, EventRow.id == ImageRow.event_id)
        .where(
            or_(EventRow.local_date.is_(None), EventRow.local_date >= since), ImageRow.downloaded_at.is_not(None),
            ImageRow.poster_hash.is_not(None), ImageRow.poster_hash != "",
        )
        .order_by(ImageRow.event_id, ImageRow.position)
        .execution_options(yield_per=5000)
    )  # fmt: skip
    posters: dict[str, str] = {}
    for event_id, url, value in rows:
        if event_id not in posters and value and not is_site_logo(url):
            posters[event_id] = value
    return posters


def _tier_counts(session: Session) -> dict[str, int]:
    rows = session.execute(select(TicketRow.event_id, func.count()).group_by(TicketRow.event_id))
    return {event_id: count for event_id, count in rows}


def _latest_free_until(members: list[_Listing]) -> datetime | None:
    """Free entry for the event lasts as long as its longest-lasting free listing (None = open-ended)."""
    free = [m.free_entry_until for m in members if m.has_free_entry]
    if not free or any(until is None for until in free):
        return None
    return max(u for u in free if u is not None)
