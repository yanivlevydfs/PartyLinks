"""TikTik Online (tiktik-online.co.il) - tickets and packages for concerts, festivals and sport abroad.

WooCommerce shop. Listing: the public Store API (``/wp-json/wc/store/v1/products``), the whole
catalogue (~2,900 products; Nov 2026: 52 Bundesliga matches sit in that league's category alone, in
neither music nor sport), 100 products a page in id order, total in ``X-WP-Total``; ``whole_catalogue:
false`` reads the configured categories only. The Store API hides ~860 live products (packages and tickets
the shop keeps out of its catalogue grid, Nov 2026: 857 of the product sitemap's 4,957 Hebrew pages): the
product sitemap's Hebrew ``/product/`` pages (the /en/ /fr/ /ru/ /ar/ copies are translations) add them. Gift cards and merch have no event and are dropped. Its prices
are labelled ILS but are euros, and it has no date or venue. Details: each product page carries
a schema.org ``MusicEvent`` or, for a match, a ``SportsEvent`` (start, venue, city, country,
performer, low/high price in EUR); a match is tagged "ספורט".
About one page in six has no ``Product``/offers block: its id, price and stock then come from
the listing. One ``ScrapedEvent`` per product; ``source_event_id`` is the product id. Every
event gets ``country`` (ISO code; "ZZ" when the page names none, since TikTik sells only
abroad), which keeps it out of the Israeli feed and in the abroad section.

The page's header is read too (``page_notes``, since 4.12.2026): a date not final yet ("התאריך עדיין לא סופי", set
by the league or the producers) and a package's contents (the airline, nights, board, ticket) join the JSON-LD's one
line. The "פרטי החבילה" summary under the booking form is left out: its flight, hotel and prices are another
configuration than the header's.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import unquote

from pydantic import Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.enrichment import UNKNOWN_COUNTRY
from partylinks.models import ScrapedEvent
from partylinks.parsing import (
    ParseError,
    clean_str,
    has_time,
    html_to_text,
    jsonld_nodes,
    parse_iso,
    schema_types,
    to_decimal,
    to_int,
)
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings


class TiktikSettings(SourceSettings):
    site_url: str
    products_path: str  # Store API products endpoint
    category_ids: list[int] = Field(default_factory=list)  # WooCommerce product categories (music, sport)
    # Every product, not the categories alone: matches sit in league categories outside music and sport too.
    whole_catalogue: bool = True
    # A runaway guard only: paging follows the listing's X-WP-Total to its last page (41 pages, Nov 2026).
    max_pages: int = Field(1000, ge=1)
    page_size: int = Field(100, ge=1, le=100)  # products per listing request (the Store API allows 100 at most)
    # Rank Math's product sitemap: every published product, also those the Store API leaves out. Empty: not read.
    sitemap_path: str = ""


class TiktikScraper(BaseScraper[TiktikSettings]):
    name = "tiktik"
    settings_model = TiktikSettings
    abroad_only = True

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        by_url: dict[str, Any] = {}
        categories: list[int | None] = [None] if s.whole_catalogue or not s.category_ids else list(s.category_ids)
        for category in categories:
            products = await self.paginate(lambda index: self._listing_page(category, index), s.page_size, s.max_pages)  # noqa: B023 - awaited here
            by_url.update((p["permalink"], p) for p in products if isinstance(p, dict) and p.get("permalink"))
        if s.sitemap_path:
            listed = {_key(url) for url in by_url}
            for url in await self._sitemap_products():
                if _key(url) not in listed:
                    listed.add(_key(url))
                    by_url[url] = {"permalink": url}  # no listing entry: the page alone gives id, price, stock
        self.log.debug("listed %d products", len(by_url))
        async for event in self.stream_isolated(by_url.values(), self._fetch_product, label=lambda p: p["permalink"]):
            # Past dates, and the far placeholders some products carry ("20.5.32"): retention's rule.
            if is_current(
                event.start_at, event.end_at, RetentionSettings(), self.timezone, time_known=event.time_known
            ):
                yield event

    async def _listing_page(self, category: int | None, index: int) -> tuple[list[Any], int | None]:
        s = self.settings
        # The default order (by date) drops ~2% of products across pages; by id every one is listed.
        params: dict[str, Any] = {"per_page": s.page_size, "page": index + 1, "orderby": "id", "order": "asc"}
        if category is not None:
            params["category"] = category
        response = await self.request("GET", s.site_url + s.products_path, params=params)
        try:
            items = response.json()
        except ValueError as exc:
            raise ParseError(f"{response.request.url}: expected JSON") from exc
        if not isinstance(items, list):
            raise ParseError(f"{response.request.url}: expected a list")
        return items, to_int(response.headers.get("X-WP-Total"))

    async def _sitemap_products(self) -> list[str]:
        """The product sitemap's Hebrew product pages (the other languages' copies left out)."""
        s = self.settings
        prefix = s.site_url.rstrip("/") + "/product/"
        xml = await self.get_text(s.site_url.rstrip("/") + s.sitemap_path)
        return [url for url in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml) if url.startswith(prefix)]

    async def _fetch_product(self, listed: dict[str, Any]) -> ScrapedEvent | None:
        url = listed["permalink"]
        return parse_product(await self.get_text(url), url, self.timezone, listed if "id" in listed else None)


def _key(url: str) -> str:
    """A product URL as the listing and the sitemap both spell it (percent-encoding, trailing slash)."""
    return unquote(url).rstrip("/")


def parse_product(page_html: str, url: str, timezone: str, listed: dict[str, Any] | None = None) -> ScrapedEvent | None:
    """The product's ``MusicEvent`` / ``SportsEvent``; None for a product without one (gift card, merch).

    ``listed`` is the product's Store API entry: the fallback for id, price and stock.
    """
    nodes = jsonld_nodes(page_html)
    event = next((n for n in nodes if schema_types(n) & {"musicevent", "sportsevent"}), None)
    if event is None:
        return None
    sport = "sportsevent" in schema_types(event)
    title = clean_str(event.get("name"))
    start_at = parse_iso(event.get("startDate"), timezone)  # a date alone: the venue's time is unknown
    if not title or not start_at:
        raise ParseError(f"{url}: event without name or start")
    product = next(
        (n for n in nodes if "product" in schema_types(n) and str(n.get("sku", "")).startswith("TIKTIK-")), {}
    )
    listed = listed or {}
    product_id = str(product.get("sku", "")).removeprefix("TIKTIK-") or str(listed.get("id") or "") or None
    location = event.get("location") if isinstance(event.get("location"), dict) else {}
    address = location.get("address") if isinstance(location.get("address"), dict) else {}
    offers = event.get("offers") if isinstance(event.get("offers"), dict) else {}
    performer = event.get("performer") if isinstance(event.get("performer"), dict) else {}
    country = (clean_str(address.get("addressCountry")) or "").upper()
    low, high = to_decimal(offers.get("lowPrice")), to_decimal(offers.get("highPrice"))
    in_stock = "instock" in str(offers.get("availability", "")).lower()
    if not offers and listed:  # the listing's price is in EUR too, despite its ILS label
        prices = listed.get("prices") if isinstance(listed.get("prices"), dict) else {}
        price = to_decimal(prices.get("price"))
        low = price / 10 ** (to_int(prices.get("currency_minor_unit")) or 0) if price else None
        in_stock = listed.get("is_in_stock") is True
    image = clean_str(event.get("image"))
    artist = clean_str(performer.get("name"))
    tree = LexborHTMLParser(page_html)
    notes = page_notes(tree)
    return ScrapedEvent(
        source=TiktikScraper.name,
        source_event_id=product_id or url.rstrip("/").rsplit("/", 1)[-1],
        url=url,
        title=title,
        description="\n\n".join(t for t in (html_to_text(event.get("description")), notes) if t) or None,
        start_at=start_at,
        time_known=has_time(event.get("startDate")),
        end_at=parse_iso(event.get("endDate"), timezone) if "T" in str(event.get("endDate", "")) else None,
        venue_name=clean_str(location.get("name")),
        city=clean_str(address.get("addressLocality")),
        country=None if country == "IL" else country or UNKNOWN_COUNTRY,
        artists=[artist] if artist and not sport else [],
        source_genres=["ספורט"] if sport else [],
        images=[image] if image else [],
        currency=clean_str(offers.get("priceCurrency")) or "EUR",
        min_price=low or None,
        max_price=high or low or None,
        is_sold_out=not in_stock,
        extra={"package": "חבילה" in str(product.get("name", ""))},
    )


# Bidi isolates around names and numbers ("W4 6434"), by code point: invisible in the source.
_ISOLATES = re.compile("[" + "".join(map(chr, (0x2066, 0x2067, 0x2068, 0x2069, 0x200E, 0x200F))) + "]")


def _words(node: LexborNode | None) -> str:
    return " ".join(_ISOLATES.sub("", node.text() if node is not None else "").split())


def page_notes(tree: LexborHTMLParser) -> str | None:
    """What the page's header says beyond the JSON-LD's one line: a date not final yet ("התאריך עדיין לא סופי" and
    why) and a package's contents ("טיסה Wizz Air Malta · 3 לילות · לינה וארוחת בוקר · כרטיס להופעה"). Left out:
    the booking form, reviews, the site's FAQ, and the "פרטי החבילה" summary under the form, whose flight, hotel and
    prices are another configuration than the header's (a package "from €392" there "from €668", Dec 2026)."""
    lines: list[str] = []
    for policy in tree.css(".tkv2-date-policy.is-tentative, p.final.wait"):
        note = policy.css_first("span, small")
        head = _words(policy).removesuffix(_words(note)).strip() if note is not None else _words(policy)
        lines.append(f"{head}: {_words(note)}" if note is not None and _words(note) else head)
    included = [w for li in tree.css(".pk2-stub ul.incl li") if (w := _words(li))]
    if included:
        lines.append("כולל: " + " · ".join(included))
    return "\n".join(lines) or None
