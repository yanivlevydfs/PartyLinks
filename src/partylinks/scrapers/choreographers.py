"""The Israeli Choreographers Association (choreographers.org.il, עמותת הכוריאוגרפים): the box office of its member
choreographers' dance works: premieres and repertory evenings at its own Studio Alfa (Beit Alfa 13, Tel Aviv), at
Kelim in Bat Yam, Beit Fresco, the Dance Archive in Jerusalem, Suzanne Dellal and halls elsewhere, children's dance
shows and festival days. Its own WordPress + WooCommerce tickets.

Listing (robots.txt allows everything): the site's monthly calendar, ``admin-ajax.php`` action
``get_calendar_events`` with ``status`` = months from this one (0 = this month), read until ``empty_months`` empty
months in a row (at most ``max_months``); each day's HTML names its performance pages (``/performance/<slug>/``)
and workshop pages (``/workshop/<slug>/``: classes and courses, not read). The performance catalogue
(action ``get_wp_performances``, ``paged`` 1..its ``pages``: ~690 works, the archive) marks the ones on sale
("זמין לרכישה"): those join the list, with other sources' links to the site's performance pages
(``linked_urls``).

Each performance page has the work's title (``h1``), its text ("אודות היצירה"), its picture (``og:image``), its
post id and the ticket picker: one row per date and ticket type with the date, the hour (missing on some), the
place and its address, the price and an "out of stock" class. Rows of one date and hour are one performance; when
several rows share it, each row's place names its ticket ("כרטיס מבוגר", "כרטיס ילד") and the address the place.
The places are matched to measured points in config (``places``); an unknown place keeps its address for
geocoding and its town from ``towns``. A row whose place or address speaks of a class ("שיעור": the INA
practice classes are sold as performances) is no performance. No end on the site: enrichment's end rule.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import datetime, time
from decimal import Decimal
from html import unescape
from typing import Any
from urllib.parse import unquote, urlparse

from pydantic import BaseModel, ConfigDict, Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, og_image, to_decimal, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_CLOCK = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
_PRICE = re.compile(r"(\d[\d,]*(?:\.\d+)?)")
_SITE_SUFFIX = re.compile(r"\s*-\s*עמותת הכוריאוגרפים\s*$")


class ChoreographersPlace(BaseModel):
    """A place the site names: every word of ``match`` in the row's place + address -> its name, address, town and
    measured point."""

    model_config = ConfigDict(extra="forbid")

    match: list[str]
    venue: str
    address: str | None = None
    city: str
    latitude: float | None = None
    longitude: float | None = None


class ChoreographersSettings(SourceSettings):
    site_url: str = "https://www.choreographers.org.il"
    ajax_path: str = "/wp-admin/admin-ajax.php"
    calendar_action: str = "get_calendar_events"
    catalogue_action: str = "get_wp_performances"
    performance_prefix: str = "/performance/"
    max_months: int = 24  # calendar months read at most
    empty_months: int = 4  # stop after this many empty months in a row
    max_catalogue_pages: int = 40
    on_sale_badge: str = "badge-payment allow"
    places: list[ChoreographersPlace] = Field(default_factory=list)
    # A town's spelling in an address -> the official locality (for a place not in ``places``).
    towns: dict[str, str] = Field(default_factory=dict)
    genres: list[str] = Field(default_factory=lambda: ["מחול"])
    # A word of the title -> more words our genres read.
    title_words: dict[str, list[str]] = Field(default_factory=dict)
    # A row whose place / address holds one of these is a class, not a performance.
    class_words: list[str] = Field(default_factory=lambda: ["שיעור"])
    free_words: list[str] = Field(default_factory=lambda: ["חינם", "כניסה חופשית", "ללא עלות"])


class ChoreographersScraper(BaseScraper[ChoreographersSettings]):
    name = "choreographers"
    settings_model = ChoreographersSettings
    link_hosts = ("choreographers.org.il",)
    reads_linked_urls = True

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        ajax = s.site_url + s.ajax_path
        pages: list[str] = []
        empty = 0
        for month in range(s.max_months):  # the calendar: its failure fails the run
            data = await self.post_json(ajax, data={"action": s.calendar_action, "status": month})
            found = calendar_pages(data, s)
            pages += found
            empty = 0 if found else empty + 1
            if empty >= s.empty_months:
                break
        on_sale = await self.optional("catalogue", self._catalogue(ajax))
        linked = [p for u in self.linked_urls if (p := performance_url(u, s))]
        urls = list(dict.fromkeys([*pages, *(on_sale or []), *linked]))  # the calendar's order: nearest first
        self.log.info("%d calendar, %d on sale, %d linked: %d pages", len(set(pages)), len(on_sale or []),
                      len(linked), len(urls))  # fmt: skip
        today = datetime.now(zone(self.timezone)).date()
        retention = RetentionSettings()

        async def read(url: str) -> list[ScrapedEvent]:
            return parse_page(await self.get_text(url), url, s, self.timezone, today)

        async for events in self.stream_isolated(urls, read, lambda u: f"performance {unquote(u)}"):
            for event in events:
                if is_current(event.start_at, event.end_at, retention, self.timezone):
                    yield event

    async def _catalogue(self, ajax: str) -> list[str]:
        """The catalogue's works marked on sale, every page."""
        s = self.settings
        out: list[str] = []
        for page in range(1, s.max_catalogue_pages + 1):
            data = await self.post_json(
                ajax,
                data={"action": s.catalogue_action, "paged": page, "type": "scroll", "categories": "", "title": ""},
            )
            items = data.get("items") if isinstance(data, dict) else None
            if not items:
                break
            out += catalogue_on_sale(items, s)
            pages = data.get("pages")
            if isinstance(pages, int | str) and str(pages).isdigit() and page >= int(pages):
                break
        return out


