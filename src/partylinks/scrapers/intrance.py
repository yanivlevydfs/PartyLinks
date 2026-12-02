"""IN TRANCE (intrance.co.il) - the Israeli trance / techno portal and the producer of its own nights.

The site is static (Netlify). Its events engine (``/js/events.js``) reads one file,
``/data/events_live.json`` ("the source of truth": every event the site shows, past and upcoming,
14 on 2.12.2026): slug, name, subtitle, date, doors, end time, venue, street, city, artists, genre
slugs ("classic-trance", "uplifting-trance"), the IWANT ticket link, a price text ("79 ₪"), a minimum
age and the posters. One request lists everything; past rows are dropped before any other request.

Every current event's own page (``/events/<slug>/``) is then read once for its JSON-LD
``MusicEvent``: the line-up the feed may leave empty (``performer``, with the artist page in
``sameAs``) and the offer. Each performer with an artist page on the site gives an artist profile
(``MusicGroup``: genre, photo, Spotify / Discogs / Wikidata links) for our artist book.

Every slug: the sitemap's ``/events/<slug>/`` entries are compared with the feed; one the feed lacks
is read from its page's JSON-LD (none on 2.12.2026: the sitemap's 14 = the feed's 14). The ``/en/``
pages repeat the same events in English and are not read.

IWANT short links ("iwant.co.il/INTRANCE") are read once each for their canonical
``event.php?id=N`` URL, so the listing merges with IWANT's own.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import urljoin, urlparse

from pydantic import Field
from selectolax.lexbor import LexborHTMLParser

from partylinks.artists import ArtistProfile
from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import ParseError, clean_str, jsonld_nodes, read_clock, schema_types, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_FREE = ("חינם", "כניסה חופשית", "ללא עלות", "free")
_PRICE = re.compile(r"(\d+(?:\.\d+)?)")
_SLUG_DATE = re.compile(r"(\d{4})(?:-(\d{2})-(\d{2}))?/?$")


class InTranceSettings(SourceSettings):
    site_url: str = "https://intrance.co.il"
    feed_path: str = "/data/events_live.json"
    events_path: str = "/events/"
    sitemap_path: str = "/sitemap.xml"
    artists_path: str = "/artists/"
    # The artist catalog (the sitemap's /artists/<slug>/ pages, 1,363 on 2.12.2026): pages not saved yet
    # are read, up to this many a run (0 = none), so the whole catalog lands in two runs and later runs read
    # only the new ones.
    max_new_artists: int = 700
    # The site's genre slugs, as its own events engine labels them; unknown slugs pass with "-" as " ".
    genre_labels: dict[str, str] = Field(
        default_factory=lambda: {
            "classic-trance": "classic trance",
            "uplifting-trance": "uplifting trance",
            "progressive-trance": "progressive trance",
            "vocal-trance": "vocal trance",
            "tech-trance": "tech trance",
            "club-trance": "club trance",
            "goa-trance": "goa trance",
            "full-on": "full on",
            "melodic-techno": "melodic techno",
            "progressive-house": "progressive house",
        }
    )
    # Box office short links whose page names the canonical event URL (rel=canonical).
    canonical_hosts: list[str] = Field(default_factory=lambda: ["iwant.co.il"])
    # Image paths on the site that are posters / gallery shots, not an artist's photo.
    non_photo_paths: list[str] = Field(default_factory=lambda: ["/img/events/", "/img/gallery/"])
    # Artist-page links that are profiles worth keeping (the rest of sameAs is dropped).
    profile_hosts: list[str] = Field(
        default_factory=lambda: ["open.spotify.com", "www.discogs.com", "www.wikidata.org", "soundcloud.com"]
    )


class InTranceScraper(BaseScraper[InTranceSettings]):
    name = "intrance"
    settings_model = InTranceSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        feed = await self.get_json(s.site_url + s.feed_path)
        rows = parse_feed(feed)
        known = {str(r.get("slug")) for r in rows}
        sitemap = await self.optional("sitemap", self.get_text(s.site_url + s.sitemap_path)) or ""
        today = datetime.now(zone(self.timezone)).date()
        for slug in sorted(set(sitemap_event_slugs(sitemap, s.events_path)) - known):
            if slug_is_past(slug, today):
                continue
            row = await self.optional(f"page {slug}", self._page_row(slug))
            if row:
                rows.append(row)
        retention = RetentionSettings()
        current: list[ScrapedEvent] = []
        for row in rows:
            try:
                event = parse_event(row, s, self.timezone)
            except Exception as exc:  # noqa: BLE001 - one bad row must not cost the others
                self.record_failure(f"event {row.get('slug')}", exc)
                continue
            if event is not None and is_current(
                event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known
            ):
                current.append(event)
        for event in sorted(
            current, key=lambda e: e.start_at or datetime.max.replace(tzinfo=zone(self.timezone))
        ):  # nearest first
            page = await self.optional(f"page {event.source_event_id}", self.get_text(str(event.url)))
            if page:
                event = await self._with_page(event, page)
            link = event.extra.get("purchase_url")
            if link and urlparse(link).hostname in s.canonical_hosts and "event.php" not in link:
                canonical = await self.optional(f"canonical {link}", self._canonical(link))
                if canonical:
                    event = event.model_copy(update={"extra": {**event.extra, "purchase_url": canonical}})
            yield event
        if s.max_new_artists > 0:
            await self._read_artists(sitemap_artist_urls(sitemap, s.site_url, s.artists_path))

    async def _read_artists(self, urls: list[str]) -> None:
        """The catalog's artist pages not saved yet (nor read for a lineup this run), into ``artist_profiles``."""
        done = {p.profile_url for p in (*self.known_artists.values(), *self.artist_profiles)}
        new = [u for u in urls if u not in done][: self.settings.max_new_artists]
        self.log.debug("artist catalog: %d pages, %d new to read", len(urls), len(new))
        for url in new:
            page = await self.optional(f"artist {url}", self.get_text(url))
            if page and (profile := parse_artist(page, url, self.settings)):
                self.artist_profiles.append(profile)

    async def _page_row(self, slug: str) -> dict[str, Any] | None:
        s = self.settings
        url = f"{s.site_url}{s.events_path}{slug}/"
        node = page_event(await self.get_text(url))
        return row_from_jsonld(node, slug) if node else None

    async def _with_page(self, event: ScrapedEvent, page: str) -> ScrapedEvent:
        node = page_event(page)
        if not node:
            return event
        update: dict[str, Any] = {}
        performers = [p for p in node.get("performer") or [] if isinstance(p, dict) and clean_str(p.get("name"))]
        if performers and not event.artists:
            update["artists"] = [str(clean_str(p.get("name"))) for p in performers]
        profiles = []
        for performer in performers:
            link = clean_str(performer.get("sameAs"))
            if not link or urlparse(link).hostname != urlparse(self.settings.site_url).hostname:
                continue
            artist_page = await self.optional(f"artist {link}", self.get_text(link))
            profile = parse_artist(artist_page, link, self.settings) if artist_page else None
            if profile:
                profiles.append(profile)
        if profiles:
            update["artist_profiles"] = profiles
        offer = node.get("offers") if isinstance(node.get("offers"), dict) else {}
        link = clean_str(offer.get("url"))
        if link and not event.extra.get("purchase_url"):
            update["extra"] = {**event.extra, "purchase_url": link}
        if str(offer.get("availability") or "").endswith("SoldOut"):
            update["is_sold_out"] = True
        return event.model_copy(update=update) if update else event

    async def _canonical(self, url: str) -> str | None:
        node = LexborHTMLParser(await self.get_text(url)).css_first('link[rel="canonical"]')
        return clean_str(node.attributes.get("href")) if node else None


