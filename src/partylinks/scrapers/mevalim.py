"""Mevalim (mevalim.co.il) - show listings for every region, city, category and holiday page.

Each page (e.g. ``/central/``, ``/rehovot/``, ``/stand-up/``) holds tables of upcoming performances
fed by ``admin-ajax.php`` (``action=mevalim_load_more_events``, 20 rows per page, 1-based ``page``),
plus thumbnail carousels served by the same call. The request needs the ``mevalimAjax.nonce``
printed on the page. The region tables are curated: a city's own table holds shows its region's
table misses (Rehovot, Ness Ziona, Gedera: Nov 2026), and a carousel can hold a show no table
lists. So every single-segment page linked from the index pages (home menu, /cities/, /holidays/)
is read with every table on it; each table once.
Each row carries everything we keep: performance id, title, date+time, hall, city,
category, producer, deal + original price (base64 JSON in ``data-item``) and the
purchase link (``#updates`` when sold out). A carousel item has no hall: a table row wins.
Artwork: each event's own page (tickets.mevalim.co.il, Next.js) is fetched in parallel
for its main image (the ``/_next/image?url=`` source) and ``og:image``; a page that
fails only leaves that event without artwork. Sold-out rows have no page to fetch.
Only events that will be kept (``wanted``: e.g. in the target city) and have no stored
artwork are fetched (``refetch_artwork`` forces every page). Fetching every listed event
each hour got the source to answer 429 Too Many Requests.
Box office pages no listing names: the box office (tickets.mevalim.co.il) has no listing, sitemap or page by id, so
the pages other sources link to (``linked_urls``) are read: the page's RSC state holds the event (id, status, start
as Israel's wall clock written in UTC, hall, tickets). Only a page on sale to the public (``status`` active,
``canCheckout.public``) is an event: of 89 linked pages no table listed (13.12.2026), 5 were on sale; 55 on hold,
22 cancelled, 5 closed, 1 postponed.
Artists: mevalim.co.il keeps an artist page per performer (``/shows/<name>/`` singers,
``/stand-up/<name>/`` comedians), child pages of one parent each. They are listed through the
WordPress REST API (100 per request) and their photos resolved in one batched media request
per page; the site's placeholder images are dropped.
"""

from __future__ import annotations

import base64
import html
import json
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.artists import ArtistProfile
from partylinks.models import ScrapedEvent, TicketTier, TierStatus
from partylinks.parsing import ParseError, clean_str, to_decimal
from partylinks.scrapers.base import BaseScraper, SourceSettings, gather_or_cancel

_NONCE = re.compile(r'var mevalimAjax\s*=\s*\{[^}]*"nonce"\s*:\s*"([^"]+)"')
_PRICE = re.compile(r"\d+(?:\.\d+)?")
# Load-more buttons (data-table-id) and the rows / carousel items of every table (data-mvlm-table-id).
_TABLE_ID = re.compile(r'data-(?:mvlm-)?table-id="(\d+)"')
_ROWS = "tr[data-mvlm-event-id], a[data-mvlm-event-id]"
_BOX_OFFICE_PAGE = re.compile(r"^https://tickets\.mevalim\.co\.il/(?:[a-z]{2}/)?event/([\w-]+)/?$")
_FLIGHT = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
_FLIGHT_ROW = re.compile(r"^([0-9a-f]+):([\[{].*)$", re.MULTILINE)


class MevalimRegion(BaseModel):
    path: str
    # data-table-id on the page's load-more button; None reads every table on the page.
    table_id: int | None = None


class MevalimArtistCatalog(BaseModel):
    parent: int  # WordPress id of the parent page (/shows/, /stand-up/...)
    kind: str  # stored as the artist type: singer / comedian


