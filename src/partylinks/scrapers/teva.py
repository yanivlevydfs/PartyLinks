"""SPNI - the Society for the Protection of Nature in Israel ("החברה להגנת הטבע", teva.org.il): its public guided
tours, hikes, birdwatching walks, family workshops and holiday breaks at its field schools, all over the country.

The site is WordPress + WooCommerce (its own theme). One page lists every upcoming activity (``listing_path``,
"/activities": ~40 cards, server-rendered, no paging): the product's page, title, subtitle, tags ("לחברים בלבד",
"מתאים לכל המשפחה", "ללא עלות, בהרשמה מראש"), artwork and first date. The Store API (``/wp-json/wc/store``) has every
product (1,178, past ones and the shop too) but no date; the sitemaps' recent products that the listing lacks carry no
date (sampled 13.12.2026), so the listing is the catalogue. Each activity's page (~40) holds every date in its date
picker (``.listbox-list_date .option``: "15.12.26 בין  12:00- 10:00", a stay "23.3.27 מ- 12:00 עד <br>24.3.27 ב- 13:00";
class ``end`` = sold out), the text, "חשוב לדעת" (region, audience, meeting point) and its categories (the breadcrumb).
Then, per date, the call the page itself makes when a date is picked (admin-ajax ``create_card_section``: product id +
the option's index, no nonce): the ticket types with the price and the members' price, and the places left. One event
per date. Members-only activities ("לחברים בלבד", the ``friends-only`` category) are not public: skipped. Courses and
class series are left out by title (``skip_title_words``).

The site gives no address and no map: the place comes from the activity's own words (its meeting point, region, title,
then text) matched to ``places`` (OSM points, measured; a place OSM lacks keeps its name and city, no pin; a town or
region alone gives its city only). A bare 0 is no price; free only when the card or title says so ("ללא עלות").
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from decimal import Decimal
from html import unescape
from typing import Any
from urllib.parse import quote, urljoin

from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, to_decimal, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

# "15.12.26 בין  12:00- 10:00" (the page writes the range end first) / "22.12.26 מ- 12:30 עד 19.1.27 ב- 15:30".
_DATE = r"(\d{1,2})\.(\d{1,2})\.(\d{2,4})"
_CLOCK = r"(\d{1,2}):(\d{2})"
_ONE_DAY = re.compile(rf"{_DATE}\s*בין\s*{_CLOCK}\s*-\s*{_CLOCK}")
_STAY = re.compile(rf"{_DATE}\s*מ-\s*{_CLOCK}\s*עד\s*{_DATE}\s*ב-\s*{_CLOCK}")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_TERM = re.compile(r"\bterm=([A-Za-z0-9%_-]+)")  # the breadcrumb's "?taxonomy=product_cat&amp;term=friends-only"


class TevaPlace(BaseModel):
    # Words of the activity's meeting point / region / title / text that name this place, first match wins.
    match: list[str]
    venue_name: str | None = None  # None: a town or region alone (its city, no venue)
    city: str
    latitude: float | None = None  # OSM, measured; none when OSM does not know the place
    longitude: float | None = None


class TevaSettings(SourceSettings):
    site_url: str = "https://www.teva.org.il"
    listing_path: str = "/activities"
    ajax_path: str = "/wp/wp-admin/admin-ajax.php"
    ajax_action: str = "create_card_section"
    organizer: str = "החברה להגנת הטבע"
    # Members-only: the card's tag and the product's category (breadcrumb ``term=``).
    members_only_tags: list[str] = Field(default_factory=lambda: ["לחברים בלבד"])
    members_only_terms: list[str] = Field(default_factory=lambda: ["friends-only"])
    # Free only when the card's tags or the title say so; a phrase that is free for members only is not.
    free_words: list[str] = Field(default_factory=lambda: ["ללא עלות", "כניסה חופשית", "חינם"])
    members_words: list[str] = Field(default_factory=lambda: ["לחברים"])
    members_price_label: str = "מחיר לחברים"
    # The product's category (breadcrumb name) -> the words our genres read.
    category_labels: dict[str, list[str]] = Field(default_factory=dict)
    # Words of the "קהל יעד" field -> labels (families -> kids).
    audience_labels: dict[str, list[str]] = Field(default_factory=dict)
    # Words of the title -> labels.
    title_labels: dict[str, list[str]] = Field(default_factory=dict)
    # A text that says the activity is no walk ("אינה כוללת טיול"): its tour labels are dropped for these.
    no_walk_phrases: list[str] = Field(default_factory=list)
    no_walk_labels: list[str] = Field(default_factory=list)
    tour_labels: list[str] = Field(default_factory=list)
    places: list[TevaPlace] = Field(default_factory=list)


@dataclass
class Card:
    slug: str
    url: str
    title: str
    subtitle: str | None
    tags: list[str]
    image: str | None


@dataclass
class DateOption:
    index: str
    start: datetime
    end: datetime | None
    sold_out: bool


@dataclass
class Product:
    product_id: str
    title: str
    subtitle: str | None
    description: str | None
    info: dict[str, str]
    categories: list[str]
    terms: list[str]
    image: str | None
    dates: list[DateOption] = field(default_factory=list)


@dataclass
class Tickets:
    tiers: list[TicketTier]
    sold_out: bool


class TevaScraper(BaseScraper[TevaSettings]):
    name = "teva"
    settings_model = TevaSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        tz = zone(self.timezone)
        cards = parse_listing(await self.get_text(s.site_url + s.listing_path), s.site_url)
        skip = [w.lower() for w in s.skip_title_words]
        wanted = [c for c in cards if not members_only(c.tags, [], s) and not any(w in c.title.lower() for w in skip)]
        self.log.debug("listed %d cards, %d public", len(cards), len(wanted))

        async def read(card: Card) -> list[ScrapedEvent]:
            product = parse_product(await self.get_text(card.url), tz)
            if product is None or members_only(card.tags, product.terms, s):
                return []
            out = []
            for option in product.dates:
                if not is_current(option.start, option.end, RetentionSettings(), self.timezone):
                    continue
                tickets = await self.optional(
                    f"tickets {product.product_id}:{option.index}", self._tickets(product.product_id, option.index)
                )
                out.append(build_event(card, product, option, tickets, s))
            return out

        # Cards come in the listing's own order (by first date): nearest first; each product's dates in order.
        async for batch in self.stream_isolated(wanted, read, lambda c: f"activity {c.slug}"):
            for event in batch:  # built from the dates in order
                yield event

    async def _tickets(self, product_id: str, index: str) -> Tickets:
        s = self.settings
        response = await self.request(
            "POST",
            s.site_url + s.ajax_path,
            data={"action": s.ajax_action, "productID": product_id, "list_date": json.dumps([index])},
        )
        return parse_tickets(response.text)


def parse_listing(page_html: str, site_url: str) -> list[Card]:
    """The activities page's cards, in page order (by first date)."""
    tree = LexborHTMLParser(page_html)
    cards: list[Card] = []
    seen: set[str] = set()
    for link in tree.css("a.arch__item[href]"):
        url = urljoin(site_url, link.attributes.get("href") or "")
        if "/product/" not in url or url in seen:
            continue
        seen.add(url)
        main = next((h for h in link.css("h2") if "second-title" not in (h.attributes.get("class") or "")), None)
        title = clean_str(unescape(main.text())) if main else None
        if not title:
            continue
        sub = link.css_first("h2.second-title")
        img = link.css_first("img")
        cards.append(
            Card(
                slug=url.rstrip("/").rsplit("/", 1)[-1],
                url=url,
                title=title,
                subtitle=clean_str(sub.text()) if sub else None,
                tags=[t for p in link.css(".tags p") if (t := clean_str(p.text()))],
                image=_absolute(img.attributes.get("src") if img else None),
            )
        )
    return cards


