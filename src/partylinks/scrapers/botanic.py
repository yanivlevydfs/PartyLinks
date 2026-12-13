"""The Jerusalem Botanical Garden (botanic.co.il, "הגן הבוטני האוניברסיטאי ירושלים"), Givat Ram: the garden's own
workshops (Japanese crafts, candles, kintsugi), botanical tours in the garden and around the country, its monthly
bloom tours with the curators, study days and the yearly bonsai conference and exhibition.

The site is WordPress + WooCommerce + JetEngine. Two places hold dated activities:

* **Products** (workshops, tours, conferences, courses): the WooCommerce Store API
  (``/wp-json/wc/store/v1/products``, 100 a page, every page) lists them all with the date in the name
  ("סדנת איקבנה29.01.27⠀"), the price (minor units), the text and the pictures. Names from today on are read; each
  product page once for its own fields: "תאריך" ("יום שני, 15.02.2027"), "יום ושעות" ("יום שני 16:00-09:00": the
  range written right to left, so start = the earlier clock), "מיקום" ("הגן הבוטני", "עין גדי וצפון ים המלח",
  "ZOOM ...") and "עלות השתתפות". Instalment products ("תשלום | ..."), multi-meeting courses ("קורס"), guide
  trainings ("השתלמות": licensed guides only) and online lectures are left out.
* **Event posts** (``/events/``, the "מה קורה בגן" grid): a card's date ("22/12/2026", "23-27/4/2027",
  "17/11/26 - 31/1/27") and hours ("22:00-17:00"); each post's page once for its text, picture and place. A post
  without a date may list its own sessions ("יום שני | 14/12/26 | 14:30" + "name | guide": the bloom tours), one
  event each; a span of up to ``max_span_days`` is one event a day; a longer one (a season-long light show sold by
  the box offices) is left out. A card that repeats a product (same day, same words) is left to the product.

Places: the garden (config point, OSM) unless the place field / text names one of ``places``; an off-site tour whose
meeting point is only sent on WhatsApp keeps its locality and no pin. Free only in the site's own words.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from html import unescape
from typing import Any

from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, is_site_logo, og_image, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.text_prices import says_free

# "29.01.27" in a product's name, "15.02.2027" in its date field.
_DOTTED = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})(?![\d.])")
# "22/12/2026", "17/11/26", "23-27/4/2027" (a span inside one month).
_SLASHED = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?![\d/])")
_DAY_SPAN = re.compile(r"(?<![\d/-])(\d{1,2})\s*-\s*(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?![\d/])")
_CLOCK = re.compile(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])")
# A session line of a post: "יום שני | 14/12/26 | 14:30".
_SESSION = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})\s*\|\s*([01]?\d|2[0-3]):([0-5]\d)")
# "משך כל סיור כשעה וחצי", "משך הסיור: כשעתיים".
_LENGTH = re.compile(r"משך[^:\n]{0,20}:?\s*כ?(שעה וחצי|שעתיים וחצי|שעתיים|שלוש שעות|שעה)")
_LENGTH_HOURS = {"שעה": 1.0, "שעה וחצי": 1.5, "שעתיים": 2.0, "שעתיים וחצי": 2.5, "שלוש שעות": 3.0}
_PRICE = re.compile(r"(\d{1,4})\s*(?:₪|ש\"ח|ש״ח|שח)")
_HEBREW_WORD = re.compile(r"[א-ת]{2,}")
_BLANK = "⠀"  # the braille blank the site puts after a product's date


class Place(BaseModel):
    match: list[str]
    venue_name: str
    city: str
    address: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class BotanicSettings(SourceSettings):
    site_url: str = "https://www.botanic.co.il"
    store_path: str = "/wp-json/wc/store/v1/products"
    events_path: str = "/events/"
    page_size: int = 100
    max_pages: int = 30  # a stop for a broken paging, not a cap: the store has ~200 products
    # Product names with these words are no event of their own: instalments, courses, guide trainings.
    skip_title_words: list[str] = Field(default_factory=lambda: ["תשלום", "קורס", "השתלמות"])
    # A place field naming these is an online lecture.
    online_words: list[str] = Field(default_factory=lambda: ["zoom", "זום", "אונליין", "online"])
    # A post's span longer than this is a season-long show (sold by the box offices), not one event a day.
    max_span_days: int = 14
    # Title word -> the word our genres read (first match wins; the product's category is no kind: tours sit in
    # "סדנאות" too).
    kinds: list[tuple[str, str]] = Field(default_factory=list)
    default_kind: str | None = None
    places: list[Place] = Field(default_factory=list)
    venue_name: str
    address: str
    city: str
    latitude: float | None = None
    longitude: float | None = None


@dataclass
class Product:
    id: str
    title: str
    day: date
    url: str
    text: str
    price: Decimal | None
    images: list[str]


@dataclass
class Card:
    post_id: str
    title: str
    url: str
    dates: str
    hours: str


@dataclass
class Fields:
    day: date | None = None
    hours: str = ""
    place: str = ""
    price_line: str = ""
    lecturer: str = ""


@dataclass
class Occurrence:
    key: str
    title: str
    start: datetime
    end: datetime | None
    time_known: bool
    extra_text: str = ""
    kinds: list[str] = field(default_factory=list)


class BotanicScraper(BaseScraper[BotanicSettings]):
    name = "botanic"
    settings_model = BotanicSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        tz = zone(self.timezone)
        today = datetime.now(tz).date()
        retention = RetentionSettings()
        products: list[Product] = []
        for page in range(1, s.max_pages + 1):
            rows = await self.get_json(s.site_url + s.store_path, params={"per_page": s.page_size, "page": page})
            if not isinstance(rows, list) or not rows:
                break
            for row in rows:
                product = parse_product(row, s, today)
                if product is not None:
                    products.append(product)
            if len(rows) < s.page_size:
                break
        products.sort(key=lambda p: p.day)

        async def read_product(product: Product) -> list[ScrapedEvent]:
            html = await self.get_text(product.url)
            return product_events(product, html, s, self.timezone)

        seen: list[tuple[date, frozenset[str]]] = []
        async for events in self.stream_isolated(products, read_product, lambda p: f"product {p.id}"):
            for event in events:
                if event.start_at is not None:
                    seen.append((event.start_at.date(), words(event.title)))
                if is_current(event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known):
                    yield event

        listing = await self.optional("events page", self.get_text(s.site_url + s.events_path))
        cards = [c for c in event_cards(listing or "") if not skipped(c.title, s)]

        async def read_post(card: Card) -> list[ScrapedEvent]:
            html = await self.get_text(card.url)
            return post_events(card, html, s, self.timezone, today, seen)

        async for events in self.stream_isolated(cards, read_post, lambda c: f"event {c.post_id}"):
            for event in events:
                if is_current(event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known):
                    yield event


def skipped(title: str, s: BotanicSettings) -> bool:
    low = title.lower()
    return any(w.lower() in low for w in s.skip_title_words)


def words(title: str) -> frozenset[str]:
    return frozenset(_HEBREW_WORD.findall(title))


def same_words(a: frozenset[str], b: frozenset[str]) -> bool:
    """Two titles of one activity: all but at most one Hebrew word of the shorter one shared (at least two)."""
    shorter = min(len(a), len(b))
    return shorter >= 2 and len(a & b) >= max(2, shorter - 1)


def clean_title(name: str) -> str:
    """A product's name without its date and the blank after it: "סדנת איקבנה29.01.27⠀" -> "סדנת איקבנה"."""
    text = _DOTTED.sub(" ", unescape(name).replace(_BLANK, " "))
    return clean_str(re.sub(r"\s+", " ", text).strip(" |–-")) or ""


