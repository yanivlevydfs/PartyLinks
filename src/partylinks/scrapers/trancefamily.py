"""#TranceFamily (trance-family.com, with its Hebrew front trancefamily.net): a guide to trance events
around the world (club nights, festivals, NYE shows), each linked to its organiser's ticket page.

trance-family.com is WordPress with Modern Events Calendar (MEC). Its events are the ``mec-events`` post
type: the REST list ``/wp-json/wp/v2/mec-events`` (144 on 19.12.2026, 100 a page) names every slug, and the
``mec-events-sitemap.xml`` (145) is read too for a slug the REST list lacks. MEC's own ``/wp-json/mec/v1/events``
answers ``[]``. Neither list has the dates: each event page carries a schema.org ``MusicEvent`` (start and
end date, venue, town, country by name, performers, poster, the organiser's ticket link) and its write-up
(``.mec-single-event-description``: the paragraphs before the site's Instagram / Spotify / shop boxes).
A slug that starts with a past date ("2026-12-19-trance-friends-wroclaw") is not read; the others are.

The dates are days only. trancefamily.net's parties page (``/he/parties/``, one request) embeds the next
~6 weeks (``const WEV=[...]``, 13 on 19.12.2026) and gives a start time with its UTC offset for some of
them (``tm``); an event that has one there gets that time, the rest are day-only (``time_known`` False).
WEV's events in Israel link to intrance.co.il, not to a trance-family.com page: the intrance / iwant
sources read them.

The site lists no prices. Its one MEC category is "Festival" (42 events); every event is trance.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import AsyncIterator
from datetime import date, datetime, time
from typing import Any
from urllib.parse import urlparse

from pydantic import Field
from selectolax.lexbor import LexborHTMLParser

from partylinks.config import RetentionSettings
from partylinks.countries import UNKNOWN_COUNTRY, country_code
from partylinks.models import ScrapedEvent
from partylinks.parsing import ParseError, clean_str, html_to_text, jsonld_nodes, parse_iso, schema_types, zone
from partylinks.places import city_name
from partylinks.retention import is_current
from partylinks.scrapers.abroad import local_zone
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.partiq import israel_city

_SLUG_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})-")
_WEV = re.compile(r"const\s+WEV\s*=\s*(\[.*?\]);", re.DOTALL)
_COUNTRY_TAG = re.compile(r"\s*\(([A-Z]{2})\)\s*$")


class TranceFamilySettings(SourceSettings):
    site_url: str = "https://trance-family.com"
    rest_path: str = "/wp-json/wp/v2/mec-events?per_page=100&page={page}&_fields=id,slug,link,mec_category"
    sitemap_path: str = "/mec-events-sitemap.xml"
    events_path: str = "/events/"
    # trancefamily.net's parties page: the next weeks' events with their start times.
    times_url: str = "https://trancefamily.net/he/parties/"
    # MEC category ids -> the site's label (/wp-json/wp/v2/mec_category: one on 19.12.2026).
    categories: dict[int, str] = Field(default_factory=lambda: {4118: "festival"})
    # The write-up ends where the site's own boxes start (Instagram, Spotify, calendar, tags).
    text_stop_classes: list[str] = Field(
        default_factory=lambda: ["tf-insta-box", "tf-spotify-box", "mec-event-export-module"]
    )


class TranceFamilyScraper(BaseScraper[TranceFamilySettings]):
    name = "trancefamily"
    settings_model = TranceFamilySettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        slugs: dict[str, list[str]] = {}  # slug -> its site categories
        page = 1
        while True:
            rows = await self.get_json(s.site_url + s.rest_path.format(page=page))
            if not isinstance(rows, list) or not rows:
                break
            for row in rows:
                if isinstance(row, dict) and (slug := clean_str(row.get("slug"))):
                    slugs[slug] = [s.categories[c] for c in row.get("mec_category") or [] if c in s.categories]
            if len(rows) < 100:
                break
            page += 1
        sitemap = await self.optional("sitemap", self.get_text(s.site_url + s.sitemap_path)) or ""
        for slug in sitemap_slugs(sitemap, s.events_path):
            slugs.setdefault(slug, [])
        times_page = await self.optional("parties page", self.get_text(s.times_url)) or ""
        times = start_times(times_page, s.site_url)
        today = datetime.now(zone(self.timezone)).date()
        todo = sorted((slug for slug in slugs if not slug_is_past(slug, today)), key=slug_order)
        fresh = [slug for slug in todo if slug in self.fresh_ids]
        self.fresh_skipped += len(fresh)
        retention = RetentionSettings()

        async def read(slug: str) -> ScrapedEvent | None:
            url = f"{s.site_url}{s.events_path}{slug}/"
            event = parse_page(await self.get_text(url), url, slug, slugs[slug], times, s, self.timezone)
            if event is None or not is_current(
                event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known
            ):
                return None
            return event

        async for event in self.stream_isolated(
            [slug for slug in todo if slug not in self.fresh_ids], read, lambda slug: f"event {slug}"
        ):
            yield event


def sitemap_slugs(xml: str, events_path: str = "/events/") -> list[str]:
    """``/events/<slug>/`` slugs in the MEC sitemap."""
    found = re.findall(r"<loc>\s*https?://[^/<]+" + re.escape(events_path) + r"([^/<]+)/?\s*</loc>", xml)
    return list(dict.fromkeys(found))


def slug_date(slug: str) -> date | None:
    """The date a slug starts with ("2026-12-19-trance-friends-wroclaw"), if any."""
    found = _SLUG_DATE.match(slug)
    if not found:
        return None
    try:
        return date(int(found[1]), int(found[2]), int(found[3]))
    except ValueError:
        return None


def slug_is_past(slug: str, today: date) -> bool:
    day = slug_date(slug)
    return day is not None and day < today


def slug_order(slug: str) -> tuple[date, str]:
    """Nearest first: dated slugs by their date; undated ones after them, in the site's order kept by name."""
    return slug_date(slug) or date.max, slug


