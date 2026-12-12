"""Ecstatic Dance Israel (ecstaticdance.co.il, "אקסטטיק דאנס ישראל"): a network of ecstatic dance nights (free dance
to a DJ, no talking, no alcohol, no phones) in Tel Aviv (Suzanne Dellal), Pardes Hanna-Karkur, Haifa, Hod HaSharon,
Ma'ayan Tzvi (Hof HaCarmel), Mikhmoret, Beit Lehem HaGlilit, Modi'in, Jerusalem and Herzliya: the weekly sessions,
the special events and the network's productions (Made in Space, Soulful Sessions...), each sold on the site itself.

A Next.js app (Vercel) over a Supabase database; every page carries its data in the React Server Components
payload (``self.__next_f``). The listing pages (``/`` with each centre's coming dances, ``/e`` "אירועים וסשנים",
``/dances``, ``/special-events``, ``/djs`` and each ``/productions/<key>``) name the coming events' ids
(``/e/<uuid>``) and their start; each event page is read once, nearest first: its ``event`` object (title, the
whole text, ``starts_at`` / ``ends_at`` in UTC, ``location``, ``event_type``, ``cash_price``, places left, status,
picture), its ``center`` (the venue, the town, the site's own map point) and, for special events, its
``specialEventTiers`` (each tier's price and places left). An event with no ``ends_at`` gets enrichment's end rule
(the site shows the start only). Punch cards and package prices (``packageComparison``) are not a date's price and
are left out; a ``cash_price`` of 0 with no tier is no price (the site never calls a dance free).
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from datetime import tzinfo
from decimal import Decimal
from typing import Any

from pydantic import Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import ParseError, clean_str, parse_iso, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

# One Next.js flight row of the page: self.__next_f.push([1,"<JSON string>"]).
_FLIGHT = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_EVENT_LINK = re.compile(rf"/e/({_UUID})")
_EVENT_ID = re.compile(rf'"(?:event_id|eventId)":"({_UUID})"')
_PRODUCTION_LINK = re.compile(r'href="(/productions/[a-z0-9-]+)"')
_EVENT_OBJECT = '{"event":'  # the event page's own event object
_CENTER_OBJECT = re.compile(rf'\{{"id":"{_UUID}","name":')


class EcstaticDanceSettings(SourceSettings):
    site_url: str = "https://ecstaticdance.co.il"
    listing_paths: list[str] = Field(default_factory=lambda: ["/", "/e", "/dances", "/special-events", "/djs"])
    # The official locality of each centre (its slug) and of an organizer with no centre (its name).
    cities: dict[str, str] = Field(default_factory=dict)
    # event_type -> the site's own name of that kind (its "סוג אירוע" filter).
    type_labels: dict[str, str] = Field(
        default_factory=lambda: {
            "regular_session": "ריקוד קבוע",
            "special_event": "אירוע מיוחד",
            "workshop": "סדנה",
            "ceremony": "טקס",
        }
    )
    genre: str = "אקסטטיק דאנס"  # every event is an ecstatic dance (the site's whole subject)


class EcstaticDanceScraper(BaseScraper[EcstaticDanceSettings]):
    name = "ecstaticdance"
    settings_model = EcstaticDanceSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        tz = zone(self.timezone)
        starts: dict[str, str] = {}
        centers: dict[str, dict[str, Any]] = {}
        paths = list(s.listing_paths)
        done: set[str] = set()
        while paths:
            path = paths.pop(0)
            if path in done:
                continue
            done.add(path)
            page = await self.optional(f"listing {path}", self.get_text(s.site_url + path))
            if not page:
                continue
            for production in _PRODUCTION_LINK.findall(page):
                if production not in done:
                    paths.append(production)
            for event_id, start in listed_events(page).items():
                if start or event_id not in starts:
                    starts[event_id] = start
            centers.update(listed_centers(flight(page)))
        self.log.debug("listed %d events, %d centres", len(starts), len(centers))
        for event_id in sorted(starts, key=lambda i: (starts[i] == "", starts[i])):
            url = f"{s.site_url}/e/{event_id}"
            try:
                event = parse_event_page(await self.get_text(url), event_id, url, centers, s, tz)
            except Exception as exc:  # noqa: BLE001 - one bad page must not cost the others
                self.record_failure(f"event {event_id}", exc)
                continue
            if event and is_current(event.start_at, event.end_at, RetentionSettings(), self.timezone):
                yield event


def flight(page_html: str) -> str:
    """The page's Next.js flight data (``self.__next_f`` rows), decoded and joined."""
    rows = []
    for raw in _FLIGHT.findall(page_html):
        try:
            rows.append(json.loads(raw))
        except ValueError:
            continue
    return "".join(rows)


def listed_events(page_html: str) -> dict[str, str]:
    """Every event id the page names (links and data), with its ``starts_at`` when the data gives it ("" if not)."""
    data = flight(page_html)
    found = {event_id: "" for event_id in _EVENT_LINK.findall(page_html)}
    matches = list(_EVENT_ID.finditer(data))
    for i, match in enumerate(matches):
        # The start inside this id's own object: before the next id the data names.
        until = matches[i + 1].start() if i + 1 < len(matches) else len(data)
        nearby = re.search(r'"(?:starts_at|startsAt)":"([^"]+)"', data[match.end() : min(until, match.end() + 8000)])
        found[match.group(1)] = (nearby.group(1) if nearby else "") or found.get(match.group(1), "")
    return found


