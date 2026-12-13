"""Wine Route (wineroute.co.il, "דרך היין") - a chain of wine and spirits shops in the Tel Aviv area (Dizengoff,
Derech HaShalom, HaHashmonaim, G Tzameret, Givatayim, Ramat HaSharon, BIG Glilot, Savyon junction, Ra'anana, Ness
Ziona, Modi'in): tasting evenings in its shops, each one sold as a ticket in the web shop (wine regions, new
vintages, a blind tasting of old wines, a producer's evening, the Whisky Trail).

The site is WordPress + WooCommerce behind Cloudflare (a plain client gets 403: ``impersonate: chrome``); the Store
API answers 403 too, so pages are read. The host answers a burst of requests with its own "בדיקת אבטחה" check (a
box to tick: ~40 requests in 20 minutes from one IP, 13.12.2026), so a run asks little and slowly, and that page
stops the run as blocked. Each tasting is a product (``/product/<slug>/``). The slugs come from the "ארועים"
category ("אירועים וערבי טעימה" in the menu: every coming tasting, 14 on 13.12.2026, one page); the four "סוג
אירוע" attribute pages (``/event-type/<term>/``) and the six product sitemaps named the same 14 and no other
(13.12.2026), so they are read only when the config lists them (``list_paths``, ``product_sitemaps``; a sitemap
slug is a tasting when it names one: ``event_words``). A product page gives the JSON-LD Product (name, picture, the
club price and the shop's own price, in stock / sold out), the attribute table ("סוג אירוע": the kind of evening,
"סניפים": the shop it is in) and the long text, which writes the date in full and the hours ("21.12.26 יום ב' בין
השעות 20:00-22:00"). The year comes only from that full date; a page without one is not read as an event (the
title's "21.12" has no year: such a page is skipped as undated). The shop is matched by its name to the branches in the config: the site's own
address and its Waze point (branches page). Prices: the shop's price ("במקום: 200 ₪") is the ticket; the club's
lower price ("טעימה ב150 ₪ לחברים שלנו") is a second tier for members. Never free (no free tasting on the site).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import datetime, time, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import quote, unquote

import httpx
from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, jsonld_nodes, schema_types, to_decimal, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_PRODUCT = re.compile(r'href="(https://www\.wineroute\.co\.il/product/[^"/#?]+/?)"')
_LOC = re.compile(r"<loc>([^<]+)</loc>")
_FULL_DATE = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})(?![\d.])")
# The title's day ("21.12", "רמה\"ש 15.12"): never a clock range ("17:30-19:30").
_SHORT_DATE = re.compile(r"(?<![\d.:])(\d{1,2})\.(\d{1,2})(?![\d.:])")
_RANGE = re.compile(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)\s*[-–]\s*([01]?\d|2[0-3]):([0-5]\d)(?![\d:])")
_CLOCK = re.compile(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])")
_POST_ID = re.compile(r"\bpostid-(\d+)\b")


class Branch(BaseModel):
    """One shop: the words its name is written with on a product page, and its own address and point."""

    words: list[str]
    venue_name: str
    address: str
    city: str
    latitude: float | None = None
    longitude: float | None = None


class WineRouteSettings(SourceSettings):
    site_url: str = "https://www.wineroute.co.il"
    # The tastings' category (the "סוג אירוע" attribute pages, /event-type/<term>/, list the same ones).
    list_paths: list[str] = Field(default_factory=lambda: ["/product-category/ארועים/"])
    # Product sitemaps to look for tastings no list shows ("/product-sitemap.xml", "/product-sitemap2.xml"...).
    product_sitemaps: list[str] = Field(default_factory=list)
    # A product slug naming a tasting (the sitemaps hold every bottle too).
    event_words: list[str] = Field(default_factory=lambda: ["טעימת", "טעימה", "טרייל", "סדנת", "ערב-"])
    # Pages of a category listing (WooCommerce /page/N/), at most this many.
    max_list_pages: int = 10
    branches: list[Branch] = Field(default_factory=list)
    # Every evening is a tasting of food & drink ("קולינריה" -> food, "tastings" -> tastings); the page's "סוג אירוע"
    # is added beside them.
    source_genres: list[str] = Field(default_factory=lambda: ["קולינריה", "tastings"])
    member_tier: str = "חברי מועדון דרך היין"
    # The host's own bot check (title "בדיקת אבטחה"): the run stops as blocked.
    block_marker: str = "בדיקת אבטחה"


class WineRouteScraper(BaseScraper[WineRouteSettings]):
    name = "wineroute"
    settings_model = WineRouteSettings

    def is_blocked(self, response: httpx.Response) -> bool:
        # The host's check page, or its firewall's bare 403 to the same IP (nginx, sitemaps and categories alike).
        head = response.text[:3000]
        return response.status_code in (403, 429) and (self.settings.block_marker in head or "403 Forbidden" in head)

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        listed: list[str] = []
        for path in s.list_paths:
            listed += await self._listing(s.site_url + quote(path))
        named: list[str] = []
        for path in s.product_sitemaps:
            sitemap = await self.optional(f"sitemap {path}", self.get_text(s.site_url + path)) or ""
            named += [u for u in _LOC.findall(sitemap) if _is_event_slug(u, s.event_words)]
        urls = list(dict.fromkeys(_canonical(u) for u in [*listed, *named]))
        self.log.debug("%d listed, %d tastings in the sitemaps: %d pages", len(set(listed)), len(named), len(urls))
        retention = RetentionSettings()
        async for event in self.stream_isolated(urls, self._event, label=lambda u: f"product {unquote(u)}"):
            if is_current(event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known):
                yield event

    async def _listing(self, url: str) -> list[str]:
        """Every product a category / attribute page lists, page after page (WooCommerce ``/page/N/``)."""
        out: list[str] = []
        for n in range(1, self.settings.max_list_pages + 1):
            page_url = url if n == 1 else f"{url.rstrip('/')}/page/{n}/"
            page = await self.get_text(page_url) if n == 1 else await self.optional(page_url, self.get_text(page_url))
            found = [u for u in list_products(page or "") if u not in out]
            if not found:
                break
            out += found
        return out

    async def _event(self, url: str) -> ScrapedEvent | None:
        return parse_product(await self.get_text(url), url, self.settings, self.timezone)


def _canonical(url: str) -> str:
    """One form per product page: percent-encoded path with its trailing slash."""
    path = unquote(url).split("wineroute.co.il", 1)[-1].rstrip("/") + "/"
    return "https://www.wineroute.co.il" + quote(path)


def _is_event_slug(url: str, words: list[str]) -> bool:
    slug = unquote(url).rstrip("/").rsplit("/", 1)[-1]
    return "/product/" in url and any(slug.startswith(w) or f"-{w}" in slug for w in words)


def list_products(page_html: str) -> list[str]:
    """The product pages a listing page links to, in its order."""
    return list(dict.fromkeys(_PRODUCT.findall(page_html)))


def _attributes(tree: LexborHTMLParser) -> dict[str, str]:
    """The product's attribute table: ``pa_event-type`` -> "ערב טעימות", ``pa_branches`` -> "דיזינגוף"."""
    out: dict[str, str] = {}
    for row in tree.css("tr.woocommerce-product-attributes-item"):
        key = next(
            (c.split("--attribute_", 1)[1] for c in (row.attributes.get("class") or "").split() if "--attribute_" in c),
            None,
        )
        value = row.css_first("td")
        if key and value is not None and (text := " ".join(value.text(separator=" ").split())):
            out[key] = text
    return out


