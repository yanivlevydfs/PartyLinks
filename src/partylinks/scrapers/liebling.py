"""Liebling Haus - White City Center (lieblinghaus.org), Idelson 29, Tel Aviv: tours, talks, workshops.

A Wix site whose box office is Wix Events (tickets, free RSVP, or a link to the School of the City
shop). robots.txt allows everything but ``?lightbox=``. Each page carries its Wix Events objects in the
``wix-warmup-data`` JSON (id, slug, title, start / end in UTC + zone, place with coordinates, the
registration kind and the ticket prices), so one parser reads both routes:

1. The ``/events`` page: five event widgets, ~50 events (46 upcoming on 2.12.2026). Two widgets say
   ``hasMore`` (they load more in the browser), so the listing is not the whole catalogue.
2. ``/event-pages-sitemap.xml`` (747 pages, most of them past): each page the listing lacks, modified in
   the last ``sitemap_days`` and whose slug's date (``...-2026-12-18-10-00``) is not past, is read once
   (~350 KB compressed each; the stored ones are skipped by ``fresh_ids``). On 2.12.2026 they added
   the January tours (16.1, 23.1, 30.1), a pinhole camera workshop (18.12) and a master class copy.

Every event has a Hebrew and an English page (``1612heb`` / ``1612eng``, one date each): the English
twin of a Hebrew page is skipped. The site has no categories (every ``categories`` list is empty): the
title's kind (tour, workshop, talk, film) is its label (``title_labels``). Course pages ("6 מפגשים")
have no date (``scheduleTbd``) and are skipped. Exhibitions (``/exhibition``) are open displays with
no dates, not events: not read. The menu's other pages (tours, school of the city, holidays, online
lectures, olympus courses) embed no event list of their own; their events are on the same sitemap.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Iterator
from datetime import date, datetime, timedelta
from typing import Any

from pydantic import Field

from partylinks.models import ScrapedEvent, TicketTier, TierStatus
from partylinks.parsing import clean_str, html_to_text, parse_iso, to_decimal, to_float, zone
from partylinks.retention import RetentionSettings, is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_WARMUP = re.compile(r'<script[^>]*id="wix-warmup-data"[^>]*>(.*?)</script>', re.DOTALL)
_SITEMAP_ROW = re.compile(r"<loc>([^<]+)</loc>\s*(?:<lastmod>([^<]+)</lastmod>)?")
_SLUG_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})-\d{2}-\d{2}$")
_HEBREW = re.compile(r"[א-ת]")
# Wix Events: registration.type and event status.
_RSVP, _TICKETS, _EXTERNAL = 1, 2, 3
_ENDED, _CANCELED = 2, 3
_ONLINE = 1  # location.type


class LieblingSettings(SourceSettings):
    site_url: str = "https://www.lieblinghaus.org"
    listing_path: str = "/events"
    sitemap_path: str = "/event-pages-sitemap.xml"
    event_path: str = "/event-details/{slug}"
    sitemap_days: int = 120  # sitemap pages modified within these days are read
    venue_name: str = "בית ליבלינג"
    # The house's own address as Wix writes it: events there get the venue name.
    venue_street: str = "אידלסון 29"
    city: str = "תל אביב-יפו"
    # Title word -> the label it is given (matched against enrichment.genres keywords); first match wins
    # per label, several labels may apply.
    title_labels: dict[str, str] = Field(default_factory=dict)
    # Host of an external registration link -> the label of what it sells.
    shop_labels: dict[str, str] = Field(default_factory=dict)


class LieblingScraper(BaseScraper[LieblingSettings]):
    name = "liebling"
    settings_model = LieblingSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        listing = await self.get_text(s.site_url + s.listing_path)
        rows = warmup_events(listing)
        if not rows:
            raise ValueError("liebling: the events page has no Wix events data")
        seen: set[tuple[str, datetime]] = set()
        for event in self._keep(rows, seen):
            yield event
        listed = {clean_str(r.get("slug")) for r in rows}
        sitemap = await self.optional("sitemap", self.get_text(s.site_url + s.sitemap_path))
        today = datetime.now(zone(self.timezone)).date()
        slugs = sitemap_slugs(sitemap or "", today - timedelta(days=s.sitemap_days), today)
        todo = [slug for slug in slugs if slug not in listed and not is_english_twin(slug, slugs)]
        fresh = [slug for slug in todo if slug in self.fresh_ids]
        self.fresh_skipped += len(fresh)
        self.log.info("listing %d events, sitemap %d pages to read (%d fresh)", len(rows), len(todo), len(fresh))
        async for page in self.stream_isolated(
            [slug for slug in todo if slug not in self.fresh_ids], self._page, label=lambda slug: f"event {slug}"
        ):
            for event in self._keep(page, seen):
                yield event

    async def _page(self, slug: str) -> list[dict[str, Any]]:
        html = await self.get_text(self.settings.site_url + self.settings.event_path.format(slug=slug))
        return [r for r in warmup_events(html) if r.get("slug") == slug]

    def _keep(self, rows: list[dict[str, Any]], seen: set[tuple[str, datetime]]) -> Iterator[ScrapedEvent]:
        """The current, public, Hebrew events of ``rows``; one per title and start (Wix copies of a page)."""
        hebrew_starts = {start for r in rows if _HEBREW.search(r.get("title") or "") and (start := _start_of(r))}
        hebrew_starts |= {start for title, start in seen if _HEBREW.search(title)}
        for row in rows:
            try:
                event = parse_event(row, self.settings, self.timezone)
            except Exception as exc:  # noqa: BLE001 - one bad row must not cost the others
                self.record_failure(f"event {row.get('slug')}", exc)
                continue
            if event is None or event.start_at is None:
                continue
            key = (event.title, event.start_at)
            english = not _HEBREW.search(event.title)
            if key in seen or (english and event.start_at in hebrew_starts):
                continue
            if not is_current(event.start_at, event.end_at, RetentionSettings(), self.timezone):
                continue
            seen.add(key)
            yield event


def warmup_events(page_html: str) -> list[dict[str, Any]]:
    """The Wix Events objects in a page's warmup JSON, by id (a widget may repeat another's)."""
    found = _WARMUP.search(page_html)
    if not found:
        return []
    events: dict[str, dict[str, Any]] = {}

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "scheduling" in node and "registration" in node and node.get("slug") and node.get("id"):
                events.setdefault(str(node["id"]), node)
                return
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(json.loads(found[1]))
    return list(events.values())


def sitemap_slugs(xml: str, since: date, today: date) -> list[str]:
    """Event page slugs modified since ``since`` whose slug date (if any) is not past."""
    slugs: list[str] = []
    for url, lastmod in _SITEMAP_ROW.findall(xml):
        if "/event-details/" not in url or (lastmod and lastmod[:10] < since.isoformat()):
            continue
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        dated = _SLUG_DATE.search(slug)
        if dated and dated[1] < today.isoformat():
            continue
        slugs.append(slug)
    return list(dict.fromkeys(slugs))


def is_english_twin(slug: str, slugs: list[str]) -> bool:
    """``1612eng`` when ``1612heb`` is also listed: the same event's English page."""
    return slug.endswith("eng") and f"{slug[:-3]}heb" in slugs


