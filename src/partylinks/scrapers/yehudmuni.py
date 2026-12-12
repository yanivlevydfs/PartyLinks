"""Yehud-Monosson municipality (yehud-monosson.muni.il), "לוח אירועים": the city's own events: the municipal
community centre's shows, lectures and evenings, the city library's children's shows and story hours, the
"ליין חורף" concerts at the culture hall, the early-childhood centre's (התחל"ה) family events, MakeLab's
workshops and talks, seniors' and youth events.

A WordPress site whose events are the custom post type ``events``, served by the public REST API
``/wp-json/wp/v2/events`` (100 a page, ``X-WP-Total``: ~3,600 posts since 2023, past ones included; the API
cannot filter on the event's date, so every page is read, ~37 small requests with ``_fields``). Each post carries
ACF fields: ``event_date`` ("20261229"), ``event_hours`` ("17:00:00"), ``location`` (free text: "המתנ"ס העירוני
יהוד- מונוסון", "מייקלאב. רחוב אברהם גירון 3 א', קומה 1, יהוד - מונוסון", "זום"), its categories (``ecat``: the
audience or series, names from ``/wp-json/wp/v2/ecat``), the text and the Yoast og:image. One post is one date (a
weekly group is a post per week). The site gives no end hour: enrichment's end rule. Prices only in the text
("עלות: 40 ש"ח לילד/ה"). The server writes a CSP ``nonce="..."`` attribute into the JSON's HTML strings without
escaping its quotes; it is cut before parsing. robots.txt allows everything.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from datetime import date, datetime, time
from decimal import Decimal
from html import unescape
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.text_prices import text_tickets

_NONCE = re.compile(r' nonce="[^"]*"')
_DAY = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_HOUR = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)")
_HREF = re.compile(r'href="([^"]+)"')
# The mail filter's wrapper around a link: protect.checkpoint.com/v2/r02/___<url>___.
_CHECKPOINT = re.compile(r"___(https?://.+?)___")


class YehudPlace(BaseModel):
    """A venue the location text names: any of ``match`` -> the venue's name, address and OpenStreetMap point."""

    model_config = ConfigDict(extra="forbid")

    match: list[str]
    venue: str
    address: str
    latitude: float | None = None
    longitude: float | None = None
    city: str | None = None  # a place outside the town (a trip's destination); else the source's city


class YehudMuniSettings(SourceSettings):
    site_url: str = "https://yehud-monosson.muni.il"
    events_path: str = "/wp-json/wp/v2/events"
    categories_path: str = "/wp-json/wp/v2/ecat"
    fields: str = "id,link,title,content,acf,ecat,yoast_head_json.og_image"
    page_size: int = Field(default=100, ge=1, le=100)
    city: str = "יהוד"
    address_city: str = "יהוד-מונוסון"  # appended to an address the location text gives, for geocoding
    places: list[YehudPlace] = Field(default_factory=list)
    # Locations that are an online meeting: no place on the map.
    online_words: list[str] = Field(default_factory=lambda: ["זום", "zoom"])
    # Category -> the words our genres read for it; a category not listed passes as it is.
    labels: dict[str, list[str]] = Field(default_factory=dict)
    # Categories that are no public event (a school's quiz, a closed audience).
    skip_categories: list[str] = Field(default_factory=list)
    # Words in the text of a post that is no single public event: a course's fee, a volunteers-only workshop.
    skip_text_words: list[str] = Field(default_factory=list)
    # The text's own words for "it costs nothing" (its "קופון לשעת הדפסה חינם" is a gift, not free entry).
    free_words: list[str] = Field(
        default_factory=lambda: ["ללא עלות", "ללא תשלום", "כניסה חופשית", "הכניסה חופשית", "הכניסה חינם"]
    )
    # A picture whose URL holds one of these is a logo, not the event's artwork (MakeLab's logo on its workshops).
    logo_words: list[str] = Field(default_factory=lambda: ["logo"])
    # The municipality's notes under every text (photography, accessibility): cut from the description.
    boilerplate: list[str] = Field(default_factory=lambda: ["האירוע עשוי להיות מצולם", "לסידורי נגישות"])
    social_hosts: list[str] = Field(default_factory=lambda: ["facebook.com", "instagram.com", "wa.me", "whatsapp.com"])


class YehudMuniScraper(BaseScraper[YehudMuniSettings]):
    name = "yehudmuni"
    settings_model = YehudMuniSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        today = datetime.now(zone(self.timezone)).date()
        categories = await self.optional("categories", self._categories()) or {}
        rows = await self._rows()
        upcoming = [r for r in rows if (d := event_day(r)) is not None and d >= today]
        upcoming.sort(key=lambda r: (event_day(r), _raw_hour(r)))  # nearest first
        self.log.info("%d posts, %d from %s", len(rows), len(upcoming), today)
        retention = RetentionSettings()
        for row in upcoming:
            try:
                event = parse_event(row, categories, s, self.timezone)
            except Exception as exc:  # noqa: BLE001 - one bad post must not cost the others
                self.record_failure(f"event {row.get('id')}", exc)
                continue
            if event and is_current(event.start_at, event.end_at, retention, self.timezone):
                yield event

    async def _categories(self) -> dict[int, str]:
        s = self.settings
        response = await self.request("GET", s.site_url + s.categories_path, params={"per_page": 100})
        return parse_categories(response.text)

    async def _rows(self) -> list[dict[str, Any]]:
        s = self.settings

        async def fetch_page(index: int) -> tuple[list[dict[str, Any]], str | None]:
            response = await self.request(
                "GET",
                s.site_url + s.events_path,
                params={"per_page": s.page_size, "page": index + 1, "_fields": s.fields},
            )
            return parse_rows(response.text), response.headers.get("X-WP-Total")

        return await self.paginate(fetch_page, s.page_size, 100_000)  # X-WP-Total sets the last page


