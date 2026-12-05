"""Paykal (paykal.co.il): the OneCity WooCommerce shops municipalities and councils sell through.

One WordPress multisite, a shop per council under its own path (``/ganrave/``, ``/omer/``; Netanya's on
``netanya.paykal.co.il``). A shop sells everything a council charges for: tenders, fees, rent, courses,
subscriptions and the event tickets this source wants. Per shop (a tenant in config):

- the public WooCommerce Store API ``<shop>/wp-json/wc/store/v1/products`` (100 a page, ``X-WP-Total``
  sets the last page): name, description, price (minor units), categories, tags, images, stock;
- the Yoast ``product-sitemap*.xml`` (from ``sitemap_index.xml``): each product's ``lastmod``, and the
  hidden products the Store API leaves out (catalogue visibility "hidden": br7's 57, Nov 2026);
- the product page of each candidate: the FooEvents tab "פרטי האירוע" (``#tab-woocommerce_events``:
  תאריך, שעת התחלה, שעת סיום, מיקום). Not every event product has it (an empty tab, or none).

A product is an event when it has one date: the FooEvents date, else exactly one full date
(dd/mm/yy[yy]) in its name / description. Never an event: a product in a tender / fee category, a name
with a non-event word (``not_event_words``: מכרז, אגרה, היטל, מנוי, שכירות...), several dates in the text
(a course or a series), a closed audience (``closed_words``). A product with no date in its text is read
(its page) only when it is in an event category (``event_category_words``) and its ``lastmod`` is within
``recent_days``: old event products stay on sale long after the day. Prices: the Store API price when
above 0; a 0 is no price unless the text says free ("ללא עלות"). robots.txt disallows only cart / admin
paths. Israeli IPs only (403 abroad and on the free proxies' datacenter ranges): ``vpn: true``.
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from functools import cache
from typing import Any
from urllib.parse import unquote, urlsplit

from pydantic import BaseModel, ConfigDict, Field
from selectolax.lexbor import LexborHTMLParser

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, og_image, zone
from partylinks.places import PlaceIndex, israeli_places
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceBlockedError, SourceSettings
from partylinks.scrapers.text_prices import says_free, text_prices

_DATE = re.compile(r"(?<![\d/.])(\d{1,2})[./](\d{1,2})[./](\d{4}|\d{2})(?![\d/.])")
_CLOCK = re.compile(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)")
_RANGE = re.compile(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)\s*[-–]\s*([01]?\d|2[0-3]):([0-5]\d)(?!\d)")
# "איפה ? בית התרבות , גבעת ברנר", "מיקום: אודיטוריום", "המקום: ..."
_PLACE = re.compile(r"(?:איפה\s*\?|ה?מיקום\s*:|ה?מקום\s*:)\s*([^\n]{2,90})")
_HEBREW = re.compile(r"[א-ת]")
_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}


class PaykalShop(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str  # the shop's base: https://www.paykal.co.il/ganrave
    name: str  # the seller, shown as organizer and on /stores: "מועצה אזורית גן רווה"
    city: str  # the town; a regional council's name with ``regional``
    regional: bool = False  # the event's city is the locality its place names, else ``city``


class PaykalSettings(SourceSettings):
    site_url: str = "https://www.paykal.co.il"
    tenants: list[PaykalShop] = Field(min_length=1)
    page_size: int = Field(default=100, ge=1, le=100)
    # Undated event-category products are read only when edited this recently (sitemap lastmod).
    recent_days: int = 120
    # Category names / slugs (decoded) whose products may be events.
    event_category_words: list[str] = Field(
        default_factory=lambda: [
            "אירוע", "מופע", "הופע", "הצג", "תרבות", "קונצרט", "סרט", "פנאי", "פסטיבל", "הרצא", "ספרי",
            "event", "perform", "show", "concert", "culture", "leisure",
        ]
    )  # fmt: skip
    # Categories that are never events (tenders, fees, taxes, payments).
    skip_category_words: list[str] = Field(
        default_factory=lambda: ["מכרז", "bids", "tender", "אגר", "tax", "היטל", "תשלומ", "payment", "קנס", "ארנונ"]
    )
    # Names that are no event: a tender, a fee, rent, a subscription, a permit, a parking tag.
    not_event_words: list[str] = Field(
        default_factory=lambda: [
            "מכרז", "אגרה", "אגרת", "היטל", "תשלום", "דמי רישום", "דמי מנוי", "מנוי", "שכירות", "שכר דירה",
            "תו חני", "קנס", "גביה", "גבייה", "הזנת", "פחי אשפה", "רישיון", "חופש המידע", "טאבו", "ביטוח",
            "השכרת", "הסדר", "פיקדון", "בדיקה", "סמסטר", "קייטנ", "דוכן", "תווי שי", "כניסה לפארק",
        ]
    )  # fmt: skip
    # Events for a closed group (bereaved families, staff): not public.
    closed_words: list[str] = Field(
        default_factory=lambda: ["משפחות שכולות", "לעובדי ", "עובדי העירייה", "עובדי המועצה", "לחברי המועדון"]
    )


@dataclass
class Product:
    """One product of a shop, from the Store API row or (hidden products) its page alone."""

    shop: PaykalShop
    id: str
    url: str
    name: str
    text: str = ""  # name + description as plain text
    description: str | None = None
    categories: list[str] = field(default_factory=list)  # names
    slugs: list[str] = field(default_factory=list)  # category slugs, decoded ("music-performances")
    tags: list[str] = field(default_factory=list)
    price: Decimal | None = None
    max_price: Decimal | None = None
    in_stock: bool = True
    image: str | None = None
    lastmod: datetime | None = None
    page: str | None = None  # the product page, when already read (a hidden product)


@dataclass
class EventTab:
    """The FooEvents tab "פרטי האירוע"."""

    day: date | None = None
    start: time | None = None
    end: time | None = None
    place: str | None = None


def shop_key(url: str) -> str:
    """ "ganrave" for https://www.paykal.co.il/ganrave, "netanya" for https://netanya.paykal.co.il."""
    parts = urlsplit(url)
    path = parts.path.strip("/")
    return path.split("/")[0] if path else (parts.hostname or "").split(".")[0]