def _year(value: str) -> int:
    return int(value) + 2000 if len(value) == 2 else int(value)


def _date(day: str, month: str, year: str) -> date | None:
    try:
        return date(_year(year), int(month), int(day))
    except ValueError:
        return None


def parse_product(row: Any, s: BotanicSettings, today: date) -> Product | None:
    """A Store API product with a date from today on; None for one that is no event (course, instalment, past)."""
    if not isinstance(row, dict):
        return None
    name = unescape(str(row.get("name") or ""))
    found = _DOTTED.search(name)
    if not found or skipped(name, s):
        return None
    day = _date(*found.groups())
    url = row.get("permalink")
    if day is None or day < today or not isinstance(url, str):
        return None
    prices = row.get("prices") if isinstance(row.get("prices"), dict) else {}
    price = _minor_price(prices)
    text = html_to_text(str(row.get("description") or "")) or html_to_text(str(row.get("short_description") or ""))
    images = [i["src"] for i in row.get("images") or [] if isinstance(i, dict) and isinstance(i.get("src"), str)]
    return Product(
        id=str(row.get("id")),
        title=clean_title(name),
        day=day,
        url=url,
        text=(text or "").strip(),
        price=price,
        images=[i for i in images if not is_site_logo(i)],
    )


def _minor_price(prices: dict[str, Any]) -> Decimal | None:
    """The product's price in shekels; a bare 0 is no price."""
    try:
        raw = Decimal(str(prices.get("price") or "0"))
        unit = int(prices.get("currency_minor_unit") or 0)
    except (ArithmeticError, ValueError):
        return None
    price = raw / (Decimal(10) ** unit)
    return price if price > 0 else None