def listed_centers(data: str) -> dict[str, dict[str, Any]]:
    """The centres the page describes (id -> name, slug, venue, venueTown, point)."""
    decoder = json.JSONDecoder()
    centers = {}
    for match in _CENTER_OBJECT.finditer(data):
        try:
            obj, _ = decoder.raw_decode(data, match.start())
        except ValueError:
            continue
        if isinstance(obj, dict) and "venueTown" in obj and obj.get("id"):
            centers[str(obj["id"])] = obj
    return centers


def _decode_at(data: str, key: str) -> Any:
    """The JSON value that follows ``key`` (e.g. ``"center":``) in the flight data, or None."""
    at = data.find(key)
    if at < 0:
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(data, at + len(key))
    except ValueError:
        return None
    return value


def _text_ref(data: str, value: Any) -> str | None:
    """A flight text value: inline, or a ``"$1d"`` reference to the ``1d:T<hex length>,<text>`` row."""
    text = clean_str(value)
    if not text or not re.fullmatch(r"\$[0-9a-f]+", text):
        return text
    row = re.search(rf"(?<![0-9a-f]){re.escape(text[1:])}:T([0-9a-f]+),", data)
    if not row:
        return None
    raw = data[row.end() :].encode("utf-8")[: int(row.group(1), 16)]
    return clean_str(raw.decode("utf-8", errors="ignore"))


def parse_event_page(
    page_html: str,
    event_id: str,
    url: str,
    centers: dict[str, dict[str, Any]],
    s: EcstaticDanceSettings,
    tz: tzinfo,
) -> ScrapedEvent | None:
    data = flight(page_html)
    event = _decode_at(data, _EVENT_OBJECT)
    if not isinstance(event, dict) or str(event.get("event_id")) != event_id:
        raise ParseError("event page without its event data")
    if event.get("status") not in (None, "published"):
        return None  # a draft or a cancelled dance
    title = clean_str(event.get("title"))
    start = parse_iso(event.get("starts_at"))
    if not title or start is None:
        raise ParseError("event without title or start")
    start = start.astimezone(tz)
    end = parse_iso(event.get("ends_at"))
    end = end.astimezone(tz) if end and end > start else None

    center = _decode_at(data, '"center":')
    location = clean_str(event.get("location"))
    if not isinstance(center, dict):
        # An organizer with no centre (a production): the centre whose venue the location names, if any.
        place = (location or "").split("·")[0].strip().lower()
        center = next((c for c in centers.values() if place and _venue_of(c, place)), None)
    point = center.get("point") if isinstance(center, dict) else None
    lat = point.get("latitude") if isinstance(point, dict) else None
    lon = point.get("longitude") if isinstance(point, dict) else None
    organizer = clean_str(event.get("organization_name"))
    if isinstance(center, dict):
        venue = clean_str(center.get("venue")) or location
        town = clean_str(center.get("venueTown"))
        city = s.cities.get(str(center.get("slug"))) or s.cities.get(str(center.get("name")))
    else:
        parts = [p.strip() for p in (location or "").split("·") if p.strip()]
        venue = parts[0] if parts else None
        town = parts[1] if len(parts) > 1 else None
        city = s.cities.get(organizer or "")
    address = ", ".join(p for p in (venue, town) if p) or None
    if city and address and city.split("-")[0] not in address:
        address = f"{address}, {city}"

    kind = clean_str(event.get("event_type"))
    genres = [s.genre.lower()]
    if kind:
        genres.append(s.type_labels.get(kind, kind).lower())
    image = clean_str(event.get("image_url")) or clean_str(event.get("organization_cover_image_url"))
    artists = [a for a in (clean_str(n) for n in _decode_at(data, '"djNames":') or []) if a]
    return ScrapedEvent(
        source="ecstaticdance",
        source_event_id=event_id,
        url=url,
        title=title,
        description=_text_ref(data, event.get("description")) or _text_ref(data, event.get("description_curated")),
        start_at=start,
        end_at=end,
        venue_name=venue,
        address=address,
        city=city,
        latitude=float(lat) if lat is not None and lon is not None else None,
        longitude=float(lon) if lat is not None and lon is not None else None,
        source_genres=genres,
        organizer=organizer,
        artists=artists,
        images=[image] if image and image.startswith("https://") else [],
        tickets=tiers(event, _decode_at(data, '"specialEventTiers":')),
        extra={"purchase_url": url},
    )


def _venue_of(center: dict[str, Any], place: str) -> bool:
    """True when the location ("being Wellness Center · פרדס חנה-כרכור") starts with the centre's venue."""
    venue = clean_str(center.get("venue"))
    return venue is not None and place.startswith(venue.lower())


def tiers(event: dict[str, Any], special: Any) -> list[TicketTier]:
    """Special events: each tier with its price and places left; a dance: its single ticket (``cash_price``).

    A price of 0 is no price: the site has no free dances, and a special event's 0 means "see the tiers"."""
    out = []
    for tier in special if isinstance(special, list) else []:
        if not isinstance(tier, dict) or not tier.get("is_active", True):
            continue
        price = tier.get("price")
        left = tier.get("remaining")
        out.append(
            TicketTier(
                source_ticket_id=clean_str(tier.get("tier_id")),
                name=clean_str(tier.get("tier_key")) or "כרטיס",
                price=Decimal(str(price)) if isinstance(price, int | float) and price > 0 else None,
                remaining=left if isinstance(left, int) else None,
                is_sold_out=left == 0,
            )
        )
    if out:
        return out
    price = event.get("cash_price")
    if isinstance(price, int | float) and price > 0:
        left = event.get("remaining_count")
        return [
            TicketTier(
                name="כרטיס יחיד",
                price=Decimal(str(price)),
                remaining=left if isinstance(left, int) else None,
                is_sold_out=left == 0,
            )
        ]
    return []