class MevalimSettings(SourceSettings):
    site_url: str
    regions: list[MevalimRegion]
    ajax_path: str
    ajax_action: str
    # Pages whose single-segment links (/<slug>/: cities, categories, holidays) are read too.
    index_pages: list[str] = Field(default_factory=list)
    skip_paths: list[str] = Field(default_factory=list)  # linked pages with no events (terms, contact)
    page_size: int = Field(20, ge=1)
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
    link_hosts = ("tickets.mevalim.co.il",)

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        events: dict[str, ScrapedEvent] = {}
        for event in await self._list_events():  # pages overlap (a Tel Aviv show is also "central")
            known = events.get(event.source_event_id)
            if known is None or (not known.venue_name and event.venue_name):  # a table row over a carousel item
                events[event.source_event_id] = event
        self.log.debug("listed %d events", len(events))
        # Box office pages other sources link to that no table lists (an event the site does not show yet or any
        # more): the page says whether it is on sale.
        listed = {str(e.url).rstrip("/") for e in events.values()}
        linked = (u.split("?")[0].rstrip("/") for u in self.linked_urls)
        pages = [u for u in dict.fromkeys(linked) if _BOX_OFFICE_PAGE.match(u) and u not in listed]
        async for event in self.stream_isolated(pages, self._box_office_page, label=str):
            if event is not None and event.source_event_id not in events:
                events[event.source_event_id] = event
        for catalog in self.settings.artist_catalogs:
            self.artist_profiles += await self.optional(f"artists {catalog.kind}", self._list_artists(catalog)) or []
        if self.settings.artist_catalogs:
            self.log.debug("listed %d artists", len(self.artist_profiles))
        if not self.settings.fetch_artwork:
            for event in events.values():
                yield event
            return
        # Regions are listed one after another: the artwork pages (and saves) go soonest first, so a
        # cut run holds the nearest week (Nov 2026).
        listed = soonest_first(list(events.values()))
        async for event in self.stream_isolated(listed, self._with_artwork, label=lambda e: e.source_event_id):
            yield event

    async def _list_events(self) -> list[ScrapedEvent]:
        s = self.settings
        pages: dict[str, int | None] = {r.path: r.table_id for r in s.regions}
        html_of: dict[str, str] = {}
        for index in s.index_pages:
            page_html = await self.optional(f"index {index}", self.get_text(s.site_url + index))
            if page_html is None:
                continue
            html_of[index] = page_html
            pages.setdefault(index, None)
            for path in linked_pages(page_html, s.site_url):
                if path not in s.skip_paths:
                    pages.setdefault(path, None)
        self.log.debug("reading %d pages", len(pages))

        async def tables(path: str, table_id: int | None) -> list[tuple[int, str, str]]:
            page_html = html_of.get(path) or await self.get_text(s.site_url + path)
            ids = [table_id] if table_id is not None else list(dict.fromkeys(map(int, _TABLE_ID.findall(page_html))))
            if not ids:  # a link list (/cities/, /holidays/): no table, no nonce
                return []
            match = _NONCE.search(page_html)
            if not match:
                raise ParseError("mevalimAjax nonce not found on the page")
            return [(t, match.group(1), s.site_url + path) for t in ids]

        found = await gather_or_cancel(self.optional(f"page {p}", tables(p, t)) for p, t in pages.items())
        todo: dict[int, tuple[str, str]] = {}
        for page_tables in found:
            for table_id, nonce, page_url in page_tables or []:
                todo.setdefault(table_id, (nonce, page_url))  # a table shared by several pages is read once
        self.log.debug("reading %d tables", len(todo))
        listed = await gather_or_cancel(
            self.optional(f"table {t}", self._table_events(t, nonce, url)) for t, (nonce, url) in todo.items()
        )
        return [event for table in listed for event in table or []]

    async def _table_events(self, table_id: int, nonce: str, page_url: str) -> list[ScrapedEvent]:
        s = self.settings

        async def page(index: int) -> tuple[list[LexborNode], None]:
            payload = await self.post_json(
                s.site_url + s.ajax_path,
                data={
                    "action": s.ajax_action,
                    "nonce": nonce,
                    "is_passed": 0,
                    "post_id": table_id,
                    "page": index + 1,
                    "source_type": "mevalim",
                },
                headers={"X-Requested-With": "XMLHttpRequest"},
                expect=dict,
            )
            if not payload.get("success"):
                raise ParseError(f"load more refused: {payload.get('data')}")
            return parse_rows(str((payload.get("data") or {}).get("content") or "")), None

        events: dict[str, ScrapedEvent] = {}
        for row in await self.paginate(page, s.page_size, s.max_pages):
            try:
                event = parse_row(row, page_url, self.timezone)
            except Exception as exc:  # noqa: BLE001 - one bad row never drops the listing
                self.record_failure(row.attributes.get("data-mvlm-event-id") or "row", exc)
                continue
            if not is_past(event):
                events[event.source_event_id] = event  # pages overlap by a row or two
        return list(events.values())

    async def _box_office_page(self, url: str) -> ScrapedEvent | None:
        return parse_box_office_page(await self.get_text(url), url, self.timezone)

    async def _with_artwork(self, event: ScrapedEvent) -> ScrapedEvent:
        known = self.known_images.get(event.source_event_id)
        if known and not self.settings.refetch_artwork:  # artwork rarely changes: no request
            event.image_url, event.images = known[0], known
            return event
        # Sold-out rows point at their region page on the main site: no event page to fetch.
        if str(event.url).startswith(self.settings.site_url) or not self.wanted(event):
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
            media = await self.optional("artist photos", self.get_json(s.site_url + s.media_api_path, params=params, expect=list))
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