def _unescape(value: Any) -> str:
    return html.unescape(str(value or "")).strip()


def _amount(value: Any, minor: int) -> Decimal | None:
    try:
        return Decimal(str(value)) / (Decimal(10) ** minor) if value not in (None, "") else None
    except ArithmeticError:
        return None


def parse_store_row(row: dict[str, Any], shop: PaykalShop) -> Product | None:
    """A Store API product row; None without an id or link."""
    pid, url = row.get("id"), clean_str(row.get("permalink"))
    if not pid or not url:
        return None
    prices = row.get("prices") or {}
    minor = int(prices.get("currency_minor_unit") or 0)
    price_range = prices.get("price_range") or {}
    low = _amount(price_range.get("min_amount"), minor) if price_range else _amount(prices.get("price"), minor)
    high = _amount(price_range.get("max_amount"), minor) if price_range else None
    description = html_to_text(row.get("description")) or html_to_text(row.get("short_description"))
    name = _unescape(row.get("name"))
    images = [clean_str(i.get("src")) for i in row.get("images") or [] if isinstance(i, dict)]
    return Product(
        shop=shop,
        id=str(pid),
        url=url,
        name=name,
        text=f"{name}\n{description or ''}\n{html_to_text(row.get('short_description')) or ''}",
        description=description,
        categories=[_unescape(c.get("name")) for c in row.get("categories") or [] if c.get("name")],
        slugs=[unquote(str(c.get("slug") or "")) for c in row.get("categories") or [] if c.get("slug")],
        tags=[_unescape(t.get("name")) for t in row.get("tags") or [] if t.get("name")],
        price=low,
        max_price=high if high and low is not None and high > low else None,
        in_stock=row.get("is_in_stock") is not False,
        image=next((i for i in images if i), None),
    )


