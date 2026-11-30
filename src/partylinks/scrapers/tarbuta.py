"""Tarbuta (tarbuta.com, "תרבותא") - a lecture producer's own WooCommerce shop: evening lectures, lecture series,
a conference and a few workshops in Tel Aviv, Haifa, Herzliya, Jerusalem and Modi'in (Beit Zionei America, the Tel
Aviv Museum of Art, Suzanne Dellal, Zappa, Haifa Cinematheque, Selik, UpTown...).

Every lecture is a product. The WooCommerce store API (``wc/store/v1/products``, 100 a page: one call for the
~93 products) gives the id, name, permalink, price (minor units; a variable product's ``price_range``), stock,
description and artwork. The store's product categories are no categories ("כללי" / "פורמט2" hold everything,
"גיפט קארד" is the gift card), so ``wp/v2/product`` (``_fields=id,city``) and ``wp/v2/city`` give each product's
city - the shop's own city menu (הרצליה, חיפה, ירושלים, מודיעין, תל אביב and the misspelt "תל איב").

The day, hour, hall and address are only on the product page (Elementor icon lists: "יום שני" / "22/02/2027",
"שעה 20:00" / "בית ציוני אמריקה, אולם מרתה", "דניאל פריש 1, ת״א", "מחיר ₪98.00"): one request per product. A
hall ("אולם מרתה", "(קאופמן)") is cut off so a building is one venue; ``venues`` maps the shop's spellings to
the building, its address and pin.

A series sold whole ("(3 מפגשים)", a text with "מפגש 2: ... | 15.03 שעה 20:00") is one product: it becomes one
event per meeting, at the product's venue. A meeting also sold alone (a single product at the same start and
venue) is that product's event; the others (Chaplin and Hitchcock of the Hollywood series) are only here,
without a price of their own.

Products no API lists (hidden from the catalogue) are read from the landing pages (``page-sitemap.xml``: the
lecturers' and venues' pages link them) and from other sources' links to tarbuta.com (``link_hosts``: HaMesila,
ZOA): their page gives everything but the city. robots.txt allows all but /wp-admin/ and add-to-cart links.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from html import unescape
from typing import Any
from urllib.parse import unquote, urlsplit

from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, og_image, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_DAY = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")
_HOUR = re.compile(r"שעה\s*(\d{1,2}):(\d{2})")
_AMOUNT = re.compile(r"(\d[\d,]*(?:\.\d+)?)")
_PRODUCT_PATH = re.compile(r"^/product/([^/?#]+)/?$")
_PRODUCT_LINK = re.compile(r"https?://(?:www\.)?tarbuta\.com/product/([^/\"'#?\s<>]+)")
_HALL = re.compile(r"\s*(?:[,\-–]\s*)?אולם\s+\S+\s*$")  # "בית ציוני אמריקה, אולם מרתה" -> the building
_ROOM = re.compile(r"\s*\([^()]*\)\s*$")  # "מוזיאון תל אביב לאמנות (קאופמן)"
_MEETINGS = re.compile(r"\s*\(\s*\d+\s*מפגשים\s*\)\s*")  # "(4 מפגשים)" in a series' name
# "מפגש 2: צ'רלי צ'פלין | האיש שהצחיק את העולם | 15.03 שעה 20:00" (":" or a dash after the number)
_MEETING = re.compile(
    r"מפגש\s*(\d+)\s*[:\-–]\s*(.+?)\s*\|\s*(\d{1,2})\.(\d{1,2})(?:\.\d{2,4})?\s*(?:\|\s*)?שעה\s*(\d{1,2}):(\d{2})"
)


class Place(BaseModel):
    venue_name: str
    address: str | None = None
    city: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class TarbutaSettings(SourceSettings):
    site_url: str = "https://tarbuta.com"
    products_path: str = "/wp-json/wc/store/v1/products"
    product_terms_path: str = "/wp-json/wp/v2/product"
    cities_path: str = "/wp-json/wp/v2/city"
    page_sitemap_path: str = "/page-sitemap.xml"
    per_page: int = Field(100, ge=1, le=100)
    max_pages: int = Field(20, ge=1)
    # Product types and categories that are no lecture (the gift card).
    skip_types: list[str] = Field(default_factory=lambda: ["pw-gift-card"])
    skip_categories: list[str] = Field(default_factory=lambda: ["גיפט קארד"])
    # The shop's city terms -> our city (its misspellings); a term here mapped to "" is no place (Zoom).
    city_names: dict[str, str] = Field(default_factory=dict)
    # The shop's venue line (hall cut off, ״ -> ") -> the building.
    venues: dict[str, Place] = Field(default_factory=dict)
    # Title words -> the categories declared for it; a title with none is a lecture.
    title_labels: dict[str, list[str]] = Field(default_factory=dict)
    default_labels: list[str] = Field(default_factory=lambda: ["הרצאה"])
    organizer: str = "תרבותא"


@dataclass
class PageFacts:
    """What a product page says: the day, hour, hall, address and price (and its own title / artwork / text,
    for a product no API lists)."""

    url: str
    day: date | None = None
    hour: tuple[int, int] | None = None
    venue: str | None = None
    address: str | None = None
    prices: list[Decimal] = field(default_factory=list)
    title: str | None = None
    lecturer: str | None = None
    image: str | None = None
    description: str | None = None
    product_id: str | None = None
    sold_out: bool = False


class TarbutaScraper(BaseScraper[TarbutaSettings]):
    name = "tarbuta"
    settings_model = TarbutaSettings
    link_hosts = ("tarbuta.com",)

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        products = await self.paginate(self._products_page, s.per_page, s.max_pages)
        products = [p for p in products if keep_product(p, s)]
        cities = await self.optional("cities", self._cities())
        by_slug = {str(p.get("slug") or ""): p for p in products}
        urls = [str(p.get("permalink") or "") for p in products if str(p.get("permalink") or "").startswith("http")]
        extra = [u for u in await self._hidden_product_urls() if product_slug(u) not in by_slug]
        self.log.debug("%d products, %d more from landing pages and links", len(urls), len(extra))

        async def read(url: str) -> PageFacts | None:
            return parse_page(await self.get_text(url), url)

        facts: dict[str, PageFacts] = {}
        async for fact in self.stream_isolated([*urls, *extra], read, lambda u: f"product page {u}"):
            facts[product_slug(fact.url) or fact.url] = fact

        events: list[ScrapedEvent] = []
        series: list[tuple[dict[str, Any] | None, PageFacts]] = []
        for slug, fact in facts.items():
            product = by_slug.get(slug)
            try:
                if product is not None and is_series(product):
                    # a course's meetings lose the series' name ("קורס ..."): skip by the series' own name
                    name = str(product.get("name") or "").casefold()
                    if not any(w.strip() and w.casefold() in name for w in s.skip_title_words):
                        series.append((product, fact))
                    continue
                event = build_event(product, fact, (cities or {}).get(str((product or {}).get("id"))), s, self.timezone)
            except Exception as exc:  # noqa: BLE001 - one odd product never drops the others
                self.record_failure(f"product {slug}", exc)
                continue
            if event:
                events.append(event)
        sold_alone = {(e.start_at, e.venue_name) for e in events}
        for product, fact in series:
            try:
                meetings = series_events(
                    product or {}, fact, (cities or {}).get(str((product or {}).get("id"))), s, self.timezone
                )
            except Exception as exc:  # noqa: BLE001
                self.record_failure(f"series {fact.url}", exc)
                continue
            events += [m for m in meetings if (m.start_at, m.venue_name) not in sold_alone]
        events.sort(key=lambda e: (e.start_at or datetime.max.replace(tzinfo=zone(self.timezone)), e.source_event_id))
        for event in events:  # nearest first
            if is_current(
                event.start_at, event.end_at, RetentionSettings(), self.timezone, time_known=event.time_known
            ):
                yield event

    async def _products_page(self, index: int) -> tuple[list[dict[str, Any]], int | None]:
        rows = await self.get_json(
            self.settings.site_url + self.settings.products_path,
            params={"per_page": self.settings.per_page, "page": index + 1},
        )
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else [], None

    async def _cities(self) -> dict[str, str]:
        """Product id -> its city term's name (the shop's city menu)."""
        s = self.settings
        terms = await self.get_json(s.site_url + s.cities_path, params={"per_page": 100, "_fields": "id,name"})
        names = {
            str(t.get("id")): clean_str(unescape(str(t.get("name") or ""))) or ""
            for t in terms if isinstance(t, dict)
        }  # fmt: skip
        out: dict[str, str] = {}
        for page in range(1, s.max_pages + 1):
            rows = await self.get_json(
                s.site_url + s.product_terms_path, params={"per_page": 100, "page": page, "_fields": "id,city"}
            )
            rows = [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
            for row in rows:
                ids = [str(i) for i in row.get("city") or [] if str(i) in names]
                if ids:
                    out[str(row.get("id"))] = names[ids[0]]
            if len(rows) < 100:
                break
        return out

    async def _hidden_product_urls(self) -> list[str]:
        """Product pages the landing pages and other sources link (a product hidden from the catalogue)."""
        s = self.settings
        found: dict[str, str] = {}
        for url in self.linked_urls:
            slug = product_slug(url)
            if slug:
                found.setdefault(slug, f"{s.site_url}/product/{slug}/")
        sitemap = await self.optional("page sitemap", self.get_text(s.site_url + s.page_sitemap_path))
        pages = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", sitemap or "")
        for page in pages:
            html = await self.optional(f"landing page {page}", self.get_text(page))
            for slug in product_links(html or ""):
                found.setdefault(slug, f"{s.site_url}/product/{slug}/")
        return list(found.values())


def keep_product(product: dict[str, Any], s: TarbutaSettings) -> bool:
    if str(product.get("type") or "") in s.skip_types:
        return False
    names = {
        clean_str(unescape(str(c.get("name") or ""))) for c in product.get("categories") or [] if isinstance(c, dict)
    }
    return not names & set(s.skip_categories)


def product_slug(url: str) -> str | None:
    """The product's slug in a tarbuta.com product link (decoded), else None."""
    parts = urlsplit(url)
    if not parts.netloc.lower().removeprefix("www.").endswith("tarbuta.com"):
        return None
    match = _PRODUCT_PATH.match(parts.path)
    return unquote(match.group(1)) if match else None