def performance_url(url: str, s: ChoreographersSettings) -> str | None:
    """A link to a performance page of the site, in the site's own form; None for any other link."""
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return None
    site = urlparse(s.site_url)
    if parsed.netloc.lower().removeprefix("www.") != (site.netloc.lower().removeprefix("www.")):
        return None
    path = parsed.path
    if not path.startswith(s.performance_prefix) or len(path.strip("/").split("/")) != 2:
        return None
    return f"{site.scheme}://{site.netloc}{path.rstrip('/')}/"


def calendar_pages(data: Any, s: ChoreographersSettings) -> list[str]:
    """One month of the calendar (``{"days": {n: {"events": html}}}``) -> its performance pages, by day."""
    days = data.get("days") if isinstance(data, dict) else None
    if isinstance(days, dict):
        days = list(days.values())
    if not isinstance(days, list):
        return []
    out: list[str] = []
    for day in days:
        html = day.get("events") if isinstance(day, dict) else None
        if not isinstance(html, str) or not html.strip():
            continue
        for a in LexborHTMLParser(html).css("a[href]"):
            if url := performance_url(a.attributes.get("href") or "", s):
                out.append(url)
    return list(dict.fromkeys(out))


def catalogue_on_sale(items: list[Any], s: ChoreographersSettings) -> list[str]:
    """The catalogue's cards (``{"html": "<li>..."}``) marked on sale -> their performance pages."""
    out: list[str] = []
    for item in items:
        html = item.get("html") if isinstance(item, dict) else None
        if not isinstance(html, str) or s.on_sale_badge not in html:
            continue
        a = LexborHTMLParser(html).css_first("a[href]")
        if a is not None and (url := performance_url(a.attributes.get("href") or "", s)):
            out.append(url)
    return out


def _text(node: LexborNode | None) -> str:
    return " ".join((node.text() if node else "").split())


def place_of(text: str, s: ChoreographersSettings) -> ChoreographersPlace | None:
    low = text.lower()
    return next((p for p in s.places if all(w.lower() in low for w in p.match)), None)


def town_of(text: str, s: ChoreographersSettings) -> str | None:
    for name in sorted(s.towns, key=len, reverse=True):  # "תל אביב-יפו" before "תל אביב"
        if name in text:
            return s.towns[name]
    return None


def _price(node: LexborNode | None) -> Decimal | None:
    m = _PRICE.search(_text(node).replace("₪", " "))
    return to_decimal(m.group(1).replace(",", "")) if m else None


