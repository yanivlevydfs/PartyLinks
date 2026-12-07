"""HappyTLV (happytlv.com) - Tel Aviv night-out guide: parties, bars' happy hours and places.

robots.txt allows everything but ``/_api/``. One sitemap lists every page; three kinds are read:

* Parties: ``/tel-aviv-parties/<venue>-<yyyy-mm-dd>[-<id>]``. Only upcoming dates are fetched
  (the date is in the path); each page's schema.org ``Event`` gives name, start/end, place,
  organizer, age, image and one ``Offer`` with the price and the seller's link (Go-Out, Eventer...),
  kept as ``extra["purchase_url"]`` (without HappyTLV's referral) so dedup ties it to that seller's
  own listing. Hub pages (lines, venues, music, holidays) have no date in the path and are skipped.
  ``/tel-aviv-party/`` holds the same parties again and is not read.
* Happy hours: ``/tel-aviv-happy-hours/<bar>``. A bar's page is a schema.org ``BarOrPub`` /
  ``Restaurant`` with address, coordinates, image and ``makesOffer``: the deal ("30% על שתייה
  ואוכל") and its weekly hours. A happy hour is a weekly deal, not an event, so it becomes one
  event per day it runs over the next ``happy_hour_days`` days, under the "happy_hour" category.
  Hub pages (areas, themes: ``/dizengoff``, ``/date``...) are ``ItemList`` pages and are skipped.
* Places: escape rooms, attractions, coffee carts, chef restaurants, work spaces, volunteering, clubs
  and team activities (``places``: section path -> category word). Team activities come to the office:
  their pages have a phone but no address, so they are listed without a map pin. A place's page is a schema.org
  business (``EntertainmentBusiness``, ``CafeOrCoffeeShop``, ``NGO``...) with address, coordinates and,
  for most, ``openingHoursSpecification``. Like a happy hour it becomes one event per day it is open
  over the next ``place_days`` days; a place without hours is an all-day event (midnight, no end).
  Hubs (cities, themes) are ``ItemList`` pages and are skipped.
* Shows and kids' events (``event_sections``: section path -> category word, since 2.12.2026): a show's page
  (``/shows/<name>-<id>``: cb12224, lev95103, gesher2659...) carries one schema.org ``ComedyEvent`` /
  ``TheaterEvent`` / ``MusicEvent`` per date, a kids' event page (``/tel-aviv-kids/<name>-<yyyy-mm-dd>``,
  upcoming only) one ``ChildrensEvent``; each becomes an event like a party, its seller's link kept. Hubs
  (genres, months, cities, venues, artists, ages) and the kids' activity places (``/פעילויות/``: museums,
  pools, no hours) are not read: a hub's events are the show pages' own, and ``event_page`` matches no hub.

Every page's body is read too (``PageContent``, since 4.12.2026): most of what a page says is not in its JSON-LD (a
place's blurb, tip and length of visit, its "about", an escape room's rooms, a restaurant's facts and press, a party's
paragraphs and music, a kids' event's text). It becomes the description (paragraphs, lists, headings); the page's
tags join ``amenities`` and a place's FAQ is kept as ``extra["faq"]``. A restaurant's dishes are left out (their
words read as genres: "סלסה"), as are source notes, "report a mistake" lines and the nearby cards.
"""

from __future__ import annotations

import hashlib
import html
import re
from collections.abc import AsyncIterator
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

from pydantic import Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import (
    ParseError,
    clean_str,
    html_to_text,
    jsonld_nodes,
    og_image,
    parse_iso,
    schema_types,
    to_decimal,
    to_float,
    zone,
)
from partylinks.placeinfo.pages import happytlv_cards, happytlv_details
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.venues import PLACE_LISTING

_LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")
_PARTY_DATE = re.compile(r"-(\d{4}-\d{2}-\d{2})(?:-\d+)?/?$")
_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]  # date.weekday() order
_PLACES = {"barorpub", "restaurant", "foodestablishment", "cafeorcoffeeshop", "localbusiness", "nightclub"}
# JSON-LD nodes that are not the page's place: hubs list places, the rest is page furniture.
# Some attractions carry their Google rating as the street: "4.6 (10230 ביקורות)".
_RATING = re.compile(r"^\s*\d(?:\.\d)?\s*\(")
_NOT_A_PLACE = {"itemlist", "breadcrumblist", "faqpage", "question", "webpage", "website", "collectionpage", "event"}
# A party's poster (/img/parties/1783590637808.webp): never a place's picture.
_PARTY_POSTER = re.compile(r"/img/parties/")
_SITE_IMAGE = re.compile(r"/og-[a-z]+\.(?:jpe?g|png|webp)$")  # og-home.jpg, og-default.jpg
HAPPY_HOUR = "happy hour"
KOSHER = "kosher"  # declared genre word (enrichment.declared_genres.kosher)