def members_only(tags: list[str], terms: list[str], s: TevaSettings) -> bool:
    return any(m in t for t in tags for m in s.members_only_tags) or any(t in s.members_only_terms for t in terms)


def parse_product(page_html: str, tz: tzinfo) -> Product | None:
    """One activity's page: its id, every date of its date picker, its text, info fields and categories."""
    tree = LexborHTMLParser(page_html)
    card = tree.css_first("section.section-card[data-value]")
    plain = [
        h for h in tree.css("h1") if not {"sr-only", "second-title"} & set((h.attributes.get("class") or "").split())
    ]
    title = clean_str(unescape(plain[0].text())) if plain else None
    if card is None or not title:
        return None
    sub = tree.css_first("h1.second-title")
    info: dict[str, str] = {}
    for item in tree.css(".product-import li"):
        name = item.css_first(".info-wrap .title")
        spans = item.css(".info-wrap > span")
        value = clean_str(" ".join(x.text(separator=" ") for x in spans[1:])) if len(spans) > 1 else None
        if name is not None and (key := clean_str(name.text())) and value:
            info[key] = value
    about = tree.css_first(".product-des")
    description = None
    if about is not None:
        heading = about.css_first("h2")
        if heading is not None:
            heading.decompose()
        description = html_to_text(about.inner_html)
    og = tree.css_first('meta[property="og:image"]')
    product = Product(
        product_id=str(card.attributes.get("data-value")),
        title=title,
        subtitle=clean_str(sub.text()) if sub else None,
        description=description,
        info=info,
        categories=_breadcrumb_names(tree),
        terms=sorted({unescape(m) for m in _TERM.findall(page_html)}),
        image=_absolute(og.attributes.get("content") if og else None),
    )
    seen: set[datetime] = set()
    for option in tree.css(".listbox-list_date .option"):
        parsed = parse_date_option(option, tz)
        if parsed and parsed.start not in seen:  # the picker repeats a slot now and then ("22.2.27 17:30-15:00" twice)
            seen.add(parsed.start)
            product.dates.append(parsed)
    product.dates.sort(key=lambda d: d.start)
    return product


