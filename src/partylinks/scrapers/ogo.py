"""OGO (ogo.co.il, formerly makore.app) - a human-moderated guide to cultural events in all of Israel.

Not a box office: each event links to the seller (municipal halls, Smarticket tenants, Kupat Bravo,
Tickchak, theatres...), kept as ``extra["purchase_url"]`` so dedup ties it to that seller's own
listing; most of those sellers are scraped by no other source. Not related to makore.co.il.

robots.txt disallows every URL with a query string and ``/*/filtered`` (the filter pages), so the
catalogue comes from the sitemap: an index of five sitemaps listing every event page (~13k, past
ones included) as ``/ru/event/il/<city>/<yyyy>/<mm>/<dd>/<slug>-<id>``. There is no bulk feed
(RSS: last 50), so it is one request per event: only dates within ``days_ahead`` are fetched (the date is in the path), in the configured locale (``he``: Hebrew name
and description). Each page's schema.org ``Event`` JSON-LD is parsed with the generic parser shared
with Chillz. That JSON-LD is in Russian on every locale for the city, language and tags, so the city
comes from the URL's English slug and tags / language are translated below. An event OGO gives
without a price or picture (~1 in 3, Nov 2026: the page state has ``price_min: null``,
``is_free: null`` too) is completed from its seller's page (``seller_offers``).
The JSON-LD has one offer, the top of the range the page's "עלות" row shows ("45-65 ₪": 65 stored, 4.12.2026,
6 of 39 pages): ``price_range`` reads the row and the cheapest price becomes a second tier, a copy of the offer
(a min_price alone is recomputed from the tiers by enrichment). ``ogo_abroad`` gets it through ``parse_event``.
"""

from __future__ import annotations

import html
import re
from collections.abc import AsyncIterator
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import cache
from urllib.parse import urljoin

import httpx
from pydantic import Field
from selectolax.lexbor import LexborHTMLParser

from partylinks.config import RetentionSettings, get_settings
from partylinks.models import ScrapedEvent
from partylinks.parsing import ParseError, clean_str, html_to_text, jsonld_nodes, schema_types, to_decimal, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.chillz import EVENT_TYPES, parse_page
from partylinks.scrapers.seller_offers import SellerLookup, SellerLookupSettings

_LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")
_NEXT_REDIRECT = re.compile(r'NEXT_REDIRECT;\w+;(/[^;"\\]+);30[178]')
# https://www.ogo.co.il/ru/event/il/tel-aviv/2026/11/16/yonat-barak-...-xnGgs5FWzgbbqgweE227fm
_EVENT_URL = re.compile(
    r"^(https?://[^/]+)/[a-z]{2}(/event/il/([^/]+)/(\d{4})/(\d{2})/(\d{2})/[^/?#]*-([A-Za-z0-9]+))/?$"
)
_NO_CITY = "any-city"
# 'משחק כדורגל "עירוני טבריה - עירוני קרית שמונה"', 'משחק כדורסל "..."', 'משחק "..."': the teams inside.
_GAME = re.compile(r'^משחק(?: כדורגל| כדורסל)? "(\S[^"]* - [^"]*\S)"$')
_ABROAD = "за границей"
# The site's tags (Russian on every locale) as the category words enrichment knows.
_TAGS = {
    "концерт": "concert",
    "вечеринка": "party",
    "стендап": "stand up",
    "спектакль": "theatre",
    "представление": "show",
    "детское": "kids",
    "лекция": "lecture",
    "встреча": "meeting",  # not "meetup": that word means hi-tech meetups here
    "мастер-класс": "workshop",
    "выставка": "exhibition",
    "открытие": "opening",
    "кинопоказ": "screening",
    "экскурсия": "tour",
    "еда": "food",
    "спорт": "sport",
    "конференция": "conference",
    # Untranslated, "праздник" / "фестиваль" matched the Russian-language genre's keywords: 214 of 1,390
    # ogo_us events (Hanukkah, Shabbat dinners) were filed as Russian (Nov 2026).
    "праздник": "holidays",
    "фестиваль": "festival",
    "прогулка": "tour",
    "ярмарка": "fair",
    "шабат": "religious",
    "вебинар": "lecture",
    "стрим": "lecture",
    "групповое занятие": "workshop",
    "языковой клуб": "meetups",
    "благотворительность": "charity",
    "аукцион": "charity",
}
_LANGUAGES = {
    "иврит": "he",
    "русский": "ru",
    "английский": "en",
    "французский": "fr",
    "испанский": "es",
    "арабский": "ar",
    "немецкий": "de",
    "итальянский": "it",
    "идиш": "yi",
}


