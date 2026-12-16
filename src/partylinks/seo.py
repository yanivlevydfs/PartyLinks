"""Search, social and AI visibility for the React site.

The site renders in the browser, but crawlers, link previews and LLM fetchers often don't run
JavaScript. So every public page is served from here with its own ``<head>`` (title, description,
canonical, hreflang, Open Graph / Twitter, local geo tags), schema.org JSON-LD, and a plain-HTML
copy of the content inside ``#root`` that React replaces on load. Also serves ``sitemap.xml``,
``robots.txt`` and ``llms.txt``.
"""

from __future__ import annotations

import json
import re
import threading
import time
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from functools import cache
from html import escape
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, quote, unquote, urlsplit
from zoneinfo import ZoneInfo

import yaml
from fastapi import FastAPI, Request, Response, status
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from sqlalchemy import ColumnElement, String, cast, func, or_, select
from sqlalchemy.orm import Session, object_session, selectinload

from partylinks import shortlinks
from partylinks.alerts.criteria import PRICE_BANDS
from partylinks.artist_bio import bio as artist_bio
from partylinks.artist_links.models import links_for as artist_links_for
from partylinks.artwork.service import urls as artwork_urls
from partylinks.config import CitySettings, Settings, get_settings
from partylinks.countries import country_name, is_country
from partylinks.db import EventRow, like_pattern, lineup_has, open_now_filters, upcoming_filter
from partylinks.dedup import primary_listing
from partylinks.event_hubs import answer as event_answer
from partylinks.event_hubs import breadcrumbs as event_breadcrumbs
from partylinks.event_hubs import event_type, place_words
from partylinks.event_hubs import hubs as event_hubs
from partylinks.event_text import blocks_html, description_layout
from partylinks.event_text.group import group_description
from partylinks.page_codes import Kind, artist_path, short_path, venue_path
from partylinks.page_codes import code_of as page_code_of
from partylinks.page_codes import name_for as page_name_for
from partylinks.pictures import live_image_url
from partylinks.placecards import first_opening
from partylinks.placeinfo.seo import place_seo
from partylinks.places import all_cities, city_abroad, city_name, city_point, city_zone
from partylinks.retention import is_current
from partylinks.smartrails.rails import SMART_ROWS
from partylinks.venue_profiles import cached_profiles as cached_venue_profiles
from partylinks.venue_profiles import logo_path as venue_logo_path
from partylinks.venue_profiles import profile_for as venue_profile_for
from partylinks.venues import PLACE_LISTING

CONTENT_DIR = Path(__file__).resolve().parents[2] / "content"
AI_CRAWLERS = [
    "OAI-SearchBot", "ChatGPT-User", "GPTBot", "Claude-SearchBot", "Claude-User", "ClaudeBot", "PerplexityBot",
    "Perplexity-User", "Google-Extended", "Applebot-Extended", "Bingbot",
]  # fmt: skip

# Operational / private endpoints crawlers have no business indexing.
ROBOTS_PRIVATE = ["/admin", "/admin/api/", "/docs", "/redoc", "/openapi.json", "/health", "/runs", "/sources",
                  "/maintenance", "/changes", "/account", "/alerts", "/saved", "/groups", "/row/", "/auth/", "/api/me",
                  # The ticket redirect: crawlers read our site, not the sellers' (the owner, 16.12.2026). 449 of Googlebot's
                  # 1,183 visits in four days went there. The links stay in the pages and the llms files.
                  "/go/"]

CURRENCY_SYMBOLS = {"ILS": "₪", "EUR": "€", "USD": "$", "GBP": "£"}

TEXT: dict[str, dict[str, str]] = {
    "he": {
        "site_title": "אירועים ומסיבות בישראל: לאן יוצאים הערב? · SPOTX",
        "site_desc": "כל האירועים והמסיבות בישראל במקום אחד: לאן לצאת לבלות הערב ובסופ״ש, הופעות, סטנדאפ, תיאטרון ומסיבות בכל עיר, עם מחירים וכרטיסים. מתעדכן כל הזמן.",
        "upcoming": "אירועים קרובים בכל הארץ",
        "venues": "מקומות אירועים בכל הארץ",
        "artists": "אמנים ו־DJs בישראל",
        "map": "מפת האירועים של ישראל",
        "abroad": "אירועים בחו״ל: הופעות ופסטיבלים בעולם",
        "abroad_desc": "כרטיסים וחבילות להופעות ופסטיבלים בחו״ל: תאריכים, מקומות ומחירים.",
        "venue_desc": "אירועים קרובים ב{name}: תאריכים, ליינאפ וכרטיסים.",
        "artist_desc": "האירועים וההופעות הקרובים של {name}: תאריכים, מקומות וכרטיסים.",
        "free": "כניסה חופשית",
        "free_and_paid": "חינם + בתשלום",
        "from": "החל מ־{p}",
        "lineup": "ליינאפ",
        "about_event": "על האירוע",
        "tickets": "לכרטיסים",
        "not_found": "העמוד לא נמצא",
        "event_over": "המסיבה הזאת כבר נגמרה",
        "locale": "he_IL",
    },
    "en": {
        "site_title": "Events and parties in Israel: what's on tonight? · SPOTX",
        "site_desc": "Every event, party and show in Israel in one place: dates, lineups, ticket prices, free entry, venues and a map. Always up to date.",
        "upcoming": "Upcoming events in Israel",
        "venues": "Event venues in Israel",
        "artists": "Artists & DJs playing Israel",
        "map": "Israel events map",
        "abroad": "Events abroad: concerts and festivals worldwide",
        "abroad_desc": "Tickets and packages for concerts and festivals abroad: dates, venues and prices.",
        "venue_desc": "Upcoming events at {name}: dates, lineups and tickets.",
        "artist_desc": "{name}'s upcoming events and shows in Israel: dates, venues and tickets.",
        "free": "Free entry",
        "free_and_paid": "Free + paid",
        "from": "From {p}",
        "lineup": "Lineup",
        "about_event": "About the event",
        "tickets": "Tickets",
        "not_found": "Page not found",
        "event_over": "This party is over",
        "locale": "en_US",
    },
}
DAYS = {
    "he": ["שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון"],
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
}


# Landing pages answer what people actually search for ("מה עושים הערב", "מסיבות טכנו") with a live
# list and an FAQ whose answers are computed from the listings, so search and AI engines can quote them.
GENRES_HE = {
    "techno": "טכנו", "house": "האוס", "trance": "טראנס", "hip_hop": "היפ הופ", "rnb": "R&B", "mainstream": "מיינסטרים",
    "pop": "פופ", "reggaeton_latin": "רגאטון / לטיני", "afro": "אפרו", "dancehall_reggae": "דאנסהול / רגאיי",
    "mizrahi": "מזרחית", "israeli": "מוזיקה ישראלית", "greek": "יוונית", "arabic": "ערבית", "disco_funk": "דיסקו / פאנק",
    "drum_and_bass": "דראם אנד בייס", "bass_dubstep": "בייס / דאבסטפ", "hardstyle": "הארדסטייל", "edm": "EDM",
    "electronic": "מוזיקה אלקטרונית", "downtempo_chill": "צ׳יל", "throwback": "נוסטלגיה", "eighties": "אייטיז / שנות ה־80", "nineties": "ניינטיז / שנות ה־90", "rock_indie": "רוק / אינדי",
    "jazz": "ג׳אז", "world_balkan": "בלקן / וורלד", "live_show": "הופעות חיות", "lgbt": "גאווה", "stand_up": "סטנדאפ",
    "karaoke": "קריוקי", "hi_tech": "הייטק", "conference": "כנסים", "classical_opera": "קלאסית / אופרה",
    "ai": "AI ובינה מלאכותית", "cyber": "סייבר", "software_dev": "פיתוח תוכנה", "data": "דאטה", "cloud_devops": "ענן ו-DevOps",
    "startups": "סטארטאפים ויזמות", "product": "ניהול מוצר", "gaming": "גיימינג", "web3": "בלוקצ׳יין ו-Web3",
    "cinema": "קולנוע וסרטים", "happy_hour": "האפי האוור", "dark_wave": "דארק ווייב / סינת׳", "yoga_wellness": "יוגה ורוחניות",
    "liberal": "ליברלי / חילופי זוגות", "kink": "בדסמ / פטיש", "sensual": "טנטרה וחושניות", "gender_balance": "איזון מגדרי",
    "festival": "פסטיבלים", "meetups": "מפגשים", "online": "אונליין / זום", "culture": "תרבות", "exhibitions": "תערוכות", "photography": "צילום", "workshops": "סדנאות",
    "markets": "שווקים וקניות", "food": "אוכל", "environment": "סביבה", "religious": "דת ומסורת", "holidays": "חגים",
    "sport": "ספורט", "theatre": "תיאטרון", "kids": "ילדים ומשפחה", "lectures": "הרצאות והעשרה", "tours": "סיורים וטיולים",
    "dance": "מחול", "ballroom": "ריקודים סלוניים", "folk_dance": "ריקודי עם", "latin_dance": "ריקודים לטיניים", "salsa": "סלסה",
    "escape_rooms": "חדרי בריחה", "attractions": "אטרקציות", "coffee_carts": "עגלות קפה", "fine_dining": "מסעדות שף", "restaurants": "מסעדות", "bars": "ברים", "kosher": "מקומות כשרים",
    "work_spaces": "חללי עבודה", "volunteering": "התנדבות", "team_activities": "פעילויות לצוות", "nightclubs": "מועדונים",
    "pools": "בריכות ופארקי מים", "pool_party": "מסיבות בריכה",
    "psytrance": "פסיי טראנס", "hard_techno": "הארד טכנו", "melodic_techno": "מלודיק טכנו / האוס", "minimal_deep_tech": "מינימל / דיפ טק", "deep_house": "דיפ האוס", "tech_house": "טק האוס", "progressive_house": "פרוגרסיב האוס", "organic_house": "אורגניק האוס", "afro_house": "אפרו האוס", "indie_dance": "אינדי דאנס", "ambient": "אמביינט", "metal": "מטאל", "punk": "פאנק רוק", "blues": "בלוז", "kpop": "K-Pop", "brazilian": "מוזיקה ברזילאית", "amapiano": "אמאפיאנו", "country": "קאנטרי", "flamenco": "פלמנקו", "chanson": "שאנסון", "singalong": "שירה בציבור", "jewish_music": "מוזיקה יהודית", "hasidic": "מוזיקה חסידית", "piyut": "פיוט", "klezmer": "כליזמר",
    "nature_party": "מסיבות טבע", "open_bar": "אלכוהול חופשי", "over_40": "מסיבות 40 פלוס", "youth": "מסיבות נוער",
    "musicals": "מחזמרים", "russian": "ברוסית", "parents_babies": "הורים ותינוקות", "seniors": "אזרחים ותיקים", "english": "באנגלית ולעולים", "literature": "ספרות ושירה", "museums": "מוזיאונים", "circus_magic": "קרקס וקוסמות", "meditation": "מדיטציה ורוחניות", "sports_matches": "משחקי ספורט", "running": "ריצה ומרוצים", "tastings": "טעימות יין ובירה", "cooking_class": "סדנאות בישול", "singles_dating": "רווקים והיכרויות", "women_only": "לנשים", "accessible": "מונגש ונגיש", "quiz_games": "טריוויה ומשחקי קופסה", "students": "סטודנטים", "drag_cabaret": "דראג וקברט", "improv": "אימפרוביזציה",
    "g_parties": "מסיבות ומועדונים", "g_live": "הופעות ומוזיקה חיה", "g_stage": "במה ומסך", "g_culture": "תרבות והעשרה",
    "g_kids": "ילדים ומשפחה", "g_food": "אוכל ושתייה", "g_leisure": "פנאי וספורט", "g_tech": "הייטק ועסקים",
    "g_community": "קהילה ו-LGBTQ+",
    "christmas": "חג המולד", "christmas_markets": "שווקי חג המולד", "hanukkah": "חנוכה", "purim": "פורים", "new_year_eve": "סילבסטר", "ramadan": "רמדאן", "eid_al_adha": "חג הקורבן", "easter": "פסחא", "mawlid": "מולד הנביא", "nabi_shuayb": "נבי שועייב", "g_holidays": "חגים ומועדים",
}  # fmt: skip
GENRES_EN_FIX = {"rnb": "R&B", "edm": "EDM", "hip_hop": "Hip Hop", "lgbt": "LGBTQ+", "reggaeton_latin": "Reggaeton / Latin",
                 "stand_up": "Stand-up comedy", "eighties": "80s", "nineties": "90s", "live_show": "Live music",
                 "hi_tech": "Hi-tech", "classical_opera": "Classical / Opera", "ai": "AI", "cinema": "Cinema & Movies",
                 "software_dev": "Software development", "cloud_devops": "Cloud & DevOps", "web3": "Web3 & Blockchain",
                 "happy_hour": "Happy hour", "dark_wave": "Dark Wave / Synth", "yoga_wellness": "Yoga & Wellness",
                 "liberal": "Liberal / Swingers", "kink": "BDSM / Fetish", "sensual": "Tantra & Sensual",
                 "gender_balance": "Gender balanced",
                 "melodic_techno": "Melodic House & Techno", "minimal_deep_tech": "Minimal / Deep Tech", "kpop": "K-Pop", "singalong": "Sing-along", "hasidic": "Hasidic Music", "brazilian": "Brazilian", "punk": "Punk",
                 "kids": "Kids & Family", "lectures": "Lectures & Talks", "tours": "Tours & Trips",
                 "ballroom": "Ballroom Dancing", "folk_dance": "Folk Dancing", "latin_dance": "Latin Dancing",
                 "team_activities": "Team activities", "nightclubs": "Clubs",
                 "pools": "Pools & Water parks", "pool_party": "Pool parties",
                 "nature_party": "Nature parties", "open_bar": "Open bar", "over_40": "40+ parties", "youth": "Teen parties",
                 "musicals": "Musicals", "russian": "In Russian", "parents_babies": "Parents & Babies", "seniors": "Seniors", "english": "In English & Olim", "literature": "Books & Poetry", "museums": "Museums", "circus_magic": "Circus & Magic", "meditation": "Meditation & Spirituality", "sports_matches": "Sports Matches", "running": "Running & Races", "tastings": "Wine & Beer Tastings", "cooking_class": "Cooking Classes", "singles_dating": "Singles & Dating", "women_only": "For Women", "accessible": "Accessible", "quiz_games": "Trivia & Board Games", "students": "Students", "drag_cabaret": "Drag & Cabaret", "improv": "Improv",
                 "g_parties": "Parties & Clubs", "g_live": "Live Music", "g_stage": "Stage & Screen",
                 "g_culture": "Culture & Learning", "g_kids": "Kids & Family", "g_food": "Food & Drinks",
                 "g_leisure": "Leisure & Sport", "g_tech": "Tech & Business", "g_community": "Community & LGBTQ+",
                 "christmas_markets": "Christmas markets", "new_year_eve": "New Year's Eve", "eid_al_adha": "Eid al-Adha",
                 "easter": "Easter", "mawlid": "Mawlid", "nabi_shuayb": "Nabi Shu'ayb",
                 "g_holidays": "Holidays"}  # fmt: skip
# seo.genre_page_min in Settings: fewer upcoming events than this, no landing page (thin content).


def genre_label(genre: str, lang: str) -> str:
    if lang == "he":
        return GENRES_HE.get(genre, genre)
    return GENRES_EN_FIX.get(genre, genre.replace("_", " ").title())


@dataclass
class Page:
    title: str
    description: str
    path: str  # canonical path, without ?lang
    lang: str
    image: str | None = None
    jsonld: list[dict[str, Any]] = field(default_factory=list)
    body: str = ""
    noindex: bool = False
    status: int = 200
    og_type: str = "website"
    langs: tuple[str, ...] = ("he", "en")  # languages the content exists in (untranslated blog posts: Hebrew only)
    markdown: str | None = None  # path of the page's Markdown twin (a blog post's .md), for AI assistants


# --------------------------------------------------------------------------- helpers
def _url(cfg: Settings, path: str, lang: str = "he") -> str:
    return f"{cfg.site.base_url}{path}" + ("?lang=en" if lang == "en" else "")


class _HasSlug(Protocol):
    """An EventRow, or a sitemap row of its id / slug / code columns alone."""

    @property
    def id(self) -> str: ...
    @property
    def slug(self) -> str | None: ...


def event_path(row: _HasSlug) -> str:
    """The event page's one address: the short link ``/e/<code>`` (partylinks.shortlinks); a listing not
    given a code yet, the old ``/event/<slug>`` (it answers 301 to the short one once there is one)."""
    return event_href(getattr(row, "code", None), row.slug, row.id)


def event_href(code: str | None, slug: str | None, event_id: str) -> str:
    return shortlinks.path(code) if code else f"/event/{quote(slug or event_id, safe='')}"


def go_path(event_id: str, code: str | None = None) -> str:
    """Our redirect to the seller's page (GET /go/...): ticket links are handed out one click at a
    time, rate-limited, and never appear in bulk in the API or the pages. ``/go/<code>`` (the short
    link's code) when the listing has one; ``/go/<listing id>`` still answers for older links."""
    return f"/go/{code}" if code else f"/go/{quote(event_id, safe='')}"


def _cover(cfg: Settings, row: EventRow, drawn: bool = True) -> str | None:
    """The event's picture; with ``drawn``, else its drawn card (it carries the event's name, date and place).
    Owner's rule: the drawn card stands in everywhere a picture is missing, JSON-LD too (Search Console
    flagged events without "image")."""
    if row.cover_url:
        return cfg.site.base_url + row.cover_url
    own = live_image_url(row)  # our stored copy; None until downloaded, failed or a logo (partylinks.pictures)
    own = cfg.site.base_url + own if own else None
    if (session := object_session(row)) is None:
        return own
    # A duplicate listing's picture, as the cards show it (no card is drawn while one exists: 458 events had
    # no picture at all on their page, 2026-11-10); then its own stored copy; else the drawn card.
    from partylinks.api import _group_covers  # local: api imports this module

    found = _group_covers(session, [row]).get(row.group_id or "")
    if found or own or not drawn:
        return cfg.site.base_url + found if found else own
    card = artwork_urls(session, [row.id]).get(row.id)
    return cfg.site.base_url + card if card else None


def _when(row: EventRow, cfg: Settings, lang: str) -> str:
    if row.start_at is None:
        return ""
    if not row.time_known and row.local_date:  # a date alone: no made-up midnight
        return f"{DAYS[lang][row.local_date.weekday()]} {row.local_date:%d/%m/%Y}"
    local = row.start_at.astimezone(ZoneInfo(cfg.timezone))  # Israel time, abroad too (2.12.2026), marked
    mark = (" (שעון ישראל)" if lang == "he" else " (Israel time)") if row.time_zone and row.time_zone != cfg.timezone else ""
    return f"{DAYS[lang][local.weekday()]} {local:%d/%m/%Y %H:%M}{mark}"


def _price(row: EventRow, lang: str) -> str:
    if row.entry_type == "free_and_paid":  # a 0 RSVP tier beside paid tickets: not a free event
        return TEXT[lang]["free_and_paid"]
    if row.entry_type == "free" or row.min_price == 0:
        return TEXT[lang]["free"]
    if row.min_price is None:
        return ""
    symbol = CURRENCY_SYMBOLS.get(row.currency, f"{row.currency} ")
    return TEXT[lang]["from"].format(p=f"{symbol}{float(row.min_price):g}")


