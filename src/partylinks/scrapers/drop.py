"""Drop (tdrop.net) - self-serve ticketing for party producers: raves, house parties, festivals.

Next.js on Supabase; robots.txt allows everything. Listing: the sitemap lists every event page
(``/events/<16 hex>``, older ones base62; ~1,060 all-time) with ``lastmod`` set to the event's end
date, so only pages ending from yesterday on are read (~50), all of them. It is the site's whole
catalogue: the page's own ``/api/event/all`` (every section, "all" / "latest", total 1,066) holds
the same upcoming events, plus 3 past ones whose sale the producer paused (Nov 2026). Details: each
page's schema.org ``Event`` JSON-LD gives name, start/end, image, place, organizer and one ``Offer``
per ticket tier. Its times are the venue's wall clock written as UTC ("22:00:00.000Z" is a 22:00
party, as the API's ``eventStartTime`` and the texts say), so the clock is kept and the zone set.
Every offer's price reads "0" whatever the tier costs, so the tiers come from the JSON the page
itself loads (``/api/event/general/<id>``: ``eventTicketTypes`` with price, discount and round
status current / soon / soldout / expired); the JSON-LD offers stay as a fallback, price unknown.
The API adds the minimum age, the site's categories (Techno / Mainstream / Trance; few events
have one) and the description as the producer wrote it (HTML with its paragraphs and line-by-line lineups and
rules; the JSON-LD runs it all into one line, 4.12.2026), which replaces the JSON-LD's. Many raves name only a region ("מרכז הארץ", "השרון") until the location is sent to
ticket holders; the site has no city field, so the city comes from the place's name.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

from partylinks.config import RetentionSettings
from partylinks.countries import UNKNOWN_COUNTRY, country_code
from partylinks.models import ScrapedEvent, TicketTier, TierStatus
from partylinks.parsing import (
    ParseError,
    clean_str,
    has_time,
    html_to_text,
    jsonld_nodes,
    parse_iso,
    schema_types,
    to_decimal,
    to_int,
)
from partylinks.places import city_abroad
from partylinks.retention import is_current
from partylinks.scrapers.abroad import local_zone
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.partiq import israel_city

_URL = re.compile(r"<url>\s*<loc>\s*(https://[^<\s]+/events/([0-9A-Za-z]{8,}))\s*</loc>\s*(?:<lastmod>\s*([^<\s]+))?")
_PREFIX = re.compile(r"^\s*\[HTMLDESC\]\s*")
_AS_UTC = re.compile(r"(?:Z|[+-]00:?00)$")
# A place named only for the country is no place; the site's stand-in artwork is no artwork.
_NO_PLACE = {"israel", "ישראל", "to be announced"}
_NO_IMAGE = "/defaults/"


class DropSettings(SourceSettings):
    site_url: str
    sitemap_path: str


class DropScraper(BaseScraper[DropSettings]):
    name = "drop"
    settings_model = DropSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        urls = upcoming_urls(await self.get_text(s.site_url + s.sitemap_path), datetime.now(UTC) - timedelta(days=1))
        self.log.debug("listed %d upcoming events", len(urls))
        async for event in self.stream_isolated(urls, self._fetch_event, label=lambda u: u):
            if is_current(event.start_at, event.end_at, RetentionSettings(), self.timezone):
                yield event

    async def _fetch_event(self, url: str) -> ScrapedEvent | None:
        event = parse_event(await self.get_text(url), url, self.timezone)
        if event is None:
            return None
        api = f"{self.settings.site_url}/api/event/general/{event.source_event_id}"
        data = await self.optional(f"tickets {event.source_event_id}", self.get_json(api, expect=dict))
        return with_api_tickets(event, data or {})


def upcoming_urls(sitemap: str, since: datetime) -> list[str]:
    """Event pages whose ``lastmod`` (the event's end date) is ``since`` or later, soonest first; undated ones last.

    The sitemap is in no date order (Nov 2026): sorted, a cut run keeps the nearest.
    """
    urls: dict[str, datetime] = {}
    far = datetime.max.replace(tzinfo=UTC)
    for url, _, lastmod in _URL.findall(sitemap):
        day = parse_iso(lastmod, "UTC")
        if day is None or day >= since:
            urls.setdefault(url, day or far)
    return sorted(urls, key=urls.__getitem__)


def parse_event(page_html: str, url: str, timezone: str) -> ScrapedEvent | None:
    """The page's ``Event``; None when cancelled."""
    event = next((n for n in jsonld_nodes(page_html) if "event" in schema_types(n)), None)
    if event is None:
        raise ParseError(f"{url}: no Event JSON-LD")
    if str(event.get("eventStatus") or "").endswith("EventCancelled"):
        return None
    location = event.get("location") if isinstance(event.get("location"), dict) else {}
    address = location.get("address") if isinstance(location.get("address"), dict) else {}
    organizer = event.get("organizer") if isinstance(event.get("organizer"), dict) else {}
    offers = [o for o in _list(event.get("offers")) if isinstance(o, dict)]
    tickets = [_tier(o) for o in offers]
    venue = clean_str(location.get("name"))
    venue = None if venue and venue.casefold() in _NO_PLACE else venue
    street = clean_str(address.get("streetAddress"))
    country = (clean_str(address.get("addressCountry")) or "").upper()
    country = _abroad(venue) if country in ("", "IL") else country
    # Israel: a town the place names, a kibbutz / moshav of the CBS list too ("עין החורש", 19.12.2026). Abroad: the
    # place's part that is a city there ("Hilltop - Goa - India" -> Goa); Israel's towns never name one abroad.
    locality = clean_str(address.get("addressLocality"))
    city = locality or (_city_abroad(venue, country) if country else israel_city(street, venue))
    tz = local_zone(country, timezone, city) if country else timezone
    title, start = clean_str(event.get("name")), _wall_clock(event.get("startDate"), tz)
    if not title or not start:
        raise ParseError(f"{url}: Event without name or start")
    return ScrapedEvent(
        source=DropScraper.name,
        source_event_id=url.rstrip("/").rsplit("/", 1)[-1],
        url=clean_str(event.get("url")) or url,
        title=title,
        description=html_to_text(_PREFIX.sub("", str(event.get("description") or ""))),
        start_at=start,
        time_known=has_time(event.get("startDate")),
        end_at=_wall_clock(event.get("endDate"), tz),
        time_zone=tz if country else None,
        venue_name=venue,
        address=street if street != venue else None,
        city=city,
        country=country,
        organizer=clean_str(organizer.get("name")),
        images=[i for i in _list(event.get("image")) if isinstance(i, str) and _NO_IMAGE not in i],
        tickets=tickets,
        is_sold_out=bool(tickets) and all(t.status is TierStatus.SOLD_OUT for t in tickets),
    )


def _wall_clock(value: Any, tz: str) -> datetime | None:
    """The venue's clock reading: the page writes it as UTC ("2026-12-31T22:00:00.000Z" is a 22:00 party)."""
    text = clean_str(value)
    return parse_iso(_AS_UTC.sub("", text), tz) if text else None


def _abroad(venue: str | None) -> str | None:
    """ "Hilltop - Goa - India": a place named with its country last; the site gives no other sign of abroad."""
    parts = re.split(r"\s+-\s+|\s*,\s*", venue or "")
    code = country_code(parts[-1]) if len(parts) > 1 else None
    return None if code in (None, "IL", UNKNOWN_COUNTRY) else code


def _city_abroad(venue: str | None, country: str) -> str | None:
    """The part of "Hilltop - Goa - India" / "Pushkar , rajastan , India" that GeoNames knows as a city of ``country``."""
    parts = [p for p in re.split(r"\s+-\s+|\s*,\s*", venue or "") if p and country_code(p) != country]
    return next((p for p in parts if city_abroad(p, country)), None)


def _tier(offer: dict[str, Any]) -> TicketTier:
    """A ticket tier by name and availability; its price is not published (reads "0")."""
    sold_out = str(offer.get("availability") or "").endswith("SoldOut")
    return TicketTier(
        name=clean_str(offer.get("name")) or "כרטיס",
        status=TierStatus.SOLD_OUT if sold_out else TierStatus.ON_SALE,
        sale_start=parse_iso(offer.get("validFrom")),
        sale_end=parse_iso(offer.get("validThrough")),
    )


_STATUS = {"soon": TierStatus.COMING_SOON, "soldout": TierStatus.SOLD_OUT, "expired": TierStatus.CLOSED}


def with_api_tickets(event: ScrapedEvent, data: dict[str, Any]) -> ScrapedEvent:
    """``event`` with the event API's categories, minimum age, description (its lines kept) and priced tiers
    (JSON-LD tiers if it lists none)."""
    update: dict[str, Any] = {
        "source_genres": [
            c["name"].lower() for c in _list(data.get("categories")) if isinstance(c, dict) and c.get("name")
        ],
        "min_age": to_int(data.get("minAge")),
    }
    if description := html_to_text(_PREFIX.sub("", str(data.get("description") or ""))):
        update["description"] = description
    tickets = [_api_tier(t) for t in _list(data.get("eventTicketTypes")) if isinstance(t, dict)]
    if tickets:
        update |= {"tickets": tickets, "is_sold_out": all(t.status is TierStatus.SOLD_OUT for t in tickets)}
    return event.model_copy(update=update)


def _api_tier(t: dict[str, Any]) -> TicketTier:
    # The page's own rule: a discount counts only when it is above 0 and below the price.
    price, discount = to_decimal(t.get("price")), to_decimal(t.get("discountedPrice"))
    discounted = price is not None and discount is not None and 0 < discount < price
    quantity, sold = to_int(t.get("quantity")), to_int(t.get("soldQuantity")) or 0
    return TicketTier(
        source_ticket_id=clean_str(t.get("id")),
        name=clean_str(t.get("name")) or "כרטיס",
        price=discount if discounted else price,
        original_price=price if discounted else None,
        currency=clean_str(t.get("currency")) or "ILS",
        status=_STATUS.get(str(t.get("status")), TierStatus.ON_SALE),
        remaining=max(quantity - sold, 0) if quantity is not None else None,
        sale_start=parse_iso(t.get("sellStartDateTimeWithTimezone")),
        sale_end=parse_iso(t.get("sellEndDateTimeWithTimezone")),
    )


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value] if value else []
