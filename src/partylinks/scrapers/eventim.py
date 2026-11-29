"""Eventim Israel (eventim.co.il) - concerts, theatre, shows and sport.

robots.txt disallows ``/api/`` and ``/search/``, so only public files are read.
Listing: the events sitemap (``events1_he.xml.gz``, gzip) lists every event page
as ``/event/<slug>-<id>/``. Details, all from the event page:

* ``window.dataLayer.push({... "event":"pageMeta" ...})`` - on every page: name, start/end,
  venue, city, genre / sub-genre, availability (``event_tickets_available`` "1|0").
* ticket rows (``[data-qa=tickettype]``): name (``data-tt-name``) and price. A seat-map page has
  none; its tiers come from the JSON-LD ``AggregateOffer`` -> ``itemOffered.offers`` (one ``Offer``
  per price category: ``category``, ``price``, ``availability``).
* ``og:image``: the artwork.
* schema.org event JSON-LD - on some pages only: street address, performer and
  ``eventStatus`` (``EventCancelled`` events are dropped). A page without pageMeta is read
  from its JSON-LD Event alone (the Chillz parser).

A page with neither is logged once with what came back (status, size, title, challenge
markers); ``max_empty_streak`` such pages in a row stop the run as blocked, and a page with a
challenge marker (``challenge_markers``, as Chillz's checkpoint markers) moves to the next proxy.
Once Akamai refuses the pages (Nov 2026: on the first from our VPN, after ~20 from any IP), the rest
come from the site's public search API (``api_url``, eventim_api), which lists every event.

The homepage refuses non-browser clients and a browser user agent from a non-browser
client gets its connection dropped; the sitemap and event pages answer an honest agent.
"""

from __future__ import annotations

import gzip
import json
import re
import urllib.parse
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
from pydantic import Field
from selectolax.lexbor import LexborHTMLParser

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier, TierStatus
from partylinks.parsing import (
    ParseError,
    clean_str,
    html_to_text,
    jsonld_nodes,
    og_image,
    parse_iso,
    schema_types,
    to_decimal,
)
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceBlockedError, SourceSettings
from partylinks.scrapers.chillz import EVENT_TYPES, parse_page
from partylinks.scrapers.eventim_api import list_products, plain_name, product_event
from partylinks.scrapers.eventim_listing import (
    TYPE_GENRES,
    Listed,
    details_or_listing,
    last_page,
    listing_event,
    parse_listing,
)

_EVENT_ID = re.compile(r"-(\d+)/?$")
_LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")
_PUSH = re.compile(r"dataLayer\.push\(\s*(?=\{)")
_PRICE = re.compile(r"\d[\d,]*(?:\.\d+)?")


class EventimSettings(SourceSettings):
    site_url: str
    sitemap_path: str
    # A cap on the event pages read: none by default (the owner's rule: every event; the sitemap held 531, Nov 2026).
    max_events: int | None = Field(None, ge=1)
    # Event pages whose (decoded) URL holds one of these words: all when empty. Zappa uses it to
    # read only its own clubs, and Eventim skips the same words so no event is read twice.
    url_words: list[str] = Field(default_factory=list)
    skip_url_words: list[str] = Field(default_factory=list)
    # Body markers of a bot-check / interstitial page (case-insensitive), as Chillz's checkpoint_markers.
    challenge_markers: list[str] = Field(default_factory=list)
    # Logged on a page without event data, never acted on (they show on real pages too: Akamai's sensor).
    diagnostic_markers: list[str] = Field(default_factory=list)
    # This many event pages in a row without event data: the site is serving us something else, stop as blocked.
    max_empty_streak: int = Field(20, ge=1)
    # City pages (/city/<slug>-<id>/, Akamai never challenges them): the events Akamai refused the pages of
    # come from their ItemList item instead (eventim_listing). Empty: no fallback.
    city_paths: list[str] = Field(default_factory=list)
    max_city_pages: int | None = Field(None, ge=1)  # none: to the last page
    type_genres: dict[str, str] = Field(default_factory=lambda: dict(TYPE_GENRES))
    # The site's public search API (eventim_api): every event Akamai refused the page of comes from its
    # product (artwork, price, venue with coordinates, artists). Empty: no API.
    api_url: str = ""
    api_web_id: str = ""
    api_language: str = "iw"
    api_page_size: int = Field(100, ge=1, le=100)