def page_lines(html: str) -> list[str]:
    tree = LexborHTMLParser(html)
    for node in tree.css("script, style, header, footer, nav"):
        node.decompose()
    body = tree.body
    if body is None:
        return []
    return [line for raw in body.text(separator="\n").split("\n") if (line := " ".join(raw.split()))]


_LABELS = {
    "תאריך": "day",
    "תאריך פתיחה": "day",
    "יום ושעות": "hours",
    "מיקום": "place",
    "מרצה": "lecturer",
    "עלות השתתפות": "price_line",
}


def product_fields(html: str) -> Fields:
    """The product page's labelled fields: a "label -" line and its value on the next line (or "label - value")."""
    out = Fields()
    lines = page_lines(html)
    for i, line in enumerate(lines):
        label, _, value = line.partition(" -")
        key = _LABELS.get(label.strip().rstrip("-–").strip())
        if key is None:
            continue
        value = value.strip(" -–") or (lines[i + 1] if i + 1 < len(lines) else "")
        if key == "day" and out.day is None:
            m = _DOTTED.search(value)
            out.day = _date(*m.groups()) if m else None
        elif key == "lecturer" and not out.lecturer and label.strip() == "מרצה":
            out.lecturer = lines[i + 1] if i + 1 < len(lines) and not value else value
        elif key in ("hours", "place", "price_line") and not getattr(out, key):
            setattr(out, key, value)
    return out


def clock_range(text: str) -> tuple[time | None, time | None]:
    """The earlier and later clock of a range ("16:00-09:00" is 09:00 to 16:00: written right to left)."""
    clocks = sorted(time(int(h), int(m)) for h, m in _CLOCK.findall(text))
    if not clocks:
        return None, None
    return clocks[0], (clocks[-1] if len(clocks) > 1 and clocks[-1] > clocks[0] else None)


def text_length(text: str) -> timedelta | None:
    m = _LENGTH.search(text)
    return timedelta(hours=_LENGTH_HOURS[m.group(1)]) if m else None


def resolve_place(place: str, text: str, s: BotanicSettings) -> Place | None:
    """The configured place the place field names (a post has none: its text); None = the garden or unknown."""
    source = place or text
    for p in s.places:
        if any(m in source for m in p.match):
            return p
    return None


def kinds_of(title: str, s: BotanicSettings, opening: str = "") -> list[str]:
    """The kind the title names, else the text's opening line ("סיורים בוטנים ברחבי הארץ"), else the default."""
    for source in (title, opening):
        for word, label in s.kinds:
            if word in source:
                return [label]
    return [s.default_kind] if s.default_kind else []


