"""Showman (showman.co.il, "ШОУМАН"): a Russian-language box office selling its own seats to the tours of
Russian-speaking artists in Israel: concerts, plays, stand-up, children's shows, lectures, club nights and New
Year balls, in culture halls nationwide.

A WordPress + WooCommerce shop (robots.txt allows everything but the cart and wp-admin). A show is a "grouped"
product (``/e/<slug>/``) whose page lists its performances in a table: one row per performance (``tr
id="product-<id>"``): the day ("16 декабря 2026"; Ukrainian month names on the Ukrainian film nights), the weekday
and hour ("Среда, 17:30"), the town, the hall, the street, the price range ("115 ₪ - 165 ₪") and either the
performance's own page (``/e/<slug>-<town>-<id>/``, its seat map) or "Билеты проданы" (sold out). A one-off
event (a lecture, a club night) is a "simple" product: the same table with one dated row and below it its ticket
types with their prices ("Входной билет 86 ₪").

Listing: the shop's front page and every filter of it (each category ``/?pt=<tag>``, newest, rating) list the
grouped shows on sale (45 on 13.12.2026, the filters add none); the Store API's simple products without a parent
(``/wp-json/wc/store/v1/products?type=simple&parent=0``, 72, past ones too) are the one-off events, which no
listing shows; other sources' links to the shop (``linked_urls``: a performance page names its show in its back
link). Then one request per show / event page. The product tags (``/wp-json/wc/store/v1/products/tags``: Концерт,
Театр, Юмор, Детям, Лекция, Вечеринка...) are the categories. No coordinates or Hebrew names on the site: the
halls are matched to OpenStreetMap points in config (``halls``), the towns to their Hebrew names (``cities``). No
end hour: enrichment's end rule. The Store API's price of 1 ₪ is a placeholder, never read.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from datetime import date, datetime, time
from decimal import Decimal
from html import unescape
from typing import Any
from urllib.parse import quote, unquote, urlparse

from pydantic import BaseModel, ConfigDict, Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, jsonld_nodes, og_image, to_decimal, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_MONTHS = {
    # Russian
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6, "июля": 7, "августа": 8,
    "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
    # Ukrainian (the Ukrainian film nights' pages)
    "січня": 1, "лютого": 2, "березня": 3, "квітня": 4, "травня": 5, "червня": 6, "липня": 7, "серпня": 8,
    "вересня": 9, "жовтня": 10, "листопада": 11, "грудня": 12,
}  # fmt: skip
_DAY = re.compile(r"(\d{1,2})\s+(\w+)\s+(\d{4})")
_CLOCK = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
_SHOW_BUTTON = re.compile(r'href="(https://showman\.co\.il/e/[^"#?]+)"\s+class="button')
_TAG_CLASS = re.compile(r"\bproduct_tag-(\d+)\b")
_JS_TITLE = re.compile(r'let title = ("(?:[^"\\]|\\.)*");')
_PRICE = re.compile(r"(\d[\d,]*(?:\.\d+)?)")


class ShowmanHall(BaseModel):
    """A hall the site names: the Russian name's words (``match``, all of them) in a town -> its Hebrew name and
    its OpenStreetMap point."""

    model_config = ConfigDict(extra="forbid")

    town: str  # the site's town, as it writes it ("Ришон ле-Цион")
    match: list[str]
    venue: str
    address: str | None = None  # the hall's street in Hebrew, for geocoding, when OpenStreetMap has no point for it
    latitude: float | None = None
    longitude: float | None = None
    city: str | None = None  # the official locality, when the site's town is a neighbourhood (Кирьят-Хаим)


class ShowmanSettings(SourceSettings):
    site_url: str = "https://showman.co.il"
    # The front page and its filters (newest, rating, each category): every grouped show on sale.
    listing_paths: list[str] = Field(default_factory=lambda: ["/"])
    singles_path: str = "/wp-json/wc/store/v1/products?type=simple&parent=0&per_page=100&orderby=date&order=desc"
    tags_path: str = "/wp-json/wc/store/v1/products/tags?per_page=100"
    # The site's town -> the official locality's Hebrew name.
    cities: dict[str, str] = Field(default_factory=dict)
    halls: list[ShowmanHall] = Field(default_factory=list)
    # Tag -> the words our genres read for it; a tag not listed passes as it is.
    labels: dict[str, list[str]] = Field(default_factory=dict)
    sold_out_words: list[str] = Field(default_factory=lambda: ["Билеты проданы", "Квитки продано"])
    free_words: list[str] = Field(default_factory=lambda: ["бесплатно", "свободный вход", "вход свободный"])


class ShowmanScraper(BaseScraper[ShowmanSettings]):
    name = "showman"
    settings_model = ShowmanSettings
    link_hosts = ("showman.co.il",)
    reads_linked_urls = True

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        tags = await self.optional("tags", self._tags()) or {}
        pages: dict[str, None] = {}
        for path in s.listing_paths:
            html = await self.optional(f"listing {path}", self.get_text(s.site_url + path))
            for url in show_links(html or ""):
                pages.setdefault(url)
        singles = await self.optional("one-off events", self.get_json(s.site_url + s.singles_path)) or []
        for url in single_links(singles):
            pages.setdefault(url)
        for url in self.linked_urls:
            if (page := shop_page(url)) is not None:
                pages.setdefault(page)
        self.log.info("%d show / event pages", len(pages))
        today = datetime.now(zone(self.timezone)).date()
        retention = RetentionSettings()
        seen: set[str] = set()

        async def read(url: str) -> list[ScrapedEvent]:
            html = await self.get_text(url)
            if (parent := back_link(html)) is not None and parent not in pages:  # a performance's seat map
                pages[parent] = None
                html = await self.get_text(parent)
                url = parent
            return parse_page(html, url, tags, s, self.timezone, today)

        async for events in self.stream_isolated(list(pages), read, lambda u: f"page {u}"):
            for event in events:
                if event.source_event_id in seen:
                    continue
                seen.add(event.source_event_id)
                if is_current(event.start_at, event.end_at, retention, self.timezone):
                    yield event

    async def _tags(self) -> dict[str, str]:
        return parse_tags(await self.get_json(self.settings.site_url + self.settings.tags_path))


def parse_tags(rows: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    for row in rows if isinstance(rows, list) else []:
        if (
            isinstance(row, dict)
            and str(row.get("id", "")).isdigit()
            and (name := clean_str(unescape(str(row.get("name") or ""))))
        ):
            out[str(row["id"])] = name
    return out


def show_links(html: str) -> list[str]:
    """The show pages a listing's cards link ("Купить билеты" buttons), in the page's order."""
    return list(dict.fromkeys(u.rstrip("/") + "/" for u in _SHOW_BUTTON.findall(html)))


def single_links(rows: Any) -> list[str]:
    """The pages of the Store API's one-off events (simple products without a parent show)."""
    out: list[str] = []
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and not row.get("parent") and (link := shop_page(str(row.get("permalink") or ""))):
            out.append(link)
    return out