class HappyTlvSettings(SourceSettings):
    site_url: str
    sitemap_path: str
    parties_path: str  # /tel-aviv-parties/
    happy_hours_path: str  # /tel-aviv-happy-hours/
    # A happy hour becomes one event per day it runs, this many days ahead (today included).
    happy_hour_days: int = Field(7, ge=1, le=31)
    # Place sections: path (/escape-rooms/) -> the category word its places are declared under.
    places: dict[str, str] = Field(default_factory=dict)
    # A place becomes one event per day it is open, this many days ahead (today included).
    place_days: int = Field(7, ge=1, le=31)
    # Categories whose places are listed only with their opening hours: a club without hours is not open every
    # day (only on its party nights, which come as events): "Art Club, tonight" on a night with no party (29.11.2026).
    hours_only: list[str] = Field(default_factory=list)
    # Event sections: path (/shows/) -> the category word its events are declared under; a page is read when
    # its last path segment matches event_page (a show's id, a kids' event's date: hubs have neither).
    event_sections: dict[str, str] = Field(default_factory=dict)
    event_page: str = r"-[a-z]+\d+(?:-[0-9a-f]{3,})?$|-\d{4}-\d{2}-\d{2}$"
    max_pages: int = Field(3000, ge=1)


class HappyTlvScraper(BaseScraper[HappyTlvSettings]):
    name = "happytlv"
    settings_model = HappyTlvSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        today = datetime.now(zone(self.timezone)).date()
        sitemap = await self.get_text(s.site_url + s.sitemap_path)
        parties, bars, places = split_sitemap(sitemap, s, today)
        shows = event_section_pages(sitemap, s, today)
        pages = nearest_first([*parties, *shows], [*bars, *places], today)
        # The hub's tags ("דייט", "קוקטיילים"): one request for every bar.
        cards = happytlv_cards(
            await self.optional("hub", self.get_text(s.site_url + s.happy_hours_path.rstrip("/"))) or ""
        )
        party_pages = set(parties)
        if len(pages) > s.max_pages:
            self.log.warning("listing truncated at max_pages=%d (%d found)", s.max_pages, len(pages))
        self.log.debug(
            "listed %d upcoming parties, %d happy-hour and %d place pages", len(parties), len(bars), len(places)
        )

        async def fetch(url: str) -> list[ScrapedEvent]:
            page = await self.get_text(url)
            if url in shows:
                return parse_event_page(page, url, self.timezone, shows[url])
            if url in party_pages:
                party = parse_party(page, url, self.timezone)
                return [party] if party else []
            if url in places:
                category = places[url]
                hours_only = category in s.hours_only
                return parse_place(page, url, self.timezone, today, s.place_days, category, hours_only)
            events = parse_happy_hours(page, url, self.timezone, today, s.happy_hour_days)
            for event in events:
                event.extra |= cards.get(unquote(url).rsplit("/", 1)[-1], {})
            return events

        async for events in self.stream_isolated(pages[: s.max_pages], fetch, label=lambda u: unquote(u)):
            for event in events or []:
                yield event


def split_sitemap(sitemap: str, s: HappyTlvSettings, today: date) -> tuple[list[str], list[str], dict[str, str]]:
    """(upcoming party pages, happy-hour pages, place pages -> category word) of the sitemap, each once."""
    parties: dict[str, None] = {}
    bars: dict[str, None] = {}
    places: dict[str, str] = {}
    for url in map(html.unescape, _LOC.findall(sitemap)):  # XML entities: &apos; &amp;
        path = urlsplit(url).path
        if path.startswith(s.parties_path):
            day = _PARTY_DATE.search(path)
            if day and date.fromisoformat(day.group(1)) >= today - timedelta(days=1):
                parties[url] = None
        elif path.startswith(s.happy_hours_path) and path.rstrip("/") != s.happy_hours_path.rstrip("/"):
            bars[url] = None
        elif section := next((p for p in s.places if path.startswith(p)), None):
            places[url] = s.places[section]
    return list(parties), list(bars), places