def build_event(
    key: str,
    title: str,
    url: str,
    start: datetime,
    end: datetime | None,
    time_known: bool,
    text: str,
    place_field: str,
    images: list[str],
    tiers: list[TicketTier],
    kinds: list[str],
    s: BotanicSettings,
) -> ScrapedEvent:
    place = resolve_place(place_field, text, s)
    off_site = place is None and bool(place_field) and "הגן הבוטני" not in place_field
    prices = [t.price for t in tiers if t.price is not None and not t.is_free]
    return ScrapedEvent(
        source=BotanicScraper.name,
        source_event_id=key,
        url=url,
        title=title,
        description=text or None,
        start_at=start,
        end_at=end,
        time_known=time_known,
        venue_name=place.venue_name if place else (place_field if off_site else s.venue_name),
        address=(place.address if place else None) if (place or off_site) else s.address,
        city=place.city if place else (None if off_site else s.city),
        latitude=place.latitude if place else (None if off_site else s.latitude),
        longitude=place.longitude if place else (None if off_site else s.longitude),
        source_genres=[k.lower() for k in kinds],
        organizer="הגן הבוטני האוניברסיטאי ירושלים",
        images=images,
        tickets=tiers,
        min_price=min(prices, default=None),
        max_price=max(prices, default=None),
        extra={"purchase_url": url},
    )


def product_tiers(product: Product, fields: Fields) -> list[TicketTier]:
    line = fields.price_line
    m = _PRICE.search(line)
    if m and int(m.group(1)) > 0:
        return [TicketTier(name="כרטיס", price=Decimal(m.group(1)))]
    if says_free(line):
        return [TicketTier(name="ללא עלות", price=Decimal(0), is_free=True)]
    if product.price:
        return [TicketTier(name="כרטיס", price=product.price)]
    return []


def product_events(product: Product, html: str, s: BotanicSettings, timezone: str) -> list[ScrapedEvent]:
    """One product page -> its one dated event; [] for an online lecture."""
    fields = product_fields(html)
    if any(w in fields.place.lower() for w in s.online_words):
        return []
    tz = zone(timezone)
    day = fields.day or product.day
    first, last = clock_range(fields.hours)
    start = datetime.combine(day, first or time.min, tz)
    end = datetime.combine(day, last, tz) if first and last else None
    text = product.text
    if fields.lecturer:
        text = f"{text}\n\nמרצה: {fields.lecturer}".strip()
    image = og_image(html)
    images = product.images or ([image] if image and not is_site_logo(image) else [])
    return [
        build_event(
            f"p{product.id}-{start:%Y%m%d%H%M}",
            product.title,
            product.url,
            start,
            end,
            first is not None,
            text,
            fields.place,
            images[:4],
            product_tiers(product, fields),
            kinds_of(product.title, s, product.text.split("\n")[0][:80]),
            s,
        )
    ]


def _field_texts(node: LexborNode) -> list[str]:
    return [" ".join(f.text().split()) for f in node.css(".jet-listing-dynamic-field__content")]


def event_cards(html: str) -> list[Card]:
    """The /events/ page's event-post cards (links to /events/<slug>/), one per post."""
    tree = LexborHTMLParser(html)
    cards: dict[str, Card] = {}
    for item in tree.css(".jet-listing-grid__item"):
        post_id = item.attributes.get("data-post-id") or ""
        link = item.css_first("a[href*='/events/']")
        heading = item.css_first("h1, h2, h3, h4")
        if not post_id or link is None or heading is None or post_id in cards:
            continue
        title = clean_str(" ".join(heading.text().split()))
        if not title:
            continue
        texts = _field_texts(item)
        dates = next((t for t in texts if _SLASHED.search(t) or _DAY_SPAN.search(t)), "")
        hours = next((t for t in texts if t != dates and len(_CLOCK.findall(t)) >= 1 and len(t) < 30), "")
        cards[post_id] = Card(post_id, title, unescape(link.attributes.get("href") or ""), dates, hours)
    return list(cards.values())