def start_times(page: str, site_url: str = "https://trance-family.com") -> dict[str, datetime]:
    """trancefamily.net's parties page: event page slug -> its start time (only the ones with ``tm``)."""
    found = _WEV.search(page)
    if not found:
        return {}
    try:
        rows = json.loads(found[1])
    except ValueError:
        return {}
    times: dict[str, datetime] = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        slug = _page_slug(row.get("u"), urlparse(site_url).hostname)
        start = parse_iso(row.get("tm")) if isinstance(row.get("tm"), str) else None
        if slug and start is not None and start.tzinfo is not None:
            times[slug] = start
    return times


def _page_slug(url: Any, host: str | None) -> str | None:
    """The slug of an event page on this site (WEV's events in Israel link to intrance.co.il)."""
    if not isinstance(url, str) or urlparse(url).hostname != host:
        return None
    parts = [p for p in urlparse(url).path.split("/") if p]
    return parts[-1] if len(parts) >= 2 and parts[-2] == "events" else None


def page_event(page: str) -> dict[str, Any] | None:
    """The page's ``MusicEvent`` / ``Event`` node."""
    for node in jsonld_nodes(page):
        if schema_types(node) & {"musicevent", "event"}:
            return node
    return None


def write_up(page: str, settings: TranceFamilySettings) -> str | None:
    """The event's own text: the description's headings and paragraphs before the site's boxes."""
    root = LexborHTMLParser(page).css_first(".mec-single-event-description")
    if root is None:
        return None
    parts: list[str] = []
    for node in root.iter():
        classes = set((node.attributes.get("class") or "").split())
        if classes & set(settings.text_stop_classes):
            break
        if node.tag in {"h1", "h2", "h3", "h4", "h5", "p", "ul", "ol"}:
            text = html_to_text(node.html)
            if text:
                parts.append(text)
    return "\n\n".join(parts) or None


def parse_page(
    page: str,
    url: str,
    slug: str,
    categories: list[str],
    times: dict[str, datetime],
    settings: TranceFamilySettings,
    timezone: str,
) -> ScrapedEvent | None:
    """One event page; None when cancelled or postponed."""
    node = page_event(page)
    if node is None:
        raise ParseError(f"{slug}: no MusicEvent")
    if str(node.get("eventStatus") or "").endswith(("EventCancelled", "EventPostponed")):
        return None
    title = clean_str(node.get("name"))
    first = clean_str(node.get("startDate"))
    if not title or not first:
        raise ParseError(f"{slug}: no name or start date")
    location = node.get("location") if isinstance(node.get("location"), dict) else {}
    address = location.get("address") if isinstance(location.get("address"), dict) else {}
    venue = clean_str(html.unescape(str(location.get("name") or "")))  # "H1 Club &amp; Lounge"
    locality = clean_str(html.unescape(str(address.get("addressLocality") or "")))
    tag = _COUNTRY_TAG.search(title)
    code = country_code(clean_str(address.get("addressCountry")) or (tag[1] if tag else None))
    abroad = code not in (UNKNOWN_COUNTRY, "IL")
    if abroad:
        city = city_name(locality, code) if locality else None
        tz = zone(local_zone(code, timezone, city))
    else:
        city = israel_city(locality, venue) or locality
        tz = zone(timezone)
    day = date.fromisoformat(first[:10])
    start = times.get(slug)
    known = start is not None and start.date() == day
    start_at = start.astimezone(tz) if known and start else datetime.combine(day, time(0, 0), tzinfo=tz)
    last = clean_str(node.get("endDate"))
    end_day = date.fromisoformat(last[:10]) if last else None
    # A festival over days ends on its last day; a one-day night has no end on the site (the end rule).
    end_at = datetime.combine(end_day, time(23, 59), tzinfo=tz) if end_day and end_day > day else None
    offer = node.get("offers") if isinstance(node.get("offers"), dict) else {}
    link = clean_str(offer.get("url"))
    image = node.get("image")
    images = [i for i in (image if isinstance(image, list) else [image]) if isinstance(i, str) and i.startswith("http")]
    performers = node.get("performer") or []
    artists = [
        n for p in (performers if isinstance(performers, list) else [performers])
        if isinstance(p, dict) and (n := clean_str(p.get("name"))) and n.lower() not in {"&friends", "friends"}
    ]  # fmt: skip
    return ScrapedEvent(
        source=TranceFamilyScraper.name,
        source_event_id=slug,
        url=url,
        title=_COUNTRY_TAG.sub("", title).strip(),
        description=write_up(page, settings) or clean_str(node.get("description")),
        start_at=start_at,
        end_at=end_at,
        time_known=known,
        venue_name=venue,
        address=", ".join(p for p in (venue, locality, clean_str(address.get("addressCountry"))) if p) or None,
        city=city,
        country=code if abroad else None,
        time_zone=str(tz) if abroad else None,
        source_genres=["trance", *categories],
        artists=list(dict.fromkeys(artists)),
        images=list(dict.fromkeys(images)),
        extra={"purchase_url": link} if link and urlparse(link).hostname not in {"trance-family.com"} else {},
    )
