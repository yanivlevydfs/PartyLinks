"""Ethos (ethos.co.il, "אתו"ס"), Haifa's municipal culture company: the shows, concerts, films and games in its halls
(the Haifa Auditorium and its Rappaport hall, the Krieger centre, the Beat club, Beit Hecht, the Haifa Cinematheque,
the Romema sports hall) that its own box office does not sell.

Its box office is the Smarticket tenant ``ethos`` (read by ``smarticket``). The site lists more than the tenant sells:
shows a producer sells elsewhere (Castilia, the Philharmonic, Showman, Haifa Seasons, Fever, Go-Out...) and free shows
with no ticket at all (the Beat club's youth band nights). This source reads the site's own listing and keeps only
those: an event whose page embeds the tenant's iframe (``ethos.smarticket.co.il``) is the tenant's and is left out.

1) The listing: the page's own call ``/includes/events.php?ajax=1&category=&date=<today>&lang=heb&start=N`` (the
   category pages' "load more"; an empty category is every category; 16 cards a page, N from 0 until a page is empty:
   17 pages, 260 cards on 13.12.2026), each card's page link, picture, date, hour and hall, its category in the card's
   class (``cat-music``...). Zoo cards (``cat-monkey``: the zoo's day tickets) are not read.
2) Each card's page: title, subtitle, date (a range "1.5.24 - 1.5.28" is a class / studio / weekly group, not an
   event: left out), hour, hall and its address, the text, the pictures, the category (breadcrumb), the ticket
   button (the seller's page, kept as ``purchase_url``) or the tenant's iframe.

No prices on the site (the seller prices); free only when the page says "הכניסה חופשית". Halls are pinned in
``halls`` (OSM / GovMap points, measured); a hall not there keeps its name and address (geocoded).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, tzinfo
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_ID = re.compile(r"/(?:Event|Festival)/(\d+)/")
_DATE = re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{2,4})$")
_CLOCK = re.compile(r"^(\d{1,2}):(\d{2})$")


class EthosHall(BaseModel):
    venue_name: str
    address: str
    latitude: float | None = None
    longitude: float | None = None


class EthosSettings(SourceSettings):
    site_url: str = "https://www.ethos.co.il"
    listing_path: str = "/includes/events.php"
    city: str = "חיפה"
    organizer: str = 'אתו"ס'
    # A page that embeds an iframe from this host is sold by the Smarticket tenant (the `smarticket` source).
    tenant_host: str = "ethos.smarticket.co.il"
    # Card classes not read (cat-monkey: the zoo's day tickets).
    skip_card_classes: list[str] = Field(default_factory=lambda: ["cat-monkey"])
    # Ticket hosts whose listings are not events here (a seller's source decides: Askolot's series sold whole).
    skip_hosts: list[str] = Field(default_factory=list)
    # Page text that marks a closed event.
    closed_words: list[str] = Field(default_factory=lambda: ["אירוע סגור"])
    free_words: list[str] = Field(default_factory=lambda: ["הכניסה חופשית", "הכניסה חינם"])
    max_pages: int = 60
    # The site's category (breadcrumb) -> the words our genres read; a category not here is passed as it is.
    labels: dict[str, list[str]] = Field(default_factory=dict)
    # The hall name on the page -> its venue and pin.
    halls: dict[str, EthosHall] = Field(default_factory=dict)


@dataclass
class Card:
    event_id: str
    url: str
    css: list[str]
    image: str | None


@dataclass
class Page:
    title: str
    subtitle: str | None
    dates: str
    clock: str | None
    hall: str | None
    address: str | None
    description: str | None
    category: str | None
    images: list[str]
    purchase_url: str | None


class EthosScraper(BaseScraper[EthosSettings]):
    name = "ethos"
    settings_model = EthosSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        tz = zone(self.timezone)
        today = datetime.now(tz).date()
        cards: list[Card] = []
        seen: set[str] = set()
        for page in range(s.max_pages):
            params = {"ajax": 1, "category": "", "date": f"{today:%d.%m.%Y}", "lang": "heb", "start": page, "limit": 7}
            found = parse_listing(await self.get_text(s.site_url + s.listing_path, params=params))
            if not found:
                break
            for card in found:
                if card.event_id not in seen:
                    seen.add(card.event_id)
                    cards.append(card)
        else:
            self.log.warning("listing cut at max_pages=%d", s.max_pages)
        wanted = [c for c in cards if not set(c.css) & set(s.skip_card_classes)]
        self.log.debug("listed %d cards, %d read", len(cards), len(wanted))

        async def read(card: Card) -> ScrapedEvent | None:
            page = parse_page(await self.get_text(card.url))
            if page is None:
                return None
            event = build_event(card, page, s, tz)
            if event is None or not is_current(event.start_at, event.end_at, RetentionSettings(), self.timezone):
                return None
            return event

        # The listing is in date order: nearest first.
        async for event in self.stream_isolated(wanted, read, lambda c: f"event {c.event_id}"):
            yield event


def parse_listing(fragment: str) -> list[Card]:
    """One listing page's cards (the ``events.php`` fragment or a category page), in page order."""
    tree = LexborHTMLParser(fragment)
    cards: list[Card] = []
    for link in tree.css("a.cat-img[href]"):
        url = link.attributes.get("href") or ""
        m = _ID.search(url)
        if not m:
            continue
        img = link.css_first("img")
        src = img.attributes.get("src") if img else None
        cards.append(
            Card(
                event_id=m.group(1),
                url=url,
                css=(link.attributes.get("class") or "").split(),
                image=src if src and src.startswith("http") else None,
            )
        )
    return cards


