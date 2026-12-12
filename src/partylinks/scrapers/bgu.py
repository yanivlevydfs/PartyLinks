"""Ben-Gurion University of the Negev (bgu.ac.il, "אוניברסיטת בן-גוריון בנגב"): the university's events calendar
("לוח האירועים האוניברסיטאי", /events/): public lectures ("מדע על הבר" in Be'er Sheva's pubs), conferences,
exhibitions and launches at the Senate and Trumpeldor galleries, tours, workshops, the campus comedy festival.

An Umbraco site whose /events/ page is a Vue app fed by one POST, ``/umbraco/Surface/EventSurface/GetEvents``
(no token needed), with the page's filters as JSON: ``startDate`` (Israel's today: the coming events only), the
culture (``he-IL``; ``en-US`` lists the English-only events) and ``currentPage`` (10 a page, ``totalPages``).
Each row has the event's node id, page, title, short text, ``startDate`` / ``endDate`` (the wall clock in
Israel, wrongly marked "Z": the row's own "add to calendar" button says "12.16.2026 18:00" for
"2026-12-16T18:00:00Z"), place, campus ids (Be'er Sheva, Eilat, Sde Boker), type ids (named in the answer's
``eventsTypes``), the site's free flag, an online flag and the registration link. Each event page is read once
for its whole text (``.article-wrap__content.content-block``) and picture.

Left out: open days and information meetings ("ימים פתוחים ומפגשי חשיפה", which also hold the registration
openings), the board of governors' session, careers events, ceremonies and the academic-year openings (the
university's own people), and online events (no place). The site gives a start and an end for every event; an end
that is not after the start is dropped (enrichment's end rule then). Free only by the site's ``freeEvent`` flag;
otherwise no price (the site states none).
"""

from __future__ import annotations

import html
from collections.abc import AsyncIterator
from datetime import datetime, time, tzinfo
from decimal import Decimal
from functools import cache
from typing import Any
from urllib.parse import urljoin

from pydantic import Field
from selectolax.lexbor import LexborHTMLParser

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import ParseError, clean_str, html_to_text, og_image, zone
from partylinks.places import PlaceIndex, israeli_places
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings


class BguSettings(SourceSettings):
    site_url: str = "https://www.bgu.ac.il"
    api_path: str = "/umbraco/Surface/EventSurface/GetEvents"
    node_id: int = 1784  # the events page's node (the request names it)
    cultures: list[str] = Field(default_factory=lambda: ["he-IL", "en-US"])
    max_pages: int = Field(50, ge=1)  # a stop for a broken totalPages, far above the ~2 pages it has
    # Type ids that are not public events: open days / information meetings / registration openings (7888),
    # the board of governors' session (57064), careers (101397), ceremonies (24535), academic-year openings (179557).
    skip_types: list[str] = Field(default_factory=lambda: ["7888", "57064", "101397", "24535", "179557"])
    campus_cities: dict[str, str] = Field(
        default_factory=lambda: {"2109": "באר שבע", "2110": "אילת", "2126": "שדה בוקר"}
    )
    # Points of the places the rows name (a word of the place -> OSM point): the campus halls and the library.
    places: dict[str, tuple[float, float]] = Field(default_factory=dict)
    # The place when a row has none (never seen: every row names one).
    fallback_venue: str = "אוניברסיטת בן-גוריון בנגב"