def event_section_pages(sitemap: str, s: HappyTlvSettings, today: date) -> dict[str, str]:
    """The event pages of ``event_sections`` (page -> category word): a dated page only from yesterday on."""
    pattern = re.compile(s.event_page)
    pages: dict[str, str] = {}
    for url in map(html.unescape, _LOC.findall(sitemap)):
        path = unquote(urlsplit(url).path).rstrip("/")
        section = next((p for p in s.event_sections if path.startswith(p.rstrip("/") + "/")), None)
        last = path.rsplit("/", 1)[-1]
        if section is None or path.count("/") != 2 or not pattern.search(last):
            continue
        day = _PARTY_DATE.search(last)
        if day and date.fromisoformat(day.group(1)) < today - timedelta(days=1):
            continue
        pages[url] = s.event_sections[section]
    return pages


def nearest_first(parties: list[str], places: list[str], today: date) -> list[str]:
    """Pages in fetch order, soonest first: parties by the date in their path; happy hours and places,
    whose events start today, after today's parties and before tomorrow's. A run cut short (a deploy)
    then holds this week, not next month's parties (Nov 2026)."""

    def day(url: str) -> date:
        match = _PARTY_DATE.search(urlsplit(url).path)
        return date.fromisoformat(match.group(1)) if match else today

    order = [(day(u), 0, u) for u in parties] + [(today, 1, u) for u in places]
    return [u for _, _, u in sorted(order, key=lambda o: o[:2])]


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value] if value else []


def _without_query(url: str | None) -> str | None:
    """A seller's link without HappyTLV's referral parameters."""
    return urlunsplit(urlsplit(url)._replace(query="", fragment="")) if url else None


_EVENT_KINDS = {"comedyevent": "סטנדאפ", "theaterevent": "תיאטרון", "musicevent": "הופעה", "childrensevent": "ילדים",
                "danceevent": "מחול"}  # fmt: skip


# A page taken off the calendar (cancelled or changed) while still in the sitemap: "האירוע כבר לא בלוח" (kids),
# "הערב הזה כבר לא בלוח של HappyTLV" (parties), and no Event JSON-LD. No event, and no error. A show that is
# over keeps its page with "ההופעה כבר התקיימה" in the title (רובלוקס, Neve Yosef, 7.12.2026): the same.
_OFF_CALENDAR = re.compile("כבר לא בלוח|כבר התקיימה")
_OFFSET = re.compile(r"(?:[+-]\d{2}:?\d{2}|Z)$")


def _same_page(a: Any, b: str) -> bool:
    return isinstance(a, str) and unquote(a).rstrip("/") == unquote(b).rstrip("/")


def parse_event_page(page_html: str, url: str, timezone: str, category: str) -> list[ScrapedEvent]:
    """A show's / kids' event's page: one event per date (its own Event nodes, not a hub's), cancelled ones left out."""
    nodes = [
        n
        for n in jsonld_nodes(page_html)
        if any(t == "event" or t.endswith("event") for t in schema_types(n))
        and (not n.get("url") or _same_page(n.get("url"), url))
    ]
    if not nodes:
        if _OFF_CALENDAR.search(page_html):
            return []
        raise ParseError(f"{url}: no Event JSON-LD of its own")
    slug = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]
    content = PageContent(page_html)
    events = []
    for node in nodes:
        # The kids' pages write the wall clock with +03:00 all year ("08:30" on 25.12 read 07:30, the page's FAQ
        # says 08:30): the clock is taken as Israel time whatever offset it carries.
        node = {
            k: _OFFSET.sub("", v) if k in ("startDate", "endDate") and isinstance(v, str) else v
            for k, v in node.items()
        }
        event = _party_event(node, url, timezone)
        if event is None:
            continue
        kinds = [k for t in schema_types(node) if (k := _EVENT_KINDS.get(t))]
        event.source_event_id = f"{slug}@{event.start_at:%Y%m%dT%H%M}" if event.start_at else slug
        event.source_genres = list(dict.fromkeys([category, *kinds, *_page_genres(content)]))
        event.description = content.text or event.description
        events.append(event)
    return events