def parse_page(page_html: str) -> Page | None:
    """One event page: title, dates, hour, hall, text, pictures, category and the ticket link or tenant iframe."""
    tree = LexborHTMLParser(page_html)
    h1 = tree.css_first(".sub-header-title h1")
    title = clean_str(h1.text()) if h1 else None
    if not title:
        return None
    cells = tree.css(".event-info .row > div")
    by_icon: dict[str, list[str]] = {}
    for cell in cells:
        use = cell.css_first("use")
        icon = (use.attributes.get("xlink:href") or "").lstrip("#") if use else ""
        by_icon[icon] = [t for d in cell.iter() if d.tag == "div" and (t := clean_str(d.text()))]
    dates = (by_icon.get("calender") or [""])[0]
    clock = (by_icon.get("clock") or [None])[0]
    place = by_icon.get("route") or []
    sub = tree.css_first(".event-subtitle")
    text = tree.css_first(".event-text")
    description = None
    if text is not None:
        for junk in text.css("style, script, .add-to-calendar, .addeventatc"):
            junk.decompose()
        description = html_to_text(text.inner_html)
    crumbs = [clean_str(a.text()) for a in tree.css(".breadcrumbs a")]
    images = [
        src for img in tree.css(".event-gallery img") if (src := img.attributes.get("src")) and src.startswith("http")
    ]
    frame = tree.css_first("iframe#tickets_frame")
    frame_src = (frame.attributes.get("src") or "") if frame else ""
    button = tree.css_first("a.tickets-purchase-btn[href]")
    href = (button.attributes.get("href") or "") if button else ""
    return Page(
        title=title,
        subtitle=clean_str(sub.text()) if sub else None,
        dates=dates,
        clock=clock,
        hall=place[0] if place else None,
        address=place[1] if len(place) > 1 else None,
        description=description,
        category=crumbs[1] if len(crumbs) > 1 else None,
        images=list(dict.fromkeys(images)),
        purchase_url=href if href.startswith("http") else (frame_src or None),
    )


def build_event(card: Card, page: Page, s: EthosSettings, tz: tzinfo) -> ScrapedEvent | None:
    """The event of one page, or None: the tenant's, a class (a date range), closed, or a skipped seller."""
    if page.purchase_url and urlsplit(page.purchase_url).hostname == s.tenant_host:
        return None
    host = urlsplit(page.purchase_url).hostname if page.purchase_url else None
    if host and any(host == h or host.endswith("." + h) for h in s.skip_hosts):
        return None
    text = " ".join(t for t in (page.subtitle, page.description) if t)
    if any(w in text for w in s.closed_words):
        return None
    m = _DATE.match(page.dates.strip())
    if not m:  # "1.5.24 - 1.5.28": a class or a weekly group, not one event
        return None
    day, month, year = (int(g) for g in m.groups())
    year = year + 2000 if year < 100 else year
    c = _CLOCK.match(page.clock or "")
    time_known = bool(c)
    start = datetime(year, month, day, int(c.group(1)) if c else 0, int(c.group(2)) if c else 0, tzinfo=tz)
    hall = s.halls.get(page.hall or "")
    free = any(w in text for w in s.free_words)
    extra: dict[str, Any] = {}
    if page.purchase_url:
        extra["purchase_url"] = page.purchase_url
    if page.subtitle:
        extra["subtitle"] = page.subtitle
    if page.hall and hall and hall.venue_name != page.hall:
        extra["hall"] = page.hall
    description = "\n\n".join(p for p in (page.subtitle, page.description) if p) or None
    return ScrapedEvent(
        source=EthosScraper.name,
        source_event_id=card.event_id,
        url=card.url,
        title=page.title,
        description=description,
        start_at=start,
        end_at=None,
        time_known=time_known,
        venue_name=hall.venue_name if hall else page.hall,
        address=hall.address if hall else (f"{page.address}, {s.city}" if page.address else None),
        city=s.city,
        latitude=hall.latitude if hall else None,
        longitude=hall.longitude if hall else None,
        source_genres=[w.lower() for w in s.labels.get(page.category, [page.category])] if page.category else [],
        images=page.images or ([card.image] if card.image else []),
        tickets=[TicketTier(name="כניסה חופשית", price=Decimal(0), is_free=True)] if free else [],
        min_price=Decimal(0) if free else None,
        max_price=Decimal(0) if free else None,
        organizer=s.organizer,
        extra=extra,
    )