class BguScraper(BaseScraper[BguSettings]):
    name = "bgu"
    settings_model = BguSettings

    def default_headers(self) -> dict[str, str]:
        return {"Referer": f"{self.settings.site_url}/events/", "X-Requested-With": "XMLHttpRequest"}

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        tz = zone(self.timezone)
        today = datetime.now(tz).date()
        rows: dict[str, dict[str, Any]] = {}
        type_names: dict[str, str] = {}
        for culture in s.cultures:
            page, pages = 1, 1
            while page <= min(pages, s.max_pages):
                body = {
                    "totalPages": 0, "currentPage": page, "searchTerm": "", "startDate": today.isoformat(),
                    "endDate": None, "eventTypes": [], "eventAudiences": [], "campuses": [], "isFree": False,
                    "isOnline": False, "cultureCode": culture, "nodeId": s.node_id,
                }  # fmt: skip
                data = await self.post_json(s.site_url + s.api_path, json=body, expect=dict)
                pages = int(data.get("totalPages") or 0)
                for t in data.get("eventsTypes") or []:
                    if isinstance(t, dict) and t.get("id") is not None and clean_str(t.get("name")):
                        type_names.setdefault(str(t["id"]), str(clean_str(t.get("name"))))
                for row in data.get("eventsList") or []:
                    if isinstance(row, dict) and (key := str(row.get("nodeId") or row.get("url") or "")):
                        rows.setdefault(key, row)
                page += 1
        self.log.debug("listed %d events", len(rows))
        listed = sorted(rows.items(), key=lambda kv: str(kv[1].get("startDate") or ""))
        for key, row in listed:
            try:
                event = parse_row(key, row, type_names, s, tz)
            except (ParseError, ValueError) as exc:
                self.record_failure(f"event {key}", exc)
                continue
            if event is None:
                continue
            if not is_current(
                event.start_at, event.end_at, RetentionSettings(), self.timezone, time_known=event.time_known
            ):
                continue
            page_html = await self.optional(f"{event.url} page", self.get_text(str(event.url)))
            if page_html:
                add_page(event, page_html, s)
            yield event


def wall_clock(value: Any, tz: tzinfo) -> datetime | None:
    """The API's "2026-12-16T18:00:00Z": Israel's wall clock marked Z (the page's calendar button says 18:00)."""
    text = clean_str(value)
    if not text:
        return None
    return datetime.fromisoformat(text.removesuffix("Z")).replace(tzinfo=tz)


def parse_row(
    key: str, row: dict[str, Any], type_names: dict[str, str], s: BguSettings, tz: tzinfo
) -> ScrapedEvent | None:
    types = [str(t) for t in row.get("eventTypes") or []]
    if any(t in s.skip_types for t in types) or row.get("onlineEvent"):
        return None
    title = clean_str(html.unescape(str(row.get("pageTitle") or "")))
    start = wall_clock(row.get("startDate"), tz)
    path = clean_str(row.get("url"))
    if not title or start is None or not path:
        raise ParseError("event without title, start or page")
    end = wall_clock(row.get("endDate"), tz)
    time_known = start.time() != time(0, 0)
    if end is not None and (end <= start or not time_known):
        end = None
    campuses = [str(c) for c in row.get("campusesList") or []]
    place = clean_str(row.get("location"))
    # The campus the row names; a row with none names its town in the place ("טרומפלדור 19 באר שבע").
    city = next((s.campus_cities[c] for c in campuses if c in s.campus_cities), None) or next(
        (name for _, name in _localities().find(place)), None
    )
    point = next((p for word, p in s.places.items() if place and word.lower() in place.lower()), None)
    link = clean_str(row.get("registrationLinkUrl"))
    purchase = link if link and link.startswith(("http://", "https://")) and "bgu.ac.il" not in link else None
    image = clean_str(row.get("backgroundImageUrl"))
    return ScrapedEvent(
        source="bgu",
        source_event_id=key,
        url=urljoin(s.site_url + "/", path),
        title=title,
        description=clean_str(row.get("shortDescription")),
        start_at=start,
        end_at=end,
        time_known=time_known,
        venue_name=place or s.fallback_venue,
        address=f"{place}, {city}" if place and city else place,
        city=city,
        latitude=point[0] if point else None,
        longitude=point[1] if point else None,
        source_genres=[type_names[t].lower() for t in types if t in type_names],
        images=[urljoin(s.site_url + "/", image)] if image else [],
        tickets=[TicketTier(name="כניסה חופשית", price=Decimal(0), is_free=True)] if row.get("freeEvent") else [],
        extra={"purchase_url": purchase} if purchase else {},
    )


@cache
def _localities() -> PlaceIndex:
    return PlaceIndex(list(israeli_places(500)))


def add_page(event: ScrapedEvent, page_html: str, s: BguSettings) -> None:
    """The event page's whole text (the listing has one line of it) and, when the listing has none, its picture."""
    tree = LexborHTMLParser(page_html)
    node = tree.css_first(".article-wrap__content.content-block")
    if node is not None:
        for junk in node.css(".article-wrap__info-buttons, .share-drop, button, script, style"):
            junk.decompose()
        text = html_to_text(node.html)
        if text and len(text) > len(event.description or ""):
            event.description = text
    if not event.images and (image := og_image(page_html)):
        event.images = [urljoin(s.site_url + "/", image)]