def _page_genres(content: PageContent) -> list[str]:
    """The page's own kind and music words: a kids' event's "סוג" ("סרטים"), a party's "מוזיקה" (its genre links)."""
    return [w.strip() for label in ("סוג", "מוזיקה") for w in content.facts.get(label, "").split(",") if w.strip()]


def parse_party(page_html: str, url: str, timezone: str) -> ScrapedEvent | None:
    """The page's ``Event``; None when cancelled."""
    event = next((n for n in jsonld_nodes(page_html) if "event" in schema_types(n)), None)
    if event is None:
        if _OFF_CALENDAR.search(page_html):
            return None
        raise ParseError(f"{url}: no Event JSON-LD")
    party = _party_event(event, url, timezone)
    if party is not None:
        # The page's paragraphs (the JSON-LD runs them into one line), its music and producers.
        content = PageContent(page_html)
        party.description = content.text or party.description
        party.source_genres = _page_genres(content)
    return party


def _party_event(event: dict[str, Any], url: str, timezone: str) -> ScrapedEvent | None:
    """One schema.org Event node as an event; None when cancelled."""
    if str(event.get("eventStatus") or "").endswith("EventCancelled"):
        return None
    title, start = clean_str(event.get("name")), parse_iso(event.get("startDate"), timezone)
    if not title or not start:
        raise ParseError(f"{url}: Event without name or start")
    place = _dict(event.get("location"))
    address = _dict(place.get("address"))
    offer = next((o for o in _list(event.get("offers")) if isinstance(o, dict)), {})
    price = to_decimal(offer.get("price"))
    # A 0 is the guide's "no price" (19 of its 34 "free" parties were paid at the seller, 29.11.2026): free
    # entry only when the page says so.
    if price == 0 and event.get("isAccessibleForFree") not in ("true", "True", True):
        price = None
    age = re.match(r"\s*(\d+)", str(event.get("typicalAgeRange") or ""))
    return ScrapedEvent(
        source=HappyTlvScraper.name,
        source_event_id=urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1],
        url=url,
        title=title,
        description=html_to_text(event.get("description")),
        start_at=start,
        end_at=parse_iso(event.get("endDate"), timezone),
        venue_name=clean_str(place.get("name")),
        address=clean_str(address.get("streetAddress")),
        city=clean_str(address.get("addressLocality")),
        organizer=clean_str(_dict(event.get("organizer")).get("name")),
        min_age=int(age.group(1)) if age else None,
        images=[i for i in _list(event.get("image")) if isinstance(i, str)],
        currency=clean_str(offer.get("priceCurrency")) or "ILS",
        tickets=[TicketTier(name="כרטיס", price=price, is_free=price == 0)] if price is not None else [],
        extra={"purchase_url": _without_query(clean_str(offer.get("url")))} if offer.get("url") else {},
    )


# ----------------------------------------------------------------- the page's own words
# Most of a page is in its HTML only: a place's JSON-LD has no description (the Bahai Gardens' blurb, tip and length
# of visit, its "about", its tags were all lost: an empty event page, 4.12.2026), or Google's type ("בית קפה").
# Paragraphs by class, and paragraphs without one inside these sections; the source notes ("לפי גוגל, נבדק ב-...")
# and the "report a mistake" lines have classes of their own and are left out.
_PROSE = {"desc", "special", "sdesc", "ap-lead", "dp-lead"}
_PROSE_SECTIONS = {"aboutp", "dp-sec", "book", "pn-about"}
# Facts the page lists that the event's own fields already show (when, where, phone, hours).
_SHOWN_FACTS = {"מתי", "איפה", "כתובת", "טלפון", "שעות"}
_FAQ_SECTIONS = {"vfaq", "efaq", "pfaq", "sabout", "dp-faq"}
_MARKS = re.compile(r"^[^\w(\"'״]+")  # the emoji a tag opens with: "🧒מתאים לילדים"
# Bidi isolates (U+2066-U+2069) and LRM / RLM around numbers ("150–300"), by code point: invisible in the source.
_ISOLATES = re.compile("[" + "".join(map(chr, (0x2066, 0x2067, 0x2068, 0x2069, 0x200E, 0x200F))) + "]")
_SPACES = re.compile(r"\s+")