class EventimScraper(BaseScraper[EventimSettings]):
    name = "eventim"
    settings_model = EventimSettings

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.empty_pages = 0  # event pages without event data this run
        self._empty_streak = 0

    def is_blocked(self, response: httpx.Response) -> bool:
        """Akamai answers 403 (or 429) once it rate-limits us; an HTML page with a challenge marker
        and no event data is its bot check. Either moves to the next proxy, then stops the run."""
        if response.status_code in (403, 429):
            return True
        if "html" not in response.headers.get("content-type", ""):
            return False  # the gzip sitemap
        body = response.text
        return bool(challenge_markers(body, self.settings.challenge_markers)) and not has_event_data(body)

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        urls = await self._list_urls()
        self.log.debug("listed %d events", len(urls))
        listed: Listed = {}
        s = self.settings
        if s.api_url:
            api = list_products(self, s.api_url, s.api_web_id, s.api_language, s.api_page_size)
            products = await self.optional("api", api)
            listed.update(products or {})
        for path in s.city_paths:
            listed.update(await self.optional(f"city {path}", self._list_city(path)) or {})
        urls = self._add_listed(urls, listed)

        def build(event_id: str, url: str, item: dict[str, Any]) -> ScrapedEvent | None:
            if "productId" in item:
                return product_event(event_id, url, item, self.timezone, self.name)
            return listing_event(event_id, url, item, self.timezone, self.name, s.type_genres)

        # The sitemap has no dates; the API / city listing does: event pages soonest first, so a run cut
        # half-way (or by Akamai) already holds the nearest week (Nov 2026).
        urls = soonest_urls(urls, listed, self.timezone)
        lost_only = bool(s.api_url)  # the API lists every event: a refused page loses nothing
        events = details_or_listing(self, urls, self._fetch_event, listed, s.type_genres, build, lost_only=lost_only)
        async for event in events:
            if is_current(
                event.start_at, event.end_at, RetentionSettings(), self.timezone, time_known=event.time_known
            ):
                yield event

    def _add_listed(self, urls: list[str], listed: Listed) -> list[str]:
        """The sitemap's event pages, plus listed events it lacks that this source should read (none here)."""
        return urls

    async def _list_city(self, path: str) -> Listed:
        s = self.settings
        url = urllib.parse.urljoin(s.site_url, path)
        page_html = await self.get_text(url)
        found, last = parse_listing(page_html, s.site_url), last_page(page_html)
        for page in range(2, min(last, s.max_city_pages or last) + 1):
            more = await self.optional(f"city {path} page {page}", self.get_text(url, params={"page": page}))
            found.update(parse_listing(more or "", s.site_url))
        return found

    async def _list_urls(self) -> list[str]:
        s = self.settings
        urls = pick_urls(await self._sitemap(s.site_url + s.sitemap_path), s.url_words, s.skip_url_words)
        return _capped(self, urls)

    async def _sitemap(self, url: str) -> list[str]:
        body = (await self.request("GET", url)).content
        return sitemap_event_urls(gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body)

    async def _fetch_event(self, url: str) -> ScrapedEvent | None:
        response = await self.request("GET", url)
        body = response.text
        if has_event_data(body):
            self._empty_streak = 0
            return parse_event(body, url, self.timezone, self.name)
        self.empty_pages += 1
        self._empty_streak += 1
        self.log.warning(
            "no event data (%d this run): %s",
            self.empty_pages,
            describe_page(response, [*self.settings.challenge_markers, *self.settings.diagnostic_markers]),
        )
        if self._empty_streak >= self.settings.max_empty_streak:
            raise SourceBlockedError(f"{self.name}: {self._empty_streak} event pages in a row without event data")
        raise ParseError(f"{url}: no pageMeta or Event JSON-LD on the page")


class ZappaSettings(EventimSettings):
    # zappa-club.co.il's own events sitemap: every show the Zappa site sells, at its clubs and elsewhere
    # (~600, Nov 2026; the Eventim sitemap's pages named for Zappa are ~170 of them). Empty: those alone.
    club_sitemap_url: str = "https://www.zappa-club.co.il/staticsite/sitemap/ZPE/events1_he.xml.gz"


class ZappaScraper(EventimScraper):
    """Zappa clubs (Herzliya, Tel Aviv Midtown, Jerusalem, Haifa), Amphi Shuni and the shows zappa-club.co.il sells.

    Zappa belongs to Eventim: zappa-club.co.il is served by Eventim's Akamai and its shows are
    Eventim event pages (same ids, same templates), so this reads the Zappa site's own events sitemap
    (``club_sitemap_url``, every show it sells) and the Eventim sitemap's pages named for Zappa
    (``url_words``), with the Eventim parser, and stores them as their own source.
    """

    name = "zappa"
    settings_model = ZappaSettings  # type: ignore[assignment]

    async def _list_urls(self) -> list[str]:
        s = self.settings
        assert isinstance(s, ZappaSettings)
        urls = await super()._list_urls()
        if not s.club_sitemap_url:
            return urls
        club = await self._sitemap(s.club_sitemap_url)
        by_id = {_event_id(url): url for url in urls} | {_event_id(url): url for url in club}  # the club's page wins
        return _capped(self, list(by_id.values()))

    def _add_listed(self, urls: list[str], listed: Listed) -> list[str]:
        """The API's shows at a Zappa venue that neither sitemap lists (23.11.2026: 1 of 532, a Zappa Haifa night)."""
        s = self.settings
        have = {_event_id(url) for url in urls}
        extra = [page for event_id, (page, item) in listed.items() if event_id not in have and _at_zappa(page, item, s)]
        if extra:
            self.log.debug("%d Zappa shows from the API that the sitemaps lack", len(extra))
        return urls + extra


