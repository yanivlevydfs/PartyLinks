"""Western Galilee Now (westgalil.org.il, "זמן גליל מערבי" / "הגליל המערבי עכשיו"), the Western Galilee tourism
association: its events calendar - winery evenings, farm and studio workshops, Christmas tours, artist talks, home
hospitality meals and its seasonal festivals (the winter festival on winterfestival.westgalil.org.il) in the
kibbutzim, moshavim and villages of Mateh Asher, Ma'ale Yosef, Misgav and Akko.

The site is a Next.js app over WordPress. The events list (``/list?things-to-do=events``) loads more cards from
the app's own JSON route (``api_path``: ``/api/events?locale=he&page=N``, 12 a page, ``total`` given, soonest
first): per card the slug, title, subtitle, summary, start and end (with the zone), the site's category and its
``evt-type`` / ``location`` / ``good-to-know`` terms, the place name with its point (the business's own pin), the
artwork, the price per person and the festival site the event belongs to (``festivalSite``). A card is one date:
an event with several dates comes once per date. The list page itself (one request) names the terms (the facets:
``location`` slug -> the village, ``evt-type`` slug -> the category name). Each event page (one request each; a
festival event's page on its festival host) adds the full text and its registration dates (``days``: ``full`` is
sold out). The page is the registration link (the site's own form). The ``upcoming-events`` sitemap names the
same events (5 of 5 in the list, 13.12.2026); a slug it adds that the list lacks is read from its page's JSON-LD.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urljoin

from pydantic import Field
from selectolax.lexbor import LexborHTMLParser

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, jsonld_nodes, parse_iso, schema_types
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

# One Next.js flight row of a page: self.__next_f.push([1,"<JSON string>"]).
_FLIGHT = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
# A facet term in the list page's flight data: {"taxonomy":"location","term":{"id":1,"slug":"lotem","name":"לוטם"...
_TERM = re.compile(r'"taxonomy":"([a-z-]+)","term":\{"id":\d+,"slug":"([^"]+)","name":"([^"]+)"')
_TERMS = re.compile(r'"taxonomy":"([a-z-]+)","terms":(\[[^\]]*\])')
_SITEMAP_SLUG = re.compile(r"<loc>[^<]*/evt/([^<>/]+)/?</loc>")
_PRICE = re.compile(r"\d+(?:\.\d+)?")


class WestGalilSettings(SourceSettings):
    site_url: str = "https://www.westgalil.org.il"
    # The events list (its facets name the terms) and the JSON route its "load more" reads.
    list_path: str = "/list?things-to-do=events"
    api_path: str = "/api/events?locale=he&page={page}"
    # The sitemap of coming events (the list's events; a slug only it names is read from its page).
    sitemap_path: str = "/sitemaps/upcoming-events-he.xml"
    # A card's festivalSite -> its host ("winterfestival" -> https://winterfestival.westgalil.org.il).
    festival_url: str = "https://{site}.westgalil.org.il"
    # The site's own "free entry" term (good-to-know): free only when the card has no price.
    free_term: str = "free-entry"
    # A place line's settlement prefix, dropped for the town ("קיבוץ לוטם" -> "לוטם").
    settlement_prefixes: list[str] = Field(default_factory=lambda: ["קיבוץ ", "מושב ", "כפר "])
    # A location term's village -> the town our cities write (when the two differ).
    towns: dict[str, str] = Field(default_factory=dict)
    # A category / evt-type name -> the words our genres read.
    labels: dict[str, list[str]] = Field(default_factory=dict)
    # Towns whose events are not listed (the owner's rule: no Arab-society events, 13.12.2026), matched against the
    # event's town and its place line ("אוהל אל עין, כמאנה").
    skip_towns: list[str] = Field(default_factory=list)
    # A name our genres misread ("תרבות ואמנות": "אמנות" reads as exhibitions on a workshop): only its labels go out.
    label_only: list[str] = Field(default_factory=list)


@dataclass
class Card:
    """One date of one event, as the JSON route gives it."""

    slug: str
    title: str
    start: datetime
    end: datetime | None
    url: str
    summary: str | None = None
    subtitle: str | None = None
    category: str | None = None
    terms: dict[str, list[str]] = field(default_factory=dict)
    place: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    image: str | None = None
    price: str | None = None
    brand: str | None = None


class WestGalilScraper(BaseScraper[WestGalilSettings]):
    name = "westgalil"
    settings_model = WestGalilSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        names = await self.optional("list page terms", self._terms()) or {}
        cards = await self._cards()
        listed = {c.slug for c in cards}
        extra = await self.optional("sitemap", self._sitemap_slugs()) or []
        missing = [slug for slug in extra if slug not in listed]
        self.log.debug("%d cards, sitemap adds %d slugs", len(cards), len(missing))
        keep = [
            c
            for c in cards
            if is_current(c.start, c.end, RetentionSettings(), self.timezone)
            and not skipped_town(town_of(c, names, s), c.place, s)
        ]

        async def read(card: Card) -> ScrapedEvent | None:
            return build_event(card, await self.get_text(card.url), names, s)

        async for event in self.stream_isolated(keep, read, label=lambda c: f"{c.slug} {c.start.isoformat()}"):
            if event:
                yield event

        async def read_page(slug: str) -> list[ScrapedEvent]:
            url = f"{s.site_url}/evt/{slug}"
            return events_from_jsonld(slug, url, await self.get_text(url), names, s)

        async for events in self.stream_isolated(missing, read_page, label=lambda slug: slug):
            for event in events or []:
                current = is_current(event.start_at, event.end_at, RetentionSettings(), self.timezone)
                if current and not skipped_town(event.city, event.venue_name, s):
                    yield event

    async def _terms(self) -> dict[str, dict[str, str]]:
        return list_terms(await self.get_text(self.settings.site_url + self.settings.list_path))

    async def _sitemap_slugs(self) -> list[str]:
        return _SITEMAP_SLUG.findall(await self.get_text(self.settings.site_url + self.settings.sitemap_path))

    async def _cards(self) -> list[Card]:
        """Every page of the JSON route, until a page is empty or the total is reached."""
        s = self.settings
        cards: list[Card] = []
        page, total = 1, None
        while total is None or len(cards) < total:
            data = await self.get_json(
                s.site_url + s.api_path.format(page=page), headers={"Accept": "application/json"}
            )
            rows = data.get("items") if isinstance(data, dict) else None
            if not rows:
                break
            total = int(data.get("total") or 0)
            for row in rows:
                try:
                    card = parse_card(row, s)
                except Exception as exc:  # noqa: BLE001 - one bad card must not cost the others
                    self.record_failure(f"card {row.get('slug') if isinstance(row, dict) else row!r}", exc)
                    continue
                if card:
                    cards.append(card)
            page += 1
        return cards


def flight(page: str) -> str:
    """The page's Next.js flight data (``self.__next_f`` rows), decoded and joined."""
    return "".join(json.loads(chunk) for chunk in _FLIGHT.findall(page))