def _words(node: LexborNode | None) -> str:
    return _SPACES.sub(" ", _ISOLATES.sub("", node.text() if node else "")).strip()


def _classes(node: LexborNode) -> set[str]:
    return set((node.attributes.get("class") or "").split())


class PageContent:
    """What a HappyTLV page says in its body: ``text`` (paragraphs, list lines and headings, as the event page lays
    them out: partylinks.event_text), ``amenities`` (its tags: "מתאים לילדים", "יש שירותים"), ``faq`` ([question,
    answer]) and ``facts`` (a fact list's label -> value: "מוזיקה" -> "מיינסטרים, היפ הופ")."""

    def __init__(self, page_html: str) -> None:
        self.lines: list[str] = []
        self.amenities: list[str] = []
        self.faq: list[list[str]] = []
        self.facts: dict[str, str] = {}
        self._heading: str | None = None  # a section's title, written once the section has something to say
        main = LexborHTMLParser(page_html).css_first("main")
        if main is not None:
            self._walk(main, set())

    @property
    def text(self) -> str | None:
        out: list[str] = []
        for line in self.lines:
            if not line or line not in out:  # a line the page says twice (a lead and its "about") once
                out.append(line)
        return "\n".join(out).strip() or None

    def _add(self, lines: list[str]) -> None:
        if lines:
            self.lines += ["", *([f"**{self._heading}**"] if self._heading else []), *lines]
            self._heading = None

    def _para(self, text: str) -> None:
        self._add([text] if text else [])

    def _items(self, items: list[str]) -> None:
        self._add([f"• {i}" for i in items if i])

    def _walk(self, node: LexborNode, section: set[str]) -> None:
        for child in node.iter():
            tag, cls = child.tag, _classes(child)
            if tag in ("nav", "aside", "header", "footer", "script", "style", "form") or cls & {"grid", "pgrid"}:
                continue
            if cls & {"en", "en-faq"}:  # the English edition of a page
                continue
            if tag == "section":
                if cls & _FAQ_SECTIONS:
                    self.faq += [
                        [q, a]
                        for d in child.css("details")
                        if (q := _words(d.css_first("summary"))) and (a := _words(d.css_first("p")))
                    ]
                    continue
                if cls & {"dp-src"}:  # how HappyTLV chose a restaurant, not about it
                    continue
                self._heading = None
                self._walk(child, cls)
                self._heading = None
            elif tag == "p" and (cls & _PROSE or (not cls and section & _PROSE_SECTIONS)):
                links = "".join(_words(a) for a in child.css("a"))
                if _words(child).replace(" ", "") != links.replace(" ", ""):  # not a lone "book here ←" link
                    self._para(_ISOLATES.sub("", html_to_text(child.html) or ""))  # its line breaks kept
            elif tag == "h2" and section & {"dp-sec", "book"} and not _words(child).startswith("על "):
                self._heading = _words(child)
            elif tag == "div" and "rooms" in cls:
                self._items([self._room(r) for r in child.css("div.room")])
            elif tag == "ul" and "dp-dishes" in cls:
                # Not text: dish words read as genres ("סלסה של לימון" made a restaurant salsa); the menu is a
                # link of its own (extra["menu_url"]).
                continue
            elif tag == "ul" and "dp-press-l" in cls:  # reviews and articles about it, linked
                self._items([self._press(a) for a in child.css("a[href^='http']")])
            elif tag == "dl":
                self._facts(child)
            elif (tag == "ul" and cls & {"ap-tags", "etags"}) or (tag == "p" and "dp-amen" in cls):
                self.amenities += [_MARKS.sub("", _words(t)) for t in child.css("li, span.chip")]
            elif tag == "p" and "ap-meta" in cls:  # rating and price are fields of their own; parking, payment not
                self.amenities += [_MARKS.sub("", w) for s in child.css("span") if not {"★", "₪"} & set(w := _words(s))]
            else:
                self._walk(child, section)

    @staticmethod
    def _room(room: LexborNode) -> str:
        head = room.css_first("div.rhead")
        name, theme = _words(head.css_first("b") if head else None), _words(room.css_first("span.rtheme"))
        meta = [_words(s) for s in room.css("div.rmeta > span")]
        notes = [_words(n) for n in room.css("p.rnote")]
        return " · ".join(x for x in [f"{name} ({theme})" if theme else name, *meta, *notes] if x)

    @staticmethod
    def _press(a: LexborNode) -> str:
        words = ": ".join(w for w in (_words(a.css_first(".pr-o")), _words(a.css_first(".pr-t"))) if w)
        return f"[{words or _words(a)}]({a.attributes.get('href')})"

    def _facts(self, dl: LexborNode) -> None:
        lines = []
        for dt in dl.css("dt"):
            dd = dt.next
            while dd is not None and dd.tag != "dd":
                dd = dd.next
            label = _words(dt)
            links = [_words(a) for a in dd.css("a")] if dd is not None else []
            value = ", ".join(links) if len(links) > 1 else _words(dd)  # "מוזיקה": one link per genre
            if not label or not value:
                continue
            self.facts[label] = value
            if label == "עוד":  # a kids' event's own text: "קהל: ילדים | מרכז תותים מזמין ..."
                for part in value.split(" | "):
                    self._para(part.strip())
            elif label not in _SHOWN_FACTS:
                lines.append(f"{label}: {value}")
        self._add(lines)