def _capped(scraper: EventimScraper, urls: list[str]) -> list[str]:
    cap = scraper.settings.max_events
    if cap is None or len(urls) <= cap:
        return urls
    scraper.log.warning("listing truncated at max_events=%d (%d found)", cap, len(urls))
    return urls[:cap]


def _at_zappa(page: str, item: dict[str, Any], s: EventimSettings) -> bool:
    """A listed show at a Zappa venue: its page or venue name holds a ``url_words`` word (dashes as spaces too)."""
    live = (item.get("typeAttributes") or {}).get("liveEntertainment") or {}
    venue = str((live.get("location") or {}).get("name") or "")
    words = [*s.url_words, *(w.replace("-", " ") for w in s.url_words)]
    return bool(pick_urls([page], words, s.skip_url_words) or pick_urls([venue], words, s.skip_url_words))


def _event_id(url: str) -> str:
    return m.group(1) if (m := _EVENT_ID.search(urllib.parse.urlsplit(url).path)) else url


def soonest_urls(urls: list[str], listed: Listed, timezone: str) -> list[str]:
    """Event pages by the start their API product or city-page item gives; unlisted ones last, in sitemap order."""
    last = datetime.max.replace(tzinfo=UTC)

    def start(url: str) -> datetime:
        _, item = listed.get(_event_id(url), ("", {}))
        live = (item.get("typeAttributes") or {}).get("liveEntertainment") or {}
        return parse_iso(live.get("startDate") or item.get("startDate"), timezone) or last

    return sorted(urls, key=start)


def pick_urls(urls: list[str], words: list[str], skip: list[str]) -> list[str]:
    def has(url: str, needles: list[str]) -> bool:
        decoded = urllib.parse.unquote(url).casefold()
        return any(n.casefold() in decoded for n in needles)

    return [u for u in urls if (not words or has(u, words)) and not has(u, skip)]


def sitemap_event_urls(xml: bytes) -> list[str]:
    return list(dict.fromkeys(u for u in _LOC.findall(xml.decode("utf-8")) if "/event/" in u and _EVENT_ID.search(u)))


def challenge_markers(page_html: str, markers: list[str]) -> list[str]:
    head = page_html[:200_000].casefold()
    return [m for m in markers if m.casefold() in head]


def has_event_data(page_html: str) -> bool:
    return page_meta(page_html) is not None or bool(_event_ld(page_html, ""))


def describe_page(response: httpx.Response, markers: list[str]) -> str:
    """One line on a page that came back without event data: what did the site send instead?"""
    body = response.text
    title = LexborHTMLParser(body).css_first("title")
    refresh = 'http-equiv="refresh"' in body.casefold()
    return (
        f"{response.status_code} {response.url} len={len(body)} title={(clean_str(title.text()) if title else None)!r} "
        f"ld+json={'application/ld+json' in body} meta_refresh={refresh} "
        f"markers={challenge_markers(body, markers)}"
    )


def _event_ld(page_html: str, event_id: str) -> dict[str, Any]:
    """The page's schema.org Event: the one whose url holds the event id, else the first."""
    events = [n for n in jsonld_nodes(page_html) if schema_types(n) & EVENT_TYPES]
    return next((n for n in events if event_id and event_id in str(n.get("url") or "")), events[0] if events else {})


