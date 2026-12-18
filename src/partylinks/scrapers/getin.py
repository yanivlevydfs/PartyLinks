"""GETIN (get-in.com) - an Israeli-founded ticketing platform for club nights and festivals, now mostly abroad
(New York, Los Angeles, Toronto, Dubai, Mexico, Uruguay, Thailand, Turkey, Ibiza) plus a few Israeli nights.
Producers sell on it directly, so its pages are the seller.

The platform moved on ~13.12.2026: getin.xyz now redirects to get-in.com, the old ``api.get-in.com``
``filter-events`` answers ``{"events": []}``, and the event pages render in the browser (no JSON-LD, no event
data in the server's HTML). The site's own API is ``api-new.getin.xyz/api`` (robots.txt there allows all):

* ``GET /events``: every upcoming public event in one answer (41 on 18.12.2026; no paging: ``page``, ``limit``,
  ``country_code`` and the like answer the same list). Measured 18.12.2026 that nothing is missing: the sitemap's
  165 event ids add 118 past events and 11 of the platform's tests, and the 168 explore / country / city / venue /
  producer pages link 115 events beyond the list, 111 past and 4 tests.
* ``GET /events/<id>``: local start and end with the venue's time zone, the venue (address, city, country,
  coordinates, slug, picture), the currency, the GETIN categories and the description.
* ``GET /events/<id>/tickets``: each ticket type with its price, sold out / coming soon, and the site's own kind:
  a registration ticket (``isRegistrationTicketType``, an RSVP: "Free before 11") is free entry, a regular one
  is paid; a regular ticket at 0 is no price.

Artists: no API names them. Each artist page in the sitemap (/artist/<slug>, ~240) holds, in its Next state,
the artist (photo, Spotify, links, genres) and its own ``upcoming_events``: that is how an event gets its lineup.
The page's "Happening soon" carousel links other artists' events, so only ``upcoming_events`` counts.

Requests per run: 1 list + 2 per event + 1 sitemap + 1 per artist page + venue pictures.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from functools import cache
from importlib import resources
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

from pydantic import Field

from partylinks.artists import ArtistProfile
from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier, TierStatus
from partylinks.parsing import ParseError, clean_str, html_to_text, to_decimal, to_float, zone
from partylinks.retention import is_current
from partylinks.scrapers.abroad import local_zone
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.venue_profiles import VENUE_PROFILE, VenueProfile

_LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")
_FLIGHT = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
# Artist page links worth keeping (the rest of its *_url keys are its own pictures).
_NOT_LINKS = {"image_url", "external_url"}


class GetinSettings(SourceSettings):
    api_url: str = "https://api-new.getin.xyz/api"
    site_url: str = "https://get-in.com"  # event, venue and artist pages
    sitemap_path: str = "/sitemap.xml"
    # Read every artist page in the sitemap for the events' lineups (~240 requests).
    read_artists: bool = True
    # An event with no category and no artist genre (a private birthday night): it is a club night.
    default_genre: str = "nightlife"
    # GETIN category names whose words name other genres as well: "indie dance" read as dance (ballet) and
    # as indie rock. Written as one word, it is indie dance alone (enrichment.genres.indie_dance).
    # "afro tech" (an artist genre) read as hi-tech: it is afro house.
    category_labels: dict[str, str] = Field(
        default_factory=lambda: {"indie dance": "indiedance", "afro tech": "afro house"}
    )
    # GETIN has no kids' category: an event whose title or text names one of these is a family event, not the
    # default club night (a parent-and-child pajama party in Rishon LeZion at 11:00 read as nightclubs, 18.12.2026).
    family_words: list[str] = Field(
        default_factory=lambda: [
            "לכל המשפחה",
            "הורה וילד",
            "הורים וילדים",
            "חוויה משפחתית",
            "for the whole family",
            "family-friendly",
            "family friendly",
            "kids party",
        ]
    )
    family_genre: str = "kids"
    # Artist genres (a Spotify match) dropped: a club night's "&friends" matched a metal band (Nov 2026).
    artist_genres_skip: list[str] = Field(default_factory=lambda: ["metal"])


@dataclass(frozen=True)
class ArtistPage:
    """One artist page: its profile and the ids of its own upcoming events."""

    profile: ArtistProfile
    events: tuple[str, ...]


class GetinScraper(BaseScraper[GetinSettings]):
    name = "getin"
    settings_model = GetinSettings

    def default_headers(self) -> dict[str, str]:
        return {"X-Requested-With": "XMLHttpRequest", "Origin": self.settings.site_url, "Accept": "application/json"}

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        rows = event_rows(await self.get_json(f"{s.api_url}/events"))
        if not rows:
            raise ParseError("events lists no event")
        lineups = await self._lineups() if s.read_artists else {}
        retention = RetentionSettings()
        venues: dict[str, VenueProfile] = {}

        async def fetch(row: dict[str, Any]) -> ScrapedEvent | None:
            event_id = str(row["event_id"])
            detail = await self.get_json(f"{s.api_url}/events/{event_id}")
            tickets = await self.optional(
                f"tickets {event_id}", self.get_json(f"{s.api_url}/events/{event_id}/tickets")
            )
            event = parse_event(row, detail, tickets, s, self.timezone)
            if event is None or not is_current(event.start_at, event.end_at, retention, self.timezone, now=_now()):
                return None
            event = with_artists(event, lineups.get(event_id, []), s)
            if profile := venue_of(_data(detail).get("venue") or row.get("venue"), s):
                venues.setdefault(profile.key, profile)
                event = event.model_copy(update={"extra": {**event.extra, VENUE_PROFILE: profile.key}})
            return event

        async for event in self.stream_isolated(rows, fetch, label=lambda r: str(r.get("event_id"))):
            yield event
        self.venue_profiles = await self._with_logos(list(venues.values()))
        self.log.debug("%d events listed, %d with a lineup, %d venue profiles", len(rows), len(lineups), len(venues))

    async def _lineups(self) -> dict[str, list[ArtistProfile]]:
        """Event id -> its artists, from every artist page the sitemap names (each page's own upcoming events)."""
        sitemap = await self.optional("sitemap", self.get_text(self.settings.site_url + self.settings.sitemap_path))
        pages = artist_pages(sitemap or "", self.settings.site_url)

        async def read(url: str) -> ArtistPage | None:
            return parse_artist_page(await self.get_text(url), url)

        out: dict[str, list[ArtistProfile]] = {}
        async for page in self.stream_isolated(pages, read, label=lambda u: u):
            if page is not None:
                for event_id in page.events:
                    out.setdefault(event_id, []).append(page.profile)
        return out

    async def _with_logos(self, profiles: list[VenueProfile]) -> list[VenueProfile]:
        async def logo(profile: VenueProfile) -> VenueProfile:
            if profile.logo_url:
                response = await self.optional(f"venue picture {profile.key}", self.request("GET", profile.logo_url))
                profile.logo = response.content if response is not None else None
            return profile

        return [p async for p in self.stream_isolated(profiles, logo, label=lambda p: p.key)]


def _data(answer: Any) -> dict[str, Any]:
    data = answer.get("data") if isinstance(answer, dict) else None
    return data if isinstance(data, dict) else {}


def event_rows(answer: Any) -> list[dict[str, Any]]:
    """``/events``: its rows with an id, once each, in order."""
    rows = answer.get("data") if isinstance(answer, dict) else None
    out: dict[str, dict[str, Any]] = {}
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and row.get("event_id") is not None:
            out.setdefault(str(row["event_id"]), row)
    return list(out.values())


def genre_labels(names: list[str], s: GetinSettings) -> list[str]:
    """GETIN's category / genre names as ``source_genres``: lower case, once each, relabelled where a
    name's words would read as other genres (``category_labels``)."""
    out = (n.strip().lower() for n in names if isinstance(n, str) and n.strip())
    return list(dict.fromkeys(s.category_labels.get(n, n) for n in out))


def artist_pages(xml: str, site_url: str) -> list[str]:
    """The sitemap's artist pages (/artist/<slug>), in order."""
    out = []
    for loc in dict.fromkeys(_LOC.findall(xml)):
        path = urlsplit(loc).path.strip("/").split("/")
        if loc.startswith(site_url) and len(path) == 2 and path[0] == "artist":
            out.append(loc)
    return out


def tiers(answer: Any, currency: str) -> list[TicketTier]:
    """``/events/<id>/tickets`` as tiers: a registration (RSVP) ticket is free entry, a regular one its price; a
    regular ticket at 0 or without a price, a donation and a waiting list say nothing of the price."""
    rows = _data(answer).get("tickets")
    out = []
    for t in rows if isinstance(rows, list) else []:
        if not isinstance(t, dict) or not (name := clean_str(t.get("name"))):
            continue
        status = (
            TierStatus.SOLD_OUT
            if t.get("isSoldOut")
            else TierStatus.COMING_SOON
            if t.get("isComingSoon")
            else TierStatus.ON_SALE
            if t.get("isActive", True)
            else TierStatus.CLOSED
        )
        price = to_decimal(t.get("price"))
        common = {"source_ticket_id": str(t["id"]) if t.get("id") is not None else None, "name": name, "status": status}
        if t.get("isRegistrationTicketType") and not price:
            out.append(TicketTier(**common, price=Decimal(0), is_free=True, currency=currency))
        elif t.get("isRegularTicketType") and price:
            out.append(TicketTier(**common, price=price, currency=currency))
    return out


def city_only(venue: dict[str, Any]) -> bool:
    """A "venue" that is its city alone ("Tel Aviv-Yafo, Israel", "Beverly Hills", "Playa del Carmen", 18.12.2026):
    its point is the city's centre, never a place to pin."""
    name, city = clean_str(venue.get("name")), clean_str(venue.get("city"))
    return bool(name and city and name.split(",")[0].strip().casefold() == city.casefold())


def _description(detail: dict[str, Any]) -> str | None:
    texts = detail.get("description_languages")
    for text in texts if isinstance(texts, list) else []:
        if isinstance(text, dict) and (body := html_to_text(str(text.get("description") or text.get("html") or ""))):
            return body
    return None


def parse_event(
    row: dict[str, Any], detail_answer: Any, tickets_answer: Any, s: GetinSettings, timezone: str
) -> ScrapedEvent | None:
    """One event from its list row, its detail and its tickets; None without a title or a start, or ended."""
    detail = _data(detail_answer)
    kind = detail.get("type") if isinstance(detail.get("type"), dict) else {}
    if kind.get("is_ended"):
        return None
    venue = detail.get("venue") if isinstance(detail.get("venue"), dict) else row.get("venue")
    venue = venue if isinstance(venue, dict) else {}
    tz = clean_str(detail.get("time_zone"))
    country = (clean_str(venue.get("country_code")) or "").upper() or (_zone_countries().get(tz) if tz else None)
    abroad = country not in (None, "IL", "PS")
    city = clean_str(venue.get("city"))
    tz = tz or (local_zone(country or "", timezone, city) if abroad else timezone)
    title = clean_str(detail.get("title")) or clean_str(row.get("title"))
    start = _local(detail.get("full_start_date") or row.get("start_date"), tz)
    end = _local(detail.get("full_end_date") or row.get("end_date"), tz)
    if not title or not start:
        return None
    place = {} if city_only(venue) else venue  # the city stands; no venue, no point
    lat, lon = to_float(place.get("lat")), to_float(place.get("lon"))
    images = detail.get("images") if isinstance(detail.get("images"), dict) else row.get("images")
    image = clean_str(images.get("desktop")) if isinstance(images, dict) else None
    categories = detail.get("event_categories") if isinstance(detail.get("event_categories"), list) else []
    names = [str(c["name"]) for c in categories if isinstance(c, dict) and c.get("name")]
    money = detail.get("currency") if isinstance(detail.get("currency"), dict) else {}
    currency = clean_str(money.get("name")) or "ILS"
    tickets = tiers(tickets_answer, currency)
    paid = [t.price for t in tickets if t.price]
    if not tickets and (low := to_decimal(detail.get("min_ticket_price"))):  # the tickets call failed
        high = to_decimal(detail.get("max_ticket_price")) or low
        paid = [low, high]
        tickets = [TicketTier(name="כרטיס", price=low, currency=currency)]
    slug = clean_str(detail.get("url_friendly")) or clean_str(row.get("url_friendly"))
    description = _description(detail)
    text = f"{title}\n{description or ''}".casefold()
    family = any(w.casefold() in text for w in s.family_words)
    genres = genre_labels(names, s) or [s.family_genre if family else s.default_genre]
    return ScrapedEvent(
        source=GetinScraper.name,
        source_event_id=str(row["event_id"]),
        url=f"{s.site_url}/event/{quote(slug or str(row['event_id']))}",
        title=title,
        description=description,
        start_at=start,
        end_at=end if end and end > start else None,
        time_known=True,
        venue_name=clean_str(place.get("name")),
        address=clean_str(place.get("address")),
        city=city,
        country=country if abroad else None,
        time_zone=tz if abroad else None,
        latitude=lat if lat is not None and lon is not None else None,
        longitude=lon if lat is not None and lon is not None else None,
        source_genres=genres,
        images=[image] if image else [],
        currency=currency if paid else "ILS",
        min_price=min(paid) if paid else None,
        max_price=max(paid) if paid else None,
        tickets=tickets,
    )


def with_artists(event: ScrapedEvent, artists: list[ArtistProfile], s: GetinSettings) -> ScrapedEvent:
    """The event with its lineup; the artists' genres join the event's when GETIN gave it no category."""
    if not artists:
        return event
    genres = [a.genre for a in artists if a.genre and not any(w in a.genre.lower() for w in s.artist_genres_skip)]
    update: dict[str, Any] = {"artists": [a.name for a in artists], "artist_profiles": list(artists)}
    if event.source_genres == [s.default_genre] and genres:
        update["source_genres"] = genre_labels(genres, s)
    return event.model_copy(update=update)


@cache
def _zone_countries() -> dict[str, str]:
    """IANA time zone -> ISO country, from tzdata's zone.tab ("Asia/Bangkok" -> "TH")."""
    table = resources.files("tzdata.zoneinfo").joinpath("zone.tab").read_text(encoding="utf-8")
    rows = (line.split("\t") for line in table.splitlines() if line and not line.startswith("#"))
    return {row[2]: row[0] for row in rows if len(row) >= 3}


def _flight(page_html: str) -> str:
    """The page's Next.js flight data (``self.__next_f`` chunks), decoded and joined."""
    out = []
    for chunk in _FLIGHT.findall(page_html):
        try:
            out.append(json.loads(chunk))
        except json.JSONDecodeError:
            continue
    return "".join(out)


def _flight_object(page_html: str, key: str, first: str) -> dict[str, Any]:
    """The object under ``"<key>":`` whose first key is ``first``, in the page's flight data; {} when absent."""
    data = _flight(page_html)
    at = data.find(f'"{key}":{{"{first}":')
    if at < 0:
        return {}
    at += len(key) + 3
    try:
        value, _ = json.JSONDecoder().raw_decode(data, at)
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def parse_artist_page(page_html: str, url: str) -> ArtistPage | None:
    """An artist page: its Next state's artist (name, photo, Spotify, links, genres) and its upcoming events."""
    artist = _flight_object(page_html, "artist", "id")
    if not (name := clean_str(artist.get("name"))):
        return None
    external = clean_str(artist.get("external_url"))
    links = [clean_str(v) for k, v in artist.items() if k.endswith("_url") and k not in _NOT_LINKS]
    if external and "spotify.com" not in external:
        links.append(external)
    genres = [g for g in (clean_str(x) for x in artist.get("genres") or []) if g]
    upcoming = artist.get("upcoming_events") if isinstance(artist.get("upcoming_events"), list) else []
    profile = ArtistProfile(
        name=name,
        source=GetinScraper.name,
        genre=genres[0] if genres else None,
        image_url=clean_str(artist.get("image_url")),
        spotify_url=external if external and "spotify.com" in external else None,
        profile_url=_plain(url),
        links=list(dict.fromkeys(u for u in links if u and u.startswith("http"))),
    )
    events = (str(e["id"]) for e in upcoming if isinstance(e, dict) and e.get("id") is not None)
    return ArtistPage(profile, tuple(dict.fromkeys(events)))


def venue_of(venue: Any, s: GetinSettings) -> VenueProfile | None:
    """The event's venue as a profile: name, address, coordinates, its GETIN page and its picture."""
    venue = venue if isinstance(venue, dict) else {}
    slug, name = clean_str(venue.get("slug")), clean_str(venue.get("name"))
    if not slug or not name or city_only(venue):
        return None
    lat, lon = to_float(venue.get("lat")), to_float(venue.get("lon"))
    return VenueProfile(
        key=f"{GetinScraper.name}-{quote(slug, safe='-_.')}",
        name=name,
        source=GetinScraper.name,
        aliases=[name],
        address=clean_str(venue.get("address")),
        latitude=lat if lat is not None and lon is not None else None,
        longitude=lon if lat is not None and lon is not None else None,
        profile_url=f"{s.site_url}/venue/{quote(slug)}",
        logo_url=clean_str(venue.get("image_url")),
    )


def _now() -> datetime:
    return datetime.now(UTC)


def _local(value: Any, tz: str) -> datetime | None:
    """ "2026-12-02 20:00:00" in the venue's zone."""
    text = clean_str(value)
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=zone(tz)) if text else None
    except ValueError:
        return None


def _plain(url: str) -> str:
    """The page without its query (?seller_code=getin)."""
    return urlunsplit(urlsplit(url)._replace(query="", fragment=""))