def shop_page(url: str) -> str | None:
    """A link to the shop's product page, without its query ("?sm=14507") or fragment; None for other pages."""
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return None
    if parsed.netloc.lower().removeprefix("www.") != "showman.co.il" or not parsed.path.startswith("/e/"):
        return None
    slug = parsed.path[3:].strip("/")
    if not slug or "/" in slug:
        return None
    # One spelling per page: other sites' links write its Cyrillic letters' escapes in upper case.
    return f"https://showman.co.il/e/{quote(unquote(slug), safe='-_.~').lower()}/"


def back_link(html: str) -> str | None:
    """A performance's seat-map page links back to its show; None on a show or event page."""
    if "event-details-container" not in html or "woocommerce-grouped-product-list" in html:
        return None
    node = LexborHTMLParser(html).css_first(".event-details-container a.back-button")
    return shop_page(node.attributes.get("href") or "") if node else None


def _text(node: LexborNode | None) -> str:
    return " ".join((node.text() if node else "").split())


def parse_day(text: str, clock: str) -> datetime | None:
    m = _DAY.search(text)
    if not m or (month := _MONTHS.get(m.group(2).lower())) is None:
        return None
    try:
        day = date(int(m.group(3)), month, int(m.group(1)))
    except ValueError:
        return None
    c = _CLOCK.search(clock)
    return datetime.combine(day, time(int(c.group(1)), int(c.group(2))) if c else time(0, 0))


def hall_of(town: str, hall: str, s: ShowmanSettings) -> ShowmanHall | None:
    low = hall.lower()
    for known in s.halls:
        if known.town == town and all(w.lower() in low for w in known.match):
            return known
    return None