def product_links(html: str) -> list[str]:
    """The product slugs a page links, in page order (decoded)."""
    return list(dict.fromkeys(unquote(m) for m in _PRODUCT_LINK.findall(html)))


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("״", '"').replace("׳", "'")).strip()


def parse_page(html: str, url: str) -> PageFacts:
    """A product page's facts: the desktop icon lists (the mobile copies repeat them) and the page's meta."""
    tree = LexborHTMLParser(html)
    facts = PageFacts(url=url)
    widgets = tree.css(".elementor-widget-icon-list")
    desktop = [w for w in widgets if "elementor-hidden-mobile" in (w.attributes.get("class") or "")]
    groups = [
        [_norm(x.text(separator=" ", strip=True)) for x in w.css(".elementor-icon-list-text")]
        for w in (desktop or widgets)
    ]
    venue_group = -1
    for index, items in enumerate(groups):
        for position, item in enumerate(items):
            if facts.day is None and (day := _DAY.search(item)):
                try:
                    facts.day = date(int(day.group(3)), int(day.group(2)), int(day.group(1)))
                except ValueError:
                    pass
            elif facts.hour is None and (hour := _HOUR.match(item)):
                facts.hour = (int(hour.group(1)), int(hour.group(2)))
                if position + 1 < len(items) and items[position + 1]:
                    facts.venue = items[position + 1]
                    venue_group = index
            elif item.startswith("מחיר"):
                facts.prices = amounts(item)
    if venue_group >= 0 and venue_group + 1 < len(groups):
        nxt = " ".join(groups[venue_group + 1]).strip()
        if nxt and not nxt.startswith("מחיר"):
            facts.address = nxt
    headings = [_norm(h.text(strip=True)) for h in tree.css("h2.elementor-heading-title")]
    title = _meta(tree, "og:image:alt") or (headings[0] if headings else None)
    facts.title = clean_str(unescape(title)) if title else None
    if facts.title and facts.title in headings:
        after = headings.index(facts.title) + 1
        facts.lecturer = headings[after] if after < len(headings) and len(headings[after]) < 60 else None
    facts.image = og_image(html)
    facts.description = clean_str(unescape(_meta(tree, "og:description") or "")) or None
    button = tree.css_first('[name="add-to-cart"]')
    facts.product_id = (button.attributes.get("value") if button is not None else None) or None
    facts.sold_out = tree.css_first(".product.outofstock, .stock.out-of-stock") is not None
    return facts