def _summary(row: EventRow, cfg: Settings, lang: str) -> str:
    parts = [_when(row, cfg, lang), row.venue_name or row.city, _price(row, lang)]
    if row.lineup:
        parts.append(", ".join(row.lineup[:5]))
    return " · ".join(p for p in parts if p)


def event_faq(row: EventRow, cfg: Settings, lang: str) -> list[tuple[str, str]]:
    """The event page's questions and answers, from its own fields (the page shows the same; FAQPage for search)."""
    he = lang == "he"
    where = ", ".join(x for x in [row.venue_name, row.address, row.city] if x)
    genres = ", ".join(genre_label(g, lang) for g in (row.genres or [])[:3])
    price = _price(row, lang)
    faq = [
        ("איפה מתקיים האירוע?" if he else "Where is the event?", where),
        ("מתי מתקיים האירוע?" if he else "When is the event?", _when(row, cfg, lang)),
        ("כמה עולה כרטיס?" if he else "How much is a ticket?", price),
        (("איזה סגנון מוזיקה?" if he else "What music?") if event_type(row, cfg) == "MusicEvent"
         else ("איזה סוג אירוע?" if he else "What kind of event?"), genres),
        ("מי מופיע?" if he else "Who plays?", ", ".join((row.lineup or [])[:6])),
        (
            "מגיל כמה הכניסה?" if he else "What is the minimum age?",
            (f"מגיל {row.min_age}" if he else f"{row.min_age}+") if row.min_age else "",
        ),
    ]
    return [(q, a) for q, a in faq if a]


def _faq_ld(faq: list[tuple[str, str]]) -> list[dict[str, Any]]:
    if not faq:
        return []
    return [{
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq],
    }]


def _clip(text: str | None, limit: int | None = None) -> str:
    limit = get_settings().seo.description_chars if limit is None else limit
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _iso(dt: datetime | None, cfg: Settings, row: EventRow) -> str | None:
    """A time in the venue's zone; a date alone (time unknown) as the date only."""
    if not row.time_known and row.local_date and dt is row.start_at:
        return row.local_date.isoformat()
    # Whole seconds: Google's date parser refuses microseconds (first_seen_at has them).
    return dt.astimezone(ZoneInfo(row.time_zone or cfg.timezone)).isoformat(timespec="seconds") if dt else None


def _upcoming(session: Session, *where: Any, limit: int | None = None, abroad: bool | None = False) -> list[EventRow]:
    """``abroad``: None for events anywhere (an artist's page, like the site's). One listing per real event
    (the primary): the same party sold on four sites is listed once."""
    if abroad is not None:
        where = (EventRow.country.is_not(None) if abroad else EventRow.country.is_(None), *where)
    where = (upcoming_filter(), EventRow.is_primary.is_(True), *where)
    limit = get_settings().seo.list_limit if limit is None else limit
    return list(
        session.scalars(
            select(EventRow)
            .where(*where, first_opening(where))  # a place once (its next opening), not once a day
            .order_by(EventRow.start_at.asc().nulls_first())
            .limit(limit)
            .options(selectinload(EventRow.images))
        )
    )


def _event_list_html(rows: list[EventRow], cfg: Settings, lang: str) -> str:
    items = "".join(
        f'<li><a href="{escape(event_path(r))}">{escape(r.title)}</a> · {escape(_summary(r, cfg, lang))}</li>'
        for r in rows
    )
    return f"<ul>{items}</ul>"


# --------------------------------------------------------------------------- JSON-LD
def _place(row: EventRow) -> dict[str, Any]:
    place: dict[str, Any] = {
        "@type": "Place",
        "name": row.venue_name or row.address or row.city or "Israel",
        "address": {
            "@type": "PostalAddress",
            "streetAddress": row.address or None,
            "addressLocality": row.city or None,
            # An event abroad is in its own country (ZZ: unknown, left out), not Israel.
            "addressCountry": "IL" if not row.country else None if row.country == "ZZ" else row.country,
        },
    }
    if row.latitude is not None and row.longitude is not None:
        place["geo"] = {"@type": "GeoCoordinates", "latitude": row.latitude, "longitude": row.longitude}
    return place


def _ticket_url(row: EventRow, cfg: Settings) -> str:
    """Our /go/ redirect to the seller (seller links never sit in a page). robots.txt closes it to
    every crawler; those that come anyway are not counted as clicks."""
    return _url(cfg, go_path(row.id, row.code))


def _offers(row: EventRow, cfg: Settings) -> list[dict[str, Any]] | dict[str, Any] | None:
    """Per Google: an Offer per ticket type, price with fees, availability InStock / SoldOut / PreOrder only."""
    # The same event sold on another site with a price (dedup's best listing): its offers, bought there.
    session = object_session(row)
    if row.min_price is None and row.best_listing_id not in (None, row.id) and session is not None:
        best = session.get(EventRow, row.best_listing_id)
        if best is not None and best.min_price is not None:
            return _offers(best, cfg)
    availability = {
        "on_sale": "https://schema.org/InStock",
        "sold_out": "https://schema.org/SoldOut",
        "coming_soon": "https://schema.org/PreOrder",
        "closed": "https://schema.org/SoldOut",
    }
    # Google needs a currency on every Offer (Search Console: 5 without one): the ticket's, the event's,
    # else shekels for an event in Israel; none known abroad: no Offer.
    home = "ILS" if not row.country else None
    offers = [
        {
            "@type": "Offer",
            "name": t.name,
            "price": float(t.total_price if t.total_price is not None else t.price or 0),
            "priceCurrency": t.currency or row.currency or home,
            "availability": availability.get(t.status, "https://schema.org/InStock"),
            "url": _ticket_url(row, cfg),
            # On sale since: the seller's own sale start, else when we first saw it on sale.
            "validFrom": _iso(t.sale_start or row.first_seen_at, cfg, row),
        }
        for t in row.tickets
        if (t.price is not None or t.is_free) and (t.currency or row.currency or home)
    ]
    if offers:
        return offers
    if row.min_price is not None and (row.currency or home):  # tiers unknown: one Offer at the lowest price (Google's "price")
        return {
            "@type": "Offer",
            "price": float(row.min_price),
            "priceCurrency": row.currency or home,
            "url": _ticket_url(row, cfg),
            "availability": "https://schema.org/SoldOut" if row.is_sold_out else "https://schema.org/InStock",
            "validFrom": _iso(row.first_seen_at, cfg, row),
        }
    return None  # no price known: no made-up offer


def _organizer(row: EventRow, cfg: Settings) -> dict[str, Any] | None:
    """Who puts the event on: the organizer the seller names, with its ticket page as the link (we keep
    no organizer sites); without one, the venue (a club runs its own nights), with its page here."""
    if row.organizer:
        return {"@type": "Organization", "name": row.organizer, "url": _ticket_url(row, cfg)}
    if row.venue_name:
        own = object_session(row)  # its short /v/ address when the row is read from the database
        href = venue_path(own, row.venue_name) if own is not None else f"/venue/{quote(row.venue_name, safe='')}"
        return {"@type": "Organization", "name": row.venue_name, "url": _url(cfg, href)}
    # Neither (16 of 6,680, all Geektime's own conferences): the site that runs and sells it, by its
    # source name (as the tickets link shows it), linked to its ticket page.
    return {"@type": "Organization", "name": row.source, "url": _ticket_url(row, cfg)}


def _about(row: EventRow) -> str:
    """A description without the seller's text. Google: describe the event, don't repeat date or place."""
    parts = [row.title, ", ".join(row.lineup[:5]), ", ".join(genre_label(g, "he") for g in (row.genres or [])[:3]), row.organizer]
    return " · ".join(p for p in parts if p)


def _end(row: EventRow, cfg: Settings) -> str | None:
    """The end the seller gives; without one, the event's own day (a date: no made-up hour)."""
    end = row.end_at if row.end_known is not False else None  # our estimate is no seller's end
    return _iso(end, cfg, row) or (row.local_date.isoformat() if row.local_date else None)


def event_jsonld(
    row: EventRow, cfg: Settings, same_as: dict[str, list[dict[str, str]]] | None = None, description: str | None = None
) -> dict[str, Any]:
    """``same_as``: lineup name -> its links (partylinks.artist_links), each performer's sameAs. ``description``:
    the text shown on the page (event_text.group), else the row's own."""
    same_as = same_as or {}
    own = object_session(row)  # the artists' short /a/ addresses when the row is read from the database
    data: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": event_type(row, cfg),  # by category: TheaterEvent, ComedyEvent, Festival... (partylinks.event_hubs)
        "@id": _url(cfg, event_path(row)) + "#event",
        "name": row.title,
        "url": _url(cfg, event_path(row)),
        "startDate": _iso(row.start_at, cfg, row),
        "endDate": _end(row, cfg),
        "eventStatus": "https://schema.org/EventScheduled",
        "eventAttendanceMode": "https://schema.org/OfflineEventAttendanceMode",
        "location": _place(row),
        # The event's own artwork, else its drawn card (never the site logo).
        "image": [i for i in [_cover(cfg, row)] if i],
        "description": _clip(description or row.description) or _clip(_about(row)),
        "inLanguage": "he",
        "isAccessibleForFree": row.entry_type == "free" or None,
        "typicalAgeRange": f"{row.min_age}-" if row.min_age else None,
        "keywords": ", ".join(row.genres) or None,
        # The lineup; without one, whoever puts the event on (a theatre's own show, a club night).
        "performer": [
            {"@type": "Person", "name": n, "url": _url(cfg, artist_path(own, n) if own is not None else f"/artist/{quote(n, safe='')}")}
            | ({"sameAs": [link["url"] for link in same_as[n]]} if n in same_as else {})
            for n in row.lineup
        ]
        or [o for o in [_organizer(row, cfg)] if o]
        or None,
        "organizer": _organizer(row, cfg),
        "offers": _offers(row, cfg),
    }
    return {k: v for k, v in data.items() if v not in (None, [], "")}


def _event_ref(row: EventRow, cfg: Settings) -> dict[str, Any]:
    """An event named on a venue / artist page. Google reads each as an Event item of its own and checks
    it like the event page (location, description, image, offers...): the same data, minus @context."""
    return {k: v for k, v in event_jsonld(row, cfg).items() if k != "@context"}


def _breadcrumbs(cfg: Settings, lang: str, *crumbs: tuple[str, str]) -> dict[str, Any]:
    items = [(cfg.site.name, "/"), *crumbs]
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i, "name": name, "item": _url(cfg, path, lang)}
            for i, (name, path) in enumerate(items, start=1)
        ],
    }


def _item_list(rows: list[EventRow], cfg: Settings, name: str) -> dict[str, Any]:
    return {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": name,
        "itemListElement": [
            {"@type": "ListItem", "position": i, "url": _url(cfg, event_path(r)), "name": r.title}
            for i, r in enumerate(rows, start=1)
        ],
    }


def _event_item_list(rows: list[EventRow], cfg: Settings, name: str) -> dict[str, Any]:
    """An ItemList whose items are the events themselves (date, place with address and geo, offers with price
    and ticket link, image, organizer, status), not their links alone: what answer engines read off a holiday
    page. The holiday pages and the holiday genres' pages only: a few dozen pages, not every landing page."""
    if rows:  # every row's tickets in one query, not one per row (the offers)
        session = object_session(rows[0])
        if session is not None:
            session.scalars(select(EventRow).where(EventRow.id.in_([r.id for r in rows])).options(selectinload(EventRow.tickets))).all()
    return {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": name,
        "numberOfItems": len(rows),
        "itemListElement": [{"@type": "ListItem", "position": i, "item": _event_ref(r, cfg)} for i, r in enumerate(rows, start=1)],
    }


# A place "open today" (a club, a lake, an escape room listed every day), not a dated event.
_NOT_PLACE = ~func.coalesce(EventRow.extra[PLACE_LISTING].as_boolean(), False)


def _website(cfg: Settings, lang: str) -> list[dict[str, Any]]:
    """The home page's Organization and WebSite nodes (Google: on the home page only), for its @graph."""
    base = cfg.site.base_url
    org: dict[str, Any] = {
        "@type": "Organization",
        "@id": base + "/#org",
        "name": cfg.site.name,
        "alternateName": [*cfg.site.alternate_names, urlsplit(base).hostname],
        "url": base + "/",
        "description": TEXT[lang]["site_desc"],
        "logo": {"@type": "ImageObject", "url": base + "/icon-512.png?v=spotx2", "width": 512, "height": 512},
        "areaServed": {"@type": "Country", "name": "Israel"},
        # No address in the markup: the contact page hides it from harvesters.
        "contactPoint": {"@type": "ContactPoint", "contactType": "customer support", "url": base + "/contact",
                         "availableLanguage": ["he", "en"]},
    }  # fmt: skip
    if cfg.site.same_as:
        org["sameAs"] = cfg.site.same_as
    site = {
        "@type": "WebSite",
        "@id": base + "/#website",
        "name": cfg.site.name,
        # Google's site name: the other names people search it by (site.alternate_names), the domain last.
        "alternateName": [*cfg.site.alternate_names, urlsplit(base).hostname],
        "url": base + "/",
        "description": TEXT[lang]["site_desc"],
        "inLanguage": ["he", "en"],
        "publisher": {"@id": base + "/#org"},
    }
    return [org, site]


# --------------------------------------------------------------------------- pages
def _where_to(session: Session, cfg: Settings, lang: str) -> list[tuple[str, str]]:
    """The home page's own question, "where to go out?", answered from tonight's and this weekend's listings."""
    he, qa = lang == "he", []
    for when, ask in (("tonight", ("לאן יוצאים הערב?", "Where to go out tonight?")),
                      ("weekend", ("לאן יוצאים בסוף השבוע?", "Where to go out this weekend?"))):  # fmt: skip
        where = (*_when_where(when, cfg), _NOT_PLACE)
        rows = _upcoming(session, *where, limit=cfg.seo.landing_rows)
        if not rows:
            continue
        # The real count (rows stop at seo.landing_rows), and examples that are events many sites sell, not places open daily.
        count = session.scalar(
            select(func.count()).select_from(EventRow)
            .where(upcoming_filter(), EventRow.is_primary.is_(True), EventRow.country.is_(None), *where)
        ) or len(rows)  # fmt: skip
        popular = sorted(rows, key=lambda r: -(r.group_size or 1))
        top = ", ".join(list(dict.fromkeys(r.title for r in popular))[:5])
        genres = ", ".join(genre_label(g, lang) for g, _ in Counter(g for r in rows for g in r.genres or []).most_common(3))
        qa.append((ask[0 if he else 1], (
            f"יש {count} אירועים ב-{cfg.site.name}, למשל: {top}." + (f" הכי הרבה: {genres}." if genres else "")
            + " בוחרים מתי, איפה (או לידי), קטגוריה ושעה, ומקבלים רק את מה שמתאים."
            if he else f"{cfg.site.name} lists {count} events, such as {top}." + (f" Most popular: {genres}." if genres else "")
            + " Pick when, where (or near me), genre and time, and get only what fits."
        )))  # fmt: skip
    return qa


def _home_graph(cfg: Settings, lang: str, t: dict[str, str], rows: list[EventRow], faq: list[tuple[str, str]]) -> dict[str, Any]:
    """One linked @graph: the organization, the site, this page, its list of events and its questions."""
    base = cfg.site.base_url
    events = {**_item_list(rows, cfg, t["upcoming"]), "@id": base + "/#upcoming"}
    events.pop("@context")
    page = {
        "@type": "WebPage",
        "@id": base + "/#webpage",
        "url": base + "/",
        "name": t["site_title"],
        "description": t["site_desc"],
        "inLanguage": lang,
        "isPartOf": {"@id": base + "/#website"},
        "about": {"@id": base + "/#org"},
        "primaryImageOfPage": base + "/og-default.png?v=spotx2",
        "mainEntity": {"@id": base + "/#upcoming"},
    }
    graph = [*_website(cfg, lang), page, events]
    if faq:
        graph.append({
            "@type": "FAQPage",
            "@id": base + "/#faq",
            "isPartOf": {"@id": base + "/#website"},
            "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq],
        })  # fmt: skip
    return {"@context": "https://schema.org", "@graph": graph}


# The home page's own menu in the HTML Google reads first: its main sections, by name (Google's sitelinks
# advice: a logical structure with important pages linked, short relevant anchor text). What people search
# for comes first (tonight, the weekend, parties, shows, the big cities): on "spotx.fun" Google showed a
# place and two events already over as sitelinks (6.12.2026), with no city or event type in this menu.
SECTIONS = [
    ("/tonight", "מה עושים הערב", "Tonight"), ("/weekend", "סוף השבוע", "This weekend"),
    ("/genre/g_parties", "מסיבות", "Parties"), ("/genre/g_live", "הופעות", "Live shows"),
    ("/genre/stand_up", "סטנדאפ", "Stand-up"), ("/genre/theatre", "תיאטרון", "Theatre"),
    ("/genre/g_kids", "ילדים ומשפחה", "Kids and family"),
    ("/city/tel-aviv", "תל אביב", "Tel Aviv"), ("/city/jerusalem", "ירושלים", "Jerusalem"),
    ("/city/haifa", "חיפה", "Haifa"), ("/city/beer-sheva", "באר שבע", "Beer Sheva"), ("/city/eilat", "אילת", "Eilat"),
    ("/venues", "מקומות", "Venues"), ("/artists", "אמנים", "Artists"), ("/map", "מפת אירועים", "Event map"),
    ("/abroad", "אירועים בחו״ל", "Events abroad"), ("/cities", "ערים", "Cities"), ("/blog", "מגזין", "Magazine"),
    ("/partners", "פרסום ושיתופי פעולה", "Advertise with us"), ("/about", "אודות", "About"),
    ("/contact", "צור קשר", "Contact us"), ("/accessibility", "הצהרת נגישות", "Accessibility statement"),
]  # fmt: skip


def home_page(session: Session, cfg: Settings, lang: str) -> Page:
    t = TEXT[lang]
    nav = "<nav><ul>" + "".join(
        f'<li><a href="{path}">{escape(he if lang == "he" else en)}</a></li>' for path, he, en in SECTIONS
    ) + "</ul></nav>"
    rows = _upcoming(session, _NOT_PLACE)
    faq = _where_to(session, cfg, lang)
    faq_html = "".join(f"<h2>{escape(q)}</h2><p>{escape(a)}</p>" for q, a in faq)
    return Page(
        title=t["site_title"],
        description=t["site_desc"],
        path="/",
        lang=lang,
        jsonld=[_home_graph(cfg, lang, t, rows, faq)],
        body=f"<h1>{escape(t['site_title'])}</h1><p>{escape(t['site_desc'])}</p>{nav}{faq_html}{_landing_links(session, cfg, lang)}"
        f"<h2>{escape(t['upcoming'])}</h2>" + _event_list_html(rows, cfg, lang),
    )


