"""Hecht Museum (mushecht.haifa.ac.il, "מוזיאון הכט"), University of Haifa - the "ארכיאולוגיה עכשיו" lecture
series, concerts (swing nights, the classical and organ series, family concerts) and stand-up evenings in the
museum's auditorium.

The site is WordPress. Its ``event`` post type is in wp-json: one call (``events_path``, 100 a page, ``_embed`` for
the artwork and the terms) gives every event post (~25, most past) with its ACF fields: the day (``acf.date``,
``YYYYMMDD``) and a one-line summary. The day is the listing's; the post text repeats the date (copied posts keep
an old one, so it is not read) and gives the time ("תחילת הרצאה 18:00 | התכנסות החל מ-17:30": the first clock is
the start), the price ("מחיר כרטיס: 35 ₪") and the Eventer purchase link (a short ``eventer.co.il/<code>``). The
``enentag`` terms are the series ("ארכיאולוגיה עכשיו", "לילות סווינג", "רביעי הגדול"); ``labels`` in the config
maps each to the words our genres read. A post copied for a new date can stay twice on the same day: one event per
title and day. Every event is in the auditorium: venue, address and point come from the config. robots.txt
allows everything.

The museum's event shop (museumstore.haifa.ac.il, WooCommerce, the site's "חנות אירועים") also sells dated family
activities that have no ``event`` post (2.12.2026: the Hanukkah treasure workshop on 7.12 and 9.12). Its Store API
(``store_products_path``, one page of 100) gives each product's date choices as an attribute ("תאריך: 7.12.26;
שעה: 10:30", "27.9.26"): one event per date still on sale (a sold-out date has no variation), its time from the
term or else the first clock of the text, the price, artwork and categories. Products without a date choice
(season series, classes, admission tickets, books) and the "אירועי עבר" category are no events.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import date, datetime, time
from decimal import Decimal
from html import unescape
from typing import Any
from urllib.parse import urlparse

from pydantic import Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.text_prices import text_tickets

_CLOCK = re.compile(r"(?<![\d.:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])")
_HREF = re.compile(r'href="(https?://[^"]+)"')
_DAY = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_STORE_DAY = re.compile(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})(?!\d)")


class HechtMuseumSettings(SourceSettings):
    site_url: str = "https://mushecht.haifa.ac.il"
    events_path: str = "/wp-json/wp/v2/event"
    per_page: int = Field(100, ge=1, le=100)
    max_pages: int = Field(5, ge=1)
    term_taxonomy: str = "enentag"  # the series terms
    # Hosts whose link in the post text is the event's ticket page.
    ticket_hosts: list[str] = Field(default_factory=lambda: ["eventer.co.il", "smarticket.co.il", "tickchak.co.il"])
    # A series term -> the words declared instead (our genres read them).
    labels: dict[str, list[str]] = Field(default_factory=dict)
    # The event shop's Store API; None = not read.
    store_url: str | None = "https://museumstore.haifa.ac.il"
    store_products_path: str = "/wp-json/wc/store/v1/products"
    # Past items and classes / series sold whole ("חוג/סדרה (אירוע רב פעמי)").
    store_skip_categories: list[str] = Field(default_factory=lambda: ["אירועי עבר", "חוג/סדרה (אירוע רב פעמי)"])
    venue_name: str
    address: str
    city: str
    latitude: float | None = None
    longitude: float | None = None


class HechtMuseumScraper(BaseScraper[HechtMuseumSettings]):
    name = "hechtmuseum"
    settings_model = HechtMuseumSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings

        async def page(index: int) -> tuple[list[dict[str, Any]], str | None]:
            params = {"per_page": s.per_page, "page": index + 1, "_embed": "wp:featuredmedia,wp:term"}
            response = await self.request("GET", s.site_url + s.events_path, params=params)
            rows = response.json()
            return ([r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []), response.headers.get(
                "X-WP-Total"
            )

        posts = await self.paginate(page, s.per_page, s.max_pages)
        self.log.debug("listed %d event posts", len(posts))
        unique: dict[tuple[str, date], ScrapedEvent] = {}
        for post in sorted(posts, key=lambda p: int(p.get("id") or 0)):  # a newer copy replaces an older one
            try:
                event = parse_post(post, s, self.timezone)
            except Exception as exc:  # noqa: BLE001 - one odd post never drops the others
                self.record_failure(f"event {post.get('id')}", exc)
                continue
            if (
                event
                and event.start_at
                and is_current(
                    event.start_at, event.end_at, RetentionSettings(), self.timezone, time_known=event.time_known
                )
            ):
                unique[(event.title, event.start_at.date())] = event
        if s.store_url:
            for product in await self.optional("event shop", self._store_products()) or []:
                try:
                    found = parse_product(product, s, self.timezone)
                except Exception as exc:  # noqa: BLE001 - one odd product never drops the others
                    self.record_failure(f"product {product.get('id')}", exc)
                    continue
                for event in found:
                    if event.start_at and is_current(
                        event.start_at, event.end_at, RetentionSettings(), self.timezone, time_known=event.time_known
                    ):
                        unique.setdefault((event.title, event.start_at.date()), event)
        for event in sorted(unique.values(), key=lambda e: (e.start_at, e.source_event_id)):
            yield event  # nearest first

    async def _store_products(self) -> list[dict[str, Any]]:
        s = self.settings
        rows = await self.get_json(f"{s.store_url}{s.store_products_path}", expect=list, params={"per_page": 100})
        return [r for r in rows if isinstance(r, dict)]


def parse_product(product: dict[str, Any], s: HechtMuseumSettings, timezone: str) -> list[ScrapedEvent]:
    """One event-shop product -> an event per date on sale; [] for a product with no date choice."""
    title = clean_str(unescape(str(product.get("name") or "")))
    categories = [
        name for c in product.get("categories") or [] if (name := clean_str(unescape(str(c.get("name") or ""))))
    ]
    if not product.get("id") or not title or not product.get("is_in_stock"):
        return []
    if any(c in s.store_skip_categories for c in categories):
        return []
    text = html_to_text(str(product.get("description") or "")) or None
    on_sale: dict[str, set[str | None]] = {}
    for variation in product.get("variations") or []:
        for attr in variation.get("attributes") or []:
            on_sale.setdefault(str(attr.get("name")), set()).add(attr.get("value"))
    days: dict[str, tuple[date, time | None]] = {}
    for attribute in product.get("attributes") or []:
        allowed = on_sale.get(str(attribute.get("name")), {None})
        for term in attribute.get("terms") or []:
            name = unescape(str(term.get("name") or ""))
            found = _STORE_DAY.search(name)
            if not found or (None not in allowed and name not in allowed and term.get("slug") not in allowed):
                continue
            day, month, year = (int(x) for x in found.groups())
            clock = _CLOCK.search(name[found.end() :])
            try:
                when = date(year + 2000 if year < 100 else year, month, day)
            except ValueError:
                continue
            days[name] = (when, time(int(clock.group(1)), int(clock.group(2))) if clock else None)
    if not days:
        return []
    text_clock = _CLOCK.search(text or "")
    prices = product.get("prices") or {}
    unit = int(prices.get("currency_minor_unit") or 0)
    price = Decimal(str(prices["price"])) / (10**unit) if str(prices.get("price") or "").isdigit() else None
    tickets = [TicketTier(name="כרטיס", price=price)] if price is not None else []
    images = [str(i["src"]) for i in product.get("images") or [] if str(i.get("src") or "").startswith("http")]
    url = str(product.get("permalink") or f"{s.store_url}/?p={product['id']}")
    events = []
    for when, clock in sorted(days.values(), key=lambda d: (d[0], d[1] or time.min)):
        at = clock or (time(int(text_clock.group(1)), int(text_clock.group(2))) if text_clock else None)
        start = datetime.combine(when, at or time.min, tzinfo=zone(timezone))
        events.append(
            ScrapedEvent(
                source=HechtMuseumScraper.name,
                source_event_id=f"store-{product['id']}-{start:%Y%m%d%H%M}",
                url=url,
                title=title,
                description=text,
                start_at=start,
                time_known=at is not None,
                venue_name=s.venue_name,
                address=s.address,
                city=s.city,
                latitude=s.latitude,
                longitude=s.longitude,
                source_genres=list(dict.fromkeys(c.lower() for c in categories)),
                images=images,
                tickets=list(tickets),
                min_price=price,
                max_price=price,
                extra={"purchase_url": url},
            )
        )
    return events


def parse_post(post: dict[str, Any], s: HechtMuseumSettings, timezone: str) -> ScrapedEvent | None:
    """One ``event`` post -> its event; None without an id, a link, a title or a day."""
    acf = post.get("acf") if isinstance(post.get("acf"), dict) else {}
    title = clean_str(unescape(str((post.get("title") or {}).get("rendered") or "")))
    day = _DAY.match(str(acf.get("date") or "").strip())
    if not post.get("id") or not post.get("link") or not title or not day:
        return None
    content = str((post.get("content") or {}).get("rendered") or "")
    text = html_to_text(content) or ""
    clock = _CLOCK.search(text)
    start = datetime.combine(
        date(int(day.group(1)), int(day.group(2)), int(day.group(3))),
        time(int(clock.group(1)), int(clock.group(2))) if clock else time.min,
        tzinfo=zone(timezone),
    )
    terms = _terms(post, s.term_taxonomy)
    declared: list[str] = []
    for name in terms:
        declared += [name, *s.labels.get(name, [])]
    extra: dict[str, Any] = {}
    if link := ticket_link(content, s.ticket_hosts):
        extra["purchase_url"] = link
    media = (post.get("_embedded") or {}).get("wp:featuredmedia") or []
    images = [
        m["source_url"] for m in media if isinstance(m, dict) and str(m.get("source_url") or "").startswith("http")
    ]
    tickets = text_tickets(text)
    prices = [t.price for t in tickets if t.price is not None]
    return ScrapedEvent(
        source=HechtMuseumScraper.name,
        source_event_id=str(post["id"]),
        url=str(post["link"]),
        title=title,
        description=text or clean_str(acf.get("description")),
        start_at=start,
        time_known=bool(clock),
        venue_name=s.venue_name,
        address=s.address,
        city=s.city,
        latitude=s.latitude,
        longitude=s.longitude,
        source_genres=list(dict.fromkeys(g.lower() for g in declared)),
        images=images,
        tickets=tickets,
        min_price=min(prices, default=None),
        max_price=max(prices, default=None),
        extra=extra,
    )


def ticket_link(content: str, hosts: list[str]) -> str | None:
    """The first link in the post text to a ticket seller (``hosts``)."""
    for href in _HREF.findall(content):
        host = (urlparse(unescape(href)).hostname or "").removeprefix("www.")
        if any(host == h or host.endswith("." + h) for h in hosts):
            return unescape(href)
    return None


def _terms(post: dict[str, Any], taxonomy: str) -> list[str]:
    """The names of the post's embedded terms in ``taxonomy``."""
    names: list[str] = []
    for group in (post.get("_embedded") or {}).get("wp:term") or []:
        for term in group if isinstance(group, list) else []:
            if (
                isinstance(term, dict)
                and term.get("taxonomy") == taxonomy
                and (name := clean_str(unescape(str(term.get("name") or "")).replace("\xa0", " ")))
            ):
                names.append(name)
    return names