def _meta(tree: LexborHTMLParser, prop: str) -> str | None:
    node = tree.css_first(f'meta[property="{prop}"]')
    return node.attributes.get("content") if node is not None else None


def amounts(text: str) -> list[Decimal]:
    """The shekel amounts in a price line ("מחיר ₪330.00–₪590.00 ..."), without the 0s (a 0 is no price)."""
    out: list[Decimal] = []
    for raw in _AMOUNT.findall(text.split("טווח")[0]):
        try:
            value = Decimal(raw.replace(",", ""))
        except InvalidOperation:
            continue
        if value > 0:
            out.append(value)
    return out


def api_prices(product: dict[str, Any]) -> list[Decimal]:
    """The store API's price (or a variable product's range), in shekels; a 0 is no price."""
    prices = product.get("prices") if isinstance(product.get("prices"), dict) else {}
    try:
        scale = Decimal(10) ** int(prices.get("currency_minor_unit") or 2)
    except (TypeError, ValueError):
        return []
    rng = prices.get("price_range") if isinstance(prices.get("price_range"), dict) else {}
    out: list[Decimal] = []
    for raw in (rng.get("min_amount"), rng.get("max_amount")) if rng else (prices.get("price"),):
        try:
            value = Decimal(str(raw)) / scale
        except (InvalidOperation, TypeError):
            continue
        if value > 0:
            out.append(value)
    return sorted(set(out))