def parse_event(page_html: str, url: str, timezone: str, source: str = "eventim") -> ScrapedEvent | None:
    """One event page; None when the event is cancelled. pageMeta first, else the JSON-LD Event."""
    url_id = m.group(1) if (m := _EVENT_ID.search(url)) else url
    meta = page_meta(page_html)
    ld = _event_ld(page_html, url_id)
    if str(ld.get("eventStatus") or "").endswith("EventCancelled"):
        return None
    if meta is None:
        event = parse_page(page_html, url, timezone) if ld else None
        if event is None or event.start_at is None:
            raise ParseError(f"{url}: no pageMeta or dated Event JSON-LD on the page")
        tickets = parse_tickets(page_html) or event.tickets  # the page's rows when it has them
        prices = [t.price for t in tickets if t.price is not None]
        return event.model_copy(update={
            "source": source, "source_event_id": url_id, "tickets": tickets,
            "min_price": min(prices, default=event.min_price), "max_price": max(prices, default=event.max_price),
        })  # fmt: skip
    start = parse_iso(meta.get("event_date"), timezone)
    if start is None:
        raise ParseError(f"{url}: no event date")
    tickets = parse_tickets(page_html) or ld_tickets(ld)
    available = str(meta.get("event_tickets_available") or "").startswith("1")
    if not available:
        tickets = [t.model_copy(update={"status": TierStatus.SOLD_OUT}) for t in tickets]
    prices = [t.price for t in tickets if t.price is not None]
    location = ld.get("location") if isinstance(ld.get("location"), dict) else {}
    address = location.get("address") if isinstance(location.get("address"), dict) else {}
    performers = ld.get("performer") or []
    offer = next((o for o in _list(ld.get("offers")) if isinstance(o, dict)), {})
    item = offer.get("itemOffered") if isinstance(offer.get("itemOffered"), dict) else {}
    image = og_image(page_html) or clean_str(meta.get("event_series_image"))
    event_id = clean_str(meta.get("event_id")) or url_id
    return ScrapedEvent(
        source=source,
        source_event_id=event_id,
        url=url,
        title=plain_name(meta.get("event_name")) or plain_name(ld.get("name")) or "",
        description=html_to_text(item.get("description") or ld.get("description")),
        start_at=start,
        end_at=parse_iso(meta.get("event_date_end"), timezone),
        venue_name=clean_str(meta.get("event_venue_name")) or clean_str(location.get("name")),
        address=clean_str(address.get("streetAddress")),
        city=clean_str(meta.get("event_city_name")) or clean_str(address.get("addressLocality")),
        source_genres=list(
            dict.fromkeys(_strings(meta.get("event_series_genre")) + _strings(meta.get("event_series_sub_genre")))
        ),
        artists=[n for p in _list(performers) if isinstance(p, dict) and (n := clean_str(p.get("name")))],
        images=[image] if image else [],
        min_price=min(prices, default=None),
        max_price=max(prices, default=None),
        is_sold_out=not available,
        tickets=tickets,
        extra={
            "series_id": clean_str(meta.get("event_serie_ID")),
            "venue_id": clean_str(meta.get("event_venue_id")),
            "booking_type": clean_str(meta.get("event_booking_type_default")),
        },
    )


def page_meta(page_html: str) -> dict[str, Any] | None:
    """The ``dataLayer.push`` object with ``"event": "pageMeta"`` (it may hold raw line breaks)."""
    decoder = json.JSONDecoder(strict=False)
    for match in _PUSH.finditer(page_html):
        try:
            obj, _ = decoder.raw_decode(page_html, match.end())
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("event") == "pageMeta":
            return obj
    return None


def parse_tickets(page_html: str) -> list[TicketTier]:
    """One tier per ticket row (name and price), identical rows merged."""
    seen: dict[tuple[str, Decimal | None], TicketTier] = {}
    for row in LexborHTMLParser(page_html).css('[data-qa="tickettype"]'):
        name = clean_str(row.attributes.get("data-tt-name")) or "כרטיס"
        price_node = row.css_first('[data-qa="tickettypeItem-price"]')
        found = _PRICE.search(price_node.text() if price_node else "")
        price = to_decimal(found.group().replace(",", "")) if found else None
        seen.setdefault(
            (name, price), TicketTier(name=name, price=price, is_free=price == 0, status=TierStatus.ON_SALE)
        )
    return list(seen.values())


def ld_tickets(ld: dict[str, Any]) -> list[TicketTier]:
    """One tier per price category of the Event's offers (an AggregateOffer nests them in
    ``itemOffered.offers``), identical ones merged."""
    seen: dict[tuple[str, Decimal | None], TicketTier] = {}
    pending = [o for o in _list(ld.get("offers")) if isinstance(o, dict)]
    while pending:
        offer = pending.pop(0)
        item = offer.get("itemOffered") if isinstance(offer.get("itemOffered"), dict) else {}
        nested = [o for o in _list(offer.get("offers")) + _list(item.get("offers")) if isinstance(o, dict)]
        pending.extend(nested)
        price = to_decimal(offer.get("price"))
        if nested or price is None:
            continue
        name = clean_str(offer.get("category")) or clean_str(offer.get("name")) or "כרטיס"
        sold_out = str(offer.get("availability") or "").endswith("SoldOut")
        seen.setdefault((name, price), TicketTier(
            name=name, price=price, is_free=price == 0, status=TierStatus.SOLD_OUT if sold_out else TierStatus.ON_SALE,
        ))  # fmt: skip
    return list(seen.values())


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value] if value else []


def _strings(value: Any) -> list[str]:
    return [s for v in _list(value) if (s := clean_str(v))]