def title_of(html: str, tree: LexborHTMLParser) -> str | None:
    m = _JS_TITLE.search(html)
    if m:
        try:
            return clean_str(unescape(json.loads(m.group(1))))
        except ValueError:
            pass
    for node in jsonld_nodes(html):
        if node.get("@type") == "BreadcrumbList":
            items = node.get("itemListElement") or []
            last = items[-1] if isinstance(items, list) and items else {}
            name = (last.get("item") or {}).get("name") if isinstance(last, dict) else None
            if name:
                return clean_str(unescape(str(name)))
    return clean_str(_text(tree.css_first(".product-banner h1"))) or None


def _prices(node: LexborNode | None) -> list[Decimal]:
    out: list[Decimal] = []
    for bdi in node.css("bdi") if node else []:
        m = _PRICE.search(bdi.text().replace("\xa0", " "))
        if m and (value := to_decimal(m.group(1).replace(",", ""))) is not None and value > 0:
            out.append(value)
    return out


def parse_page(
    html: str, url: str, tags: dict[str, str], s: ShowmanSettings, timezone: str, today: date
) -> list[ScrapedEvent]:
    """A show's page -> one event per upcoming performance; a one-off event's page -> its one date."""
    tree = LexborHTMLParser(html)
    product = tree.css_first("div[id^=product-]")
    title = title_of(html, tree)
    if product is None or not title:
        return []
    product_id = (product.attributes.get("id") or "").removeprefix("product-")
    classes = product.attributes.get("class") or ""
    words: list[str] = []
    for tag_id in _TAG_CLASS.findall(classes):
        if name := tags.get(tag_id):
            words += s.labels.get(name, [name])
    genres = list(dict.fromkeys(w.lower() for w in words))
    about = product.css_first(".product-description")
    description = html_to_text(about.html or "") if about is not None else None
    image = og_image(html)
    rows = product.css("tr.woocommerce-grouped-product-list-item")
    dated = [r for r in rows if r.css_first(".date-dmy-part")]
    # A one-off event's ticket types follow its one dated row.
    tier_rows = [r for r in rows if "ticket" in (r.attributes.get("class") or "").split()]
    out: list[ScrapedEvent] = []
    for row in dated:
        start = parse_day(_text(row.css_first(".date-dmy-part")), _text(row.css_first(".date-time-part")))
        if start is None or start.date() < today:
            continue
        row_id = (row.attributes.get("id") or "").removeprefix("product-") or product_id
        town = _text(row.css_first("td.woocommerce-grouped-product-list-item__label b"))
        hall_name = _text(row.css_first(".hall-title"))
        street = _text(row.css_first(".address"))
        hall = hall_of(town, hall_name, s)
        city = (hall.city if hall and hall.city else None) or s.cities.get(town)
        link = row.css_first("a.sm-btn-add-to-cart[href]")
        page = shop_page(link.attributes.get("href") or "") if link else None
        sold_out = any(w in row.text() for w in s.sold_out_words)
        tiers: list[TicketTier] = []
        prices = _prices(row.css_first(".woocommerce-grouped-product-list-item__price"))
        if tier_rows and len(dated) == 1:
            for tier_row in tier_rows:
                name = _text(tier_row.css_first(".woocommerce-grouped-product-list-item__label b")) or "כרטיס"
                tier_prices = _prices(tier_row.css_first(".woocommerce-grouped-product-list-item__price"))
                if tier_prices:
                    tiers.append(TicketTier(name=name, price=tier_prices[0]))
                elif any(w in name.lower() for w in s.free_words):
                    tiers.append(TicketTier(name=name, price=Decimal(0), is_free=True))
            prices = [t.price for t in tiers if t.price is not None and not t.is_free]
        elif prices:
            tiers = [TicketTier(name="כרטיס", price=p) for p in dict.fromkeys(prices)]
        out.append(
            ScrapedEvent(
                source=ShowmanScraper.name,
                source_event_id=row_id,
                url=page or url,
                title=title,
                description=description,
                start_at=start.replace(tzinfo=zone(timezone)),
                time_known=bool(_CLOCK.search(_text(row.css_first(".date-time-part")))),
                venue_name=hall.venue if hall else (hall_name or None),
                address=(hall.address if hall and hall.address else None)
                or (", ".join(p for p in (street, city or town) if p) or None),
                city=city,
                latitude=hall.latitude if hall else None,
                longitude=hall.longitude if hall else None,
                source_genres=genres,
                images=[image] if image else [],
                tickets=tiers,
                min_price=min(prices, default=None),
                max_price=max(prices, default=None),
                is_sold_out=sold_out,
                extra={"purchase_url": page or url, "show_id": product_id},
            )
        )
    return out