def list_terms(page: str) -> dict[str, dict[str, str]]:
    """The list page's facets: taxonomy -> {term slug: its name} ("location" -> {"lotem": "לוטם"})."""
    data = flight(page)
    terms: dict[str, dict[str, str]] = {}
    for taxonomy, slug, name in _TERM.findall(data):
        terms.setdefault(taxonomy, {})[slug] = name
    for taxonomy, rows in _TERMS.findall(data):
        try:
            parsed = json.loads(rows)
        except ValueError:
            continue
        for row in parsed:
            if isinstance(row, dict) and row.get("slug") and row.get("name"):
                terms.setdefault(taxonomy, {})[str(row["slug"])] = str(row["name"])
    return terms


def parse_card(row: dict[str, Any], s: WestGalilSettings) -> Card | None:
    """One card of the JSON route; None without a slug, a title or a start."""
    slug = clean_str(row.get("slug"))
    title = clean_str(row.get("title"))
    start = parse_iso(row.get("startsAt"))
    if not slug or not title or start is None:
        return None
    end = parse_iso(row.get("endsAt"))
    site = clean_str(row.get("festivalSite"))
    base = s.festival_url.format(site=site) if site else s.site_url
    place = row.get("place") if isinstance(row.get("place"), dict) else {}
    point = place.get("point") if isinstance(place.get("point"), dict) else {}
    image = row.get("image") if isinstance(row.get("image"), dict) else {}
    category = row.get("category") if isinstance(row.get("category"), dict) else {}
    terms = {k: [str(v) for v in vals] for k, vals in (row.get("termSlugs") or {}).items() if isinstance(vals, list)}
    brand = row.get("brand") if isinstance(row.get("brand"), dict) else {}
    lat, lng = point.get("latitude"), point.get("longitude")
    return Card(
        slug=slug,
        title=title,
        start=start,
        end=end if end and end > start else None,
        url=urljoin(base + "/", str(row.get("ctaHref") or f"/evt/{slug}").lstrip("/")),
        summary=clean_str(row.get("summary")),
        subtitle=clean_str(row.get("subtitle")),
        category=clean_str(category.get("name")),
        terms=terms,
        place=clean_str(place.get("name") or row.get("venue")),
        latitude=float(lat) if isinstance(lat, (int, float)) and isinstance(lng, (int, float)) else None,
        longitude=float(lng) if isinstance(lat, (int, float)) and isinstance(lng, (int, float)) else None,
        image=clean_str(image.get("url")),
        price=clean_str(row.get("price")),
        brand=clean_str(brand.get("name")),
    )