def event_page(session: Session, cfg: Settings, lang: str, ref: str) -> Page | None:
    row = session.scalar(
        select(EventRow)
        .where(or_(EventRow.id == ref, EventRow.slug == ref, EventRow.code == ref))
        .options(selectinload(EventRow.tickets), selectinload(EventRow.images))
    )
    row = row and primary_listing(session, row)  # one page per real event, as event_redirect sends it
    if row is None or not is_current(row.start_at, row.end_at, cfg.retention, cfg.timezone, time_known=row.time_known):
        return None  # over but not purged yet (the nightly pass): gone all the same, never a past event's page
    t = TEXT[lang]
    summary = _summary(row, cfg, lang)
    where = " · ".join(x for x in [row.venue_name, row.address, row.city] if x)
    lineup = (
        f"<h2>{t['lineup']}</h2><ul>"
        + "".join(f'<li><a href="{escape(artist_path(session, n))}">{escape(n)}</a></li>' for n in row.lineup)
        + "</ul>"
        if row.lineup
        else ""
    )
    own_text = group_description(session, row, cfg.event_text)  # or the same event's text on another site
    text = blocks_html(description_layout(own_text, cfg.event_text))
    about = f"<h2>{t['about_event']}</h2>{text}" if text else ""
    venue_link = f'<a href="{escape(venue_path(session, row.venue_name))}">{escape(row.venue_name)}</a>' if row.venue_name else ""
    # Its trail by place and category (city > genre in the city; abroad: country > city > genre there).
    crumbs = [] if (row.extra or {}).get(PLACE_LISTING) else event_breadcrumbs(session, cfg, lang, row)
    if not crumbs and row.venue_name:
        crumbs = [(row.venue_name, venue_path(session, row.venue_name))]
    place = place_seo(session, row, cfg.place_info, lang, _url(cfg, event_path(row)), _cover(cfg, row)) if (row.extra or {}).get(PLACE_LISTING) else None
    more = "" if place else _more_html(session, cfg, lang, row)
    faq = [] if place else event_faq(row, cfg, lang)
    faq_html = "".join(f"<h3>{escape(q)}</h3><p>{escape(a)}</p>" for q, a in faq)
    # The pages it is listed on (techno in Tel Aviv, Tel Aviv, techno in Israel, its region, its country...),
    # linked by name: the event is found through them and they through it.
    hubs = [] if place else event_hubs(session, cfg, lang, row)
    hubs_html = (f"<nav><h2>{'האירוע מופיע גם ב' if lang == 'he' else 'Listed in'}</h2><ul>"
                 + "".join(f'<li><a href="{escape(p)}">{escape(n)}</a></li>' for p, n in hubs) + "</ul></nav>") if hubs else ""
    town = place_words(row, lang)
    lead = "" if place else f"<p>{escape(event_answer(row, cfg, lang))}</p>"
    return Page(
        title=" · ".join(x for x in [row.title, town if town and town not in row.title else "", _when(row, cfg, lang), cfg.site.name] if x),
        description=_clip(f"{event_answer(row, cfg, lang) if not place else summary} {own_text or ''}", cfg.seo.event_description_chars),
        # A place open every day is a new listing (and URL) each day: one page for it, its venue page.
        path=venue_path(session, row.venue_name) if place and row.venue_name else event_path(row),
        lang=lang,
        image=_cover(cfg, row),
        og_type="event",
        jsonld=[place[0] if place else event_jsonld(row, cfg, artist_links_for(session, cfg.artist_links, row.lineup or []), own_text), _breadcrumbs(cfg, lang, *crumbs, (row.title, event_path(row))), *_faq_ld(faq)],
        body=(
            f"<article><h1>{escape(row.title)}</h1>{lead}<p>{escape(_when(row, cfg, lang))}</p>"
            f"<p>{venue_link} {escape(where)}</p><p>{escape(_price(row, lang))}</p>{about}"
            f"{place[1] if place else ''}{lineup}{faq_html}"
            f'<p><a href="{escape(go_path(row.id, row.code))}?at=seo" rel="nofollow noopener">{t["tickets"]} ({escape(row.source)})</a></p></article>'
            + hubs_html + more
        ),
    )


def moved_to(session: Session, request: Request, ref: str) -> str | None:
    """The short link an event page's address answers 301 to (see event_redirect), or None."""
    short = request.url.path.startswith("/e/")
    code = shortlinks.normalize(ref) if short else None
    if short and code is None:
        return None
    where = EventRow.code == code if short else or_(EventRow.id == ref, EventRow.slug == ref)
    row = session.scalar(select(EventRow).where(where)) or (None if short else successor(session, ref))
    target = row and primary_listing(session, row)
    if target is None or not target.code:
        return None  # gone (410), or not given a code yet: the page as it is
    dest = shortlinks.path(target.code)
    return None if request.url.path == dest else dest


_SLUG_PARTS = re.compile(r"^(?P<base>.+-\d{4}-\d{2}-\d{2})-(?P<source>[a-z0-9_]+)-(?P<digest>[0-9a-f]{6,8})$")


def successor(session: Session, slug: str) -> EventRow | None:
    """The same event under a new address: an old ``<title>-<date>-<source>-<hash>`` slug no row has any
    more, when the site gave the event a new id (makore's Chopin marathon, Nov 2026: its old link answered
    "this party is over" while the event was still on sale). An upcoming primary listing of that local
    date whose slug has the same title and date (the redirect goes to the group's primary anyway); the same
    source first. Else the listing itself under a new title: the same date, source and id hash (the slug's
    tail is the hash of the listing's id). None: no such event (it is over)."""
    if not (m := _SLUG_PARTS.match(slug)):
        return None
    try:
        day = date.fromisoformat(m["base"][-10:])
    except ValueError:
        return None
    rows = session.scalars(
        select(EventRow).where(
            # One day's primaries by the local_date index, not a scan of every slug: bots ask for hundreds
            # of gone addresses an hour.
            EventRow.local_date == day,
            EventRow.is_primary.is_(True),
            EventRow.slug.startswith(m["base"] + "-", autoescape=True),
            upcoming_filter(),
        )
    ).all()
    rows = [r for r in rows if (p := _SLUG_PARTS.match(r.slug or "")) and p["base"] == m["base"]]
    if not rows:  # a new title, same listing (Fever's Hebrew names, 4.12.2026): the source and id's hash stay
        tail = f"-{m['source']}-{m['digest']}"
        rows = session.scalars(
            select(EventRow).where(
                EventRow.local_date == day, EventRow.source == m["source"], upcoming_filter(),
                EventRow.slug.endswith(tail, autoescape=True),
            )
        ).all()  # fmt: skip
    return min(rows, key=lambda r: (r.source != m["source"], r.id), default=None)


def event_redirect(request: Request, ref: str) -> Response | None:
    """Where an event page's address is not its canonical short link, the 301 to it: the old
    ``/event/<slug>`` (or ``/event/<id>``), a code in another case or with a tail, a duplicate listing's
    code (to its group's primary). None: serve the page here (or its 410, when there is no such event)."""
    with request.app.state.db.session(write=False) as session:
        dest = moved_to(session, request, ref)
    if dest is None:
        return None
    query = f"?{request.url.query}" if request.url.query else ""
    # A day in caches, not forever: a regroup may make another listing the primary.
    return RedirectResponse(dest + query, status.HTTP_301_MOVED_PERMANENTLY, headers={"Cache-Control": "public, max-age=86400"})


def _more_html(session: Session, cfg: Settings, lang: str, row: EventRow) -> str:
    """Other upcoming events at the same venue (else in the same city) and the city's pages: an event page
    alone is a few lines, which Google crawled and left out of its index ("Crawled - currently not indexed")."""
    n = cfg.site.related_events
    if n <= 0:
        return ""
    others = (EventRow.id != row.id, _NOT_PLACE)
    rows, near = [], ""
    if row.venue_name:
        rows, near = _upcoming(session, like_contains(EventRow.venue_name, row.venue_name, whole=True), *others, limit=n, abroad=None), row.venue_name
    if not rows and row.city:
        rows, near = _upcoming(session, EventRow.city == row.city, *others, limit=n, abroad=None), row.city
    head = (f"עוד ב{near}" if lang == "he" else f"More at {near}") if rows else ""
    links = _related(session, cfg, lang, venue_path(session, row.venue_name)) if row.venue_name else []
    return (f"<section><h2>{escape(head)}</h2>{_event_list_html(rows, cfg, lang)}</section>" if rows else "") + _links_html(links, lang)


def like_contains(column: Any, value: str, *, whole: bool = False) -> ColumnElement[bool]:
    """Case-insensitive substring match with the visitor's % and _ taken literally ("100% club" is not every venue).
    ``whole``: the whole value, any case - a venue's page is that venue only ("היכל התרבות" is not every
    היכל התרבות in the country).

    ``whole`` is lower() = lower(), not ILIKE: an ILIKE can use no btree index, and the venue lookup of
    every event page ("more at this venue", twice) scanned the whole events table, ~200 ms a page
    (2026-11-22: crawler bursts of /e/ pages ran out of build slots and got 503s). On a venue_name column
    it reads ix_events_venue_name_lower."""
    if whole:
        return func.lower(column) == func.lower(value)
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return column.ilike(f"%{escaped}%", escape="\\")


def venue_page(session: Session, cfg: Settings, lang: str, name: str) -> Page:
    t = TEXT[lang]
    # Abroad too: the venues index and sitemap list venues abroad, and the app's venue page shows their events.
    rows = _upcoming(session, like_contains(EventRow.venue_name, name, whole=True), abroad=None)
    path = venue_path(session, name)  # /v/<code> (partylinks.page_codes); /venue/<name> before it has one
    place: dict[str, Any] = {"@context": "https://schema.org", **(_place(rows[0]) if rows else {"@type": "Place"}), "name": name}
    place["@type"] = "MusicVenue"
    place["url"] = _url(cfg, path)
    if rows:
        place["event"] = [_event_ref(r, cfg) for r in rows]
    spot = next((r for r in rows if (r.extra or {}).get(PLACE_LISTING)), None)
    details = place_seo(session, spot, cfg.place_info, lang, _url(cfg, path), _cover(cfg, spot)) if spot else None
    profile = venue_profile_for(session, cached_venue_profiles(session), name)
    about = (profile.about if profile else None) or t["venue_desc"].format(name=name)
    logo = cfg.site.base_url + logo if profile and (logo := venue_logo_path(profile)) else None
    place["description"] = about
    if logo:
        place["image"] = logo
    if profile and profile.links:
        place["sameAs"] = profile.links
    return Page(
        # Abroad: the venue's city, not "upcoming events in Israel" (Madarae is in San Francisco).
        title=f"{name} · {rows[0].city if rows and rows[0].country and rows[0].city else t['upcoming']} · {cfg.site.name}",
        description=about[: cfg.seo.description_chars],
        path=path,
        lang=lang,
        image=logo or (_cover(cfg, rows[0]) if rows else None),
        jsonld=[details[0] if details else place, _breadcrumbs(cfg, lang, (t["venues"], "/venues"), (name, path))],
        body=f"<h1>{escape(name)}</h1><p>{escape(about)}</p>" + (details[1] if details else "") + _event_list_html(rows, cfg, lang)
        + _links_html(_related(session, cfg, lang, path), lang),
        noindex=not rows,
    )


def artist_page(session: Session, cfg: Settings, lang: str, name: str) -> Page:
    t = TEXT[lang]
    rows = _upcoming(session, lineup_has(name), abroad=None)  # the whole name, abroad too: as /events?artist=
    path = artist_path(session, name)  # /a/<code> (partylinks.page_codes); /artist/<name> before it has one
    person: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "Person",
        "name": name,
        "url": _url(cfg, path),
        "performerIn": [_event_ref(r, cfg) for r in rows],
    }
    about = (artist_bio(session, cfg, lang, name) if rows else None) or t["artist_desc"].format(name=name)
    person["description"] = about
    if links := artist_links_for(session, cfg.artist_links, [name]).get(name):
        person["sameAs"] = [link["url"] for link in links]  # Spotify, YouTube, Instagram... (partylinks.artist_links)
    return Page(
        title=f"{name} · {t['artists']} · {cfg.site.name}",
        description=about,
        path=path,
        lang=lang,
        image=_cover(cfg, rows[0]) if rows else None,
        jsonld=[person, _breadcrumbs(cfg, lang, (t["artists"], "/artists"), (name, path))],
        body=f"<h1>{escape(name)}</h1><p>{escape(about)}</p>" + _event_list_html(rows, cfg, lang),
        noindex=not rows,
    )


def _names(session: Session, kind: str, verified_only: bool = False) -> list[str]:
    """Venue / artist names, most events first. Only the one column (not ~28k whole rows); "PETTRA" and
    "Pettra" are one name (one page, one sitemap URL), spelled the most used way, as /categories does."""
    column = EventRow.venue_name if kind == "venues" else EventRow.lineup
    spellings: Counter[str] = Counter()
    for value in session.scalars(select(column).where(upcoming_filter(), EventRow.is_primary.is_(True))):
        names: list[str] = [value] if isinstance(value, str) else list(value or [])  # a venue or a lineup
        spellings.update(n for n in names if n)
    merged: dict[str, tuple[str, int]] = {}
    for name, n in spellings.most_common():
        shown, total = merged.get(name.casefold(), (name, 0))
        merged[name.casefold()] = (shown, total + n)
    if kind == "artists" and verified_only:
        from partylinks.artistdb import ArtistProfileRow  # lazily: artistdb imports db (see artist_links)

        profiled = set(session.scalars(select(ArtistProfileRow.key)))
        merged = {k: v for k, v in merged.items() if k in profiled}
    return [name for name, _ in sorted(merged.values(), key=lambda item: (-item[1], item[0]))]


def index_page(session: Session, cfg: Settings, lang: str, kind: str) -> Page:
    t = TEXT[lang]
    names = _names(session, kind, cfg.site.artists_verified_only)[: cfg.seo.index_names]
    def href(n: str) -> str:
        return venue_path(session, n) if kind == "venues" else artist_path(session, n)

    links = "".join(f'<li><a href="{escape(href(n))}">{escape(n)}</a></li>' for n in names)
    return Page(
        title=f"{t[kind]} · {cfg.site.name}",
        description=t["site_desc"],
        path=f"/{kind}",
        lang=lang,
        jsonld=[_breadcrumbs(cfg, lang, (t[kind], f"/{kind}"))],
        body=f"<h1>{escape(t[kind])}</h1><ul>{links}</ul>",
    )


def map_page(session: Session, cfg: Settings, lang: str) -> Page:
    t = TEXT[lang]
    rows = _upcoming(session, EventRow.latitude.is_not(None), limit=cfg.seo.map_rows)
    return Page(
        title=f"{t['map']} · {cfg.site.name}",
        description=t["site_desc"],
        path="/map",
        lang=lang,
        jsonld=[_breadcrumbs(cfg, lang, (t["map"], "/map"))],
        body=f"<h1>{escape(t['map'])}</h1>" + _event_list_html(rows, cfg, lang),
    )


def abroad_page(session: Session, cfg: Settings, lang: str) -> Page:
    t = TEXT[lang]
    rows = list(
        session.scalars(
            select(EventRow)
            .where(upcoming_filter(), EventRow.country.is_not(None), EventRow.is_primary.is_(True))
            .order_by(EventRow.start_at.asc().nulls_first())
            .limit(cfg.seo.list_limit)
            .options(selectinload(EventRow.images))
        )
    )
    return Page(
        title=f"{t['abroad']} · {cfg.site.name}",
        description=t["abroad_desc"],
        path="/abroad",
        lang=lang,
        jsonld=[_breadcrumbs(cfg, lang, (t["abroad"], "/abroad"))],
        body=f"<h1>{escape(t['abroad'])}</h1>" + _event_list_html(rows, cfg, lang) + _links_html(_related(session, cfg, lang, "/abroad"), lang),
        noindex=not rows,
    )


def accessibility_page(session: Session, cfg: Settings, lang: str) -> Page:
    a = cfg.site.accessibility
    he = lang == "he"
    title = "הצהרת נגישות" if he else "Accessibility statement"
    text = (
        f"{cfg.site.name} פועל להנגשת האתר לכלל הגולשים, בהתאם לתקנות שוויון זכויות לאנשים עם מוגבלות "
        "(התאמות נגישות לשירות), התשע\"ג-2013, ולתקן הישראלי ת\"י 5568 (WCAG 2.0 ברמה AA)."
        if he
        else f"{cfg.site.name} works to make this website accessible to everyone, per the Israeli Equal Rights for "
        "Persons with Disabilities regulations (2013) and Israeli Standard IS 5568 (WCAG 2.0 level AA)."
    )
    contact = ""
    if a.has_contact:
        items = [a.coordinator, a.phone]  # never the email: the page reveals it on a click (harvesters)
        contact = "<ul>" + "".join(f"<li>{escape(i)}</li>" for i in items if i) + "</ul>"
    return Page(
        title=f"{title} · {cfg.site.name}",
        description=text,
        path="/accessibility",
        lang=lang,
        jsonld=[_breadcrumbs(cfg, lang, (title, "/accessibility"))],
        body=f"<h1>{title}</h1><p>{escape(text)}</p>{contact}"
        + f'<p><a href="/contact">{"צור קשר" if he else "Contact us"}</a></p>',
    )


def privacy_page(session: Session, cfg: Settings, lang: str) -> Page:
    he = lang == "he"
    title = "מדיניות פרטיות ועוגיות" if he else "Privacy and cookie policy"
    text = (
        f"{cfg.site.name} פועל לפי חוק הגנת הפרטיות, התשמ\"א-1981 (כולל תיקון 13). השימוש באתר אינו "
        "מחייב הרשמה (חשבון Google הוא רשות) ואין בו עוגיות פרסום; נשמרים בדפדפן רק פריטים הכרחיים, וסטטיסטיקת גלישה (Google Analytics) ותוכן מצד שלישי "
        "(מפה) נטענים רק בהסכמה."
        if he
        else f"{cfg.site.name} follows the Israeli Privacy Protection Law, 1981 (including Amendment 13). Using the site "
        "needs no sign-up (a Google or Facebook account is optional) and there are no advertising cookies; only necessary items are stored in the browser, and usage statistics "
        "(Google Analytics) and third-party content (the map) load only with consent."
    )
    contact = ""  # the address is revealed on the page by a click, never in the HTML (harvesters)
    return Page(
        title=f"{title} · {cfg.site.name}",
        description=text,
        path="/privacy",
        lang=lang,
        jsonld=[_breadcrumbs(cfg, lang, (title, "/privacy"))],
        body=f"<h1>{title}</h1><p>{escape(text)}</p>{contact}",
    )


def terms_page(session: Session, cfg: Settings, lang: str) -> Page:
    he = lang == "he"
    title = "תנאי שימוש" if he else "Terms of use"
    text = (
        f"{cfg.site.name} רק אוסף ומציג אירועים שנמכרים באתרים אחרים, ואינו מוכר כרטיסים ואינו צד לעסקה. האתר "
        "ובעליו אינם אחראים לאירועים, לתוכנם, למחירים או לשינויי מחיר; הרכישה באחריות אתר הכרטיסים והמארגן."
        if he
        else f"{cfg.site.name} only collects and shows events sold on other sites; it sells no tickets and is not a "
        "party to any purchase. The site and its owners are not responsible for the events, their content, prices "
        "or price changes; purchases are the responsibility of the ticketing site and the organizer."
    )
    return Page(
        title=f"{title} · {cfg.site.name}",
        description=text,
        path="/terms",
        lang=lang,
        jsonld=[_breadcrumbs(cfg, lang, (title, "/terms"))],
        body=f"<h1>{title}</h1><p>{escape(text)}</p>",
    )