class OgoSettings(SourceSettings, SellerLookupSettings):
    site_url: str
    sitemap_path: str  # the sitemap index
    locale: str = "he"  # he | ru | en: language of the fetched pages (name, description)
    # Event pages dated from today to this many days ahead are fetched: ~250 a day near term, one
    # request each, and the site answers 429 above ~2.5 requests/s, so 10 days fit a 30-minute run.
    days_ahead: int = Field(10, ge=1)
    max_events: int = Field(5000, ge=1)
    # A recurring event stays in the sitemap under its FIRST date (a weekly yoga class at 2026/08/05) while
    # its page gives the next session: pages dated this many days back are read too, right after today's.
    # Without them 33 of Tel Aviv municipality's 119 upcoming events were never read (Nov 2026).
    recurring_days_back: int = Field(120, ge=0)


class OgoScraper(BaseScraper[OgoSettings]):
    name = "ogo"
    settings_model = OgoSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        today = datetime.now(zone(self.timezone)).date()
        index = await self.get_text(s.site_url + s.sitemap_path)
        sitemaps = [xml for url in _locs(index) if (xml := await self._sitemap(url)) is not None]
        urls = upcoming_event_urls(
            sitemaps, s.locale, today, today + timedelta(days=s.days_ahead), today - timedelta(days=s.recurring_days_back)
        )
        if self.fresh_ids:  # a run after an interrupted one: pages read since then are not read again
            kept = [u for u in urls if (m := _EVENT_URL.match(u)) is None or m.group(7) not in self.fresh_ids]
            self.fresh_skipped = len(urls) - len(kept)
            self.log.debug("resumed: %d pages read since the interrupted run skipped", self.fresh_skipped)
            urls = kept
        if len(urls) > s.max_events:
            self.log.warning("listing truncated at max_events=%d (%d found)", s.max_events, len(urls))
        self.log.debug("listed %d upcoming events", len(urls))
        self._sellers = SellerLookup(self, s)
        retention = RetentionSettings()
        async for event in self.stream_isolated(urls[: s.max_events], self._fetch_event, label=lambda u: u):
            # A page dated in the past that is not recurring is over.
            if is_current(event.start_at, event.end_at, retention, self.timezone):
                yield event
        self.log.debug("seller filled %s", dict(self._sellers.filled))

    async def _sitemap(self, url: str) -> str | None:
        """One sitemap of the index; None when the index lists one the site has dropped (404, Nov 2026)."""
        try:
            return await self.get_text(url)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
            self.log.debug("sitemap gone: %s", url)
            return None

    async def _fetch_event(self, url: str) -> ScrapedEvent | None:
        try:
            page = await self.get_text(url)
        except httpx.HTTPStatusError as exc:
            # A re-listed event's old URL answers 308 with no Location header: Next.js puts the new
            # path in the body instead ("NEXT_REDIRECT;replace;/he/event/...;308").
            moved = _NEXT_REDIRECT.search(exc.response.text) if exc.response.is_redirect else None
            if not moved:
                raise
            url = urljoin(url, moved.group(1))
            page = await self.get_text(url)
        event = parse_event(page, url, self.timezone)
        # The page (~2.8 MB as text) goes before the seller's request, which waits behind thousands of
        # pages: kept, they piled up to 1.7 GB in 28 min and the worker hit the 8 GB limit (Nov 2026).
        del page
        # Many OGO events give no price or picture: the seller's page has them (seller_offers).
        return await self._sellers.fill(event) if event is not None else None