def card_days(dates: str, today: date, max_span: int) -> list[date]:
    """The days of a card's date field: one day, a span inside a month ("23-27/4/2027") or "a - b"."""
    span = _DAY_SPAN.search(dates)
    if span:
        first = _date(span.group(1), span.group(3), span.group(4))
        last = _date(span.group(2), span.group(3), span.group(4))
    else:
        found = [_date(*m) for m in _SLASHED.findall(dates)]
        days = [d for d in found if d]
        if not days:
            return []
        first, last = days[0], days[-1]
    if first is None or last is None or last < first or (last - first).days + 1 > max_span:
        return []
    return [first + timedelta(days=n) for n in range((last - first).days + 1) if first + timedelta(days=n) >= today]


def post_text(html: str) -> str:
    """The post's own text: its JetEngine content field (the card fields and page chrome left out)."""
    tree = LexborHTMLParser(html)
    best = ""
    for node in tree.css(".jet-listing-dynamic-field__content"):
        if node.html and len(node.text()) > len(best):
            best = node.html
    return (html_to_text(best) or "").strip() if best else ""


def program_clocks(lines: list[str]) -> tuple[time | None, time | None]:
    """A study day's programme: the gathering's clock ("8:00 - 8:30 | התכנסות") and the end ("16:30 | סיום")."""
    start = end = None
    for line in lines:
        if start is None and "התכנסות" in line:
            start, _ = clock_range(line)
        if "סיום" in line:
            clocks = _CLOCK.findall(line)
            if clocks:
                end = time(int(clocks[-1][0]), int(clocks[-1][1]))
    return start, (end if start and end and end > start else None)


def post_events(
    card: Card, html: str, s: BotanicSettings, timezone: str, today: date, seen: list[tuple[date, frozenset[str]]]
) -> list[ScrapedEvent]:
    """One event post -> one event per day of its card's date, or per session line it lists."""
    tz = zone(timezone)
    lines = page_lines(html)
    text = post_text(html)
    image = og_image(html)
    images = [image] if image and not is_site_logo(image) else []
    tiers = [TicketTier(name="ללא עלות", price=Decimal(0), is_free=True)] if says_free(text) else []
    kinds = kinds_of(card.title, s)
    out: list[Occurrence] = []
    days = card_days(card.dates, today, s.max_span_days)
    if days:
        first, last = clock_range(card.hours)
        if first is None and len(days) == 1:
            first, last = program_clocks(lines)
        for day in days:
            start = datetime.combine(day, first or time.min, tz)
            end = datetime.combine(day, last, tz) if first and last else None
            out.append(Occurrence(f"e{card.post_id}-{start:%Y%m%d%H%M}", card.title, start, end, first is not None))
    elif not card.dates:
        length = text_length("\n".join(lines))
        for i, line in enumerate(lines):
            m = _SESSION.search(line)
            if not m:
                continue
            day = _date(m.group(1), m.group(2), m.group(3))
            if day is None or day < today:
                continue
            start = datetime.combine(day, time(int(m.group(4)), int(m.group(5))), tz)
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            name, _, guide = nxt.partition("|") if "|" in nxt and not _SESSION.search(nxt) else ("", "", "")
            title = f"{card.title}: {name.strip()}" if name.strip() else card.title
            extra = f"בהדרכת {guide.strip()}" if guide.strip() else ""
            out.append(
                Occurrence(
                    f"e{card.post_id}-{start:%Y%m%d%H%M}",
                    title,
                    start,
                    start + length if length else None,
                    True,
                    extra,
                    ["סיור"],
                )
            )
    events = []
    for o in out:
        if any(d == o.start.date() and same_words(w, words(o.title)) for d, w in seen):
            continue  # the same day's product (bonsai conference) carries it with its hours and price
        body = "\n\n".join(t for t in (o.extra_text, text) if t)
        events.append(
            build_event(
                o.key, o.title, card.url, o.start, o.end, o.time_known, body, "", images, tiers, o.kinds or kinds, s
            )
        )
    return events