# About, FAQ, contact and partnerships: the React app (web/src/pages/Info.tsx) has the full text;
# crawlers that don't run JavaScript get this summary. path -> ((title he, en), (text he, en)).
INFO_PAGES = {
    "/about": (("אודות", "About"), (
        "{name} אוסף את כל האירועים, המסיבות וההופעות בישראל מעשרות אתרי כרטיסים למקום אחד, כדי שיהיה קל למצוא לאן יוצאים.",
        "{name} collects every event, party and show in Israel from dozens of ticketing sites into one place, so finding where to go out is easy.",
    )),
    "/faq": (("שאלות נפוצות", "FAQ"), (
        "תשובות לשאלות נפוצות על {name}: מאיפה מגיעים האירועים, האם אנחנו מוכרים כרטיסים, כמה זה עולה ואיך מוסיפים אירוע.",
        "Answers to common questions about {name}: where the events come from, whether we sell tickets, what it costs and how to add an event.",
    )),
    "/contact": (("צור קשר", "Contact us"), (
        "שאלה, הצעה, טעות באירוע או אירוע חסר? כתבו ל-{name} ונחזור אליכם.",
        "A question, a suggestion, a wrong detail or a missing event? Write to {name} and we'll get back to you.",
    )),
    "/stores": (("חנויות הכרטיסים", "Ticket stores"), (
        "כל אתרי הכרטיסים, המועדונים והיכלי התרבות ש-{name} אוסף מהם אירועים, וכמה אירועים קרובים יש לכל אחד.",
        "Every ticketing site, club and culture hall {name} collects events from, and how many upcoming events each one has.",
    )),
    "/partners": (("פרסום ושיתופי פעולה", "Advertise with us"), (
        "מפיקים, מקומות, אתרי כרטיסים ומותגים: בואו נעבוד יחד כדי שהאירועים שלכם יגיעו לעוד אנשים ב-{name}.",
        "Promoters, venues, ticketing sites and brands: let's work together to bring your events to more people on {name}.",
    )),
    # Events users post (web/src/community/SubmitPage.tsx, partylinks.community).
    "/submit": (("הוספת אירוע", "Add an event"), (
        "מפיקים, מקומות ואמנים: פרסמו את האירוע הציבורי שלכם ב-{name} בחינם, עם קישור לכרטיסים או כניסה חופשית.",
        "Promoters, venues and artists: list your public event on {name} for free, with a ticket link or free entry.",
    )),
    # The request form (web/src/promote/PromotePage.tsx, partylinks.promote).
    "/promote": (("קידום אירוע", "Promote your event"), (
        "האירוע שלכם כבר ב-{name}? בחרו אותו, ספרו לנו מה תרצו לקדם, ונחזור אליכם עם הצעת מחיר לפרסום ממומן.",
        "Your event is already on {name}? Pick it, tell us what you want to promote, and we'll come back with a quote for sponsored placement.",
    )),
}


INFO_TEXT = Path(__file__).resolve().parents[2] / "web" / "src" / "pages" / "infoText.json"  # shared with Info.tsx


@cache
def _info_texts() -> dict[str, Any]:
    return json.loads(INFO_TEXT.read_text(encoding="utf-8"))


def _info_text(path: str, lang: str) -> tuple[str, list[dict[str, Any]]]:
    """/about and /faq in full, as the web app shows them: (HTML, JSON-LD). A crawler without JavaScript got one sentence."""
    if path == "/faq":
        faq = [(q, a) for q, a in _info_texts()["faq"][lang]]
        return "".join(f"<h2>{escape(q)}</h2><p>{escape(a)}</p>" for q, a in faq), _faq_ld(faq)
    if path == "/about":
        t = _info_texts()["about"][lang]
        how = "".join(f"<li>{escape(x)}</li>" for x in t["how"])
        return (f"<p>{escape(t['intro'])}</p><h2>{escape(t['whyTitle'])}</h2><p>{escape(t['why'])}</p>"
                f"<h2>{escape(t['howTitle'])}</h2><ul>{how}</ul><h2>{escape(t['freeTitle'])}</h2><p>{escape(t['free'])}</p>"), []  # fmt: skip
    return "", []


def info_page(path: str) -> Any:
    if path == "/partners":  # the full page: partners_page.py, texts shared with the React page
        from partylinks.partners_page import partners_page  # local: it imports this module

        return partners_page

    def build(session: Session, cfg: Settings, lang: str) -> Page:
        i = 0 if lang == "he" else 1
        title, text = INFO_PAGES[path][0][i], INFO_PAGES[path][1][i].format(name=cfg.site.name)
        more, ld = _info_text(path, lang)
        return Page(
            title=f"{title} · {cfg.site.name}",
            description=text,
            path=path,
            lang=lang,
            jsonld=[*ld, _breadcrumbs(cfg, lang, (title, path))],
            body=f"<h1>{escape(title)}</h1><p>{escape(text)}</p>{more}",  # no email: revealed on the page by a click
        )

    return build


# --------------------------------------------------------------------------- landing pages
# kind: "tonight" | "weekend" | "genre" | "city", or "genre_tonight" / "genre_weekend" for one genre
# tonight or this weekend ("טכנו הערב", "סטנדאפ בסופ״ש"). Every page needs seo.genre_page_min events.
WHENS = ("tonight", "weekend")
# /price/<slug>: the price filter's bands (PRICE_BANDS), as PRICE_PAGES in web/src/pages/Home.tsx.
PRICE_PAGES = {"under-50": "u50", "50-150": "50_150", "150-300": "150_300", "300-plus": "300p"}
PRICE_LABELS = {"u50": ("עד ₪50", "up to ₪50"), "50_150": ("ב־₪50–150", "for ₪50–150"),
                "150_300": ("ב־₪150–300", "for ₪150–300"), "300p": ("ב־₪300 ומעלה", "for ₪300 and up")}  # fmt: skip


def _price_where(band: str) -> list[ColumnElement[bool]]:
    """Any ticket in the band, as the API's min_price / max_price."""
    low, high = PRICE_BANDS[band]
    return ([EventRow.group_max_price >= low] if low is not None else []) + (
        [EventRow.group_min_price <= high] if high is not None else []
    )


def price_pages(session: Session) -> dict[str, str]:
    """{slug: band} of the price pages with enough upcoming events."""
    return _facet(("price",), lambda: {
        slug: band for slug, band in PRICE_PAGES.items()
        if (session.scalar(select(func.count()).select_from(EventRow).where(upcoming_filter(), *_price_where(band))) or 0) >= get_settings().seo.genre_page_min
    })  # fmt: skip


def _genre_filter(genre: str, cfg: Settings) -> ColumnElement[bool]:
    # An umbrella genre ("electronic") also matches its sub-genres (techno, house...).
    # The slug comes from the address: "%" / "_" in it are letters, not wildcards (security audit 5.12.2026).
    genres = cfg.enrichment.expand_genres([genre])
    return or_(*(cast(EventRow.genres, String).like(like_pattern(f'"{g}"'), escape="\\") for g in genres))


def _when_where(when: str | None, cfg: Settings) -> list[ColumnElement[bool]]:
    today = datetime.now(ZoneInfo(cfg.timezone)).date()
    if when == "now":  # /now: open at this hour (a bar's happy hour, a party in progress)
        return open_now_filters(ZoneInfo(cfg.timezone))
    if when == "tonight":
        return [EventRow.local_date == today]
    if when == "weekend":
        return [EventRow.is_weekend.is_(True), EventRow.local_date <= today + timedelta(days=7)]
    return []


def genre_counts(session: Session, cfg: Settings | None = None, when: str | None = None) -> dict[str, int]:
    """Genres with enough upcoming events (tonight / this weekend) for a landing page, most events first."""

    def build() -> dict[str, int]:
        counts: Counter[str] = Counter()
        # Parents expanded once per distinct combination, not per event; only the displayed (is_primary) copy, so thin
        # pages no longer ride on a duplicate's.
        rows = _tally(session, (EventRow.genres,), EventRow.is_primary.is_(True), EventRow.country.is_(None),
                      *(_when_where(when, cfg) if cfg else []))  # fmt: skip
        for genres, n in rows:
            for genre in (cfg.enrichment.with_parents(genres or []) if cfg else genres or []):
                counts[genre] += n
        least = get_settings().seo.genre_page_min
        return {g: n for g, n in counts.most_common() if n >= least}

    # Every event page asked afresh, in both languages: 315 ms each time, most of its build (production, 16.12.2026).
    return _facet(("genre_counts", id(cfg), when), build)


# A town that is not in the config (GeoNames, places.py) gets a city page only with this many upcoming
# events (seo.town_page_min): the busiest towns (Shoham, Ganei Tikva, Tiberias...), not every village with a show or two.


def _page_cities(cfg: Settings) -> list[CitySettings]:
    """Configured cities, then every other Israeli town (GeoNames), with a plain-ASCII URL key ("yavne", not "yavné")."""
    configured = {c.key for c in cfg.enrichment.cities}
    return [c if c.key in configured else c.model_copy(update={"key": _ascii_slug(c.key)})
            for c in all_cities(cfg.enrichment.cities, cfg.enrichment.places_min_population)]  # fmt: skip