def _place_extra(place: dict[str, Any], page_html: str, content: PageContent) -> dict[str, Any]:
    """A place's ``happytlv_details`` with the page body's tags added to its amenities, and its FAQ."""
    found = happytlv_details(place, page_html)
    amenities = list(dict.fromkeys([*found.get("amenities", []), *(a for a in content.amenities if a)]))
    return found | ({"amenities": amenities} if amenities else {}) | ({"faq": content.faq} if content.faq else {})


def price_level(place: dict[str, Any]) -> int | None:
    """schema.org ``priceRange`` as a level: "₪₪" -> 2 (1 to 4); None when not given."""
    signs = sum(str(place.get("priceRange") or "").count(c) for c in "₪$")
    return min(signs, 4) or None


def is_kosher(page_html: str) -> bool:
    """The page's own FAQ: "האם קומראן כשר?" answered "כן, ..." or "כשרה לפי המסעדה" ("לא כשרה" is
    not). Bars and restaurants only ask it when they know; a page without the question is not kosher."""
    for node in jsonld_nodes(page_html):
        name = str(node.get("name") or "")
        if "question" in schema_types(node) and name.startswith("האם") and "כשר" in name:
            answer = clean_str(_dict(node.get("acceptedAnswer")).get("text")) or ""
            return answer.startswith(("כן", "כשר"))
    return False


def _clock(value: Any) -> time | None:
    match = re.match(r"\s*(\d{1,2}):(\d{2})", str(value or ""))
    return time(int(match.group(1)) % 24, int(match.group(2))) if match else None


def _open_days(specs: list[Any], today: date, days: int, tz: tzinfo) -> list[tuple[datetime, datetime]]:
    """(start, end) of every opening in schema.org weekly hours, ``days`` days from ``today``."""
    out = []
    for spec in (s for s in specs if isinstance(s, dict)):
        opens, closes = _clock(spec.get("opens")), _clock(spec.get("closes"))
        weekdays = {str(d).rsplit("/", 1)[-1] for d in _list(spec.get("dayOfWeek"))}
        if opens is None or closes is None:
            continue
        for day in (today + timedelta(days=n) for n in range(days)):
            if _DAYS[day.weekday()] in weekdays:
                end_day = day + timedelta(days=1) if closes <= opens else day
                out.append((datetime.combine(day, opens, tz), datetime.combine(end_day, closes, tz)))
    return sorted(out)