def parse_page(html: str, url: str, s: ChoreographersSettings, timezone: str, today: Any) -> list[ScrapedEvent]:
    """A performance page -> one event per date and hour of its ticket picker."""
    tree = LexborHTMLParser(html)
    title = clean_str(unescape(_text(tree.css_first("h1"))))
    if not title:
        meta = tree.css_first('meta[property="og:title"]')
        title = clean_str(_SITE_SUFFIX.sub("", unescape(meta.attributes.get("content") or ""))) if meta else None
    picker = tree.css_first("ul.dropdown-menu[aria-labelledby=dropdownMenuDates]")
    if not title or picker is None:
        return []  # no dates on sale
    post = tree.css_first("input#eventId")
    post_id = (post.attributes.get("value") or "").strip() if post else ""
    post_id = post_id or unquote(urlparse(url).path).strip("/").split("/")[-1]
    about = tree.css_first(".text-about-author")
    description = html_to_text(about.html or "") if about is not None else None
    if not description:
        meta = tree.css_first('meta[property="og:description"]')
        description = clean_str(meta.attributes.get("content")) if meta else None
    if description:  # the text opens with the work's name again
        first, _, rest = description.partition("\n")
        description = rest.strip() or description if first.strip() == title else description
    image = og_image(html)
    words = list(s.genres)
    for key, extra in s.title_words.items():
        if key.lower() in title.lower():
            words += extra
    genres = list(dict.fromkeys(w.lower() for w in words))

    # date + hour -> its rows: (place, address, price, sold out, id)
    slots: dict[tuple[str, str], list[tuple[str, str, Decimal | None, bool, str]]] = {}
    for li in picker.css("li"):
        item = li.css_first("a.dropdown-item")
        when = li.css_first(".date")
        if item is None or when is None:
            continue
        date_text = (when.text(deep=False) or "").strip() or _text(when)
        d = _DATE.search(date_text)
        if not d:
            continue
        c = _CLOCK.search(date_text)
        place_node = li.css_first(".place > span:not(.address)")
        place = _text(place_node).rstrip(",").strip()
        address = _text(li.css_first(".address"))
        if any(w in f"{place} {address}" for w in s.class_words):
            continue
        sold_out = "out-of-stock" in (li.attributes.get("class") or "")
        key = (d.group(0), c.group(0) if c else "")
        row_id = (item.attributes.get("data-value") or "").strip()
        slots.setdefault(key, []).append((place, address, _price(li.css_first(".price")), sold_out, row_id))

    out: list[ScrapedEvent] = []
    for (day_text, clock), rows in slots.items():
        d = _DATE.search(day_text)
        if d is None:
            continue
        try:
            day = datetime(int(d.group(3)), int(d.group(2)), int(d.group(1))).date()
        except ValueError:
            continue
        if day < today:
            continue
        c = _CLOCK.search(clock)
        start = datetime.combine(day, time(int(c.group(1)), int(c.group(2))) if c else time(0, 0))
        several = len(rows) > 1
        place_text, address = rows[0][0], rows[0][1]
        where = address if several else f"{place_text} {address}"
        known = place_of(where, s)
        tiers: list[TicketTier] = []
        for place, _, price, sold_out, row_id in rows:
            name = place if several and place else "כרטיס"
            if price is not None and price > 0:
                tiers.append(TicketTier(source_ticket_id=row_id or None, name=name, price=price, is_sold_out=sold_out))
            elif any(w in place for w in s.free_words):
                tiers.append(TicketTier(name=name, price=Decimal(0), is_free=True, is_sold_out=sold_out))
            # a bare 0 or no price is no price
        prices = [t.price for t in tiers if t.price is not None and not t.is_free]
        venue = known.venue if known else (address if several else place_text) or None
        out.append(
            ScrapedEvent(
                source=ChoreographersScraper.name,
                source_event_id=f"{post_id}:{start:%Y%m%d%H%M}",
                url=url,
                title=title,
                description=description,
                start_at=start.replace(tzinfo=zone(timezone)),
                time_known=c is not None,
                venue_name=venue,
                address=known.address if known else (address or None),
                city=known.city if known else town_of(where, s),
                latitude=known.latitude if known else None,
                longitude=known.longitude if known else None,
                source_genres=genres,
                images=[image] if image else [],
                tickets=tiers,
                min_price=min(prices) if prices else None,
                max_price=max(prices) if prices else None,
                is_sold_out=all(r[3] for r in rows),
                extra={"purchase_url": url, "post_id": post_id},
            )
        )
    return out