def _ascii_slug(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")


FACET_STALE_S = 600.0  # an expired answer is still given this long while one request counts it again
FACET_WAIT_S = 15.0  # the first answer: wait this long for the request already counting it, then count it too


class _Facets:
    """Answers kept by key with the time each was built, and a lock per key: one request counts, never all of them."""

    def __init__(self) -> None:
        self.items: dict[tuple[Any, ...], tuple[float, Any]] = {}
        self.locks: defaultdict[tuple[Any, ...], threading.Lock] = defaultdict(threading.Lock)

    def clear(self) -> None:
        self.items.clear()

    def put(self, key: tuple[Any, ...], value: Any) -> None:
        now = time.monotonic()
        self.items[key] = (now, value)
        for old in [k for k, (built, _) in list(self.items.items()) if now - built > FACET_STALE_S]:
            self.items.pop(old, None)  # yesterday's settings object, a page nobody asks for


@cache
def _facets() -> _Facets:
    return _Facets()


def _facet[T](key: tuple[Any, ...], build: Callable[[], T]) -> T:
    """Which cities, genres, regions and countries have pages: every SEO page asks, several times, and each answer
    reads all upcoming events. Reused for ``api.cache_ttl_seconds``, the age a cached page may reach anyway; then one
    request counts again and the others get the last answer meanwhile. Callers never mutate it."""
    store, ttl = _facets(), get_settings().api.cache_ttl_seconds

    def kept(age: float) -> tuple[Any] | None:
        hit = store.items.get(key)
        return (hit[1],) if hit and time.monotonic() - hit[0] < age else None

    if hit := kept(ttl):
        return hit[0]
    old, lock = kept(FACET_STALE_S), store.locks[key]
    # Bounded: the one counting may itself wait for a database connection that a waiting request holds.
    mine = lock.acquire(blocking=False) if old else lock.acquire(timeout=FACET_WAIT_S)
    if not mine and old:
        return old[0]
    try:
        if hit := kept(ttl):  # counted while this one waited
            return hit[0]
        value = build()
        store.put(key, value)
        return value
    finally:
        if mine:
            lock.release()


def _tally(session: Session, columns: tuple[Any, ...], *where: ColumnElement[bool]) -> list[Any]:
    """(*columns, how many) of the upcoming events, counted by the database. Read row by row and counted here, 356,000
    events took a process ~1 s of its one core for each of the lists below, every minute (production, 16.12.2026)."""
    return list(session.execute(select(*columns, func.count()).where(upcoming_filter(), *where).group_by(*columns)))


def _counter(session: Session, column: Any, *where: ColumnElement[bool]) -> Counter[Any]:
    return Counter({value: n for value, n in _tally(session, (column,), *where)})


def city_pages(session: Session, cfg: Settings, when: str | None = None) -> list[CitySettings]:
    """Cities with enough upcoming events (tonight / this weekend) for a page."""

    def build() -> list[CitySettings]:
        counts = _counter(session, EventRow.city, *_when_where(when, cfg))
        configured = {c.key for c in cfg.enrichment.cities}
        return [c for c in _page_cities(cfg) if counts[c.he] >= (cfg.seo.genre_page_min if c.key in configured else cfg.seo.town_page_min)]

    return _facet(("city_pages", id(cfg), when), build)


def city_genre_counts(session: Session, cfg: Settings, when: str | None = None) -> dict[str, dict[str, int]]:
    """City (Hebrew name) -> genres with enough upcoming events there (tonight / this weekend) for a /city/<key>/<genre> page
    (/city/<key>/<genre>/weekend)."""

    def build() -> dict[str, dict[str, int]]:
        counts: dict[str, Counter[str]] = {}
        rows = _tally(session, (EventRow.city, EventRow.genres), EventRow.is_primary.is_(True), EventRow.country.is_(None),
                      EventRow.city.is_not(None), *_when_where(when, cfg))  # fmt: skip
        for city, genres, n in rows:
            if city:
                cnt = counts.setdefault(city, Counter())
                for genre in cfg.enrichment.with_parents(genres or []):
                    cnt[genre] += n
        return {c: {g: n for g, n in cnt.most_common() if n >= cfg.seo.genre_page_min} for c, cnt in counts.items()}

    return _facet(("city_genre_counts", id(cfg), when), build)


# Regions of the country with a /region/<key> page: (name, "in <name>" in Hebrew, English name).
# Tel Aviv and Eilat are cities with their own pages.
REGION_NAMES = {
    "gush_dan": ("גוש דן והמרכז", "בגוש דן ובמרכז", "Gush Dan and the Center"),
    "sharon": ("השרון", "בשרון", "the Sharon"),
    "jerusalem": ("ירושלים והסביבה", "בירושלים והסביבה", "the Jerusalem area"),
    "haifa": ("חיפה והקריות", "בחיפה ובקריות", "Haifa and the Krayot"),
    "galilee": ("הצפון והגליל", "בצפון ובגליל", "the North and Galilee"),
    "negev": ("הדרום והנגב", "בדרום ובנגב", "the South and the Negev"),
}


def region_pages(session: Session) -> list[str]:
    def build() -> list[str]:
        counts = _counter(session, EventRow.area, EventRow.country.is_(None))
        return [k for k in REGION_NAMES if counts[k] >= get_settings().seo.genre_page_min]

    return _facet(("region_pages",), build)


def abroad_countries(session: Session) -> dict[str, str]:
    """URL slug (English name) -> country code, for countries with enough upcoming events for /abroad/<slug>."""

    def build() -> dict[str, str]:
        counts = _counter(session, EventRow.country, EventRow.country.is_not(None))
        out: dict[str, str] = {}
        for code, n in counts.most_common():
            if code and n >= get_settings().seo.genre_page_min and is_country(code):
                out[_ascii_slug(country_name(code, "en"))] = code
        return out

    return _facet(("abroad_countries",), build)


_HEBREW = re.compile(r"[\u0590-\u05ff]")
_YIDDISH = re.compile(r"ע|\Bא|יי")  # ע and a mid-word א as vowels: "בערלין", "לאנדאן", not "ברלין", "לונדון"


def hebrew_city_name(names: tuple[str, ...]) -> str | None:
    """The Hebrew one of a city's GeoNames names. Their Hebrew-script names list Yiddish first
    ("פאריז", "בארצעלאנע"): the one with the fewest Yiddish vowel letters, the first of equals."""
    hebrew = [n for n in names if _HEBREW.search(n)]
    return min(hebrew, key=lambda n: len(_YIDDISH.findall(n))) if hebrew else None


@dataclass(frozen=True)
class AbroadCity:
    """A city abroad with a page, /abroad/<country slug>/<slug>: its names and the stored spellings of it."""

    code: str  # country, ISO alpha-2
    country_slug: str
    slug: str  # its GeoNames (English) name, plain ASCII
    he: str
    en: str
    spellings: tuple[str, ...]  # every EventRow.city stored for it ("Paris", "פריז", "פריז, צרפת")
    events: int
    center: tuple[float, float] | None

    @property
    def path(self) -> str:
        return f"/abroad/{self.country_slug}/{self.slug}"

    def name(self, lang: str) -> str:
        return self.he if lang == "he" else self.en

    @property
    def in_he(self) -> str:
        """"בפריז"; a name GeoNames has no Hebrew for keeps its Latin spelling after a hyphen: "ב-Astoria"."""
        return f"ב{self.he}" if _HEBREW.search(self.he) else f"ב-{self.he}"


def abroad_cities(session: Session) -> list[AbroadCity]:
    """Cities abroad with enough upcoming events for a page, busiest first, in countries that have one.
    A city named in two languages by different sellers ("Paris" / "פריז") is one city (its GeoNames id)."""

    def build() -> list[AbroadCity]:
        slugs = {code: slug for slug, code in abroad_countries(session).items()}
        rows = _tally(session, (EventRow.city, EventRow.country), EventRow.country.is_not(None), EventRow.city.is_not(None))
        counts: Counter[tuple[str, str]] = Counter({(city, code): n for city, code, n in rows if city and code})
        groups: dict[tuple[str, int], tuple[tuple[str, ...], Counter[str]]] = {}
        for (city, code), n in counts.items():
            found = city_abroad(city, code) if code in slugs else None
            if found:
                groups.setdefault((code, found[0]), (found[1], Counter()))[1][city] += n
        out: list[AbroadCity] = []
        taken: set[str] = set()
        for (code, _), (names, spelled) in sorted(groups.items(), key=lambda g: -g[1][1].total()):
            en = next((n for n in names if not _HEBREW.search(n)), names[0])
            hebrew = [s for s, _ in spelled.most_common() if _HEBREW.search(s)]
            he = city_name(hebrew[0], code) if hebrew else hebrew_city_name(names) or en
            slug = _ascii_slug(en)
            if spelled.total() < get_settings().seo.genre_page_min or not slug or f"{code}/{slug}" in taken:
                continue
            taken.add(f"{code}/{slug}")
            out.append(AbroadCity(code, slugs[code], slug, he, en, tuple(spelled), spelled.total(), city_point(en, code)))
        return out

    return _facet(("abroad_cities",), build)


def _abroad_city(path: str, session: Session) -> AbroadCity | None:
    return next((c for c in abroad_cities(session) if c.path == path), None)


def abroad_city_genres(session: Session, cfg: Settings, when: str | None = None) -> dict[str, dict[str, int]]:
    """City abroad (its path) -> its upcoming events (tonight / this weekend) by genre, the genres with
    enough of them for a /abroad/<country>/<city>/<genre> page; "" holds the city's total."""

    def build() -> dict[str, dict[str, int]]:
        # Keyed as the rows come (nullable columns, though the query keeps only rows with both).
        paths: dict[tuple[str | None, str | None], str] = {
            (spelled, c.code): c.path for c in abroad_cities(session) for spelled in c.spellings
        }
        counts: dict[str, Counter[str]] = {}
        rows = _tally(session, (EventRow.city, EventRow.country, EventRow.genres), EventRow.country.is_not(None),
                      EventRow.city.is_not(None), *_when_where(when, cfg))  # fmt: skip
        for city, code, genres, n in rows:
            if (path := paths.get((city, code))) is not None:
                cnt = counts.setdefault(path, Counter())
                for genre in ("", *cfg.enrichment.with_parents(genres or [])):
                    cnt[genre] += n
        return {p: {g: n for g, n in cnt.most_common() if n >= cfg.seo.genre_page_min} for p, cnt in counts.items()}

    return _facet(("abroad_city_genres", id(cfg), when), build)


def abroad_city_subpages(session: Session, cfg: Settings, world: AbroadCity) -> list[str]:
    """The sub-pages a city abroad has: tonight, this weekend (enough events in it), then its genres."""
    whens = [w for w in WHENS if "" in abroad_city_genres(session, cfg, w).get(world.path, {})]
    return [*whens, *(g for g in abroad_city_genres(session, cfg).get(world.path, {}) if g)]


def cities_index(session: Session, cfg: Settings, lang: str) -> list[dict[str, Any]]:
    """Every city with a page, by country: Israel first, then the countries abroad (busiest first).
    [{code, name, path, events, cities: [{path, name, events}]}]: what /cities shows."""

    def build() -> list[dict[str, Any]]:
        rows = _tally(session, (EventRow.city, EventRow.area, EventRow.in_target_city), EventRow.country.is_(None))
        counts: Counter[str | None] = Counter()
        # Each city's region (the page groups Israel's cities by it): its events' most common region area;
        # the target city's events carry neighbourhoods instead (Tel Aviv: Gush Dan), Eilat's its own area (the South).
        areas: dict[str, Counter[str]] = {}
        for city, area, target, n in rows:
            counts[city] += n
            region = "gush_dan" if target else "negev" if area == "eilat" else area
            if city and region in REGION_NAMES:
                areas.setdefault(city, Counter())[region] += n
        israel = sorted(city_pages(session, cfg), key=lambda c: -counts[c.he])
        region_of = {c.he: (areas[c.he].most_common(1)[0][0] if c.he in areas else "other") for c in israel}
        out = [{
            "code": "IL", "name": "ישראל" if lang == "he" else "Israel", "path": "/", "events": sum(counts[c.he] for c in israel),
            "cities": [{"path": f"/city/{c.key}", "name": c.he if lang == "he" else c.en, "events": counts[c.he], "region": region_of[c.he]}
                       for c in israel],
            "regions": [{"key": k, "name": v[0] if lang == "he" else v[2].removeprefix("the ")} for k, v in REGION_NAMES.items()]
            + [{"key": "other", "name": "עוד ערים" if lang == "he" else "More cities"}],
        }]  # fmt: skip
        countries = _counter(session, EventRow.country, EventRow.country.is_not(None))
        by_country: dict[str, list[AbroadCity]] = {}
        for c in abroad_cities(session):
            by_country.setdefault(c.code, []).append(c)
        for slug, code in abroad_countries(session).items():
            out.append({
                "code": code, "name": country_name(code, lang), "path": f"/abroad/{slug}", "events": countries[code],
                "cities": [{"path": c.path, "name": c.name(lang), "events": c.events} for c in by_country.get(code, [])],
            })  # fmt: skip
        return out

    return _facet(("cities_index", id(cfg), lang), build)


def cities_page(session: Session, cfg: Settings, lang: str) -> Page:
    he = lang == "he"
    title = "ערים: אירועים לפי עיר, בישראל ובחו״ל" if he else "Cities: events by city, in Israel and abroad"
    desc = ("כל הערים עם אירועים קרובים, לפי מדינה: ערי ישראל וערים בחו״ל, עם מסיבות, הופעות ופסטיבלים."
            if he else "Every city with upcoming events, by country: Israel's cities and cities abroad, with parties, concerts and festivals.")  # fmt: skip
    body = f"<h1>{escape(title)}</h1><p>{escape(desc)}</p>"
    for country in cities_index(session, cfg, lang):
        items = "".join(f'<li><a href="{escape(c["path"])}">{escape(c["name"])}</a></li>' for c in country["cities"])
        body += f'<section><h2><a href="{escape(country["path"])}">{escape(country["name"])}</a></h2><ul>{items}</ul></section>'
    crumb = "ערים" if he else "Cities"
    return Page(title=f"{title} · {cfg.site.name}", description=desc, path="/cities", lang=lang,
                jsonld=[_breadcrumbs(cfg, lang, (crumb, "/cities"))], body=body)  # fmt: skip


def _nearby(city: CitySettings, cities: list[CitySettings], n: int = 4) -> list[CitySettings]:
    if not city.center:
        return []
    lat, lng = city.center
    others = [c for c in cities if c.center and c.key != city.key]
    return sorted(others, key=lambda c: (c.center[0] - lat) ** 2 + ((c.center[1] - lng) * 0.85) ** 2)[:n]  # type: ignore[index]


@cache
def _city_intros(path: Path = CONTENT_DIR / "city_intros.yaml") -> dict[str, dict[str, str]]:
    """Hand-written intro paragraph per city page (content/city_intros.yaml), if there is one."""
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {} if path.is_file() else {}


def _landing_paths(session: Session, cfg: Settings) -> list[tuple[str, str, str]]:
    """(path, Hebrew name, English name) of every landing page that currently has enough events."""
    out = [("/places", "מקומות", "Places"), ("/now", "מה פתוח עכשיו", "Open now"), ("/tonight", "מה עושים הערב", "Tonight"), ("/weekend", "סוף השבוע", "This weekend")]
    cities = city_pages(session, cfg)
    out += [(f"/city/{c.key}", c.he, c.en) for c in cities]
    out += [(f"/genre/{g}", genre_label(g, "he"), genre_label(g, "en")) for g in genre_counts(session, cfg)]
    for when, he, en in (("tonight", "הערב", "tonight"), ("weekend", "בסופ״ש", "this weekend")):
        out += [(f"/genre/{g}/{when}", f"{genre_label(g, 'he')} {he}", f"{genre_label(g, 'en')} {en}")
                for g in genre_counts(session, cfg, when)]  # fmt: skip
        out += [(f"/city/{c.key}/{when}", f"{he} ב{c.he}", f"{c.en} {en}") for c in city_pages(session, cfg, when)]
    by_city = city_genre_counts(session, cfg)
    out += [(f"/city/{c.key}/{g}", f"{genre_label(g, 'he')} ב{c.he}", f"{genre_label(g, 'en')} in {c.en}")
            for c in cities for g in by_city.get(c.he, {})]  # fmt: skip
    for when, he, en in (("tonight", "הערב", "tonight"), ("weekend", "בסופ״ש", "this weekend")):
        here = city_genre_counts(session, cfg, when)
        out += [(f"/city/{c.key}/{g}/{when}", f"{genre_label(g, 'he')} ב{c.he} {he}", f"{genre_label(g, 'en')} in {c.en} {en}")
                for c in cities for g in here.get(c.he, {})]  # fmt: skip
    out += [(f"/region/{k.replace('_', '-')}", f"אירועים {REGION_NAMES[k][1]}", f"Events in {REGION_NAMES[k][2]}") for k in region_pages(session)]
    out += [(f"/abroad/{slug}", country_name(code, "he"), country_name(code, "en")) for slug, code in abroad_countries(session).items()]
    for c in abroad_cities(session):
        out.append((c.path, c.he, c.en))
        for sub in abroad_city_subpages(session, cfg, c):
            when = {"tonight": ("הערב", "tonight"), "weekend": ("בסופ״ש", "this weekend")}.get(sub)
            out.append((f"{c.path}/{sub}", f"{when[0]} {c.in_he}", f"{c.en} {when[1]}") if when
                       else (f"{c.path}/{sub}", f"{genre_label(sub, 'he')} {c.in_he}", f"{genre_label(sub, 'en')} in {c.en}"))  # fmt: skip
    out += [("/cities", "ערים", "Cities")]
    out += [(f"/price/{slug}", f"אירועים {PRICE_LABELS[b][0]}", f"Events {PRICE_LABELS[b][1]}") for slug, b in price_pages(session).items()]
    from partylinks.holiday_pages.pages import paths as holiday_paths  # local: it imports this module

    out += [("/top", "הכי מבוקשים השבוע", "Most wanted this week"), *holiday_paths(session, cfg)]
    return out


def _landing_text(kind: str, lang: str, label: str, place: str = "") -> tuple[str, str, str, str]:
    """(h1 / title, meta description, intro paragraph, FAQ scope). ``label`` is the genre or city name,
    ``place`` the "in <city / region / country>" phrase."""
    g, p = label, place
    # "אירועי הטכנו", but "אירועי חג המולד" / "אירועי מוזיקה אלקטרונית": a name of several words takes no ה.
    the_g = g if " " in g.strip() else f"ה{g}"
    if lang == "he":
        return {
            "now": ("מה פתוח עכשיו? האפי האוור, מסיבות ואירועים ברגע זה",
                    "מה פתוח עכשיו: האפי האוורים, מסעדות, מסיבות, הופעות ומקומות שפתוחים ברגע זה בישראל, עם שעות, מחירים וכרטיסים.",
                    "כל מה שפתוח ומתקיים עכשיו, לפי השעות של כל מקום ואירוע. מתעדכן כל דקה.", "עכשיו"),
            "tonight": ("מה עושים הערב? כל האירועים הערב בישראל",
                        "מה עושים הערב: כל המסיבות, ההופעות, הסטנדאפ וההצגות של הערב בישראל, עם שעות, מחירים, כניסה חופשית וכרטיסים.",
                        "כל האירועים שמתקיימים הערב, מעודכן כמה פעמים ביום מאתרי הכרטיסים בישראל.", "הערב"),
            "weekend": ("מה עושים בסוף השבוע? אירועים ומסיבות בסופ״ש",
                        "מסיבות, הופעות ואירועים לסוף השבוע הקרוב בישראל: חמישי, שישי ושבת, עם מחירים וכרטיסים.",
                        "כל האירועים של סוף השבוע הקרוב, מחמישי ועד מוצאי שבת.", "בסוף השבוע"),
            "genre": (f"{g}: אירועים ומסיבות קרובים בישראל",
                      f"כל אירועי {the_g} הקרובים בישראל: תאריכים, ליינאפ, מקומות, מחירי כרטיסים וכניסה חופשית.",
                      f"כל אירועי {the_g} הקרובים, מכל אתרי הכרטיסים במקום אחד.", f"בקטגוריית {g}"),
            "genre_tonight": (f"{g} הערב: כל אירועי {the_g} של הערב",
                              f"{g} הערב בישראל: כל אירועי {the_g} שמתקיימים הערב, עם שעות, מקומות, מחירים וכרטיסים.",
                              f"כל אירועי {the_g} של הערב, מעודכן כמה פעמים ביום.", f"בקטגוריית {g} הערב"),
            "genre_weekend": (f"{g} בסופ״ש: אירועי {g} בסוף השבוע הקרוב",
                              f"{g} בסוף השבוע: כל אירועי {the_g} של חמישי, שישי ושבת הקרובים בישראל, עם מחירים וכרטיסים.",
                              f"כל אירועי {the_g} של סוף השבוע הקרוב, מחמישי ועד מוצאי שבת.", f"בקטגוריית {g} בסוף השבוע"),
            "city": (f"מה עושים {p}? אירועים ומסיבות {p}",
                     f"כל האירועים, המסיבות וההופעות הקרובים {p}: תאריכים, ליינאפ, מקומות, מחירי כרטיסים וכניסה חופשית.",
                     f"כל האירועים הקרובים {p}, מכל אתרי הכרטיסים במקום אחד.", p),
            "city_tonight": (f"מה עושים הערב {p}? כל האירועים הערב {p}",
                             f"כל המסיבות, ההופעות והאירועים של הערב {p}: שעות, מקומות, מחירים, כניסה חופשית וכרטיסים.",
                             f"כל האירועים שמתקיימים הערב {p}, מעודכן כמה פעמים ביום.", f"הערב {p}"),
            "city_weekend": (f"מה עושים בסופ״ש {p}? אירועים בסוף השבוע {p}",
                             f"מסיבות, הופעות ואירועים לסוף השבוע הקרוב {p}: חמישי, שישי ושבת, עם מחירים וכרטיסים.",
                             f"כל האירועים של סוף השבוע הקרוב {p}, מחמישי ועד מוצאי שבת.", f"בסוף השבוע {p}"),
            "city_genre": (f"{g} {p}: כל האירועים הקרובים",
                           f"כל אירועי {the_g} הקרובים {p}: תאריכים, ליינאפ, מקומות, מחירי כרטיסים וכניסה חופשית.",
                           f"כל אירועי {the_g} {p}, מכל אתרי הכרטיסים במקום אחד.", f"בקטגוריית {g} {p}"),
            "city_genre_tonight": (f"{g} {p} הערב: כל אירועי הערב",
                                   f"{g} {p} הערב: כל אירועי {the_g} של הערב, עם שעות, מקומות, מחירים וכרטיסים.",
                                   f"כל אירועי {the_g} {p} הערב, מעודכן כמה פעמים ביום.", f"בקטגוריית {g} {p} הערב"),
            "city_genre_weekend": (f"{g} {p} בסופ״ש: כל אירועי סוף השבוע הקרוב",
                                   f"{g} {p} בסוף השבוע: כל אירועי {the_g} של חמישי, שישי ושבת הקרובים, עם שעות, מקומות, מחירים וכרטיסים.",
                                   f"כל אירועי {the_g} {p} בסוף השבוע הקרוב, מחמישי ועד מוצאי שבת.", f"בקטגוריית {g} {p} בסוף השבוע"),
            "region": (f"אירועים {p}: מה עושים {p}",
                       f"כל האירועים, המסיבות וההופעות הקרובים {p}: תאריכים, מקומות, מחירי כרטיסים וכניסה חופשית.",
                       f"כל האירועים הקרובים {p}, מכל אתרי הכרטיסים במקום אחד.", p),
            "abroad_country": (f"אירועים {p}: הופעות ופסטיבלים {p}",
                               f"כרטיסים וחבילות להופעות, מסיבות ופסטיבלים {p}: תאריכים, מקומות ומחירים.",
                               f"כל ההופעות והפסטיבלים הקרובים {p}.", p),
            "abroad_city": (f"מה עושים {p}? הופעות, מסיבות ופסטיבלים {p}",
                            f"כל ההופעות, המסיבות והפסטיבלים הקרובים {p}: תאריכים, מקומות, מחירים וכרטיסים.",
                            f"כל האירועים הקרובים {p}, מאתרי הכרטיסים והחבילות במקום אחד.", p),
            "price": (f"אירועים {g}: הופעות, מסיבות והצגות",
                      f"כל האירועים הקרובים בישראל עם כרטיס {g}: הופעות, מסיבות, סטנדאפ והצגות, עם תאריכים, מקומות וכרטיסים.",
                      f"כל האירועים הקרובים שיש בהם כרטיס {g}, מכל אתרי הכרטיסים במקום אחד.", g),
        }[kind]  # fmt: skip
    return {
        "now": ("What's open now in Israel: happy hours, parties and events",
                "What's open right now in Israel: happy hours, restaurants, parties, live music and places open at this hour, with times, prices and tickets.",
                "Everything open and happening right now, by each place's and event's own hours. Refreshed every minute.", "right now"),
        "tonight": ("What's on tonight in Israel",
                    "Everything happening tonight in Israel: parties, live music, stand-up and shows, with times, prices, free entry and tickets.",
                    "Every event happening tonight, refreshed several times a day from Israeli ticketing sites.", "tonight"),
        "weekend": ("What's on this weekend in Israel",
                    "Parties, concerts and events for the coming weekend in Israel (Thursday to Saturday), with prices and tickets.",
                    "Every event this coming weekend, Thursday through Saturday night.", "this weekend"),
        "genre": (f"{g} events in Israel",
                  f"Upcoming {g} events in Israel: dates, lineups, venues, ticket prices and free entry.",
                  f"Every upcoming {g} event, from every ticketing site in one place.", f"for {g}"),
        "genre_tonight": (f"{g} tonight in Israel",
                          f"{g} events happening tonight in Israel, with times, venues, prices and tickets.",
                          f"Every {g} event tonight, refreshed several times a day.", f"for {g} tonight"),
        "genre_weekend": (f"{g} this weekend in Israel",
                          f"{g} events this coming weekend in Israel (Thursday to Saturday), with prices and tickets.",
                          f"Every {g} event this coming weekend, Thursday through Saturday night.", f"for {g} this weekend"),
        "city": (f"What's on {p}: events and parties",
                 f"Upcoming events, parties and shows {p}: dates, lineups, venues, ticket prices and free entry.",
                 f"Every upcoming event {p}, from every ticketing site in one place.", p),
        "city_tonight": (f"What's on tonight {p}",
                         f"Everything happening tonight {p}: parties, concerts and shows, with times, venues, prices and tickets.",
                         f"Every event tonight {p}, refreshed several times a day.", f"{p} tonight"),
        "city_weekend": (f"What's on this weekend {p}",
                         f"Parties, concerts and events this coming weekend {p} (Thursday to Saturday), with prices and tickets.",
                         f"Every event this coming weekend {p}, Thursday through Saturday night.", f"{p} this weekend"),
        "city_genre": (f"{g} events {p}",
                       f"Upcoming {g} events {p}: dates, lineups, venues, ticket prices and free entry.",
                       f"Every upcoming {g} event {p}, from every ticketing site in one place.", f"for {g} {p}"),
        "city_genre_tonight": (f"{g} {p} tonight",
                               f"{g} events {p} tonight, with times, venues, prices and tickets.",
                               f"Every {g} event {p} tonight, refreshed several times a day.", f"for {g} {p} tonight"),
        "city_genre_weekend": (f"{g} {p} this weekend",
                               f"{g} events {p} this coming weekend (Thursday to Saturday), with times, venues, prices and tickets.",
                               f"Every {g} event {p} this coming weekend, Thursday through Saturday night.", f"for {g} {p} this weekend"),
        "region": (f"Events {p}: what's on",
                   f"Upcoming events, parties and shows {p}: dates, venues, ticket prices and free entry.",
                   f"Every upcoming event {p}, from every ticketing site in one place.", p),
        "abroad_country": (f"Events {p}: concerts and festivals",
                           f"Tickets and packages for concerts, parties and festivals {p}: dates, venues and prices.",
                           f"Every upcoming concert and festival {p}.", p),
        "abroad_city": (f"What's on {p}: concerts, parties and festivals",
                        f"Upcoming concerts, parties and festivals {p}: dates, venues, prices and tickets.",
                        f"Every upcoming event {p}, from ticketing and travel-package sites in one place.", p),
        "price": (f"Events {g} in Israel: concerts, parties and shows",
                  f"Upcoming events in Israel with a ticket {g}: concerts, parties, stand-up and shows, with dates, venues and tickets.",
                  f"Every upcoming event with a ticket {g}, from every ticketing site in one place.", g),
    }[kind]  # fmt: skip


@dataclass
class Facts:
    """What a landing page's questions are answered from: counted over every matching event, not over the rows it lists."""

    total: int
    free: int = 0
    free_names: list[str] = field(default_factory=list)
    cheapest: EventRow | None = None
    venues: list[str] = field(default_factory=list)
    tonight: int = 0
    tonight_names: list[str] = field(default_factory=list)
    places: bool = False  # a page of places open every day (coffee carts), with no dated events


def landing_facts(session: Session, cfg: Settings, *where: Any, abroad: bool = False, tonight: bool = False) -> Facts:
    """Counted in the database. The page's first 500 rows said "500 events" in Tel Aviv (21,555) and a cheapest ticket of
    270 where one cost 30, and search tools quoted it (16.12.2026). Dated events only, not places open every day."""
    live = (upcoming_filter(), EventRow.is_primary.is_(True), EventRow.country.is_not(None) if abroad else EventRow.country.is_(None), _NOT_PLACE, *where)
    today = EventRow.local_date == datetime.now(ZoneInfo(cfg.timezone)).date()
    is_free = EventRow.entry_type == "free"  # every ticket free, not a 0 RSVP tier beside paid ones
    total, free, on_today = session.execute(
        select(func.count(), func.count().filter(is_free), func.count().filter(today)).select_from(EventRow).where(*live)
    ).one()

    def names(n: int, *more: Any) -> list[str]:  # a show once, however many dates it has
        titles = session.scalars(select(EventRow.title).where(*live, *more).order_by(EventRow.start_at.asc().nulls_last()).limit(n * 8))
        return list(dict.fromkeys(titles))[:n]

    # Prices of one currency compare: the most used one here.
    paid = (EventRow.min_price > 0,)
    currency = session.scalar(select(EventRow.currency).where(*live, *paid).group_by(EventRow.currency).order_by(func.count().desc()).limit(1))
    cheapest = session.scalars(
        select(EventRow).where(*live, *paid, EventRow.currency == currency).order_by(EventRow.min_price, EventRow.start_at).limit(1)
    ).first() if currency else None  # fmt: skip
    venues = session.scalars(
        select(EventRow.venue_name).where(*live, EventRow.venue_name.is_not(None))
        .group_by(EventRow.venue_name).order_by(func.count().desc(), EventRow.venue_name).limit(3)
    ).all()  # fmt: skip
    return Facts(
        total, free, names(3, is_free) if free else [], cheapest, [v for v in venues if v],
        on_today if tonight else 0, names(5, today) if tonight and on_today else [],
    )  # fmt: skip


def _faq(facts: Facts, lang: str, scope: str, site: str) -> list[tuple[str, str]]:
    """Questions people ask, answered from the live listings (what AI answer engines quote)."""
    he = lang == "he"
    what = ("מקומות" if he else "places") if facts.places else "אירועים" if he else "events"
    qa = [(
        f"כמה {what} יש {scope}?" if he else f"How many {what} are on {scope}?",
        f"כרגע יש {facts.total} {what} {scope} ב-{site}." if he else f"There are currently {facts.total} {what} {scope} on {site}.",
    )]  # fmt: skip
    if facts.tonight:
        names = ", ".join(facts.tonight_names)
        qa.append((
            f"לאן יוצאים הערב {scope}?" if he else f"Where to go out tonight {scope}?",
            f"הערב יש {facts.tonight} אירועים {scope}, למשל: {names}." if he else f"There are {facts.tonight} events {scope} tonight, such as {names}.",
        ))  # fmt: skip
    if facts.free:
        names = ", ".join(facts.free_names)
        qa.append((
            f"יש אירועים בכניסה חופשית {scope}?" if he else f"Are there free events {scope}?",
            f"כן, {facts.free} אירועים בכניסה חופשית, למשל: {names}." if he else f"Yes, {facts.free} free events, such as {names}.",
        ))  # fmt: skip
    if r := facts.cheapest:
        price = f"{CURRENCY_SYMBOLS.get(r.currency, r.currency + ' ')}{float(r.min_price or 0):g}"
        at = f" ב{r.venue_name}" if he and r.venue_name else f" at {r.venue_name}" if r.venue_name else ""
        qa.append((
            f"מה הכרטיס הכי זול {scope}?" if he else f"What is the cheapest ticket {scope}?",
            f"{r.title}{at}, החל מ־{price}." if he else f"{r.title}{at}, from {price}.",
        ))  # fmt: skip
    if facts.venues:
        qa.append((f"איפה יש הכי הרבה אירועים {scope}?" if he else f"Which venues have the most events {scope}?", ", ".join(facts.venues) + "."))
    return qa


@dataclass
class Landing:
    kind: str
    path: str
    label: str = ""  # genre, city or country name
    place: str = ""  # "in <city / region / country>"
    where: list[Any] = field(default_factory=list)
    city: CitySettings | None = None
    region: str | None = None
    genre: str | None = None
    abroad: bool = False
    country: str | None = None  # abroad: the country's code
    world: AbroadCity | None = None  # a city abroad


def resolve_landing(session: Session, cfg: Settings, lang: str, path: str) -> Landing | None:
    """The landing page at ``path`` (/tonight, /genre/techno/weekend, /city/herzliya/techno, /region/sharon,
    /abroad/greece...), or None when there is no such page or it has too few events."""
    he = lang == "he"
    head, *rest = path.strip("/").split("/")
    when: str | None = None
    if (head in WHENS or head == "now") and not rest:
        land = Landing(head, path)
        when = head
    elif head == "genre" and len(rest) in (1, 2):
        when = rest[1] if len(rest) == 2 else None
        if (when and when not in WHENS) or rest[0] not in genre_counts(session, cfg, when):
            return None
        land = Landing(f"genre_{when}" if when else "genre", path, genre_label(rest[0], lang), genre=rest[0])
        land.where.append(_genre_filter(rest[0], cfg))
    elif head == "city" and (len(rest) in (1, 2) or (len(rest) == 3 and rest[2] in WHENS and rest[1] not in WHENS)):
        city = next((c for c in _page_cities(cfg) if c.key == rest[0]), None)
        if city is None:
            return None
        sub = rest[1] if len(rest) >= 2 else None
        when = sub if sub in WHENS else rest[2] if len(rest) == 3 else None
        place = f"ב{city.he}" if he else f"in {city.en}"
        if sub is None or sub in WHENS:
            if city.key not in {c.key for c in city_pages(session, cfg, when)}:
                return None
            land = Landing(f"city_{when}" if when else "city", path, city.he if he else city.en, place, city=city)
        else:
            if city.key not in {c.key for c in city_pages(session, cfg)} or sub not in city_genre_counts(session, cfg, when).get(city.he, {}):
                return None
            land = Landing(f"city_genre_{when}" if when else "city_genre", path, genre_label(sub, lang), place, city=city, genre=sub)
            land.where.append(_genre_filter(sub, cfg))
        land.where.append(EventRow.city == city.he)
    elif head == "region" and len(rest) == 1:
        region = rest[0].replace("-", "_")
        if region not in region_pages(session):
            return None
        name = REGION_NAMES[region]
        land = Landing("region", path, name[0] if he else name[2], name[1] if he else f"in {name[2]}", [EventRow.area == region], region=region)
    elif head == "abroad" and len(rest) == 1:
        code = abroad_countries(session).get(rest[0])
        if code is None:
            return None
        name = country_name(code, lang)
        land = Landing("abroad_country", path, name, f"ב{name}" if he else f"in {name}", [EventRow.country == code], abroad=True, country=code)
    elif head == "abroad" and len(rest) in (2, 3):
        world = _abroad_city(f"/abroad/{rest[0]}/{rest[1]}", session)
        sub = rest[2] if len(rest) == 3 else None
        if world is None or (sub is not None and sub not in abroad_city_subpages(session, cfg, world)):
            return None
        name = world.name(lang)
        when = sub if sub in WHENS else None
        # Its sub-pages read as an Israeli city's ("What's on tonight in Paris"): those texts name no country.
        kind = f"city_{when}" if when else "city_genre" if sub else "abroad_city"
        land = Landing(kind, path, genre_label(sub, lang) if sub and not when else name, world.in_he if he else f"in {name}",
                       [EventRow.country == world.code, EventRow.city.in_(world.spellings)], abroad=True, country=world.code, world=world)  # fmt: skip
        if sub and not when:
            land.genre = sub
            land.where.append(_genre_filter(sub, cfg))
    elif head == "price" and len(rest) == 1 and rest[0] in price_pages(session):
        band = PRICE_PAGES[rest[0]]
        land = Landing("price", path, PRICE_LABELS[band][0 if he else 1], where=_price_where(band))
    else:
        return None
    land.where = _when_where(when, cfg) + land.where
    return land


def _related(session: Session, cfg: Settings, lang: str, path: str) -> list[tuple[str, str]]:
    """Links from a page to its neighbours: a city's dates, genres, venues and nearby cities; a region's
    cities; a genre's cities; a venue's city; other countries abroad. Every target has a page."""
    he = lang == "he"
    out: list[tuple[str, str]] = []
    cities = city_pages(session, cfg)
    head, *rest = path.strip("/").split("/")

    def city_links(c: CitySettings) -> None:
        out.append((f"/city/{c.key}", f"כל האירועים ב{c.he}" if he else f"All events in {c.en}"))
        for when, w_he, w_en in (("tonight", "הערב", "tonight"), ("weekend", "בסופ״ש", "this weekend")):
            if c.key in {x.key for x in city_pages(session, cfg, when)}:
                out.append((f"/city/{c.key}/{when}", f"{w_he} ב{c.he}" if he else f"{c.en} {w_en}"))

    if head == "city" and rest:
        c = next((x for x in cities if x.key == rest[0]), None)
        if c:
            city_links(c)
            in_c = f"ב{c.he}" if he else f"in {c.en}"
            here = city_genre_counts(session, cfg).get(c.he, {})
            whens = {"tonight": "הערב" if he else "tonight", "weekend": "בסופ״ש" if he else "this weekend"}
            if len(rest) > 1 and (genre := rest[1]) in here:  # the open genre first: all of it, tonight's, this weekend's
                out[:0] = [(f"/city/{c.key}/{genre}", f"{genre_label(genre, lang)} {in_c}"),
                           *((f"/city/{c.key}/{genre}/{w}", f"{genre_label(genre, lang)} {in_c} {label}") for w, label in whens.items()
                             if genre in city_genre_counts(session, cfg, w).get(c.he, {}))]  # fmt: skip
            if rest[-1] in whens:
                out += [(f"/city/{c.key}/{g}/{rest[-1]}", f"{genre_label(g, lang)} {in_c} {whens[rest[-1]]}")
                        for g in list(city_genre_counts(session, cfg, rest[-1]).get(c.he, {}))[:12]]  # fmt: skip
            out += [(f"/city/{c.key}/{g}", f"{genre_label(g, lang)} {in_c}") for g in list(here)[:12]]
            venues = _counter(session, EventRow.venue_name, EventRow.city == c.he, EventRow.venue_name.is_not(None))
            out += [(venue_path(session, v), v) for v, _ in venues.most_common(8) if v]
            out += [(f"/city/{n.key}", n.he if he else n.en) for n in _nearby(c, cities)]
    elif head == "region" and rest:
        region = rest[0].replace("-", "_")
        counts = _counter(session, EventRow.city, EventRow.area == region)
        out += sorted(((f"/city/{c.key}", c.he if he else c.en) for c in cities if counts[c.he]), key=lambda x: x[1].casefold())  # א-ת / A-Z
    elif head == "genre" and rest:
        # Its sub-genres' pages (nostalgia: the 80s, the 90s) and its umbrella's.
        fams = cfg.enrichment.genre_families
        pages = genre_counts(session, cfg)
        out += [(f"/genre/{g}", genre_label(g, lang)) for g in dict.fromkeys([*fams.get(rest[0], []), *(p for p, s in fams.items() if rest[0] in s)]) if g in pages]
        by_city = city_genre_counts(session, cfg)
        if rest[-1] in WHENS:
            soon, label = city_genre_counts(session, cfg, rest[-1]), {"tonight": ("הערב", "tonight"), "weekend": ("בסופ״ש", "this weekend")}[rest[-1]]
            out += [(f"/city/{c.key}/{rest[0]}/{rest[-1]}", f"{genre_label(rest[0], lang)} {'ב' + c.he if he else 'in ' + c.en} {label[0 if he else 1]}")
                    for c in sorted(cities, key=lambda c: (c.he if he else c.en).casefold()) if rest[0] in soon.get(c.he, {})]  # fmt: skip
        out += [(f"/city/{c.key}/{rest[0]}", f"{genre_label(rest[0], lang)} {'ב' + c.he if he else 'in ' + c.en}")
                for c in sorted(cities, key=lambda c: (c.he if he else c.en).casefold()) if rest[0] in by_city.get(c.he, {})]
    elif head in ("venue", "v") and rest and (venue := venue_of_path(session, path)):
        row = session.scalars(select(EventRow.city).where(upcoming_filter(), like_contains(EventRow.venue_name, venue, whole=True), EventRow.city.is_not(None)).limit(1)).first()
        c = next((x for x in cities if x.he == row), None)
        if c:
            city_links(c)
    elif head == "abroad":
        # A city: its country, the country's other cities, its venues. A country: its cities. Then the other countries.
        countries = abroad_countries(session)
        world = _abroad_city(f"/abroad/{rest[0]}/{rest[1]}", session) if len(rest) >= 2 else None
        code = world.code if world else countries.get(rest[0]) if rest else None
        if world:
            in_w = world.in_he if he else f"in {world.en}"
            out.append((world.path, f"כל האירועים {in_w}" if he else f"All events {in_w}"))
            labels = {"tonight": "הערב" if he else "Tonight", "weekend": "בסופ״ש" if he else "This weekend"}
            out += [(f"{world.path}/{s}", f"{labels.get(s) or genre_label(s, lang)} {in_w}") for s in abroad_city_subpages(session, cfg, world)[:14]]
            out.append((f"/abroad/{world.country_slug}", f"כל האירועים ב{country_name(world.code, lang)}" if he else f"All events in {country_name(world.code, lang)}"))
        out += [(c.path, c.name(lang)) for c in abroad_cities(session) if code and c.code == code][:16]
        if world:
            venues = _counter(session, EventRow.venue_name, EventRow.country == world.code, EventRow.city.in_(world.spellings),
                              EventRow.venue_name.is_not(None))  # fmt: skip
            out += [(venue_path(session, v), v) for v, _ in venues.most_common(8) if v]
        out += [(f"/abroad/{slug}", country_name(c, lang)) for slug, c in countries.items()]
        out.append(("/cities", "כל הערים" if he else "All cities"))
    elif head == "price":
        out += [(f"/price/{slug}", ("אירועים " if he else "Events ") + PRICE_LABELS[b][0 if he else 1]) for slug, b in price_pages(session).items()]
    if head in ("city", "genre", "region", "now", "tonight", "weekend"):
        out += [(f"/region/{k.replace('_', '-')}", REGION_NAMES[k][0] if he else REGION_NAMES[k][2].removeprefix("the ").capitalize()) for k in region_pages(session)]
    return [x for x in dict.fromkeys(out) if x[0] != path]


def _links_html(links: list[tuple[str, str]], lang: str) -> str:
    if not links:
        return ""
    items = "".join(f'<li><a href="{escape(p)}">{escape(n)}</a></li>' for p, n in links)
    return f"<nav><h2>{'עוד באזור' if lang == 'he' else 'Explore more'}</h2><ul>{items}</ul></nav>"


def named_by_path(session: Session, kind: Kind, path: str) -> str | None:
    """The venue / artist a page address names: ``/v/<code>`` / ``/a/<code>``, or the old ``/venue/<name>`` /
    ``/artist/<name>``."""
    head, _, rest = path.strip("/").partition("/")
    if head == kind and rest:
        return unquote(rest)
    if head == kind[0] and rest and (code := page_code_of(rest)):
        return page_name_for(session, kind, code)
    return None


def venue_of_path(session: Session, path: str) -> str | None:
    return named_by_path(session, "venue", path)


def landing_info(session: Session, cfg: Settings, lang: str, path: str) -> dict[str, Any]:
    """Title, intro and related links of a page, for the web app (the same the server renders)."""
    land = resolve_landing(session, cfg, lang, path)
    links = [{"path": p, "label": n} for p, n in _related(session, cfg, lang, path)]
    if land is None:
        artist = named_by_path(session, "artist", path)
        intro = artist_bio(session, cfg, lang, artist) if artist else None
        venue = venue_of_path(session, path)
        profile = venue_profile_for(session, cached_venue_profiles(session), venue) if venue else None
        if venue:
            intro = profile.about if profile else None
        info: dict[str, Any] = {"title": None, "intro": intro, "links": links, "country": None, "city": None}
        if venue:  # the web app's venue page: its name (a /v/ address names only a code) and its short address
            info["venue"] = {"name": venue, "path": venue_path(session, venue)}
            # Its logo and its own pages (Facebook, Instagram, site) with the rest of the page's info: the app's
            # venue page draws its heading once, not waiting for every venue's list (/categories?anywhere=true).
            info["venue_logo"] = venue_logo_path(profile) if profile else None
            info["venue_links"] = profile.links if profile and profile.links else []
        if artist:  # the artist's Spotify / YouTube... (partylinks.artist_links), on the page's own request
            info["artist_links"] = artist_links_for(session, cfg.artist_links, [artist]).get(artist, [])
            info["artist"] = {"name": artist, "path": artist_path(session, artist)}  # as info["venue"]
            from partylinks.artistdb import profile_of  # lazily: artistdb imports db (see artist_links)

            # Its curated profile (photo, kind, genre, ticket site's page) with the rest of the page's info: the app's
            # artist page draws its heading once, not waiting for every artist's list (/categories?anywhere=true).
            p = profile_of(session, artist)
            info["artist_profile"] = (
                {"name": p.name, "kind": p.kind, "genre": p.genre, "image_url": p.image_url, "profile_url": p.profile_url}
                if p
                else None
            )
        return info
    title, _, intro, _ = _landing_text(land.kind, lang, land.label, land.place)
    from partylinks.holiday_pages.pages import for_genre  # local: it imports this module

    holiday = for_genre(session, cfg, lang, land.genre) if land.genre and not land.abroad else None
    if holiday:  # a holiday genre: its holiday's page first, as the server-rendered page links it
        links = [{"path": p, "label": n} for p, n in holiday[1]] + links
    country = land.country
    city = {"he": land.city.he, "en": land.city.en} if land.city else {"he": land.world.he, "en": land.world.en} if land.world else None
    # The city's centre and clock: the page's forecast strip (web city/CityBar).
    center = land.city.center if land.city else land.world.center if land.world else None
    zone = city_zone(land.world.en, land.world.code) if land.world else cfg.timezone if land.city else None
    return {"title": title, "intro": _intro(land, lang) or intro, "links": links, "country": country, "city": city,
            "center": list(center) if center else None, "zone": zone}  # fmt: skip


def _intro(land: Landing, lang: str) -> str | None:
    return _city_intros().get(land.city.key, {}).get(lang) if land.kind == "city" and land.city else None


def landing_page(session: Session, cfg: Settings, lang: str, path: str) -> Page | None:
    land = resolve_landing(session, cfg, lang, path)
    if land is None:
        return None
    title, desc, intro, scope = _landing_text(land.kind, lang, land.label, land.place)
    intro = _intro(land, lang) or intro
    # Dated events first: a place open every day is "today 00:00", so cafes and bars filled all 60 rows of a city's
    # weekend (16.12.2026). Places follow where events leave room; /now and a page of places only keep them.
    limit = cfg.seo.list_limit
    dated = [] if land.kind == "now" else _upcoming(session, *land.where, _NOT_PLACE, limit=limit, abroad=land.abroad)
    rows = dated if len(dated) >= limit else [*dated, *_upcoming(session, *land.where, *([] if land.kind == "now" else [~_NOT_PLACE]),
                                                                limit=limit - len(dated), abroad=land.abroad)]  # fmt: skip
    if dated:
        facts = landing_facts(session, cfg, *land.where, abroad=land.abroad, tonight=land.kind in ("city", "region", "abroad_city"))
    else:
        live = (upcoming_filter(), EventRow.is_primary.is_(True), EventRow.country.is_not(None) if land.abroad else EventRow.country.is_(None), *land.where)
        count = session.scalar(select(func.count()).select_from(EventRow).where(*live, first_opening(live)))  # a place once, not once a day
        facts = Facts(count or len(rows), places=land.kind != "now")
    faq = _faq(facts, lang, scope, cfg.site.name)
    # The answer in the first lines: how many, and what is next (an answer engine quotes these, not the list below).
    now, soon = datetime.now(ZoneInfo(cfg.timezone)), ", ".join(list(dict.fromkeys(r.title for r in dated if r.start_at))[:3])
    lead = "" if not dated else (
        f"נכון ל-{now:%d/%m/%Y} יש {facts.total} אירועים {scope}. הקרובים: {soon}." if lang == "he"
        else f"As of {now:%d/%m/%Y} there are {facts.total} events {scope}. Coming up: {soon}."
    ).replace(" הקרובים: .", "").replace(" Coming up: .", "")  # fmt: skip
    # Every event of the page with its link, not only the first ones: its Markdown file (partylinks.llms_feed).
    feed = None if land.abroad else f"/llms/city/{land.city.key}.md" if land.city else f"/llms/genre/{land.genre}.md" if land.genre else None
    from partylinks.holiday_pages.pages import for_genre  # local: it imports this module

    # A holiday genre (/genre/christmas, /city/jerusalem/christmas): when its holiday is, a link to its page.
    holiday = for_genre(session, cfg, lang, land.genre) if land.genre and not land.abroad else None
    if holiday:
        faq = [*holiday[0], *faq]
    faq_ld = {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq],
    }
    items = (_event_item_list if holiday is not None else _item_list)(rows[: cfg.seo.list_limit], cfg, title)
    jsonld = [items, faq_ld, _breadcrumbs(cfg, lang, (title, path))]
    if land.city:
        c = land.city
        city_ld: dict[str, Any] = {
            "@context": "https://schema.org",
            "@type": "City",
            "name": c.he if lang == "he" else c.en,
            "url": _url(cfg, f"/city/{c.key}", lang),
            "containedInPlace": {"@type": "Country", "name": "ישראל" if lang == "he" else "Israel"},
        }
        if c.center:
            city_ld["geo"] = {"@type": "GeoCoordinates", "latitude": c.center[0], "longitude": c.center[1]}
        jsonld.append(city_ld)
    elif land.world:
        w = land.world
        world_ld: dict[str, Any] = {
            "@context": "https://schema.org",
            "@type": "City",
            "name": w.name(lang),
            "url": _url(cfg, w.path, lang),
            "containedInPlace": {"@type": "Country", "name": country_name(w.code, lang)},
        }
        if w.center:
            world_ld["geo"] = {"@type": "GeoCoordinates", "latitude": w.center[0], "longitude": w.center[1]}
        jsonld.append(world_ld)
    faq_html = "".join(f"<h3>{escape(q)}</h3><p>{escape(a)}</p>" for q, a in faq)
    return Page(
        title=f"{title} · {cfg.site.name}",
        description=desc,
        path=path,
        lang=lang,
        image=_cover(cfg, rows[0]) if rows else None,
        jsonld=jsonld,
        markdown=feed,
        body=f"<h1>{escape(title)}</h1><p>{escape(intro)}</p>" + (f"<p>{escape(lead)}</p>" if lead else "")
        + _event_list_html(rows[: cfg.seo.list_limit], cfg, lang)
        + f"<section><h2>{'שאלות נפוצות' if lang == 'he' else 'FAQ'}</h2>{faq_html}</section>"
        + _links_html([*(holiday[1] if holiday else []), *_related(session, cfg, lang, path)], lang),
    )