def _loads(text: str) -> Any:
    """The API's JSON, with the unescaped ``nonce="..."`` attributes the server writes into it cut out."""
    return json.loads(_NONCE.sub("", text))


def parse_rows(text: str) -> list[dict[str, Any]]:
    rows = _loads(text)
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def parse_categories(text: str) -> dict[int, str]:
    rows = _loads(text)
    out: dict[int, str] = {}
    for row in rows if isinstance(rows, list) else []:
        name = clean_str(unescape(str(row.get("name") or ""))) if isinstance(row, dict) else None
        if name and str(row.get("id", "")).isdigit():
            out[int(row["id"])] = name
    return out


def _acf(row: dict[str, Any]) -> dict[str, Any]:
    acf = row.get("acf")
    return acf if isinstance(acf, dict) else {}


def event_day(row: dict[str, Any]) -> date | None:
    m = _DAY.match(str(_acf(row).get("event_date") or "").strip())
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _raw_hour(row: dict[str, Any]) -> str:
    return str(_acf(row).get("event_hours") or "").strip()


def _rendered(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("rendered")
    return str(value or "")


def place_of(location: str, s: YehudMuniSettings) -> YehudPlace | None:
    """The venue the location text names: a known one with its address and point; none for an online meeting
    or an empty text; else the text as the venue and, with the town, as the address geocoding reads."""
    text = " ".join(unescape(location).split())
    if not text or any(w in text.lower() for w in s.online_words):
        return None
    for place in s.places:
        if any(m in text for m in place.match):
            return place
    address = text if "יהוד" in text else f"{text}, {s.address_city}"
    return YehudPlace(match=[], venue=text, address=address)


def purchase_link(content: str, s: YehudMuniSettings) -> str | None:
    """The text's first link to a ticket shop or a sign-up form (the mail filter's wrapper removed)."""
    for href in _HREF.findall(content):
        url = unescape(href).strip()
        wrapped = _CHECKPOINT.search(url)
        if wrapped:
            url = wrapped.group(1)
        if url.startswith("http") and not any(h in url for h in s.social_hosts):
            return url
    return None


def description_of(content: str, s: YehudMuniSettings) -> str | None:
    text = (html_to_text(content) or "") if content.strip() else ""
    cut = min((i for w in s.boilerplate if (i := text.find(w)) >= 0), default=len(text))
    return clean_str(text[:cut])


def price_tiers(text: str, s: YehudMuniSettings) -> list[TicketTier]:
    """The prices the text writes ("עלות: 40 ש"ח לילד/ה"); free only when it says so in its own words
    ("ללא עלות") and names no price. A bare 0 or a free gift is no price."""
    tiers = [t for t in text_tickets(text) if not t.is_free and t.price]
    if tiers:
        return tiers
    free = any(w in text for w in s.free_words)
    return [TicketTier(name="כניסה חופשית", price=Decimal(0), is_free=True)] if free else []


def parse_event(
    row: dict[str, Any], categories: dict[int, str], s: YehudMuniSettings, timezone: str
) -> ScrapedEvent | None:
    """A post -> its event; None for a post with no date, a skipped category or no title."""
    day = event_day(row)
    title = clean_str(unescape(_rendered(row.get("title"))))
    if day is None or not title:
        return None
    labels = [categories[c] for c in row.get("ecat") or [] if isinstance(c, int) and c in categories]
    if any(label in s.skip_categories for label in labels):
        return None
    m = _HOUR.match(_raw_hour(row))
    clock = time(int(m.group(1)), int(m.group(2))) if m else time(0, 0)
    start = datetime.combine(day, clock, zone(timezone))
    location = str(_acf(row).get("location") or "")
    place = place_of(location, s)
    online = place is None and bool(location.strip())
    content = _rendered(row.get("content"))
    description = description_of(content, s)
    if any(w in (description or "") for w in s.skip_text_words):
        return None
    images = [
        url
        for img in (row.get("yoast_head_json") or {}).get("og_image") or []
        if isinstance(img, dict)
        and (url := str(img.get("url") or "").replace("http://", "https://", 1)).startswith("https://")
        and not any(w in url.lower() for w in s.logo_words)
    ]
    words: list[str] = []
    for label in labels:
        words += s.labels.get(label, [label])
    if online:
        words.append("online")
    tiers = price_tiers(description or "", s)
    prices = [t.price for t in tiers if t.price is not None and not t.is_free]
    url = str(row.get("link") or "").strip() or s.site_url
    return ScrapedEvent(
        source=YehudMuniScraper.name,
        source_event_id=str(row.get("id")),
        url=url,
        title=title,
        description=description,
        start_at=start,
        time_known=m is not None,
        venue_name=place.venue if place else None,
        address=place.address if place else None,
        city=(place.city if place else None) or s.city,
        latitude=place.latitude if place else None,
        longitude=place.longitude if place else None,
        source_genres=list(dict.fromkeys(w.lower() for w in words)),
        images=images,
        tickets=tiers,
        min_price=min(prices, default=None),
        max_price=max(prices, default=None),
        extra={"purchase_url": purchase_link(content, s) or url},
    )