def _text(tree: LexborHTMLParser, selector: str) -> str | None:
    node = tree.css_first(selector)
    if node is None:
        return None
    lines = [re.sub(r"[ \t\xa0]+", " ", line).strip() for line in node.text(separator="\n").splitlines()]
    return "\n".join(line for line in lines if line) or None


def _product(page_html: str) -> dict[str, Any]:
    return next((n for n in jsonld_nodes(page_html) if "product" in schema_types(n)), {})


def _prices(product: dict[str, Any]) -> tuple[Decimal | None, Decimal | None, bool]:
    """(the shop's price, the club's price, sold out) from the JSON-LD offer."""
    offers = product.get("offers") or []
    offer = (offers[0] if isinstance(offers, list) and offers else offers) or {}
    if not isinstance(offer, dict):
        return None, None, False
    specs = offer.get("priceSpecification") or []
    specs = specs if isinstance(specs, list) else [specs]
    listed = next((to_decimal(p.get("price")) for p in specs if "ListPrice" in str(p.get("priceType") or "")), None)
    current = next((to_decimal(p.get("price")) for p in specs if not p.get("priceType")), None)
    current = current if current is not None else to_decimal(offer.get("price"))
    sold_out = "OutOfStock" in str(offer.get("availability") or "")
    shop = listed if listed else current
    club = current if listed and current and current < listed else None
    return (shop or None), (club or None), sold_out  # a 0 is no price, never free


