"""Tickchak event pages other sources link to: events on no Tickchak LIVE page.

A seller's Tickchak page (``tickchak.co.il/<id>``, or a white label ``<seller>.tickchak.co.il/<id>``) is often on
no LIVE category page and not in LIVE's event sitemap: Tickchak LIVE lists ~70 of the events Tickchak itself sells
(13.12.2026). The ids are sequential, but an id scan finds private pages too (the page has no public / private
signal); a link on a public page (a guide's ticket button, a municipality's text) is the public signal. So the
``tickchak`` source reads the pages that other sources' upcoming events link to (``linked_urls``: their
``purchase_url`` and the links in their texts, plus this source's own stored pages), once each per run.

Measured in the prod DB on 13.12.2026: 265 distinct ids linked by other sources' upcoming events, 206 of them not a
tickchak row (ogo 154, bonire 92, makore 30, desertable 20, munievents / haifamuni / jerusalemmuni ...).

Each page carries one schema.org ``Event`` (JSON-LD): name, start and end with their offset, the place's name
(no city, no coordinates there: "בית גבריאל"), artwork, organizer, and its ``offers`` (``seller_page.jsonld_tiers``: a
bare 0 is no price; a punch card for several shows is no tier). The page's "אודות האירוע" box is the text. The
seller's pin and address are the map link under the date line (``map_link``: coordinates, street, town). A removed page redirects to Tickchak's home page
(no event): skipped quietly; a page of a white label redirects to its seller's host and is read there.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import parse_qs, urlsplit

from selectolax.lexbor import LexborHTMLParser

from partylinks.models import ScrapedEvent, TierStatus
from partylinks.parsing import (
    clean_str,
    has_time,
    html_to_text,
    is_site_logo,
    jsonld_nodes,
    og_image,
    parse_iso,
    schema_types,
    to_float,
    unescape_title,
)
from partylinks.scrapers.seller_page import jsonld_tiers

HOST = "tickchak.co.il"
# Tickchak's own sites, not a seller's event page.
NOT_PAGES = ("live.tickchak.co.il", "api-live.tickchak.co.il", "static.tickchak.co.il", "api.tickchak.co.il")
_ID = re.compile(r"^/(\d{3,8})(?:/|$)")
_POINT = re.compile(r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)")
ONLINE_WORDS = ("zoom", "בזום", "וובינר", "webinar")
# A tier for several dates is not one date's price: "כרטיסיית הצגות - כניסה ל6 הצגות" (Koom Koom, 13.12.2026).
_PACKAGE = re.compile(r"כרטיסי?יה|מנוי|לכל הסדרה|לסדרה|ל-?\s*\d+\s*(?:הצגות|מפגשים|הרצאות|סדנאות|מופעים)")


def page_id(url: str | None) -> str | None:
    """The event id of a Tickchak event page (``tickchak.co.il/115111``, ``hibba.tickchak.co.il/103143/form``);
    None for any other link (LIVE, the static files, another site)."""
    parts = urlsplit(url or "")
    host = (parts.hostname or "").lower().removeprefix("www.")
    if not (host == HOST or host.endswith("." + HOST)) or host in NOT_PAGES:
        return None
    found = _ID.match(parts.path or "")
    return found[1] if found else None


def linked_pages(urls: Iterable[str], known: set[str]) -> list[tuple[str, str]]:
    """(id, page URL) for each Tickchak event page in ``urls`` whose id is not in ``known``, once per id."""
    pages: dict[str, str] = {}
    for url in urls:
        if (eid := page_id(url)) and eid not in known and eid not in pages:
            host = (urlsplit(url).hostname or HOST).lower().removeprefix("www.")
            pages[eid] = f"https://{host}/{eid}"
    return list(pages.items())


def _page_event(nodes: list[dict[str, Any]], eid: str) -> dict[str, Any] | None:
    """The page's own Event: the one naming ``/<id>`` (its offers' links), else the only one."""
    events = [n for n in nodes if any("event" in t for t in schema_types(n)) and n.get("startDate")]
    mine = [n for n in events if re.search(rf"/{eid}(?!\d)", str(n))]
    if mine:
        return mine[0]
    return events[0] if len(events) == 1 else None


def map_link(tree: LexborHTMLParser) -> tuple[str | None, str | None, float | None, float | None]:
    """(address, town, latitude, longitude) of the page's map link under the date line: the seller's pin and its
    address, ``google.com/maps?q=32.7908765,35.0099918 (אבא הלל סילבר, 71, חיפה)`` with the address as the link's
    text. The town is the address's last part when it has a street before it; a region alone ("מחוז הצפון") is
    none. Pages whose seller set no place have no link."""
    link = tree.css_first("a.brief-location-map-title")
    query = parse_qs(urlsplit(link.attributes.get("href") or "").query).get("q", [""])[0] if link else ""
    point = _POINT.match(query)
    lat, lng = (to_float(point[1]), to_float(point[2])) if point else (None, None)
    if lat is None or lng is None or not (-90 <= lat <= 90 and -180 <= lng <= 180) or (lat == 0 and lng == 0):
        lat = lng = None
    parts = [p.strip() for p in (link.text() if link else "").split(",") if p.strip()]
    if len(parts) < 2:
        return None, None, lat, lng
    return ", ".join(parts), parts[-1], lat, lng


def _skipped(title: str, words: Iterable[str]) -> bool:
    """A word of ``words`` as a whole word of the title ("קורס", not "קורסיקה")."""
    return any(re.search(rf"(?<![\w֐-׿]){re.escape(w)}(?![\w֐-׿])", title) for w in words if w)


def parse_linked_page(
    page_html: str, url: str, eid: str, label: str = "", skip_words: Iterable[str] = ()
) -> ScrapedEvent | None:
    """The event of a Tickchak event page; None when the page holds none (removed: Tickchak's home page),
    it is cancelled, online only, or its title is a course (``skip_words``)."""
    node = _page_event(jsonld_nodes(page_html), eid)
    if node is None:
        return None
    raw_start = node.get("startDate")
    start = parse_iso(raw_start)
    title = clean_str(unescape_title(str(node.get("name") or "")))
    if start is None or not title or "cancel" in str(node.get("eventStatus") or "").lower():
        return None
    tree = LexborHTMLParser(page_html)
    place = node.get("location") if isinstance(node.get("location"), dict) else {}
    address = place.get("address") if isinstance(place.get("address"), dict) else {}
    brief = tree.css_first(".brief-ev-location")
    venue = clean_str(brief.text() if brief else None) or clean_str(address.get("streetAddress"))
    street, city, lat, lng = map_link(tree)
    locality = clean_str(address.get("addressLocality"))
    # The sellers fill one field and Tickchak copies it to both: a locality that only repeats the place is no town.
    if not city and locality and locality not in (venue, clean_str(address.get("streetAddress"))):
        city = locality
    text = f"{title} {venue or ''}".casefold()
    if any(word in text for word in ONLINE_WORDS) or _skipped(title, skip_words):
        return None
    box = tree.css_first(".details2-textbox")
    description = html_to_text(box.html if box else None) or clean_str(node.get("description"))
    images = node.get("image")
    pictures = [
        u for u in (images if isinstance(images, list) else [images]) if isinstance(u, str) and u.startswith("http")
    ]
    if not pictures and (image := og_image(page_html)):
        pictures = [image]
    pictures = [u for u in dict.fromkeys(pictures) if not is_site_logo(u)]
    tiers = [t for t in jsonld_tiers(page_html, url) if not _PACKAGE.search(t.name)]
    organizer = node.get("organizer")
    return ScrapedEvent(
        source="tickchak",
        source_event_id=f"page-{eid}",
        url=url,
        title=title,
        description=description,
        start_at=start,
        end_at=parse_iso(node.get("endDate")),
        time_known=has_time(raw_start),
        venue_name=venue,
        address=street,
        city=city,
        latitude=lat,
        longitude=lng,
        event_types=[label] if label else [],
        organizer=clean_str(organizer.get("name")) if isinstance(organizer, dict) else None,
        images=pictures,
        image_url=pictures[0] if pictures else None,
        tickets=tiers,
        is_sold_out=bool(tiers) and all(t.status == TierStatus.SOLD_OUT for t in tiers),
        extra={"provider": "tickchak", "purchase_url": url, "linked_page": True},
    )