def town_of(card: Card, names: dict[str, dict[str, str]], s: WestGalilSettings) -> str | None:
    """The event's town: its location term's village, else the place line's last part without "קיבוץ" / "מושב"."""
    locations = names.get("location", {})
    for slug in card.terms.get("location", []):
        if name := locations.get(slug):
            return s.towns.get(name, name)
    return town_from_place(card.place, s)


def skipped_town(town: str | None, place: str | None, s: WestGalilSettings) -> bool:
    """An event in one of ``skip_towns``: its town, or a town its place line names."""
    words = {p.strip() for p in (place or "").split(",")}
    return any(t == town or t in words for t in s.skip_towns)


def town_from_place(place: str | None, s: WestGalilSettings) -> str | None:
    """ "הבוסתן 6, יודפת" -> "יודפת"; "קיבוץ לוטם" -> "לוטם"; "..., עכו, ישראל" -> "עכו"."""
    if not place:
        return None
    parts = [p.strip() for p in place.split(",") if p.strip() and p.strip() != "ישראל"]
    if not parts:
        return None
    town = parts[-1]
    for prefix in s.settlement_prefixes:
        town = town.removeprefix(prefix)
    town = clean_str(town)
    return s.towns.get(town, town) if town else None


def page_text(page: str) -> str | None:
    """The event page's text (the main column's paragraphs)."""
    node = LexborHTMLParser(page).css_first("div.flex.flex-col.gap-12")
    return html_to_text(node.html) if node is not None and node.html else None


def registration_days(page: str) -> list[dict[str, Any]]:
    """The page's registration dates (``days``: ``iso``, ``times``, ``full``)."""
    data = flight(page)
    at = data.find('"eventId":')
    start = data.find('"days":[', at) if at >= 0 else -1
    if start < 0:
        return []
    i = start + len('"days":')
    depth = 0
    for j in range(i, len(data)):
        if data[j] == "[":
            depth += 1
        elif data[j] == "]":
            depth -= 1
            if depth == 0:
                try:
                    days = json.loads(data[i : j + 1])
                except ValueError:
                    return []
                return [d for d in days if isinstance(d, dict)]
    return []