def parse_sitemap(xml_text: str) -> list[tuple[str, datetime | None]]:
    """(loc, lastmod) of a Yoast sitemap or sitemap index."""
    try:
        root = ET.fromstring(xml_text.strip().encode())
    except ET.ParseError:
        return []
    out = []
    for node in [*root.findall("sm:url", _NS), *root.findall("sm:sitemap", _NS)]:
        loc = clean_str(node.findtext("sm:loc", namespaces=_NS))
        mod = clean_str(node.findtext("sm:lastmod", namespaces=_NS))
        when = None
        if mod:
            try:
                when = datetime.fromisoformat(mod)
            except ValueError:
                when = None
        if loc:
            out.append((loc, when))
    return out


def _key(url: str) -> str:
    return unquote(url).lower().rstrip("/").split("://", 1)[-1].removeprefix("www.")


def text_dates(text: str) -> list[date]:
    """Distinct full dates (with a year) in ``text``, in order."""
    found: list[date] = []
    for d, m, y in _DATE.findall(text or ""):
        year = int(y) + (2000 if len(y) == 2 else 0)
        try:
            day = date(year, int(m), int(d))
        except ValueError:
            continue
        if day not in found:
            found.append(day)
    return found


def parse_tab(page_html: str) -> EventTab:
    """The FooEvents tab: "תאריך: 16/12/2026", "שעת התחלה: 17:00", "שעת סיום: 21:30", "מיקום: ..."."""
    node = LexborHTMLParser(page_html).css_first("#tab-woocommerce_events")
    tab = EventTab()
    if node is None:
        return tab
    for p in node.css("p"):
        label = clean_str((p.css_first("b") or p).text()) or ""
        value = clean_str(p.text().replace(label, "", 1)) or ""
        if label.startswith("תאריך") and "סיום" not in label:
            days = text_dates(value)
            tab.day = days[0] if days else None
        elif label.startswith("שעת התחלה") and (m := _CLOCK.search(value)):
            tab.start = time(int(m[1]), int(m[2]))
        elif label.startswith("שעת סיום") and (m := _CLOCK.search(value)):
            tab.end = time(int(m[1]), int(m[2]))
        elif label.startswith("מיקום"):
            tab.place = clean_str(value)
    return tab


def parse_hidden_page(page_html: str, url: str, shop: PaykalShop, lastmod: datetime | None) -> Product | None:
    """A product the Store API hides (only its sitemap entry names it): title, description, price, image."""
    tree = LexborHTMLParser(page_html)
    title = tree.css_first("h1.product_title") or tree.css_first("h1")
    name = clean_str(title.text()) if title else None
    if not name:
        return None
    body = tree.css_first("#tab-description") or tree.css_first(".woocommerce-product-details__short-description")
    description = clean_str(body.text(separator="\n").replace("תיאור", "", 1)) if body else None
    pid = next((c.removeprefix("postid-") for c in (tree.body.attributes.get("class") or "").split() if c.startswith("postid-")), None) if tree.body else None  # fmt: skip
    amount = tree.css_first("p.price .woocommerce-Price-amount bdi")
    figure = re.search(r"\d[\d,]*(?:\.\d+)?", amount.text()) if amount else None
    return Product(
        shop=shop,
        id=pid or _key(url).rsplit("/", 1)[-1],
        url=url,
        name=name,
        text=f"{name}\n{description or ''}",
        description=description,
        price=Decimal(figure[0].replace(",", "")) if figure else None,
        image=og_image(page_html),
        lastmod=lastmod,
        page=page_html,
    )


def _has(words: list[str], text: str) -> bool:
    folded = text.casefold()
    return any(w.casefold() in folded for w in words if w.strip())