def parse_feed(feed: Any) -> list[dict[str, Any]]:
    """The feed's event rows."""
    rows = feed.get("events") if isinstance(feed, dict) else None
    if not isinstance(rows, list):
        raise ParseError("events_live.json has no events list")
    return [r for r in rows if isinstance(r, dict)]


def sitemap_event_slugs(xml: str, events_path: str = "/events/") -> list[str]:
    """``/events/<slug>/`` slugs in the sitemap (the Hebrew pages; ``/en/`` repeats them)."""
    found = re.findall(r"<loc>\s*https?://[^/<]+" + re.escape(events_path) + r"([^/<]+)/?\s*</loc>", xml)
    return list(dict.fromkeys(found))


def sitemap_artist_urls(xml: str, site_url: str, artists_path: str = "/artists/") -> list[str]:
    """The artist pages in the sitemap (the Hebrew ones; ``/en/`` repeats them), as the site writes them."""
    slugs = re.findall(r"<loc>\s*https?://[^/<]+" + re.escape(artists_path) + r"([^/<]+)/?\s*</loc>", xml)
    return [f"{site_url}{artists_path}{slug}/" for slug in dict.fromkeys(slugs)]


def slug_is_past(slug: str, today: date) -> bool:
    """A slug that ends in a past date or year ("ram-2022", "feel-the-muzic-2026-05-07")."""
    found = _SLUG_DATE.search(slug)
    if not found:
        return False
    if found[2]:
        try:
            return date(int(found[1]), int(found[2]), int(found[3])) < today
        except ValueError:
            return False
    return int(found[1]) < today.year


def page_event(page: str) -> dict[str, Any] | None:
    """The page's ``MusicEvent`` / ``Event`` node."""
    for node in jsonld_nodes(page):
        if schema_types(node) & {"musicevent", "event"}:
            return node
    return None