def parse_date_option(option: LexborNode, tz: tzinfo) -> DateOption | None:
    text = clean_str(html_to_text(unescape(option.attributes.get("data-value") or option.text())) or "") or ""
    index = option.attributes.get("value")
    if not index:
        return None
    sold_out = "end" in (option.attributes.get("class") or "").split()
    if m := _STAY.search(text):
        d1, mo1, y1, h1, mi1, d2, mo2, y2, h2, mi2 = m.groups()
        start = datetime(_year(y1), int(mo1), int(d1), int(h1), int(mi1), tzinfo=tz)
        end = datetime(_year(y2), int(mo2), int(d2), int(h2), int(mi2), tzinfo=tz)
        return DateOption(index, start, end if end > start else None, sold_out)
    if m := _ONE_DAY.search(text):
        d, mo, y, h1, mi1, h2, mi2 = m.groups()
        a = datetime(_year(y), int(mo), int(d), int(h1), int(mi1), tzinfo=tz)
        b = datetime(_year(y), int(mo), int(d), int(h2), int(mi2), tzinfo=tz)
        start, end = min(a, b), max(a, b)
        return DateOption(index, start, end if end > start else None, sold_out)
    return None


def _year(text: str) -> int:
    return int(text) + 2000 if len(text) == 2 else int(text)


def parse_tickets(fragment: str) -> Tickets:
    """The ticket section of one date: each type's price (the hidden ``.price``), its members' price, places left."""
    tree = LexborHTMLParser(fragment)
    section = tree.css_first("section.type-cards")
    tiers: list[TicketTier] = []
    raw: list[tuple[str, Decimal | None, Decimal | None]] = []
    for group in tree.css(".inline-group"):
        label = group.css_first(".type-card")
        name = clean_str(label.text(separator=" ")) if label else None
        price_node = group.css_first(".price")
        price = to_decimal(price_node.text(strip=True)) if price_node else None
        club = group.css_first(".price-club-text")
        club_match = _NUMBER.search(club.text()) if club else None
        if name:
            raw.append((name, price, to_decimal(club_match.group(0)) if club_match else None))
    for name, price, club in raw:
        if price is not None:
            tiers.append(TicketTier(name=name, price=price))
        if club is not None and club != price:
            tiers.append(TicketTier(name=f"{name} - מחיר לחברים", price=club))
    max_tickets = (section.attributes.get("data-max-tickets") or "").strip() if section is not None else ""
    return Tickets(tiers=tiers, sold_out=max_tickets == "0")