def candidate(product: Product, s: PaykalSettings, today: date) -> bool:
    """Whether ``product`` may be an event: worth its page."""
    cats = " ".join([*product.categories, *product.slugs])
    if _has(s.skip_category_words, cats) or _has(s.not_event_words, product.name):
        return False
    if _has(s.closed_words, product.text):
        return False
    days = text_dates(product.text)
    in_events = _has(s.event_category_words, cats)
    if len(days) == 1:
        return days[0] >= today
    if days:  # a series or a course, unless an event product's FooEvents tab names its one date
        return in_events and max(days) >= today
    if not in_events:
        return False
    return product.lastmod is None or product.lastmod >= datetime.now(UTC) - timedelta(days=s.recent_days)


@cache
def _localities() -> PlaceIndex:
    return PlaceIndex(list(israeli_places(500)))


def _city(shop: PaykalShop, place: str | None) -> str:
    """The shop's town; for a regional council the locality that ends a part of the place ("בית התרבות, גבעת
    ברנר", "בית העם בית נחמיה", "בית העם באמירים"). Only a part's last words: a word search finds villages
    inside words ("בניין" -> ניין)."""
    if not shop.regional or not place:
        return shop.city
    index = _localities()
    for part in reversed(re.split(r"\s*[,،|]\s*|\s+[-–]\s+", place)):
        words = part.split()
        for n in range(min(3, len(words)), 0, -1):
            tail = " ".join(words[-n:])
            for name in (tail, tail[1:] if n == 1 and tail[:1] in "בלמה" and len(tail) > 4 else ""):
                if name and index.is_place(name) and (hits := [c for _, c in index.find(name) if _HEBREW.search(c)]):
                    return hits[0]
    return shop.city


def _text_place(text: str) -> str | None:
    m = _PLACE.search(text or "")
    return clean_str(m[1].strip(" ,.-–")) if m else None


def _text_times(text: str, day: date) -> tuple[time | None, time | None]:
    """The hour(s) written near the date in the text: "בין השעות 15:00-18:00", "בשעה 17:00"."""
    after = text
    for m in _DATE.finditer(text):
        y = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
        if (int(m[1]), int(m[2]), y) == (day.day, day.month, day.year):
            after = text[m.end() : m.end() + 120] + "\n" + text
            break
    if r := _RANGE.search(after):
        return time(int(r[1]), int(r[2])), time(int(r[3]), int(r[4]))
    if c := _CLOCK.search(after):
        return time(int(c[1]), int(c[2])), None
    return None, None


def build_event(product: Product, tab: EventTab, timezone: str) -> ScrapedEvent | None:
    """The event of a product with one date (FooEvents' or the text's); None for any other."""
    days = text_dates(product.text)
    day = tab.day or (days[0] if len(days) == 1 else None)
    if day is None:
        return None
    start_t, end_t = (tab.start, tab.end) if tab.start else _text_times(product.text, day)
    tz = zone(timezone)
    start = datetime.combine(day, start_t or time(0), tz)
    end = datetime.combine(day, end_t, tz) if start_t and end_t and end_t > start_t else None
    place = tab.place or _text_place(product.description or "")
    venue = clean_str(re.split(r"\s*[,،]\s*", place, maxsplit=1)[0]) if place else None
    tiers: list[TicketTier] = []
    if product.price and product.price > 0:
        tiers.append(TicketTier(name="כרטיס", price=product.price))
        if product.max_price:
            tiers.append(TicketTier(name="כרטיס", price=product.max_price))
    elif says_free(product.text):  # a 0 alone is no price: free only when the text says so
        tiers.append(TicketTier(name="כניסה חופשית", price=Decimal(0), is_free=True))
    else:
        tiers.extend(TicketTier(name="כרטיס", price=p) for p in text_prices(product.text))
    genres = list(dict.fromkeys(g for g in [*product.categories, *product.tags] if g))
    return ScrapedEvent(
        source=PaykalScraper.name,
        source_event_id=f"{shop_key(product.shop.url)}:{product.id}",
        url=product.url,
        title=product.name,
        description=product.description,
        start_at=start,
        end_at=end,
        time_known=start_t is not None,
        venue_name=venue,
        address=place if place and place != venue else None,
        city=_city(product.shop, place),
        source_genres=[g.lower() for g in genres],
        organizer=product.shop.name,
        image_url=product.image,
        tickets=tiers,
        is_sold_out=not product.in_stock,
        extra={"purchase_url": product.url},
    )