def parse_happy_hours(page_html: str, url: str, timezone: str, today: date, days: int) -> list[ScrapedEvent]:
    """One event per day the bar's happy hour runs, ``days`` days from ``today``; [] for hub pages."""
    place = next((n for n in jsonld_nodes(page_html) if schema_types(n) & _PLACES and n.get("makesOffer")), None)
    if place is None:
        return []
    name = clean_str(place.get("name"))
    offer = next((o for o in _list(place.get("makesOffer")) if isinstance(o, dict)), {})
    service = _dict(offer.get("itemOffered"))
    if not name or not service:
        return []
    address, geo = _dict(place.get("address")), _dict(place.get("geo"))
    deal = clean_str(offer.get("description"))
    kosher = [KOSHER] if is_kosher(page_html) else []
    key = hashlib.sha1(url.encode()).hexdigest()[:10]
    content = PageContent(page_html)
    text = "\n\n".join(t for t in (deal, content.text) if t) or None
    details = _place_extra(place, page_html, content)
    return [
        ScrapedEvent(
            source=HappyTlvScraper.name,
            source_event_id=f"hh-{key}-{start.date().isoformat()}-{start:%H%M}",
            url=url,
            title=clean_str(offer.get("name")) or f"האפי האוור ב{name}",
            description=text,
            start_at=start,
            end_at=end,
            venue_name=name,
            address=clean_str(address.get("streetAddress")),
            city=clean_str(address.get("addressLocality")),
            latitude=to_float(geo.get("latitude")),
            longitude=to_float(geo.get("longitude")),
            images=[i for i in _list(place.get("image")) if isinstance(i, str)],
            source_genres=[HAPPY_HOUR, *kosher],
            event_types=[HAPPY_HOUR],
            extra={
                PLACE_LISTING: True,
                **({"deal": deal} if deal else {}),
                **({"price_level": level} if (level := price_level(place)) else {}),
                **({"phone": p} if (p := clean_str(place.get("telephone"))) else {}),
                **details,
            },
        )
        for start, end in _open_days(_list(service.get("hoursAvailable")), today, days, zone(timezone))
    ]


def parse_place(
    page_html: str, url: str, timezone: str, today: date, days: int, category: str, hours_only: bool = False
) -> list[ScrapedEvent]:
    """One event per day the place is open, ``days`` days from ``today`` (all day when its page gives
    no hours; none at all with ``hours_only``), under ``category``; [] for hub pages."""
    place = next(
        (
            n
            for n in jsonld_nodes(page_html)
            if not schema_types(n) & _NOT_A_PLACE
            and clean_str(n.get("name"))
            and (n.get("address") or n.get("geo") or n.get("telephone"))
        ),
        None,
    )
    if place is None:
        return []
    name = clean_str(place.get("name")) or ""
    address, geo = _dict(place.get("address")), _dict(place.get("geo"))
    street = clean_str(address.get("streetAddress"))
    tz = zone(timezone)
    hours = _list(place.get("openingHoursSpecification"))
    if hours_only and not hours:
        return []
    openings: list[tuple[datetime, datetime | None]] = (
        list(_open_days(hours, today, days, tz))
        if hours
        else [(datetime.combine(today + timedelta(days=n), time(), tz), None) for n in range(days)]
    )
    key = hashlib.sha1(url.encode()).hexdigest()[:10]
    # A chef restaurant's page has its photo as og:image only (/img/dining/bella-1.webp); og-home.jpg and
    # og-default.jpg are the site's own. Never a party poster (/img/parties/): it is one dated party, and the
    # club's everyday card wearing it read as that party on another day (Art Club / "6+1=12", 29.11.2026).
    own = og_image(page_html)
    images = [i for i in _list(place.get("image")) if isinstance(i, str) and not _PARTY_POSTER.search(i)] or (
        [own] if own and not _SITE_IMAGE.search(own) and not _PARTY_POSTER.search(own) else []
    )
    website = next((u for u in _list(place.get("sameAs")) if isinstance(u, str) and u.startswith("http")), None)
    kosher = [KOSHER] if is_kosher(page_html) else []
    content = PageContent(page_html)
    details = _place_extra(place, page_html, content)
    return [
        ScrapedEvent(
            source=HappyTlvScraper.name,
            source_event_id=f"pl-{key}-{start.date().isoformat()}-{start:%H%M}",
            url=url,
            title=name,
            # The page's own words; the JSON-LD's, when the page has none, is often Google's type ("בית קפה").
            description=content.text or html_to_text(place.get("description")),
            start_at=start,
            end_at=end,
            venue_name=name,
            address=None if street and _RATING.match(street) else street,
            city=clean_str(address.get("addressLocality")),
            latitude=to_float(geo.get("latitude")),
            longitude=to_float(geo.get("longitude")),
            images=images,
            source_genres=[category, *kosher],
            event_types=[category],
            extra={
                PLACE_LISTING: True,
                **({"phone": p} if (p := clean_str(place.get("telephone"))) else {}),
                **({"website": website} if website else {}),
                **({"price_level": level} if (level := price_level(place)) else {}),
                **details,
            },
        )
        for start, end in openings
    ]