def is_series(product: dict[str, Any]) -> bool:
    """A series sold whole: "(N מפגשים)" in the name or a second dated meeting in the text."""
    text = html_to_text(str(product.get("description") or "")) or ""
    return bool(_MEETINGS.search(unescape(str(product.get("name") or "")))) or len(_MEETING.findall(text)) >= 2


def place_of(venue: str | None, address: str | None, city: str | None, s: TarbutaSettings) -> Place:
    """The building (hall cut off) with its address, city and pin from ``venues``."""
    raw = _norm(venue or "")
    building = _ROOM.sub("", _HALL.sub("", raw)).strip(" ,-–") or raw
    known = {_norm(k): v for k, v in s.venues.items()}
    place = known.get(building) or known.get(raw)
    city_name = s.city_names.get(city or "", city) if city else None
    if place:
        return Place(
            venue_name=place.venue_name,
            address=place.address or address,
            city=city_name or place.city,
            latitude=place.latitude,
            longitude=place.longitude,
        )
    return Place(venue_name=building or s.organizer, address=address, city=city_name)


def labels_for(title: str, s: TarbutaSettings) -> list[str]:
    found = [label for word, labels in s.title_labels.items() if word in title for label in labels]
    return list(dict.fromkeys(found or s.default_labels))


def build_event(
    product: dict[str, Any] | None, facts: PageFacts, city: str | None, s: TarbutaSettings, timezone: str
) -> ScrapedEvent | None:
    """One lecture product (API row + page) -> its event; None without a day and hour or for a non-place."""
    if facts.day is None or facts.hour is None or (city and s.city_names.get(city) == ""):
        return None
    product = product or {}
    title = clean_str(unescape(str(product.get("name") or ""))) or facts.title
    url = str(product.get("permalink") or facts.url)
    if not title or not url.startswith("http"):
        return None
    tz = zone(timezone)
    start = datetime(facts.day.year, facts.day.month, facts.day.day, *facts.hour, tzinfo=tz)
    place = place_of(facts.venue, facts.address, city, s)
    prices = api_prices(product) if product else facts.prices
    images = [
        str(i["src"])
        for i in product.get("images") or []
        if isinstance(i, dict) and str(i.get("src") or "").startswith("http")
    ] or ([facts.image] if facts.image else [])
    description = html_to_text(str(product.get("description") or "")) if product else facts.description
    tickets = [TicketTier(name="כרטיס", price=p) for p in prices]
    sold_out = (product.get("is_in_stock") is False) if product else facts.sold_out
    return ScrapedEvent(
        source=TarbutaScraper.name,
        source_event_id=str(product.get("id") or facts.product_id or product_slug(url) or url),
        url=url,
        title=title,
        description=description,
        start_at=start,
        time_known=True,
        venue_name=place.venue_name,
        address=place.address,
        city=place.city,
        latitude=place.latitude,
        longitude=place.longitude,
        source_genres=[g.lower() for g in labels_for(title, s)],
        artists=[facts.lecturer] if facts.lecturer else [],
        organizer=s.organizer,
        images=images,
        tickets=tickets,
        min_price=min(prices, default=None),
        max_price=max(prices, default=None),
        is_sold_out=sold_out,
        extra={"purchase_url": url},
    )