def _locs(xml: str) -> list[str]:
    return [html.unescape(u) for u in _LOC.findall(xml)]


def upcoming_event_urls(
    sitemaps: list[str], locale: str, first: date, last: date, recurring_since: date | None = None
) -> list[str]:
    """Event pages dated ``first``..``last`` in ``locale``, each once, soonest first (a cut keeps the nearest).

    Pages dated ``recurring_since``..``first`` (a recurring event's first date) come right after ``first``'s:
    the next session of a weekly class is near."""
    since = min(recurring_since or first, first)
    found: dict[str, date] = {}
    for url in (u for xml in sitemaps for u in _locs(xml)):
        match = _EVENT_URL.match(url)
        if match and since <= (day := date(*map(int, match.group(4, 5, 6)))) <= last:
            found.setdefault(f"{match.group(1)}/{locale}{match.group(2)}", day)
    return sorted(found, key=lambda u: (max(found[u], first), found[u] < first))


# A venue line that opens with its own town in capitals ("ASHDOD Corsar Bar, ...", "RISHON LEZION, Restobar
# STATUS, ...", "BAT YAM, TIKI MOANA, ..."): Quiz Please files its games in Ashdod, Rishon LeZion, Netanya and
# Bat Yam under OGO's /tel-aviv/ URL, so they were stored (and pinned) in Tel Aviv (12.12.2026).
_TOWN_FIRST = re.compile(r"([A-Z][A-Z']+(?: [A-Z][A-Z']+)*)(?=,| [A-Z][a-z])")


@cache
def _known_towns() -> frozenset[str]:
    """Every alias and English name of `enrichment.cities`, lower case: only a real town moves an event."""
    cities = get_settings().enrichment.cities
    return frozenset(a.lower() for c in cities for a in [c.en, *c.aliases])


def _town_first(street: str | None, url_city: str | None) -> str | None:
    """The town a venue line opens with in capitals, when it is a known town other than the URL's city (a
    club's name in capitals, "BARBY, ...", is no town)."""
    found = _TOWN_FIRST.match(street or "")
    town = found.group(1).lower() if found else None
    return town if town and town != (url_city or "") and town in _known_towns() else None


def game_title(title: str, tags: list[str]) -> str:
    """A game in Israel as the other sites name it: OGO wraps some ('משחק כדורגל "עירוני טבריה - עירוני קרית
    שמונה"', 19.12.2026), so the IFA's and the clubs' "A - B" never matched it. Sport only, two teams in quotes."""
    found = _GAME.match(title)
    return found.group(1) if found and "sport" in tags else title