class PaykalScraper(BaseScraper[PaykalSettings]):
    reads_linked_urls = True
    name = "paykal"
    settings_model = PaykalSettings
    link_hosts = ("paykal.co.il",)

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s, retention = self.settings, RetentionSettings()
        today = datetime.now(zone(self.timezone)).date()
        seen: set[str] = set()
        for shop in s.tenants:
            try:
                products = await self.optional(f"{shop.url} products", self._products(shop)) or []
            except SourceBlockedError as exc:  # one shop's block never stops the others
                self.record_failure(shop.url, exc)
                continue
            seen.update(_key(p.url) for p in products)
            picked = [p for p in products if candidate(p, s, today)]
            # Nearest first: products dated in their text by that date, the undated ones after.
            picked.sort(key=lambda p: (text_dates(p.text) or [date.max])[0])
            self.log.debug("%s: %d products, %d candidates", shop.url, len(products), len(picked))
            async for event in self.stream_isolated(picked, self._event, label=lambda p: p.url):
                if is_current(event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known):
                    yield event
        linked = [u for u in dict.fromkeys(self.linked_urls) if "/product/" in u and _key(u) not in seen]
        if linked:
            shops = {shop_key(t.url): t for t in s.tenants}
            pages = [(u, shops[shop_key(u)]) for u in linked if shop_key(u) in shops]
            async for event in self.stream_isolated(pages, self._linked, label=lambda x: x[0]):
                if is_current(event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known):
                    yield event

    async def _products(self, shop: PaykalShop) -> list[Product]:
        size = self.settings.page_size

        async def fetch_page(index: int) -> tuple[list[dict[str, Any]], str | None]:
            response = await self.request(
                "GET", f"{shop.url}/wp-json/wc/store/v1/products", params={"per_page": size, "page": index + 1}
            )
            rows = response.json()
            return (rows if isinstance(rows, list) else []), response.headers.get("X-WP-Total")

        rows = await self.paginate(fetch_page, size, 100_000)  # no cap: X-WP-Total sets the last page
        products = [p for r in rows if isinstance(r, dict) and (p := parse_store_row(r, shop))]
        mods = await self.optional(f"{shop.url} sitemap", self._sitemap(shop)) or {}
        for p in products:
            p.lastmod = mods.pop(_key(p.url), (p.url, None))[1]
        cutoff = datetime.now(UTC) - timedelta(days=self.settings.recent_days)
        for url, mod in mods.values():  # hidden products, in no listing: read when edited lately
            if "/product/" in url and mod and mod >= cutoff:
                page = await self.optional(url, self.get_text(url))
                if page and (p := parse_hidden_page(page, url, shop, mod)):
                    p.categories = ["אירועים"] if parse_tab(page).day else []
                    products.append(p)
        return products

    async def _sitemap(self, shop: PaykalShop) -> dict[str, tuple[str, datetime | None]]:
        """Every product in the shop's sitemaps: its key -> (URL, lastmod)."""
        index = parse_sitemap(await self.get_text(f"{shop.url}/sitemap_index.xml"))
        out: dict[str, tuple[str, datetime | None]] = {}
        for loc, _ in index:
            if "product-sitemap" in loc:
                for url, mod in parse_sitemap(await self.get_text(loc)):
                    out[_key(url)] = (url, mod)
        return out

    async def _event(self, product: Product) -> ScrapedEvent | None:
        page = product.page or await self.get_text(product.url)
        return build_event(product, parse_tab(page), self.timezone)

    async def _linked(self, item: tuple[str, PaykalShop]) -> ScrapedEvent | None:
        url, shop = item
        page = await self.get_text(url)
        product = parse_hidden_page(page, url, shop, None)
        return build_event(product, parse_tab(page), self.timezone) if product else None