def price_tiers(price: str | None, terms: dict[str, list[str]], s: WestGalilSettings) -> list[TicketTier]:
    """The card's price per person; with no price, free only when the site tags it "free entry". A bare 0 is
    no price."""
    amount: Decimal | None = None
    match = _PRICE.search(price or "")
    if match:
        try:
            amount = Decimal(match.group())
        except InvalidOperation:
            amount = None
    if amount is not None and amount > 0:
        return [TicketTier(name="כרטיס", price=amount)]
    if s.free_term in terms.get("good-to-know", []):
        return [TicketTier(name="כניסה חופשית", price=Decimal(0), is_free=True)]
    return []


def genres_of(card: Card, names: dict[str, dict[str, str]], s: WestGalilSettings) -> list[str]:
    """The site's category and every evt-type term's name, with the words ``labels`` sets beside each. The
    festival brand ("פסטיבל חורף") is no kind: every workshop and dinner of the weekend carries it."""
    types = names.get("evt-type", {})
    declared = [card.category, *(types.get(t) for t in card.terms.get("evt-type", []))]
    out: list[str] = []
    for name in declared:
        if not name:
            continue
        if name not in s.label_only:
            out.append(name)
        out.extend(s.labels.get(name, []))
    return list(dict.fromkeys(g.lower() for g in out if g))


def build_event(card: Card, page: str, names: dict[str, dict[str, str]], s: WestGalilSettings) -> ScrapedEvent:
    """A card and its event page -> the event (the page adds the text and the sold-out mark of its date)."""
    text = page_text(page)
    description = "\n\n".join(t for t in (card.subtitle, text or card.summary) if t) or None
    day = card.start.date().isoformat()
    sold_out = any(d.get("iso") == day and d.get("full") is True for d in registration_days(page))
    tickets = price_tiers(card.price, card.terms, s)
    prices = [t.price for t in tickets if t.price is not None]
    return ScrapedEvent(
        source=WestGalilScraper.name,
        source_event_id=f"{card.slug}@{card.start.strftime('%Y%m%d%H%M')}",
        url=card.url,
        title=card.title,
        description=description,
        start_at=card.start,
        end_at=card.end,
        venue_name=card.place,
        city=town_of(card, names, s),
        latitude=card.latitude,
        longitude=card.longitude,
        source_genres=genres_of(card, names, s),
        images=[card.image] if card.image and card.image.startswith("http") else [],
        tickets=tickets,
        min_price=min(prices, default=None),
        max_price=max(prices, default=None),
        is_sold_out=sold_out,
        extra={"purchase_url": card.url, **({"festival": card.brand} if card.brand else {})},
    )


def events_from_jsonld(
    slug: str, url: str, page: str, names: dict[str, dict[str, str]], s: WestGalilSettings
) -> list[ScrapedEvent]:
    """An event page the list lacks: its JSON-LD Event nodes (one per date), as cards."""
    events: list[ScrapedEvent] = []
    for node in jsonld_nodes(page):
        if "event" not in schema_types(node):
            continue
        location = node.get("location") if isinstance(node.get("location"), dict) else {}
        geo = location.get("geo") if isinstance(location.get("geo"), dict) else {}
        offers = node.get("offers")
        offer = offers[0] if isinstance(offers, list) and offers else offers if isinstance(offers, dict) else {}
        images = node.get("image")
        image = images[0] if isinstance(images, list) and images else images if isinstance(images, str) else None
        row = {
            "slug": slug,
            "title": node.get("name"),
            "subtitle": node.get("description"),
            "startsAt": node.get("startDate"),
            "endsAt": node.get("endDate"),
            "ctaHref": url,
            "place": {
                "name": location.get("name"),
                "point": {"latitude": geo.get("latitude"), "longitude": geo.get("longitude")},
            },
            "image": {"url": image},
            "price": str(offer.get("price")) if offer.get("price") is not None else None,
        }
        card = parse_card(row, s)
        if card:
            card.url = url
            events.append(build_event(card, page, names, s))
    return events
