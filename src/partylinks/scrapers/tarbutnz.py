"""Ness Ziona's culture company (tarbut-nz.co.il, "החברה לתרבות ופנאי נס ציונה"): the culture hall, the arts
centre (המשכן לאומנויות), Beit HaPnai, the community centres (סביונצר, וואלי) - theatre, stand-up, concerts,
children's shows, film previews, Hanukkah workshops, folk dancing.

The site is WordPress. Its custom post type ``show`` ("מופעים", ~120 posts) is the whole programme, in one
wp-json listing (``list_path``, 100 a page, ``X-WP-Total``): title, link, text, the excerpt (the lead lines the
show page puts under its title, "דרמה מפתיעה.", "מופע סטנד אפ": since 4.12.2026), ``genre`` ids, the featured
image's id and an ACF block with the price range ("80-190", "149"), a subtitle ("גיל 3-10") and
``event_dates_list``: one row per performance with its Smarticket id, day ("20270215"), clock, hall ("היכל
התרבות", "המשכן לאומנויות", "בית הפנאי"; "בחירת מיקום:" is the form's empty choice) and an ``expired`` flag.
One more call names the genres (``genre_path``); ``featured_media`` is the image's URL on this site.

Every performance is sold on the company's Smarticket box office (``tarbut-nz``, also ``nz``), whose public
``/api/shows`` lists only the ~8 shows it features (10 of 160 performances, Nov 2026): the rest are here
only. The ``smarticket`` source keeps its tenant; the purchase link is that box office's
``/event/<id>``, so dedup merges the two. Each performance's Smarticket page (one request, optional) adds
its JSON-LD: the end time, the price of that date, sold out, and the hall when the site left the empty
choice ("היכל התרבות . רח' השריון 1 נס ציונה"). The halls' pins and addresses are in config (``halls``).
A bare price 0 is no price: the site names no free entry.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from decimal import Decimal
from html import unescape
from typing import Any

from pydantic import BaseModel, Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent
from partylinks.parsing import clean_str, html_to_text, is_site_logo, jsonld_nodes, parse_iso, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_AMOUNT = re.compile(r"\d+(?:\.\d+)?")
_CLOCK = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)")


class Hall(BaseModel):
    venue_name: str
    address: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class TarbutNzSettings(SourceSettings):
    site_url: str = "https://tarbut-nz.co.il"
    list_path: str = "/wp-json/wp/v2/show"
    list_fields: str = "id,link,title,content,excerpt,genre,featured_media,acf"
    per_page: int = 100
    max_pages: int = 50  # far above the ~2 pages the programme fills: no cap on the catalogue
    genre_path: str = "/wp-json/wp/v2/genre"
    box_office: str = "https://tarbut-nz.smarticket.co.il"
    event_path: str = "/event/{id}"
    city: str = "נס ציונה"
    # The site's hall names (``event_location``) -> the venue. The first one whose key the hall (or the
    # Smarticket page's place) contains wins.
    halls: dict[str, Hall] = Field(default_factory=dict)
    # The form's empty choice: no hall.
    placeholder_halls: list[str] = Field(default_factory=lambda: ["בחירת מיקום"])
    free_words: list[str] = Field(default_factory=lambda: ["חינם", "כניסה חופשית", "ללא עלות", "ללא תשלום"])
    sold_out: list[str] = Field(default_factory=lambda: ["SoldOut"])
    # Genres that only say where the site lists a show ("this month's shows"), no kind of event.
    # "בידור ומופעים" (entertainment and shows) is on nearly every post, a play or a film too.
    generic_genres: list[str] = Field(default_factory=lambda: ["מופעי החודש", "בידור ומופעים"])
    # Reading each performance's Smarticket page (end, sold out, the hall of an empty choice).
    read_box_office: bool = True


class TarbutNzScraper(BaseScraper[TarbutNzSettings]):
    name = "tarbutnz"
    settings_model = TarbutNzSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings

        async def page(index: int) -> tuple[list[dict[str, Any]], str | None]:
            params = {"per_page": s.per_page, "page": index + 1, "_fields": s.list_fields}
            response = await self.request("GET", s.site_url + s.list_path, params=params)
            rows = response.json()
            found = [r for r in rows if isinstance(r, dict) and r.get("id")] if isinstance(rows, list) else []
            return found, response.headers.get("X-WP-Total")

        shows = await self.paginate(page, s.per_page, s.max_pages)
        genres = await self._names(s.genre_path, "name", {"per_page": 100, "_fields": "id,name"})
        now = datetime.now(zone(self.timezone))
        items = [
            event
            for show in shows
            for event in parse_show(show, genres, s, self.timezone)
            if is_current(
                event.start_at, event.end_at, RetentionSettings(), self.timezone, now=now, time_known=event.time_known
            )
        ]
        items.sort(key=lambda e: e.start_at or now)  # nearest first
        self.log.debug("%d shows, %d upcoming performances", len(shows), len(items))
        if not s.read_box_office:
            for event in items:
                yield event
            return

        async def complete(event: ScrapedEvent) -> ScrapedEvent:
            url = str(event.extra.get("purchase_url"))
            page_html = await self.optional(f"box office {event.source_event_id}", self.get_text(url))
            return apply_box_office(event, page_html, s, self.timezone) if page_html else event

        async for event in self.stream_isolated(items, complete, label=lambda e: f"show {e.source_event_id}"):
            yield event

    async def _names(self, path: str, field: str, params: dict[str, Any]) -> dict[Any, str | None]:
        rows = await self.optional(path, self.get_json(self.settings.site_url + path, params=params, expect=list))
        return {r.get("id"): clean_str(r.get(field)) for r in rows or [] if isinstance(r, dict)}


def parse_show(
    show: dict[str, Any],
    genres: Mapping[Any, str | None],
    s: TarbutNzSettings,
    timezone: str,
) -> list[ScrapedEvent]:
    """One ``show`` post -> one event per performance not marked expired."""
    acf = show.get("acf") if isinstance(show.get("acf"), dict) else {}
    title = clean_str(unescape(str((show.get("title") or {}).get("rendered") or "")))
    link = clean_str(show.get("link"))
    if not title or not link:
        return []
    dates = [d for d in acf.get("event_dates_list") or [] if isinstance(d, dict)]
    show_hall = _hall_name(acf.get("event_location"), s)
    # A date left on the empty choice is in the show's hall, or the hall its other dates name.
    fallback = show_hall or next((h for d in dates if (h := _hall_name(d.get("event_location"), s))), None)
    low, high = parse_price(acf.get("מחיר_כרטיס"))
    free = _is_free(acf.get("מחיר_כרטיס"), s)
    names = [g for i in show.get("genre") or [] if (g := genres.get(i))]
    source_genres = [g.lower() for g in names if g not in s.generic_genres]
    image = clean_str(show.get("featured_media"))  # this site's REST gives the image's URL here, not an id
    image = image if image and image.startswith(("http://", "https://")) else None
    subtitle = clean_str(acf.get("תת_כותרת"))
    body = html_to_text(str((show.get("content") or {}).get("rendered") or ""))
    lead = _lead(show, subtitle, body)
    description = "\n\n".join(t for t in (subtitle, lead, body) if t) or None
    events = []
    for row in dates:
        smart_id = clean_str(row.get("smart_id"))
        start = _start(row.get("event_date"), row.get("event_time"), timezone)
        if not smart_id or start is None or row.get("expired") is True:
            continue
        start_at, time_known = start
        hall = _hall_name(row.get("event_location"), s) or fallback
        venue = _venue(hall, s)
        events.append(
            ScrapedEvent(
                source=TarbutNzScraper.name,
                source_event_id=smart_id,
                url=link,
                title=title,
                description=description,
                start_at=start_at,
                time_known=time_known,
                venue_name=venue.venue_name if venue else hall,
                address=venue.address if venue else None,
                city=s.city,
                latitude=venue.latitude if venue else None,
                longitude=venue.longitude if venue else None,
                source_genres=source_genres,
                images=[image] if image and not is_site_logo(image) else [],
                min_price=Decimal(0) if free else low,
                max_price=Decimal(0) if free else high,
                extra={
                    "purchase_url": s.box_office + s.event_path.format(id=smart_id),
                    "hall": clean_str(row.get("event_location")),
                    "post_id": show.get("id"),
                },
            )
        )
    return events


def _lead(show: dict[str, Any], subtitle: str | None, body: str | None) -> str | None:
    """The post's own excerpt: the lead lines the show page puts under its title ("דרמה מפתיעה.", "סרט דרמה-קומי
    ישראלי"), those the text does not say already. WordPress's own excerpt (the text's start, cut with "[…]") is
    no lead."""
    excerpt = html_to_text(str((show.get("excerpt") or {}).get("rendered") or "")) or ""
    if excerpt.rstrip().endswith(("[…]", "[&hellip;]", "[...]")):
        return None
    said = " ".join(f"{subtitle or ''} {body or ''}".split())
    lines = [line for line in excerpt.splitlines() if line.strip() and " ".join(line.split()) not in said]
    return "\n".join(lines) or None


def apply_box_office(event: ScrapedEvent, page_html: str, s: TarbutNzSettings, timezone: str) -> ScrapedEvent:
    """The performance's Smarticket page (JSON-LD ``Event``): its end, the date's price when the site gave
    none, sold out, and the hall when the site left it on the empty choice."""
    node = next((n for n in jsonld_nodes(page_html) if n.get("@type") == "Event"), None)
    if node is None:
        return event
    end = parse_iso(node.get("endDate"), timezone)  # naive local time
    if end is not None and event.start_at and end > event.start_at:
        event.end_at = end
    offer = node.get("offers")
    offer = offer[0] if isinstance(offer, list) and offer else offer
    if isinstance(offer, dict):
        if any(w in str(offer.get("availability") or "") for w in s.sold_out):
            event.is_sold_out = True
        price = _amount(offer.get("price"))
        if event.min_price is None and price:  # a bare 0 is no price
            event.min_price = event.max_price = price
    if event.extra.get("hall") and _hall_name(event.extra.get("hall"), s) is None:
        place = node.get("location") if isinstance(node.get("location"), dict) else {}
        name = clean_str(place.get("name"))
        venue = _venue(name, s)
        if venue:
            event.venue_name, event.address = venue.venue_name, venue.address
            event.latitude, event.longitude = venue.latitude, venue.longitude
        elif name and event.latitude is None:
            event.venue_name, event.address = name, clean_str(place.get("streetAddress")) or event.address
    return event


def parse_price(value: Any) -> tuple[Decimal | None, Decimal | None]:
    """ "80-190" -> (80, 190); "149" -> (149, 149); "" or a bare 0 -> no price."""
    amounts = [a for m in _AMOUNT.findall(str(value or "")) if (a := Decimal(m)) > 0]
    if not amounts:
        return None, None
    return min(amounts), max(amounts)


def _is_free(value: Any, s: TarbutNzSettings) -> bool:
    text = str(value or "")
    return any(w in text for w in s.free_words) and not _AMOUNT.search(text)


def _amount(value: Any) -> Decimal | None:
    found = _AMOUNT.search(str(value or ""))
    amount = Decimal(found.group(0)) if found else None
    return amount if amount else None


def _hall_name(value: Any, s: TarbutNzSettings) -> str | None:
    name = clean_str(value)
    if not name or any(name.startswith(p) for p in s.placeholder_halls):
        return None
    return name


def _venue(hall: str | None, s: TarbutNzSettings) -> Hall | None:
    if not hall:
        return None
    return next((v for key, v in s.halls.items() if key in hall), None)


def _start(day: Any, clock: Any, timezone: str) -> tuple[datetime, bool] | None:
    """("20270215", "18:00:00") -> the local start; a day with no clock is all-day."""
    text = clean_str(day) or ""
    try:
        found = datetime.strptime(text, "%Y%m%d")
    except ValueError:
        return None
    hit = _CLOCK.match(clean_str(clock) or "")
    if hit:
        found = found.replace(hour=int(hit[1]), minute=int(hit[2]))
    return found.replace(tzinfo=zone(timezone)), hit is not None