def parse_event(page_html: str, url: str, default_tz: str, domestic: bool = True) -> ScrapedEvent | None:
    """The page's event; None when cancelled or abroad (the site lists Israeli teams' away games).
    ``domestic``: an Israeli page (ogo_abroad passes False: its games keep OGO's own title)."""
    match = _EVENT_URL.match(url)
    event = parse_page(page_html, url, default_tz)
    if match is None or event is None:
        raise ParseError(f"{url}: no schema.org event on the page")
    node = next(n for n in jsonld_nodes(page_html) if schema_types(n) & EVENT_TYPES and n.get("name"))
    tags = [t for t in (clean_str(k) for k in str(node.get("keywords") or "").split(",")) if t]
    if _ABROAD in tags or str(node.get("eventStatus") or "").endswith("EventCancelled"):
        return None
    offer = next((o for o in [node.get("offers")] if isinstance(o, dict)), {})
    address = (node.get("location") or {}).get("address") or {}
    tz = zone(default_tz)
    # A date-only event has no end; an end at 23:59:59 local is the site's "until the end of the day", and an end
    # exactly a day after the start is its filler for "no end" (a 23:00 party "ending" 23:00 the next night kept
    # the event on our site a day after it was over).
    end = event.end_at
    if (
        len(str(node.get("startDate") or "")) == 10
        or (end and end.astimezone(tz).time() >= time(23, 59))
        or (end and event.start_at and end - event.start_at == timedelta(days=1))
    ):
        end = None
    # validFrom is the event's own start, not a sale start; tiers without a price say nothing.
    tickets = [t.model_copy(update={"sale_start": None}) for t in event.tickets if t.price is not None]
    if len(tickets) == 1 and len(shown := price_range(page_html)) > 1 and tickets[0].price == max(shown):
        # "45-65 ₪": the JSON-LD's one offer is the top of it; the cheapest is a tier too (enrichment
        # recomputes min_price from the tiers).
        tickets.insert(0, tickets[0].model_copy(update={"price": min(shown)}))
    language = clean_str(node.get("inLanguage"))
    age_range = clean_str(node.get("typicalAgeRange"))  # "18+", "4+", or a kids' range "2-8"
    min_age = re.fullmatch(r"(\d+)\+", age_range or "")
    url_city = None if match.group(3) == _NO_CITY else match.group(3).replace("-", " ")
    data = event.model_dump()
    # The JSON-LD flattens the text; the page shows it in paragraphs (the longest block in the reading font).
    texts = LexborHTMLParser(page_html).css(".font-reading")
    data.update(
        source=OgoScraper.name,
        source_event_id=match.group(7),
        # Not on "/any-city/" pages: Hapoel Tel Aviv's "home" games in Sofia (29.12.2026) keep the title.
        title=game_title(event.title, [_TAGS.get(t, t) for t in tags]) if domestic and url_city else event.title,
        description=(html_to_text(max(texts, key=lambda n: len(n.text())).html) if texts else None) or event.description,
        end_at=end,
        # streetAddress already ends with the city, in English ("(Nagler House) Ben-Zvi Yitzchak St 14, Haifa").
        address=clean_str(address.get("streetAddress")),
        city=_town_first(address.get("streetAddress"), url_city) or url_city,
        # Performer links lead to OGO's own listing pages, not to the artist.
        artist_profiles=[],
        # og:image is a generated share card (/opengraph-image), not artwork.
        images=[i for i in event.images if "/opengraph-image" not in i],
        image_url=None,
        source_genres=[_TAGS.get(t, t) for t in tags],
        min_age=int(min_age.group(1)) if min_age else None,
        tickets=tickets,
        min_price=min((t.price for t in tickets if t.price is not None), default=event.min_price),
        max_price=max((t.price for t in tickets if t.price is not None), default=event.max_price),
        is_sold_out=bool(tickets) and all(t.is_sold_out for t in tickets),
        extra={
            **event.extra,
            "purchase_url": clean_str(offer.get("url")),
            "language": _LANGUAGES.get((language or "").lower(), language),
            "tags": [_TAGS.get(t, t) for t in tags],
            "age_range": age_range,
        },
    )
    return ScrapedEvent.model_validate(data)  # re-validated so the artwork merge sees the filtered images


_AMOUNT = re.compile(r"\d[\d,]*(?:\.\d+)?")


def price_range(page_html: str) -> list[Decimal]:
    """The amounts the page's "עלות" row shows ("45-65 ₪": 45 and 65; "$75-199" on ogo_abroad's sites). The
    JSON-LD has one offer, the top of a range (Gennady Khazanov in Tampa, 4.12.2026: $199 stored, "$75-199" on
    the page; "ירדן ודידי" in Tel Aviv: 65 stored, "45-65 ₪"); words ("בחינם") give none."""
    for label in LexborHTMLParser(page_html).css("div"):
        if label.text(deep=False).strip() == "עלות" and (value := label.next) is not None:
            return [d for a in _AMOUNT.findall(value.text()) if (d := to_decimal(a.replace(",", ""))) is not None]
    return []