def _start_of(row: dict[str, Any]) -> datetime | None:
    return parse_iso(((row.get("scheduling") or {}).get("config") or {}).get("startDate"))


def parse_event(row: dict[str, Any], settings: LieblingSettings, timezone: str) -> ScrapedEvent | None:
    """One Wix Events object -> an event; None when cancelled, ended or undated (a course)."""
    if row.get("status") in (_ENDED, _CANCELED):
        return None
    config = (row.get("scheduling") or {}).get("config") or {}
    start = parse_iso(config.get("startDate"))
    title = clean_str(row.get("title"))
    slug = clean_str(row.get("slug"))
    if config.get("scheduleTbd") or start is None or not title or not slug:
        return None
    tz = zone(config.get("timeZoneId") or timezone)
    end = parse_iso(config.get("endDate"))
    place = row.get("location") or {}
    online = place.get("type") == _ONLINE
    coords = place.get("coordinates") or {}
    address = clean_str(place.get("address"))
    street = address.split(",")[0].strip() if address else None
    at_house = bool(street and settings.venue_street in street)
    registration = row.get("registration") or {}
    kind = registration.get("type")
    ticketing = registration.get("ticketing") or {}
    low = to_decimal((ticketing.get("lowestTicketPrice") or {}).get("amount"))
    high = to_decimal((ticketing.get("highestTicketPrice") or {}).get("amount"))
    sold_out = bool(ticketing.get("soldOut"))
    url = settings.site_url + settings.event_path.format(slug=slug)
    external = clean_str((registration.get("external") or {}).get("registration"))
    tickets: list[TicketTier] = []
    if kind == _RSVP:  # Wix RSVP: registration with no payment
        tickets = [TicketTier(name="הרשמה חופשית", price=None, is_free=True)]
    elif kind in (_TICKETS, _EXTERNAL) and low is not None and low > 0:
        status = TierStatus.SOLD_OUT if sold_out else TierStatus.ON_SALE
        tickets = [TicketTier(name="כרטיס", price=low, is_sold_out=sold_out, status=status)]
        if high is not None and high != low:
            tickets.append(TicketTier(name="כרטיס", price=high, is_sold_out=sold_out, status=status))
    image = (row.get("mainImage") or {}).get("url")
    lower = title.lower()
    labels = [label for word, label in settings.title_labels.items() if word.lower() in lower]
    labels += [label for host, label in settings.shop_labels.items() if external and host in external]
    labels = list(dict.fromkeys(labels))
    return ScrapedEvent(
        source=LieblingScraper.name,
        source_event_id=str(row.get("id")),
        url=url,
        title=title,
        description=html_to_text(clean_str(row.get("description")) or clean_str(row.get("about"))),
        start_at=start.astimezone(tz),
        end_at=end.astimezone(tz) if end and end > start else None,
        venue_name=clean_str(place.get("name")) if online else (settings.venue_name if at_house else street),
        address=None if online else street,
        city=None if online else settings.city,
        latitude=None if online else to_float(coords.get("lat")),
        longitude=None if online else to_float(coords.get("lng")),
        source_genres=labels,
        organizer=settings.venue_name,
        images=[image] if isinstance(image, str) and image.startswith("http") else [],
        min_price=low if tickets and not tickets[0].is_free else None,
        max_price=(high or low) if tickets and not tickets[0].is_free else None,
        is_sold_out=sold_out,
        tickets=tickets,
        extra={"purchase_url": external or url, "registration": kind},
    )


__all__ = ["LieblingScraper", "parse_event", "sitemap_slugs", "warmup_events"]
