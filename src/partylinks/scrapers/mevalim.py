"""Mevalim (mevalim.co.il) - every show the site lists, from its search index.

Since 20.12.2026 the site (a new theme) has no performance tables, no ``mevalimAjax`` nonce and no
load-more call: its pages print cards (``article[data-event]``: name, date without a year, city, box office
link) and the theme's search reads one JSON index, ``/wp-json/mvn/v1/search-index``. The index's ``events``
hold every performance the site shows (3,822 on 20.12.2026): name ``n``, Israel's wall clock ``t``
(``2026-12-20T17:30``), hall ``h``, city ``c``, price ``p`` (0 = none given), category slugs ``k``
(``theater,musicals``; ``cats`` names them) and, for a show Mevalim's own box office sells (1,977), its page
``l``. A show with no ``l`` (1,845) is sold elsewhere (Habima, Eynan Azrieli): not read, as before (the
tables linked only the box office). The index carries the site's post id (``e``), not the box office's
event id that identifies our stored rows, so a box office page already stored (``own_pages``: 1,764 of 1,977)
keeps its id and the index's data, and a new page is read once (its RSC state: id, status, hall, tickets).
Artwork: each event's own page (tickets.mevalim.co.il, Next.js) is fetched for its main image (the
``/_next/image?url=`` source) and ``og:image`` when none is stored yet (``refetch_artwork`` forces every
page); a page that fails only leaves that event without artwork. Fetching every listed event each hour got
the source to answer 429 Too Many Requests.
Box office pages no listing names: the box office (tickets.mevalim.co.il) has no listing, sitemap or page by id, so
the pages other sources link to (``linked_urls``) are read too: the page's RSC state holds the event (id, status, start
as Israel's wall clock written in UTC, hall, tickets). Only a page on sale to the public (``status`` active,
``canCheckout.public``) is an event: of 89 linked pages no table listed (13.12.2026), 5 were on sale; 55 on hold,
22 cancelled, 5 closed, 1 postponed.
Artists: mevalim.co.il keeps an artist page per performer (``/shows/<name>/`` singers,
``/stand-up/<name>/`` comedians), child pages of one parent each. They are listed through the
WordPress REST API (100 per request) and their photos resolved in one batched media request
per page; the site's placeholder images are dropped.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser

from partylinks.artists import ArtistProfile
from partylinks.models import ScrapedEvent, TicketTier, TierStatus
from partylinks.parsing import ParseError, clean_str, to_decimal
from partylinks.scrapers.base import BaseScraper, SourceSettings

_BOX_OFFICE_PAGE = re.compile(r"^https://tickets\.mevalim\.co\.il/(?:[a-z]{2}/)?event/([\w-]+)/?$")
_FLIGHT = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
_FLIGHT_ROW = re.compile(r"^([0-9a-f]+):([\[{].*)$", re.MULTILINE)


class MevalimArtistCatalog(BaseModel):
    parent: int  # WordPress id of the parent page (/shows/, /stand-up/...)
    kind: str  # stored as the artist type: singer / comedian


class MevalimSettings(SourceSettings):
    site_url: str
    search_index_path: str = "/wp-json/mvn/v1/search-index"
    # The index's category slug -> the label stored (the old tables' own labels, which the genre keywords read);
    # a slug not here takes the index's ``cats`` name.
    category_labels: dict[str, str] = Field(default_factory=dict)
    max_pages: int = Field(100, ge=1)
    # Fetch each event page for its artwork (one extra request per event)...
    fetch_artwork: bool = True
    # ...on every run, instead of only for events with no stored artwork yet.
    refetch_artwork: bool = False
    artist_catalogs: list[MevalimArtistCatalog] = Field(default_factory=list)
    pages_api_path: str = "/wp-json/wp/v2/pages"
    media_api_path: str = "/wp-json/wp/v2/media"
    # Media ids of the site's logo / star used when an artist page has no photo.
    placeholder_media: list[int] = Field(default_factory=list)


class MevalimScraper(BaseScraper[MevalimSettings]):
    name = "mevalim"
    settings_model = MevalimSettings
    reads_linked_urls = True
    reads_own_pages = True
    link_hosts = ("tickets.mevalim.co.il",)

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        index = await self.get_json(s.site_url + s.search_index_path, expect=dict)
        names = {c["s"]: str(c.get("t") or "") for c in index.get("cats") or [] if isinstance(c, dict) and c.get("s")}
        labels = names | s.category_labels
        stored = {url.split("?")[0].rstrip("/"): sid for sid, url in self.own_pages.items()}
        events: dict[str, ScrapedEvent] = {}
        new_pages: list[str] = []
        rows = [r for r in index.get("events") or [] if isinstance(r, dict)]
        for row in rows:
            url = box_office_url(row)
            if url is None:  # sold elsewhere: no page on Mevalim's box office
                continue
            if (event_id := stored.get(url)) is None:
                new_pages.append(url)
                continue
            try:
                event = parse_index_event(row, event_id, labels, self.timezone)
            except Exception as exc:  # noqa: BLE001 - one bad row never drops the listing
                self.record_failure(url, exc)
                continue
            if not is_past(event):
                events[event_id] = event
        self.log.debug("index: %d events, %d stored pages, %d new pages", len(rows), len(events), len(new_pages))
        # New box office pages, and the pages other sources link to that the index does not list (an event the
        # site does not show yet or any more): the page says whether it is on sale.
        listed = {str(e.url) for e in events.values()}
        linked = (u.split("?")[0].rstrip("/") for u in self.linked_urls)
        pages = [u for u in dict.fromkeys([*new_pages, *linked]) if _BOX_OFFICE_PAGE.match(u) and u not in listed]
        async for event in self.stream_isolated(pages, self._box_office_page, label=str):
            if event is not None and event.source_event_id not in events and not is_past(event):
                events[event.source_event_id] = event
        for catalog in self.settings.artist_catalogs:
            self.artist_profiles += await self.optional(f"artists {catalog.kind}", self._list_artists(catalog)) or []
        if self.settings.artist_catalogs:
            self.log.debug("listed %d artists", len(self.artist_profiles))
        if not self.settings.fetch_artwork:
            for event in events.values():
                yield event
            return
        # The artwork pages (and saves) go soonest first, so a cut run holds the nearest week (Nov 2026).
        ordered = soonest_first(list(events.values()))
        async for event in self.stream_isolated(ordered, self._with_artwork, label=lambda e: e.source_event_id):
            yield event

    async def _box_office_page(self, url: str) -> ScrapedEvent | None:
        return parse_box_office_page(await self.get_text(url), url, self.timezone)

    async def _with_artwork(self, event: ScrapedEvent) -> ScrapedEvent:
        known = self.known_images.get(event.source_event_id)
        if known and not self.settings.refetch_artwork:  # artwork rarely changes: no request
            event.image_url, event.images = known[0], known
            return event
        # A box office page read this run already gave its picture.
        if event.images or not self.wanted(event):
            return event
        page = await self.optional(f"{event.source_event_id} artwork", self.get_text(str(event.url)))
        images = parse_artwork(page) if page else []
        if images:
            event.image_url, event.images = images[0], images
        return event

    async def _list_artists(self, catalog: MevalimArtistCatalog) -> list[ArtistProfile]:
        s = self.settings
        per_page = 100  # the REST API maximum

        async def page(index: int) -> tuple[list[dict[str, Any]], str | None]:
            params = {"parent": catalog.parent, "per_page": per_page, "page": index + 1,
                      "_fields": "id,title,link,featured_media"}  # fmt: skip
            response = await self.request("GET", s.site_url + s.pages_api_path, params=params)
            pages = response.json()
            if not isinstance(pages, list):
                raise ParseError(f"{response.request.url}: expected a list of pages")
            # The total is required: asking past the last page is an error, not an empty page.
            return [p for p in pages if isinstance(p, dict)], response.headers.get("X-WP-Total")

        pages = await self.paginate(page, per_page, s.max_pages)
        media_ids = sorted({m for p in pages if (m := p.get("featured_media")) and m not in s.placeholder_media})
        photos: dict[int, str] = {}
        for start in range(0, len(media_ids), per_page):
            chunk = ",".join(map(str, media_ids[start : start + per_page]))
            params = {"include": chunk, "per_page": per_page, "_fields": "id,source_url"}
            media = await self.optional(
                "artist photos", self.get_json(s.site_url + s.media_api_path, params=params, expect=list)
            )
            photos |= {m["id"]: m["source_url"] for m in media or [] if isinstance(m, dict) and m.get("source_url")}
        return [a for p in pages if (a := parse_artist_page(p, catalog.kind, photos))]


def is_past(event: ScrapedEvent) -> bool:
    """A row of an "upcoming" table dated before yesterday is a typo (a Nahariya show on 19.02.00)."""
    return event.start_at is not None and event.start_at < datetime.now(UTC) - timedelta(days=1)


def soonest_first(events: list[ScrapedEvent]) -> list[ScrapedEvent]:
    """Events by start time, undated last: stream_isolated fetches in input order."""
    last = datetime.max.replace(tzinfo=UTC)
    return sorted(events, key=lambda e: e.start_at or last)


def parse_artist_page(page: dict[str, Any], kind: str, photos: dict[int, str]) -> ArtistProfile | None:
    name = clean_str(html.unescape(str((page.get("title") or {}).get("rendered") or "")))
    if not name or name.startswith(("הופעות", "סטנדאפ")):  # city hubs: "הופעות חיות בחיפה"
        return None
    return ArtistProfile(
        name=name,
        source=MevalimScraper.name,
        kind=kind,
        image_url=photos.get(page.get("featured_media") or 0),
        profile_url=clean_str(page.get("link")),
    )


def parse_artwork(page_html: str) -> list[str]:
    """Event artwork from its page: the main image first, then the social (og:image) one."""
    tree = LexborHTMLParser(page_html)
    found: list[str] = []
    for img in tree.css("img[src]"):
        src = img.attributes.get("src") or ""
        if "/_next/image" in src:  # Next.js optimizer: the original is the `url` query parameter
            original = parse_qs(urlsplit(html.unescape(src)).query).get("url", [""])[0]
            if original.startswith("http"):
                found.append(original)
                break
    og = tree.css_first('meta[property="og:image"]')
    if og and (content := og.attributes.get("content") or "").startswith("http"):
        found.append(content)
    return list(dict.fromkeys(found))


def box_office_url(row: dict[str, Any]) -> str | None:
    """An index row's page on Mevalim's box office, without the tracking query; None when sold elsewhere."""
    link = str(row.get("l") or "").split("?")[0].rstrip("/")
    return link if _BOX_OFFICE_PAGE.match(link) else None


def parse_index_event(row: dict[str, Any], event_id: str, labels: dict[str, str], timezone: str) -> ScrapedEvent:
    """A search-index row whose box office page is stored under ``event_id``."""
    url = box_office_url(row)
    if url is None:
        raise ParseError("no box office page")
    # Israel's wall clock: "2026-12-20T17:30".
    start = datetime.fromisoformat(str(row["t"])).replace(tzinfo=ZoneInfo(timezone))
    slugs = [k for k in (clean_str(x) for x in str(row.get("k") or "").split(",")) if k]
    # A 0 is no price given, never free (the 29.11.2026 rule): the index has no free flag.
    price = to_decimal(row.get("p"))
    price = price if price is not None and price > 0 else None
    return ScrapedEvent(
        source=MevalimScraper.name,
        source_event_id=event_id,
        url=url,
        title=clean_str(row.get("n")) or "",
        start_at=start,
        venue_name=clean_str(row.get("h")),
        city=clean_str(row.get("c")),
        event_types=list(dict.fromkeys(labels.get(k) or k for k in slugs)),
        min_price=price,
        max_price=price,
        tickets=[TicketTier(name="כרטיס", price=price, is_free=False, status=TierStatus.ON_SALE)] if price else [],
        extra={"ticket_site": "tickets.mevalim.co.il"},
    )


_NO_DATA = re.compile(r"<title>\s*No data found", re.IGNORECASE)


def parse_box_office_page(page_html: str, url: str, timezone: str) -> ScrapedEvent | None:
    """The event of a box office page (its RSC state); None unless on sale to the public."""
    payload = "".join(json.loads(row) for row in _FLIGHT.findall(page_html))
    rows: dict[str, Any] = {}
    for key, value in _FLIGHT_ROW.findall(payload):
        try:
            rows[key] = json.loads(value)
        except ValueError:
            continue

    def ref(value: Any) -> Any:  # "$23" -> row 23
        return rows.get(value[1:]) if isinstance(value, str) and value.startswith("$") else value

    found = [v for v in rows.values() if isinstance(v, dict) and "startTime" in v and "uuid" in v and "status" in v]
    if not found:
        if _NO_DATA.search(page_html):
            return None  # "No data found": the show was taken off the box office
        raise ParseError(f"{url}: no event in the page state")
    event = found[0]
    checkout = ref(event.get("canCheckout"))
    if event.get("status") != "active" or not (isinstance(checkout, dict) and checkout.get("public")):
        return None  # on hold, cancelled, closed, postponed: not on sale
    # The wall clock in Israel written as UTC: 1797456600 is 21:30 on the page's "16.12.2026 21:30".
    wall = datetime.fromtimestamp(int(event["startTime"]), UTC).replace(tzinfo=None)
    location = ref(event.get("location"))
    place = clean_str(location.get("name")) if isinstance(location, dict) else None
    venue, _, city = (place or "").rpartition(", ")
    categories = [clean_str(c.get("name")) for c in map(ref, ref(event.get("category")) or []) if isinstance(c, dict)]
    tickets = [
        t for t in map(ref, ref(event.get("tickets")) or []) if isinstance(t, dict) and not t.get("forPrivateAreaOnly")
    ]
    tiers = [
        TicketTier(
            name=clean_str(t.get("title")) or "כרטיס", price=price, is_free=bool(t.get("isFree")) and price == 0,
            status=TierStatus.SOLD_OUT if t.get("showSoldOut") else TierStatus.ON_SALE,
        )
        for t in tickets
        if (price := to_decimal(t.get("salePrice") or t.get("price"))) is not None
    ]  # fmt: skip
    prices = [t.price for t in tiers if t.price is not None]
    image = clean_str(event.get("mainImage"))
    return ScrapedEvent(
        source=MevalimScraper.name,
        source_event_id=str(event["id"]),
        url=url,
        title=clean_str(event.get("title")) or "",
        start_at=wall.replace(tzinfo=ZoneInfo(timezone)),
        venue_name=(venue or place) or None,
        city=city or None,
        address=clean_str(location.get("address")) if isinstance(location, dict) else None,
        event_types=[c for c in categories if c],
        min_price=min(prices, default=None),
        max_price=max(prices, default=None),
        tickets=tiers,
        images=[image] if image else [],
        extra={"ticket_site": "tickets.mevalim.co.il"},
    )