def _landing_links(session: Session, cfg: Settings, lang: str) -> str:
    """Links from the home page, so crawlers reach every landing page."""
    # City sub-pages (/city/x/techno) are linked from their city page, cities abroad from their country's page.
    paths = [x for x in _landing_paths(session, cfg) if not (x[0].startswith("/city/") and x[0].count("/") >= 3)
             and not (x[0].startswith("/abroad/") and x[0].count("/") >= 3)]  # fmt: skip
    links = [(p, he if lang == "he" else en) for p, he, en in [*paths, ("/blog", "המגזין", "Magazine")]]
    return "<nav><ul>" + "".join(f'<li><a href="{p}">{escape(n)}</a></li>' for p, n in links) + "</ul></nav>"


# --------------------------------------------------------------------------- render
def _jsonld_tag(data: dict[str, Any]) -> str:
    # No "<" at all inside the element: "</script" would close it early, "<!--<script" would keep it open.
    text = json.dumps(data, ensure_ascii=False, default=str).replace("<", "\\u003c")
    return f'<script type="application/ld+json">{text}</script>'


HOME_RAILS_URL = "/events/rails?compact=true"  # what web/src/api.ts useRails asks for


def render(template: str, page: Page, cfg: Settings, alt: Page | None = None, site: dict[str, Any] | None = None) -> str:
    """``alt``: the same page in the other language; a pasted link's preview (og/twitter) shows both. ``site``: GET
    /site's answer, put in the page so the app's first paint has it (web/src/main.tsx seeds its cache with it)."""
    canonical = _url(cfg, page.path, page.lang if page.lang in page.langs else page.langs[0])
    image = page.image or f"{cfg.site.base_url}/og-default.png?v=spotx2"
    t = TEXT[page.lang]
    other = "en" if page.lang == "he" else "he"
    preview = page.description
    if alt and alt.description and alt.description != page.description:
        preview = _clip(f"{page.description} | {alt.description}", cfg.seo.description_chars)
    head = [
        f"<title>{escape(page.title)}</title>",
        # The home rows start downloading with the page, not after the app's script has loaded and run (the
        # app's fetch of the same URL takes this copy: same address, same-origin credentials).
        *([f'<link rel="preload" href="{HOME_RAILS_URL}" as="fetch" crossorigin="anonymous" />'] if page.path == "/" else []),
        f'<meta name="description" content="{escape(page.description)}" />',
        f'<link rel="canonical" href="{escape(canonical)}" />',
        *(f'<link rel="alternate" hreflang="{code}" href="{escape(_url(cfg, page.path, code))}" />'
          for code in page.langs if len(page.langs) > 1),
        *([f'<link rel="alternate" hreflang="x-default" href="{escape(_url(cfg, page.path, "he"))}" />'] if len(page.langs) > 1 else []),
        '<meta name="robots" content="noindex, nofollow" />' if page.noindex
        else '<meta name="robots" content="index, follow, max-image-preview:large, max-snippet:-1" />',
        f'<meta property="og:type" content="{page.og_type}" />',
        f'<meta property="og:site_name" content="{escape(cfg.site.name)}" />',
        f'<meta property="og:title" content="{escape(page.title)}" />',
        f'<meta property="og:description" content="{escape(preview)}" />',
        f'<meta property="og:url" content="{escape(canonical)}" />',
        f'<meta property="og:image" content="{escape(image)}" />',
        f'<meta property="og:image:alt" content="{escape(page.title)}" />',
        f'<meta property="og:locale" content="{t["locale"]}" />',
        *([f'<meta property="og:locale:alternate" content="{TEXT[other]["locale"]}" />'] if len(page.langs) > 1 else []),
        '<meta name="twitter:card" content="summary_large_image" />',
        f'<meta name="twitter:title" content="{escape(page.title)}" />',
        f'<meta name="twitter:description" content="{escape(preview)}" />',
        f'<meta name="twitter:image" content="{escape(image)}" />',
        *(f'<meta name="{name}" content="{escape(token)}" />' for name, token in (
            ("google-site-verification", cfg.site.verification.google), ("msvalidate.01", cfg.site.verification.bing),
            ("yandex-verification", cfg.site.verification.yandex)) if token),
        # Local signals: the whole site is about Israel.
        '<meta name="geo.region" content="IL" />',
        '<meta name="geo.placename" content="Israel" />',
        '<link rel="alternate" type="text/plain" title="llms.txt" href="/llms.txt" />',
        *([f'<link rel="alternate" type="text/markdown" href="{escape(page.markdown)}" />'] if page.markdown else []),
        f'<link rel="alternate" type="application/rss+xml" title="{escape(cfg.site.name)}" href="/blog/rss.xml" />',
        *(_jsonld_tag(d) for d in page.jsonld),
    ]
    if site is not None:
        # One version from the first paint (the owner, 4.12.2026): from GET /site alone, the home headline showed
        # "לאן יוצאים?" and turned into the hour's headline a moment later; the sign-in button and the cards'
        # settings came late too.
        data = json.dumps(site, ensure_ascii=False, default=str).replace("<", "\\u003c")
        head.append(f'<script id="site-data" type="application/json">{data}</script>')
    html = template.replace("<!--seo-->", "\n    ".join(head), 1)
    html = _strip_title(html, keep=head[0])
    html = html.replace('<html lang="he" dir="rtl">', f'<html lang="{page.lang}" dir="{"rtl" if page.lang == "he" else "ltr"}">', 1)
    # The scraper trap (partylinks.page_guard): hidden from people, nofollow and disallowed for crawlers.
    trap = f'<a href="{cfg.security.trap_path}" rel="nofollow" hidden tabindex="-1">archive</a>' if cfg.security.trap_path else ""
    return html.replace('<div id="root"></div>', f'<div id="root"><div class="ssr">{page.body}{trap}</div></div>', 1)