def linked_pages(page_html: str, site_url: str) -> list[str]:
    """The site's single-segment pages linked from a page (``/rehovot/``, ``/stand-up/``), in order."""
    pattern = 'href="' + re.escape(site_url) + r'(/[^/"#?\s]+/)"'
    return list(dict.fromkeys(p for p in re.findall(pattern, page_html) if not p.startswith("/wp-")))


def parse_rows(fragment: str) -> list[LexborNode]:
    """Table rows and carousel items. A table fragment is bare <tr>s, dropped outside a table."""
    if "<tr" in fragment and "<table" not in fragment:
        fragment = f"<table><tbody>{fragment}</tbody></table>"
    return LexborHTMLParser(fragment).css(_ROWS)


def parse_row(row: LexborNode, region_url: str, timezone: str) -> ScrapedEvent:
    attrs = row.attributes
    event_id = clean_str(attrs.get("data-mvlm-event-id"))
    if not event_id:
        raise ParseError("event id missing")
    link = row if row.tag == "a" else row.css_first("a[href]")  # a carousel item is the link itself
    href = (link.attributes.get("href") or "") if link else ""
    sold_out = link is not None and "link-sold" in (link.attributes.get("class") or "")
    item = _item(attrs.get("data-item"))
    price = to_decimal(item.get("discount")) or _price_text(row)
    original = to_decimal(item.get("price"))
    categories = [c for c in (clean_str(x) for x in (attrs.get("data-mvlm-event-category") or "").split(",")) if c]
    # Drop tracking parameters; sold-out rows have no purchase link, so they point at the region page.
    url = urlunsplit(urlsplit(href)._replace(query="", fragment="")) if href.startswith("http") else region_url
    return ScrapedEvent(
        source=MevalimScraper.name,
        source_event_id=event_id,
        url=url,
        title=clean_str(attrs.get("data-mvlm-event-name")) or "",
        start_at=_parse_start(attrs.get("data-mvlm-event-date"), timezone),
        venue_name=_text(row, ".rgbcode_table_shortcode_table_hall"),
        city=_text(row, ".rgbcode_table_shortcode_table_city") or _text(row, ".rgbcode_table_shortcode_thumbnail_city"),
        event_types=categories,
        organizer=clean_str(attrs.get("data-mvlm-brand")),
        min_price=price,
        max_price=price,
        is_sold_out=sold_out,
        tickets=(
            [TicketTier(name="כרטיס", price=price, is_free=price == 0, status=TierStatus.SOLD_OUT if sold_out else TierStatus.ON_SALE)]
            if price is not None
            else []
        ),
        extra={
            "original_price": float(original) if original is not None and original != price else None,
            "ticket_site": clean_str(attrs.get("data-mvlm-event-domain")),
        },
    )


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


def _item(raw: str | None) -> dict[str, Any]:
    """Analytics payload: base64 JSON with ``price`` (original) and ``discount`` (deal price)."""
    try:
        data = json.loads(base64.b64decode(raw or ""))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _price_text(row: LexborNode) -> Any:
    """The row's price, or a carousel badge's (``<s>65₪</s> 45₪``: the last number is the deal)."""
    text = _text(row, ".rgbcode_table_shortcode_table_link_price") or _text(row, ".mevalim_badge__text") or ""
    found = _PRICE.findall(text)
    return to_decimal(found[-1]) if found else None


def _text(row: LexborNode, selector: str) -> str | None:
    node = row.css_first(selector)
    return clean_str(node.text()) if node else None


def _parse_start(value: Any, timezone: str) -> datetime | None:
    """Local ``dd.mm.yy HH:MM``."""
    text = clean_str(value)
    if not text:
        return None
    return datetime.strptime(text, "%d.%m.%y %H:%M").replace(tzinfo=ZoneInfo(timezone))