def row_from_jsonld(node: dict[str, Any], slug: str) -> dict[str, Any]:
    """A feed-shaped row from an event page's JSON-LD (for a slug the feed lacks)."""
    location = node.get("location") if isinstance(node.get("location"), dict) else {}
    address = location.get("address") if isinstance(location.get("address"), dict) else {}
    offer = node.get("offers") if isinstance(node.get("offers"), dict) else {}
    start = str(node.get("startDate") or "")
    image = node.get("image")
    return {
        "slug": slug,
        "name": node.get("name"),
        "date": start[:10],
        "doors": start[11:16],
        "venue": location.get("name"),
        "address": address.get("streetAddress"),
        "city": address.get("addressLocality"),
        "artists": [p.get("name") for p in node.get("performer") or [] if isinstance(p, dict)],
        "genres": [],
        "ticket_url": offer.get("url") or "",
        "posters": image if isinstance(image, list) else [image],
        "cancelled": str(node.get("eventStatus") or "").endswith(("EventCancelled", "EventPostponed")),
    }


def parse_price(text: Any) -> tuple[Decimal | None, bool]:
    """(price, free) from the feed's price text: "79 ₪" is 79; free only when the text says so, a bare 0 is
    no price."""
    value = clean_str(text)
    if not value:
        return None, False
    if any(word in value.lower() for word in _FREE):
        return None, True
    found = _PRICE.search(value.replace(",", ""))
    price = Decimal(found[1]) if found else None
    return (price if price else None), False


def parse_event(row: dict[str, Any], settings: InTranceSettings, timezone: str) -> ScrapedEvent | None:
    """One feed row; None when cancelled."""
    if row.get("cancelled") or str(row.get("status") or "").lower() in {"cancelled", "canceled", "postponed"}:
        return None
    slug, title = clean_str(row.get("slug")), clean_str(row.get("name"))
    day = clean_str(row.get("date"))
    if not slug or not title or not day:
        raise ParseError("event without slug, name or date")
    tz = zone(timezone)
    doors = read_clock(row.get("doors"))
    start = datetime.combine(date.fromisoformat(day), doors or datetime.min.time(), tzinfo=tz)
    end = None
    close = read_clock(row.get("end_time"))
    if doors and close:
        end = datetime.combine(start.date(), close, tzinfo=tz)
        if end <= start:
            end += timedelta(days=1)  # "23:00" to "05:00"
    venue, street, city = clean_str(row.get("venue")), clean_str(row.get("address")), clean_str(row.get("city"))
    posters = [p for p in [*(row.get("posters") or []), row.get("poster")] if isinstance(p, str) and p.strip()]
    images = list(dict.fromkeys(urljoin(settings.site_url + "/", p) for p in posters))
    genres = [
        settings.genre_labels.get(g, g.replace("-", " ")).lower()
        for g in row.get("genres") or []
        if isinstance(g, str) and g.strip()
    ]
    price, free = parse_price(row.get("price"))
    link = clean_str(row.get("ticket_url"))
    subtitle = clean_str(row.get("subtitle"))
    age = row.get("min_age")
    return ScrapedEvent(
        source=InTranceScraper.name,
        source_event_id=slug,
        url=f"{settings.site_url}{settings.events_path}{slug}/",
        title=title,
        description=subtitle,
        start_at=start,
        end_at=end,
        time_known=doors is not None,
        venue_name=venue,
        address=", ".join(p for p in (street, city) if p) or venue,
        city=city,
        source_genres=genres or ["trance"],  # a trance portal: a row with no genre is a trance night
        artists=[n for a in row.get("artists") or [] if (n := clean_str(a))],
        images=images,
        min_price=price,
        max_price=price,
        tickets=[TicketTier(name="כניסה חופשית", price=0, is_free=True)]
        if free
        else [TicketTier(name="כרטיס", price=price)]
        if price is not None
        else [],
        min_age=age if isinstance(age, int) and age > 0 else None,
        extra={"purchase_url": link} if link else {},
    )


def parse_artist(page: str, url: str, settings: InTranceSettings) -> ArtistProfile | None:
    """An artist page's ``MusicGroup`` / ``Person``: genre, photo and profile links."""
    for node in jsonld_nodes(page):
        if not schema_types(node) & {"musicgroup", "person", "performinggroup"}:
            continue
        name = clean_str(node.get("name"))
        if not name:
            continue
        same = node.get("sameAs")
        links = [u for u in (same if isinstance(same, list) else [same]) if isinstance(u, str)]
        links = [u for u in links if urlparse(u).hostname in settings.profile_hosts]
        spotify = next((u for u in links if "open.spotify.com" in u), None)
        genre = node.get("genre")
        genre_text = ", ".join(g for g in genre if isinstance(g, str)) if isinstance(genre, list) else clean_str(genre)
        image = node.get("image")
        return ArtistProfile(
            name=name,
            source=InTranceScraper.name,
            genre=genre_text or None,
            # An event poster or gallery shot is no artist photo (Ferry Corsten's is his 2023 night's poster).
            image_url=urljoin(url, image)
            if isinstance(image, str) and image.strip() and not any(p in image for p in settings.non_photo_paths)
            else None,
            spotify_url=spotify,
            profile_url=url,
            links=[u for u in links if u != spotify],
        )
    return None