def build_event(
    card: Card, product: Product, option: DateOption, tickets: Tickets | None, s: TevaSettings
) -> ScrapedEvent:
    free = _free(card, product, s)
    tiers: list[TicketTier] = []
    for tier in tickets.tiers if tickets else []:
        if tier.price is None or tier.price > 0:
            tiers.append(tier)
        elif free and "חברים" not in tier.name:  # a 0 is free only when the site says so; else no price
            tiers.append(TicketTier(name=tier.name, price=Decimal(0), is_free=True))
    prices = [t.price for t in tiers if t.price is not None]
    place = find_place(product, card, s)
    extra: dict[str, Any] = {}
    subtitle = product.subtitle or card.subtitle
    if subtitle:
        extra["subtitle"] = subtitle
    if meeting := product.info.get("נקודת מפגש"):
        extra["meeting_point"] = meeting
    return ScrapedEvent(
        source=TevaScraper.name,
        source_event_id=f"{product.product_id}:{option.start:%Y%m%d%H%M}",
        url=card.url,
        title=product.title or card.title,
        description=_description(product, subtitle),
        start_at=option.start,
        end_at=option.end,
        venue_name=place.venue_name if place else None,
        city=place.city if place else None,
        latitude=place.latitude if place else None,
        longitude=place.longitude if place else None,
        source_genres=labels(product, s),
        images=[i for i in dict.fromkeys((product.image, card.image)) if i],
        tickets=tiers,
        min_price=min(prices) if prices else None,
        max_price=max(prices) if prices else None,
        is_sold_out=option.sold_out or bool(tickets and tickets.sold_out),
        organizer=s.organizer,
        extra=extra,
    )


def _free(card: Card, product: Product, s: TevaSettings) -> bool:
    for phrase in [*card.tags, product.title, card.title]:
        if any(w in phrase for w in s.free_words) and not any(m in phrase for m in s.members_words):
            return True
    return False


def find_place(product: Product, card: Card, s: TevaSettings) -> TevaPlace | None:
    """The first place named by the meeting point, then the region, the title, the subtitle, the text."""
    texts = [
        product.info.get("נקודת מפגש"),
        product.info.get("אזור הפעילות"),
        product.title,
        product.subtitle or card.subtitle,
        product.description,
    ]
    for text in texts:
        if not text:
            continue
        for place in s.places:
            if any(m in text for m in place.match):
                return place
    return None


def labels(product: Product, s: TevaSettings) -> list[str]:
    out: list[str] = []
    for category in product.categories:
        out += s.category_labels.get(category, [])
    audience = product.info.get("קהל יעד") or ""
    for word, words in s.audience_labels.items():
        if word in audience:
            out += words
    for word, words in s.title_labels.items():
        if word in product.title:
            out += words
    if product.description and any(p in product.description for p in s.no_walk_phrases):
        out = [x for x in out if x not in s.tour_labels] + s.no_walk_labels
    return [x.lower() for x in dict.fromkeys(out)]


def _description(product: Product, subtitle: str | None) -> str | None:
    parts = [p for p in (subtitle, product.description) if p]
    details = [
        f"{k}: {v}"
        for k in ("קהל יעד", "רמת קושי", "משך הליכה", "אורך מסלול", "ציוד נדרש", "נקודת מפגש")
        if (v := product.info.get(k))
    ]
    if details:
        parts.append("\n".join(details))
    return "\n\n".join(parts) or None


def _breadcrumb_names(tree: LexborHTMLParser) -> list[str]:
    """The product's categories: the BreadcrumbList's middle items ("טיול רגיל", "נופשים")."""
    names: list[str] = []
    for script in tree.css('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.text())
        except ValueError:
            continue
        if not isinstance(data, dict) or data.get("@type") != "BreadcrumbList":
            continue
        items = data.get("itemListElement") or []
        for item in items[1:-1] if isinstance(items, list) else []:
            node = item.get("item") if isinstance(item, dict) else None
            name = clean_str(unescape(str(node.get("name")))) if isinstance(node, dict) and node.get("name") else None
            if name:
                names.append(name)
    return names


def _absolute(url: str | None) -> str | None:
    if not url or not url.startswith(("http://", "https://")):
        return None
    # Hebrew file names percent-encoded, as a browser sends them (an encoded one stays as it is).
    return quote(url, safe=":/%?=&")