def series_events(
    product: dict[str, Any], facts: PageFacts, city: str | None, s: TarbutaSettings, timezone: str
) -> list[ScrapedEvent]:
    """A series sold whole -> one event per meeting ("מפגש 2: <title> | 15.03 שעה 20:00"), at the series'
    venue, in the year that keeps the meetings in order from the first; without a meeting list, the series as
    one event on its page's day."""
    text = html_to_text(str(product.get("description") or "")) or ""
    matches = list(_MEETING.finditer(text))
    base = build_event(product, facts, city, s, timezone)
    if base is None or len(matches) < 2:
        return [base] if base else []
    series = _MEETINGS.sub(" ", base.title).strip()
    tz = zone(timezone)
    last = facts.day or date.today()  # build_event gave an event: the page has its day
    year = last.year
    total = base.min_price
    out: list[ScrapedEvent] = []
    for index, match in enumerate(matches):
        number, name, dd, mm, hh, mi = match.groups()
        try:
            day = date(year, int(mm), int(dd))
            if day < last and (last - day).days > 60:  # December -> January
                year += 1
                day = date(year, int(mm), int(dd))
        except ValueError:
            continue
        last = day
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[match.end() : end].strip()
        note = f'המפגש הוא חלק מהסדרה "{series}" ({len(matches)} מפגשים)'
        note += f", הנמכרת במלואה ב-₪{total:.0f}." if total else ", הנמכרת במלואה."
        meeting = _norm(name).replace(" | ", " – ").strip(" |")
        # "צ'רלי צ'פלין – האיש שהצחיק את העולם" stands alone; "טוקיו" / "אהבה" needs the series' name
        title = meeting if len(meeting.split()) >= 3 else f"{series}: {meeting}"
        out.append(
            ScrapedEvent.model_validate(
                {
                    **base.model_dump(),
                    "source_event_id": f"{base.source_event_id}-m{number}",
                    "url": f"{base.url}#meeting-{number}",
                    "title": title,
                    "description": f"{body}\n\n{note}" if body else note,
                    "start_at": datetime(day.year, day.month, day.day, int(hh), int(mi), tzinfo=tz),
                    "source_genres": [g.lower() for g in labels_for(title, s)],
                    "tickets": [],
                    "min_price": None,
                    "max_price": None,
                    "extra": {"purchase_url": str(base.url), "series_price": str(total) if total else None},
                }
            )
        )
    return out