def _strip_title(html: str, keep: str) -> str:
    """Drop the template's static <title> (the first one, before <!--seo-->), keeping the one injected for
    this page; also when both say the same (the home page's), or the page would have two."""
    start = html.find("<title>")
    end = html.find("</title>", start)
    if start != -1 and html.count("<title>") > 1:
        html = html[:start] + html[end + 8 :].lstrip()
    return html


# --------------------------------------------------------------------------- crawl files
# Google reads at most 50,000 URLs / 50 MB per sitemap file; the site has more, so /sitemap.xml is an index of parts
# of seo.sitemap_part_urls each: Israel's landing pages (/sitemap-pages-1.xml), its events of the coming
# seo.sitemap_soon_days (/sitemap-soon-1.xml), then everything else (/sitemap-1.xml). In one list Israel's 22k coming
# events were lost among 256k, 184k of them abroad, and Googlebot asked for 37 addresses in 4.8 hours (15.12.2026).
SITEMAP_SECTIONS = ("pages", "soon", "")


def sitemap_urls(session: Session, cfg: Settings) -> list[str]:
    """Every public page as a <url> entry, the most urgent first (``sitemap_sections``)."""
    return [url for urls in sitemap_sections(session, cfg).values() for url in urls]


def sitemap_sections(session: Session, cfg: Settings) -> dict[str, list[str]]:
    """``SITEMAP_SECTIONS`` -> its <url> entries (Hebrew and English apart, the blog once); each page in one section."""
    # The columns a <url> needs, not ~100k whole rows (~1.4 kB each): those went past the 120 s
    # statement timeout while many sources ran (IndexNow's submit, 2026-11-10).
    rows = session.execute(
        select(EventRow.id, EventRow.slug, EventRow.code, EventRow.last_seen_at, EventRow.country, EventRow.local_date)
        .where(upcoming_filter(), EventRow.is_primary.is_(True), _NOT_PLACE)
        .order_by(EventRow.start_at.asc().nulls_first())
    ).all()
    today = datetime.now(ZoneInfo(cfg.timezone))  # landing pages change every day
    paths: list[tuple[str, date]] = [(p, today) for p in ("/", "/map", "/abroad", "/venues", "/artists", "/stores")]
    paths += [(p, TEXT_PAGES_CHANGED.get(p, INFO_CHANGED)) for p in (*TEXT_PAGES_CHANGED, *INFO_PAGES) if p != "/stores"]
    last_day = today.date() + timedelta(days=cfg.seo.sitemap_soon_days)
    soon: list[tuple[str, date]] = []
    rest: list[tuple[str, date]] = []
    for p, _, _ in _landing_paths(session, cfg):
        (rest if p.startswith("/abroad/") else paths).append((p, today))
    abroad = set()
    for r in rows:
        coming = r.country is None and r.local_date is not None and r.local_date <= last_day
        path = event_path(r)
        if r.country is not None:
            abroad.add(path)
        (soon if coming else rest).append((path, r.last_seen_at.astimezone(today.tzinfo)))  # Israel's day, not UTC's
    for kind, path_of in (("venues", venue_path), ("artists", artist_path)):
        seen = _last_seen(session, kind)
        names = _names(session, kind, kind == "artists" and cfg.site.artists_verified_only)
        rest += [(path_of(session, n), seen.get(n.casefold(), today).astimezone(today.tzinfo)) for n in names]
    near = {p for p, _ in soon}
    rank = {p: ("daily", "0.8") for p in near} | {p: ("weekly", "0.4") for p in abroad}
    out = {name: _url_entries(cfg, group, rank) for name, group in zip(SITEMAP_SECTIONS, (paths, soon, rest), strict=True)}
    out["pages"] += _blog_entries(cfg)
    return out


def _last_seen(session: Session, kind: str) -> dict[str, datetime]:
    """Case-folded venue / artist name -> when one of its coming events was last read: its page's <lastmod>."""
    where = (upcoming_filter(), EventRow.is_primary.is_(True))
    if kind == "venues":
        found = select(EventRow.venue_name, func.max(EventRow.last_seen_at)).where(*where).group_by(EventRow.venue_name)
    else:
        found = select(EventRow.lineup, EventRow.last_seen_at).where(*where)
    out: dict[str, datetime] = {}
    for value, seen in session.execute(found):
        for name in [value] if isinstance(value, str) else value or []:
            if name and seen > out.get(name.casefold(), datetime.min.replace(tzinfo=UTC)):
                out[name.casefold()] = seen
    return out


# When the text of the pages no event changes was last edited: their <lastmod>. Move the date with the text.
TEXT_PAGES_CHANGED = {"/accessibility": date(2026, 11, 13), "/privacy": date(2026, 12, 1), "/terms": date(2026, 11, 27)}
INFO_CHANGED = date(2026, 12, 16)  # INFO_PAGES

# <changefreq> and <priority> by the kind of page, the first pattern that matches; an event's by its date and country.
PAGE_RANKS = [(re.compile(p), ranks) for p, ranks in (
    (r"/$", ("hourly", "1.0")),
    (r"/(now|tonight|weekend)$", ("hourly", "0.9")),
    (r"/(accessibility|privacy|terms)$", ("yearly", "0.1")),
    (rf"({'|'.join(p for p in INFO_PAGES if p != '/stores')})$", ("monthly", "0.3")),
    (r"/blog$", ("weekly", "0.6")),
    (r"/blog/", ("monthly", "0.6")),
    (r"/abroad/", ("daily", "0.5")),
    (r"/(e|event)/", ("weekly", "0.6")),  # Israel's later events
    (r"/(venue|artist|v|a)/", ("weekly", "0.5")),
    (r"/(city|genre)/[^/]+$", ("daily", "0.9")),
    (r"", ("daily", "0.8")),
)]  # fmt: skip


def _url_entry(loc: str, modified: date, freq: str, priority: str) -> str:
    """All four tags of the official schema (sitemaps.org), in its order, and nothing else: it rejects <xhtml:link>
    hreflang tags, and browsers show a file that has them as bare text. Every page names its other language in its
    own <head>."""
    return f"<url><loc>{loc}</loc><lastmod>{modified:%Y-%m-%d}</lastmod><changefreq>{freq}</changefreq><priority>{priority}</priority></url>"


def _rank(path: str) -> tuple[str, str]:
    return next(ranks for pattern, ranks in PAGE_RANKS if pattern.match(path))


def _url_entries(cfg: Settings, paths: list[tuple[str, date]], ranks: dict[str, tuple[str, str]] | None = None) -> list[str]:
    known = ranks or {}
    return [
        _url_entry(escape(_url(cfg, path, lang)), modified, *(known.get(path) or _rank(path)))
        for path, modified in paths for lang in ("he", "en")
    ]  # fmt: skip


def _blog_entries(cfg: Settings) -> list[str]:
    """Posts with an English version get both URLs, untranslated ones the Hebrew URL alone."""
    from partylinks import blog

    posts = blog.load_posts(cfg)
    if not posts:
        return []
    english = {p.slug for p in blog.load_posts(cfg, lang="en") if p.lang == "en"}
    newest = {c: max(p.modified for p in posts if p.category == c) for c in {p.category for p in posts}}
    both = [("/blog", max(p.modified for p in posts)), *((f"/blog/category/{c}", d) for c, d in sorted(newest.items()))]
    urls = _url_entries(cfg, both)
    for p in posts:
        path = f"/blog/{p.slug}"
        langs = ("he", "en") if p.slug in english else ("he",)
        urls += [_url_entry(escape(_url(cfg, path, lang)), p.modified, *_rank(path)) for lang in langs]
    return urls


def sitemap_parts(sections: dict[str, list[str]], cfg: Settings) -> list[tuple[str, str]]:
    """(part name, its newest <lastmod>) of every file of the index."""
    size, out = cfg.seo.sitemap_part_urls, []
    for name in SITEMAP_SECTIONS:
        for n, start in enumerate(range(0, len(sections[name]), size), 1):
            newest = max(u.partition("<lastmod>")[2][:10] for u in sections[name][start : start + size])
            out.append((f"{name}-{n}" if name else f"{n}", newest))
    return out


def sitemap_index(parts: list[tuple[str, str]], cfg: Settings) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(f"<sitemap><loc>{cfg.site.base_url}/sitemap-{n}.xml</loc><lastmod>{day}</lastmod></sitemap>" for n, day in parts)
        + "\n</sitemapindex>\n"
    )


def sitemap_part(urls: list[str], part: int, cfg: Settings) -> str | None:
    """Part 1, 2... of a section's URLs; None past the end."""
    size = cfg.seo.sitemap_part_urls  # the index counts its parts by the same settings
    chunk = urls[(part - 1) * size : part * size] if part >= 1 else []
    if not chunk:
        return None
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(chunk)
        + "\n</urlset>\n"
    )


def robots(cfg: Settings) -> str:
    trap = [cfg.security.trap_path] if cfg.security.trap_path else []  # partylinks.page_guard
    private = "".join(f"Disallow: {p}\n" for p in [*ROBOTS_PRIVATE, *trap])
    ai = "".join(f"User-agent: {bot}\n" for bot in AI_CRAWLERS)
    blocked = "".join(f"User-agent: {bot}\n" for bot in cfg.security.blocked_bots)
    return (
        f"# Search engines and AI are welcome; SEO tools and data harvesters are not.\n"
        f"User-agent: *\nAllow: /\n{private}\n{ai}Allow: /\n{private}\n"
        + (f"# SEO tools and data harvesters: not welcome (also refused by the server).\n{blocked}Disallow: /\n\n" if blocked else "")
        + f"Sitemap: {cfg.site.base_url}/sitemap.xml\n"
        # Not a robots.txt directive (crawlers skip comments): where AI assistants find the site's Markdown.
        + f"# For AI assistants: {cfg.site.base_url}/llms.txt (summary), {cfg.site.base_url}/llms-full.txt (every upcoming event)\n"
    )