def _branch(branches: list[Branch], *texts: str | None) -> Branch | None:
    """The shop the first text naming one is about (the attribute, then the text's "סניף" line, then the title)."""
    for text in texts:
        if not text:
            continue
        folded = text.replace('"', "").replace("”", "").replace("״", "").casefold()
        for branch in branches:
            if any(w.replace('"', "").casefold() in folded for w in branch.words):
                return branch
    return None


def _when(text: str, title: str, timezone: str) -> tuple[datetime, datetime | None, bool] | None:
    """The start (and end) from the text's full date and hours; the title's day must agree with it."""
    found = _FULL_DATE.search(text)
    if not found:
        return None  # undated: the title's "17.12" has no year, and no year is guessed
    day, month, year = int(found.group(1)), int(found.group(2)), int(found.group(3))
    year += 2000 if year < 100 else 0
    if (short := _SHORT_DATE.search(title)) and (int(short.group(1)), int(short.group(2))) != (day, month):
        raise ValueError(f"title date {short.group(0)} and text date {found.group(0)} differ")
    tz = zone(timezone)
    after = text[found.end() :]
    rng = _RANGE.search(after) or _RANGE.search(title) or _RANGE.search(text)
    if rng:
        start = datetime(year, month, day, int(rng.group(1)), int(rng.group(2)), tzinfo=tz)
        end = datetime(year, month, day, int(rng.group(3)), int(rng.group(4)), tzinfo=tz)
        if end <= start:
            end += timedelta(days=1)
        return start, end, True
    if clock := _CLOCK.search(after):
        return datetime(year, month, day, int(clock.group(1)), int(clock.group(2)), tzinfo=tz), None, True
    return datetime.combine(datetime(year, month, day).date(), time(0), tzinfo=tz), None, False


def parse_product(page_html: str, url: str, s: WineRouteSettings, timezone: str) -> ScrapedEvent | None:
    """One tasting's product page -> its event in its shop. None for a page that is no product or writes no full
    date (undated: skipped quietly, 1 of 14 on 13.12.2026); a shop no branch names raises (a failure to look at,
    never a guessed place)."""
    product = _product(page_html)
    tree = LexborHTMLParser(page_html)
    title = clean_str(product.get("name")) or _text(tree, "h1.product_title")
    if not title:
        return None
    attributes = _attributes(tree)
    long_text = _text(tree, "#tab-description") or _text(tree, ".woocommerce-Tabs-panel--description") or ""
    short_text = _text(tree, ".woocommerce-product-details__short-description") or clean_str(product.get("description"))
    when = _when(f"{long_text}\n{short_text or ''}", title, timezone)
    if when is None:
        return None
    start, end, time_known = when
    branch_line = next((line for line in long_text.splitlines() if "סניף" in line), None)
    branch = _branch(s.branches, attributes.get("pa_branches"), branch_line, title)
    if branch is None:
        raise ValueError(f"no known shop named (branch {attributes.get('pa_branches')!r})")
    shop, club, sold_out = _prices(product)
    tiers = []
    if shop is not None:
        tiers.append(TicketTier(name="כרטיס", price=shop, is_sold_out=sold_out))
    if club is not None:
        tiers.append(TicketTier(name=s.member_tier, price=club, is_sold_out=sold_out))
    image = product.get("image")
    image = image[0] if isinstance(image, list) and image else image
    image = image.get("url") if isinstance(image, dict) else image
    post = _POST_ID.search(page_html)
    # "אירוע טעימות וויסקי" -> "טעימות וויסקי": the bare "אירוע" is culture's declared word, no kind of evening.
    kind = re.sub(r"^אירוע\s+", "", attributes.get("pa_event-type") or "") or None
    lead = short_text if short_text and short_text not in long_text else None
    description = "\n\n".join(t for t in (lead, long_text) if t)
    return ScrapedEvent(
        source=WineRouteScraper.name,
        source_event_id=post.group(1) if post else str(product.get("sku") or url),
        url=url,
        title=title,
        description=description or None,
        start_at=start,
        end_at=end,
        time_known=time_known,
        venue_name=branch.venue_name,
        address=branch.address,
        city=branch.city,
        latitude=branch.latitude,
        longitude=branch.longitude,
        source_genres=[*s.source_genres, *([kind.casefold()] if kind else [])],
        images=[str(image)] if image else [],
        tickets=tiers,
        min_price=shop,
        max_price=shop,
        is_sold_out=sold_out,
        extra={"purchase_url": url},
    )