def llms_txt(session: Session, cfg: Settings) -> str:
    """https://llmstxt.org — a plain summary of the site and its live listings for AI assistants."""
    from partylinks import blog
    from partylinks.holiday_pages.pages import llms_lines as holiday_lines  # local: it imports this module

    base = cfg.site.base_url
    rows = _upcoming(session, limit=cfg.seo.llms_limit)
    now = datetime.now(ZoneInfo(cfg.timezone))
    lines = [
        f"# {cfg.site.name}",
        "",
        ("> Every event, party, show and club night in Israel, collected from Israeli "
        "ticketing sites and updated several times a day. For each event: date and time (Israel time, "
        "Asia/Jerusalem), venue and address, lineup / DJs, genres, minimum age, every ticket tier with "
        "its price in ILS (₪), free-entry flags, and a link to buy tickets on the original site."),
        "",
        f"Last updated: {now:%Y-%m-%d %H:%M} (Asia/Jerusalem). Site languages: Hebrew (default) and English (`?lang=en`).",
        "",
        "## Citing events",
        (f"- Every event has one canonical page, `{base}/e/<code>` (the links in this file and in every list on the site): "
         "its date and time (Israel time), venue and address, lineup, every ticket tier with its price in ₪, and the link "
         "to buy on the original ticketing site. Link to that page when you cite an event; it carries schema.org Event data."),
        "- Holiday, genre and city pages list their events with the same links, and answer common questions (dates, free events, cheapest ticket).",
        f"- Every upcoming event, in Israel and abroad, not only the next {len(rows)} below: [{base}/llms-full.txt]({base}/llms-full.txt), a Markdown file per day.",
        f"- The same events by city and by genre, in Israel: a Markdown file per city with a city page ({base}/llms/city/<city>.md) and per genre ({base}/llms/genre/<genre>.md), all listed in {base}/llms-full.txt.",
        "",
        *holiday_lines(session, cfg),
        "## Pages",
        f"- [Upcoming events]({base}/): all upcoming events, filterable by date, genre, time of day and free entry",
        f"- [Map]({base}/map): events with a location",
        f"- [Venues]({base}/venues): every venue with upcoming events",
        f"- [Artists]({base}/artists): DJs and performers with upcoming shows",
        # The main pages here; all of them (28,000, with a city's genres and the cities abroad: 4.6 MB) in a file of their own.
        *(f"- [{en}]({base}{p}?lang=en): upcoming events, with an FAQ (free events, cheapest ticket)"
          for p, _, en in _landing_paths(session, cfg) if p.count("/") <= 2),
        f"- [Every page]({base}/llms/pages.md): each city, genre, genre in a city, tonight and this weekend, in Israel and abroad",
        "",
        "## Magazine (guides with live event lists, as Markdown; the page itself without `.md`; English with `?lang=en`)",
        *(f"- [{p.title}]({base}/blog/{p.slug}.md{'?lang=en' if p.lang == 'en' else ''}): {p.description}"
          for p in blog.load_posts(cfg, lang="en")),
        "",
        "## Data (JSON API, no key needed)",
        (f"- [Events]({base}/events): filters `date=YYYY-MM-DD`, `weekend=true`, `genre`, `artist`, `venue`, "
        "`city`, `free_entry=true`, `time_slot` (morning/afternoon/evening/night), `area` (south, rothschild, center, business, "
        "beach, north, jaffa, outside), `min_price`, `max_price`, `q`; paged with `page`, `page_size`"),
        f"- [Event detail]({base}/events/{{id}}): tickets, prices, fees, images",
        f"- [Magazine posts]({base}/posts): blog posts as JSON; `/posts/{{slug}}` for one post",
        f"- [Categories]({base}/categories): counts per genre, date, venue, artist",
        *([f"- [OpenAPI schema]({base}/openapi.json)"] if cfg.security.api_docs else []),
        "",
        f"## Upcoming events (next {len(rows)})",
    ]
    for r in rows:
        genres = f" · {', '.join(r.genres)}" if r.genres else ""
        lines.append(f"- [{r.title}]({_url(cfg, event_path(r))}): {_summary(r, cfg, 'en')}{genres}")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- routes
def html_key(path: str, query: str) -> tuple[str, str]:
    """A rendered page's cache key: its path and language only. Keyed on the whole query, every share
    link's own ?fbclid= / utm_ tags missed the cache and rebuilt the page (~1.5 s for the home page)."""
    return path, "lang=en" if parse_qs(query).get("lang", [""])[-1] == "en" else ""


def register(app: FastAPI, site_dir: Path) -> None:
    """Crawl files always; server-rendered pages only when the React build exists."""

    def cfg(request: Request) -> Settings:
        return request.app.state.settings

    @app.get("/robots.txt", include_in_schema=False)
    def robots_txt(request: Request) -> PlainTextResponse:
        return PlainTextResponse(robots(cfg(request)))

    # The URL list takes ~30 s at prod size, and a crawler opens the index and every part at once:
    # built from scratch per request, all of them timed out (Search Console: "Couldn't fetch").
    # Built once, reused for an hour, then rebuilt in the background while the old list is served.
    from partylinks.api import ResponseCache  # local: api imports this module

    # The app's one build gate (BuildGate): the hourly rebuild takes a background-refresh slot and a cold build a
    # visitor's, like every other cache; with a gate of its own its ~30 s build ran beside the shared slots,
    # uncounted (1.12.2026). No build_wait: a search engine waits for the list instead of a 503 ("Couldn't fetch").
    sitemap_cache = ResponseCache(
        ttl=app.state.settings.seo.sitemap_ttl_seconds, max_stale=app.state.settings.seo.sitemap_max_stale_seconds,
        follow_writes=False, gate=getattr(app.state, "build_gate", None),
    )  # fmt: skip
    app.state.sitemap_cache = sitemap_cache
    sitemap_lock = threading.Lock()  # concurrent first requests wait for one build instead of starting their own

    def cached_urls(request: Request) -> tuple[list[tuple[str, str]], dict[str, list[str]]]:
        def build() -> bytes:  # the sections' sizes, the index's parts, then the URLs in order, a line each
            with request.app.state.db.session(write=False) as session:
                sections = sitemap_sections(session, cfg(request))
            sizes = " ".join(str(len(sections[name])) for name in SITEMAP_SECTIONS)
            parts = " ".join(f"{n}={day}" for n, day in sitemap_parts(sections, cfg(request)))
            return "\n".join([sizes, parts, *(u for name in SITEMAP_SECTIONS for u in sections[name])]).encode()

        with sitemap_lock:
            sizes, parts, *urls = sitemap_cache.get(("sitemap", ""), build)[0].decode().split("\n")
        out, start = {}, 0
        for name, size in zip(SITEMAP_SECTIONS, map(int, sizes.split()), strict=True):
            out[name] = urls[start : start + size]
            start += size
        return [(n, day) for n, _, day in (p.partition("=") for p in parts.split())], out

    @app.get("/sitemap.xml", include_in_schema=False)
    def sitemap_xml(request: Request) -> Response:
        return Response(sitemap_index(cached_urls(request)[0], cfg(request)), media_type="application/xml")

    @app.get("/sitemap-{part}.xml", include_in_schema=False)
    def sitemap_part_xml(part: str, request: Request) -> Response:
        """/sitemap-3.xml, /sitemap-soon-1.xml."""
        known = re.fullmatch(r"(?:(pages|soon)-)?([0-9]{1,5})", part)
        xml = sitemap_part(cached_urls(request)[1][known[1] or ""], int(known[2]), cfg(request)) if known else None
        return Response(xml, media_type="application/xml") if xml else Response(status_code=410)

    if key := app.state.settings.site.indexnow.key:  # IndexNow ownership proof (partylinks.indexnow)
        app.get(f"/{key}.txt", include_in_schema=False)(lambda: PlainTextResponse(key))

    @app.get("/llms.txt", include_in_schema=False)
    def llms(request: Request) -> PlainTextResponse:
        # 4-9 s of whole-table queries per request at prod size: served from the API's response cache.
        def build() -> bytes:
            with request.app.state.db.session(write=False) as session:
                return llms_txt(session, cfg(request)).encode()

        # Not the request's own key: api.CachedPages serves those before routing, as JSON.
        body = request.app.state.response_cache.get(("text:/llms.txt", ""), build)[0]
        return PlainTextResponse(body, media_type="text/markdown; charset=utf-8")

    from partylinks import llms_feed  # local: it imports this module

    llms_feed.register(app)  # /llms-full.txt and /llms/events/<day>.md: every upcoming event, a day a file

    from partylinks import blog

    index = site_dir / "index.html"

    # Rendered pages are the same for every visitor; building one runs several whole-table queries
    # (~1.5 s for the home page at prod size, ~12 s for /artists). Served from the same kind of cache
    # as the API (stale entries are rebuilt in the background), so a visitor waits only on a first visit.
    from partylinks.api import CacheBusy, ResponseCache, Uncached, site_payload  # local: api imports this module

    api_cfg = app.state.settings.api
    rendered = ResponseCache(  # scrapes write all day
        ttl=app.state.settings.seo.html_ttl_seconds, max_bytes=api_cfg.html_cache_mb << 20, max_stale=api_cfg.html_max_stale_seconds,
        follow_writes=False, build_wait=api_cfg.cache_build_wait_seconds, gate=getattr(app.state, "build_gate", None),
        visitor_wait=api_cfg.cache_visitor_wait_seconds,
    )  # fmt: skip
    app.state.html_cache = rendered  # api.CachedPages serves hits before routing

    # Addresses anyone can make up without end (an event, venue or artist by id / code / name).
    UNBOUNDED_PATHS = ("/e/", "/event/", "/v/", "/a/", "/venue/", "/artist/", "/row/")

    class _Missing(Uncached):
        """No page at this address: served, never cached (the cache forgets an Uncached build)."""

    def page(request: Request, build: Any, missing: int = 410, gone: str = "not_found") -> HTMLResponse:  # 410: drop it
        lang = "en" if request.query_params.get("lang") == "en" else "he"
        settings, db = cfg(request), request.app.state.db

        def make() -> tuple[bytes, int]:
            with db.session(write=False) as session:
                result = build(session, settings, lang)
                # The other language too, for the bilingual link preview (once per cached page).
                alt = build(session, settings, "he" if lang == "en" else "en") if result and len(result.langs) > 1 else None
            if result is None and request.url.path.startswith(UNBOUNDED_PATHS):
                # Not cached: crawlers walking thousands of expired /e/ links (and made-up /v/, /a/ codes) filled the
                # page cache with ~7 KB "gone" pages, and the busy pages went first (1.12.2026). A landing page's
                # 410 (a genre with no events) stays cached: a small set, answered before routing.
                raise _Missing(request.url.path)
            if result is None:
                return missing_page()
            return render(index.read_text(encoding="utf-8"), result, settings, alt, site_payload(request.app)).encode(), result.status

        def missing_page() -> tuple[bytes, int]:
            t = TEXT[lang]
            # An event's address says the party is over (what its page shows), never "page not found".
            result = Page(t[gone], t["site_desc"], request.url.path, lang, noindex=True, status=missing,
                          body=f"<h1>{t[gone]}</h1>")  # fmt: skip
            return render(index.read_text(encoding="utf-8"), result, settings, None, site_payload(request.app)).encode(), result.status

        try:
            body, code = rendered.get(html_key(request.url.path, request.url.query), make)
        except _Missing:  # only this: a moved event's Uncached goes on to its route's 301
            body, code = missing_page()
        except CacheBusy:  # the plain app shell: a visitor's browser renders the page, a crawler retries later
            return HTMLResponse(index.read_text(encoding="utf-8"), status_code=503, headers={"Retry-After": "30"})
        return HTMLResponse(body, status_code=code)

    @app.get("/landing-info", tags=["meta"])
    def landing_info_(path: str, request: Request, lang: str = "he") -> Response:
        """Title, intro and related links of a landing page (the web app shows what the server renders). From the
        response cache and its build gate like every public read: the web app asks on every landing page and a city's
        page counts its venues' upcoming events, built afresh per request before (1.12.2026)."""

        def body() -> bytes:
            with request.app.state.db.session(write=False) as session:
                info = landing_info(session, cfg(request), "en" if lang == "en" else "he", path)
            return json.dumps(info, ensure_ascii=False, default=str).encode()

        cache = request.app.state.response_cache
        return Response(cache.get((request.url.path, request.url.query), body)[0], media_type="application/json")

    blog.register(app, page if index.is_file() else None)
    if not index.is_file():
        return

    from partylinks.plans.preview import register_page

    register_page(app, page)  # /plan/<id>: the WhatsApp preview of a "who's coming?" link

    @app.get("/", include_in_schema=False)
    def home(request: Request) -> HTMLResponse:
        return page(request, home_page)

    def event_html(ref: str, request: Request) -> Response:
        if (moved := event_redirect(request, ref)) is not None:
            return moved

        def build(session: Session, settings: Settings, lang: str) -> Page | None:
            # Merged into another listing's group since its page was cached: the copy goes, so the next visit
            # gets the 301 above. Rebuilt in place, the old page stayed up a day past each visit (Nov 2026).
            if moved_to(session, request, ref) is not None:
                raise Uncached(request.url.path)
            # An event over is deleted (never kept past its date): 410 tells crawlers it is gone for good.
            return event_page(session, settings, lang, ref)

        try:
            return page(request, build, gone="event_over")
        except Uncached:  # merged between the check above and the build
            again = page(request, lambda s, c, lang: event_page(s, c, lang, ref), gone="event_over")
            return event_redirect(request, ref) or again

    @app.get("/event/{ref}", include_in_schema=False)
    def event(ref: str, request: Request) -> Response:
        """The old long address (``/event/<slug>``): 301 to the short one."""
        return event_html(ref, request)

    @app.get("/e/{code}", include_in_schema=False)
    def event_short(code: str, request: Request) -> Response:
        """The short link, the event page's canonical address (partylinks.shortlinks)."""
        return event_html(code, request)

    @app.get("/e/{code}/{tail:path}", include_in_schema=False)
    def event_short_tail(code: str, tail: str, request: Request) -> Response:
        """A cosmetic tail after the code (``/e/<code>/<words>``) is ignored: 301 to the code alone."""
        return event_html(code, request)

    def short_routes(kind: Kind, long: str, short: str, index_path: str, build_page: Any) -> None:
        """/<long>/<name> (the old address, the name percent-encoded): 301 to /<short>/<code> once it has one;
        /<short>/<code> serves the page (partylinks.page_codes); a code in capitals or with a tail: 301 to it."""

        def old(name: str, request: Request) -> Response:
            with request.app.state.db.session(write=False) as session:
                to = short_path(session, kind, name)
            if to.startswith(f"/{short}/"):
                query = f"?{request.url.query}" if request.url.query else ""
                return RedirectResponse(to + query, status.HTTP_301_MOVED_PERMANENTLY)
            return page(request, lambda s, c, lang: build_page(s, c, lang, name))

        def by_code(code: str, request: Request) -> Response:
            clean = page_code_of(code)
            if clean is None:
                return page(request, lambda s, c, lang: None)
            if clean != code:
                return RedirectResponse(f"/{short}/{clean}", status.HTTP_301_MOVED_PERMANENTLY)

            def build(session: Session, settings: Settings, lang: str) -> Page | None:
                name = page_name_for(session, kind, clean)
                return build_page(session, settings, lang, name) if name else None

            return page(request, build)

        def with_tail(code: str, tail: str) -> Response:
            clean = page_code_of(code)
            return RedirectResponse(f"/{short}/{clean}" if clean else index_path, status.HTTP_301_MOVED_PERMANENTLY)

        app.add_api_route(f"/{long}/{{name}}", old, methods=["GET"], include_in_schema=False)
        app.add_api_route(f"/{short}/{{code}}", by_code, methods=["GET"], include_in_schema=False)
        app.add_api_route(f"/{short}/{{code}}/{{tail:path}}", with_tail, methods=["GET"], include_in_schema=False)

    short_routes("venue", "venue", "v", "/venues", venue_page)
    short_routes("artist", "artist", "a", "/artists", artist_page)

    @app.get("/venues", include_in_schema=False)
    def venues(request: Request) -> HTMLResponse:
        return page(request, lambda s, c, lang: index_page(s, c, lang, "venues"))

    @app.get("/artists", include_in_schema=False)
    def artists(request: Request) -> HTMLResponse:
        return page(request, lambda s, c, lang: index_page(s, c, lang, "artists"))

    @app.get("/accessibility", include_in_schema=False)
    def accessibility(request: Request) -> HTMLResponse:
        return page(request, accessibility_page)

    @app.get("/accessibility-statement", include_in_schema=False)
    def accessibility_statement() -> RedirectResponse:
        """The name other Israeli sites use for it."""
        return RedirectResponse("/accessibility", status.HTTP_301_MOVED_PERMANENTLY)

    @app.get("/privacy", include_in_schema=False)
    def privacy(request: Request) -> HTMLResponse:
        return page(request, privacy_page)

    @app.get("/terms", include_in_schema=False)
    def terms(request: Request) -> HTMLResponse:
        return page(request, terms_page)

    def info_route(build: Any) -> Any:
        def route(request: Request) -> HTMLResponse:
            return page(request, build)

        return route

    for path in INFO_PAGES:
        app.get(path, include_in_schema=False)(info_route(info_page(path)))

    @app.get("/map", include_in_schema=False)
    def map_(request: Request) -> HTMLResponse:
        return page(request, map_page)

    @app.get("/abroad", include_in_schema=False)
    def abroad(request: Request) -> HTMLResponse:
        return page(request, abroad_page)

    @app.get("/cities", include_in_schema=False)
    def cities(request: Request) -> HTMLResponse:
        return page(request, cities_page)

    @app.get("/cities-index", tags=["meta"])
    def cities_index_(request: Request, lang: str = "he") -> list[dict[str, Any]]:
        """Every city with a page, by country (Israel first): the /cities page's data."""
        with request.app.state.db.session(write=False) as session:
            return cities_index(session, cfg(request), "en" if lang == "en" else "he")

    @app.get("/places", include_in_schema=False)
    def places(request: Request) -> HTMLResponse:
        from partylinks.placecards.pages import places_page  # local: placecards.pages imports this module

        return page(request, places_page)

    # Feature pages whose modules import this one: imported when a page is asked for.
    @app.get("/holidays", include_in_schema=False)
    def holidays_index(request: Request) -> HTMLResponse:
        from partylinks.holiday_pages.pages import holidays_page

        return page(request, holidays_page)

    @app.get("/holiday/{key}", include_in_schema=False)
    def holiday(key: str, request: Request) -> HTMLResponse:
        from partylinks.holiday_pages.pages import holiday_page

        return page(request, lambda s, c, lang: holiday_page(s, c, lang, key))

    @app.get("/top", include_in_schema=False)
    def top_week(request: Request) -> HTMLResponse:
        from partylinks.weekly_top.pages import top_page

        return page(request, top_page)

    def landing(request: Request) -> HTMLResponse:
        return page(request, lambda s, c, lang: landing_page(s, c, lang, request.url.path.rstrip("/")))

    for path in ("/now", "/tonight", "/weekend", "/genre/{genre}", "/genre/{genre}/{when}", "/city/{city}", "/city/{city}/{sub}", "/city/{city}/{sub}/{when}",
                 "/region/{region}", "/abroad/{country}", "/abroad/{country}/{city}",
                 "/abroad/{country}/{city}/{sub}", "/price/{band}"):  # fmt: skip
        app.get(path, include_in_schema=False)(landing)

    def _own_page(path: str, he: str, en: str) -> Callable[[Request], HTMLResponse]:
        def own(request: Request) -> HTMLResponse:
            return page(request, lambda s, c, lang: Page(he if lang == "he" else en, "", path, lang, noindex=True))

        return own

    @app.get("/admin", include_in_schema=False)
    def admin(request: Request) -> HTMLResponse:
        return page(request, lambda s, c, lang: Page("Admin", "", "/admin", lang, noindex=True))

    @app.get("/row/{key}", include_in_schema=False)
    def home_row(key: str, request: Request) -> HTMLResponse:
        """A home row's full list (web/src/row_page): the same events have indexed pages of their own (/genre/...)."""
        settings = cfg(request)
        if key not in {*(r.key for r in settings.home_rails.rows), *SMART_ROWS}:
            return page(request, lambda s, c, lang: None, missing=404)
        return page(
            request,
            lambda s, c, lang: Page("אירועים" if lang == "he" else "Events", "", f"/row/{key}", lang, noindex=True),
        )

    # A person's own pages (accounts, saved events, alerts): the app draws them; never indexed.
    for path, he, en in (("/account", "החשבון שלי", "My account"), ("/saved", "אירועים שמורים", "Saved events"),
                         ("/alerts", "ההתראות שלי", "My alerts"), ("/groups", "הקבוצות שלי", "My groups")):  # fmt: skip
        app.get(path, include_in_schema=False)(_own_page(path, he, en))
