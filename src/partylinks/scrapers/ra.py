"""Resident Advisor (ra.co): the electronic-music guide's listings in Israel.

RA's own pages read its public GraphQL endpoint (``https://ra.co/graphql``, queries only; robots.txt allows it).
One query names RA's areas in Israel (``country(urlCode: "IL")``: today "All" = the country and "Tel Aviv"); then
``eventListings`` per area from today (Israel's date), sorted by listing date, page by page to ``totalResults``.
A multi-day event is listed once per day (Tel Aviv Pride: 7 listings), so listings are merged by event id; an event
listed in both areas is read once. Each event comes with its title, start and end (the venue's local time, with no
offset: read as Israel time), the whole text and the lineup, the venue (name, address, RA's point), RA's genres,
the minimum age, the flyers and the cost as the promoter wrote it.

What RA lacks: a currency. The cost is free text ("50", "₪"); a price is kept only when the text names shekels
("₪50", "50 NIS"), a free entry only when it says so ("free", "חינם"); a bare number or 0 is no price. RA's point is
a placeholder for some venues (0, 0 for a TBA venue; 32, 35 for Sexy Fish): such a point is dropped and the address
geocoded. A TBA venue has no place: its area's city only. A listing whose title is only its promoter's name at a TBA
venue (Zygo's "zygo events", "an upcoming event series ... launching next year") is a placeholder, not an event.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import datetime, tzinfo
from decimal import Decimal
from typing import Any

from pydantic import Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import ParseError, clean_str, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

AREAS_QUERY = """query Areas($code: String) {
  country(urlCode: $code) { id name areas { id name urlName isCountry } }
}"""

LISTINGS_QUERY = """query Listings($filters: FilterInputDtoInput, $page: Int, $pageSize: Int) {
  eventListings(filters: $filters, pageSize: $pageSize, page: $page, sort: {listingDate: {order: ASCENDING}}) {
    totalResults
    data { id listingDate event {
      id title date startTime endTime content lineup cost minimumAge isTicketed contentUrl
      images { filename type }
      venue { id name address contentUrl area { id name } location { latitude longitude } }
      genres { id name }
      artists { id name }
      promoters { id name }
    } }
  }
}"""

_ARTIST_TAG = re.compile(r"<artist[^>]*>(.*?)</artist>", re.IGNORECASE | re.DOTALL)
_TAG = re.compile(r"<[^>]+>")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_SHEKEL = re.compile(r"(?:₪\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?:₪|nis\b|ils\b|ש\"ח|ש״ח|שקל))", re.IGNORECASE)
_FREE = re.compile(r"^\s*(?:free|חינם|כניסה חופשית|free entry)\s*!?\s*$", re.IGNORECASE)
_TBA = re.compile(r"^\s*tba\b", re.IGNORECASE)


class RaSettings(SourceSettings):
    site_url: str = "https://ra.co"
    api_path: str = "/graphql"
    country_code: str = "IL"
    page_size: int = 100
    max_pages: int = 50  # a stop for a runaway listing only: 5,000 listings (11 today)
    # RA area id -> the city of an event with no venue address (a TBA venue); the country area has none.
    area_cities: dict[str, str] = Field(default_factory=dict)
    # RA genre -> the words our genres read (RA's names that our keywords miss or misread).
    labels: dict[str, list[str]] = Field(default_factory=dict)


class RaScraper(BaseScraper[RaSettings]):
    name = "ra"
    settings_model = RaSettings

    def default_headers(self) -> dict[str, str]:
        # What ra.co's own pages send to its GraphQL endpoint.
        return {"Referer": f"{self.settings.site_url}/events/il/telaviv", "ra-content-language": "en"}

    async def _query(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        body = await self.post_json(
            self.settings.site_url + self.settings.api_path,
            json={"query": query, "variables": variables},
            expect=dict,
        )
        if body.get("errors") and not body.get("data"):
            raise ParseError(f"graphql: {str(body['errors'])[:200]}")
        data = body.get("data")
        if not isinstance(data, dict):
            raise ParseError("graphql answer without data")
        return data

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        tz = zone(self.timezone)
        data = await self._query(AREAS_QUERY, {"code": s.country_code})
        areas = [str(a["id"]) for c in data.get("country") or [] for a in c.get("areas") or [] if a.get("id")]
        if not areas:
            raise ParseError(f"no RA areas for {s.country_code}")
        today = datetime.now(tz).date().isoformat()
        events: dict[str, dict[str, Any]] = {}
        for area in areas:
            for row in await self.optional(f"area {area}", self._area_listings(area, today)) or []:
                event = row.get("event") if isinstance(row, dict) else None
                if isinstance(event, dict) and event.get("id") is not None:
                    events.setdefault(str(event["id"]), event)
        self.log.debug("%d areas, %d events", len(areas), len(events))
        retention = RetentionSettings()
        for event_id, raw in sorted(events.items(), key=lambda kv: str(kv[1].get("startTime") or "")):
            try:
                event = parse_event(raw, s, tz)
            except Exception as exc:  # noqa: BLE001 - one bad event must not cost the others
                self.record_failure(f"event {event_id}", exc)
                continue
            if event and is_current(event.start_at, event.end_at, retention, self.timezone):
                yield event

    async def _area_listings(self, area: str, today: str) -> list[dict[str, Any]]:
        s = self.settings
        rows: list[dict[str, Any]] = []
        for page in range(1, s.max_pages + 1):
            data = await self._query(
                LISTINGS_QUERY,
                {
                    "filters": {"areas": {"eq": int(area)}, "listingDate": {"gte": f"{today}T00:00:00.000Z"}},
                    "page": page,
                    "pageSize": s.page_size,
                },
            )
            listing = data.get("eventListings") or {}
            batch = [r for r in listing.get("data") or [] if isinstance(r, dict)]
            rows += batch
            total = listing.get("totalResults")
            if not batch or len(batch) < s.page_size or (isinstance(total, int) and len(rows) >= total):
                break
        return rows


def _local(value: Any, tz: tzinfo) -> datetime | None:
    """RA's "2026-12-17T21:00:00.000": the venue's local time, no offset."""
    text = clean_str(value)
    if not text:
        return None
    return datetime.fromisoformat(text.replace("Z", "")[:19]).replace(tzinfo=tz)


def _point(venue: dict[str, Any]) -> tuple[float | None, float | None]:
    """RA's point, unless it is a placeholder: 0 / 0 (a TBA venue) or whole degrees (Sexy Fish's 32, 35)."""
    loc = venue.get("location") if isinstance(venue.get("location"), dict) else {}
    lat, lon = loc.get("latitude"), loc.get("longitude")
    if not isinstance(lat, int | float) or not isinstance(lon, int | float):
        return None, None
    if not lat or not lon or (float(lat).is_integer() and float(lon).is_integer()):
        return None, None
    return float(lat), float(lon)


def text_of(value: Any) -> str | None:
    """RA's text: light markdown (``**bold**``) and ``<artist id="..">Name</artist>`` tags, as plain text."""
    text = clean_str(value)
    if not text:
        return None
    text = _ARTIST_TAG.sub(r"\1", text)
    text = _BOLD.sub(r"\1", _TAG.sub("", text))
    return clean_str(text)


def artists_of(event: dict[str, Any]) -> list[str]:
    """RA's linked artists, else the ``<artist>`` tags of the lineup (its plain lines may be room names)."""
    names = [clean_str(a.get("name")) for a in event.get("artists") or [] if isinstance(a, dict)]
    names += [clean_str(_TAG.sub("", m)) for m in _ARTIST_TAG.findall(str(event.get("lineup") or ""))]
    return list(dict.fromkeys(n for n in names if n))


def tickets_of(cost: Any) -> list[TicketTier]:
    """The cost as RA states it: shekels only when the text names them, free only when it says so."""
    text = clean_str(cost)
    if not text:
        return []
    if _FREE.match(text):
        return [TicketTier(name="כניסה חופשית", price=Decimal(0), is_free=True)]
    prices = sorted({Decimal(a or b) for a, b in _SHEKEL.findall(text)})
    return [TicketTier(name=text[:80], price=p) for p in prices if p > 0]


def genres_of(event: dict[str, Any], s: RaSettings) -> list[str]:
    words: list[str] = []
    for genre in event.get("genres") or []:
        name = clean_str(genre.get("name")) if isinstance(genre, dict) else None
        if name:
            words += s.labels.get(name, [name])
    return list(dict.fromkeys(w.lower() for w in words))


def parse_event(event: dict[str, Any], s: RaSettings, tz: tzinfo) -> ScrapedEvent | None:
    event_id = clean_str(event.get("id"))
    title = clean_str(event.get("title"))
    start = _local(event.get("startTime"), tz) or _local(event.get("date"), tz)
    if not event_id or not title or start is None:
        raise ParseError("event without id, title or start")
    end = _local(event.get("endTime"), tz)
    venue = event.get("venue") if isinstance(event.get("venue"), dict) else {}
    venue_name = clean_str(venue.get("name"))
    tba = venue_name is None or bool(_TBA.match(venue_name))
    promoters = {clean_str(p.get("name")) for p in event.get("promoters") or [] if isinstance(p, dict)}
    if tba and title.lower() in {p.lower() for p in promoters if p}:
        return None  # a promoter's placeholder ("zygo events"), not an event
    area = venue.get("area") if isinstance(venue.get("area"), dict) else {}
    lat, lon = (None, None) if tba else _point(venue)
    address = None if tba else clean_str(venue.get("address"))
    content, lineup = text_of(event.get("content")), text_of(event.get("lineup"))
    if lineup and lineup.upper() != "TBA":
        content = f"{content}\n\nLineup:\n{lineup}" if content else f"Lineup:\n{lineup}"
    images = [clean_str(i.get("filename")) for i in event.get("images") or [] if isinstance(i, dict)]
    path = clean_str(event.get("contentUrl")) or f"/events/{event_id}"
    url = s.site_url + path if path.startswith("/") else path
    age = event.get("minimumAge")
    return ScrapedEvent(
        source=RaScraper.name,
        source_event_id=event_id,
        url=url,
        title=title,
        description=content,
        start_at=start,
        end_at=end if end and end > start else None,
        venue_name=None if tba else venue_name,
        address=address,
        city=s.area_cities.get(str(area.get("id"))),
        latitude=lat,
        longitude=lon,
        source_genres=genres_of(event, s),
        artists=artists_of(event),
        min_age=age if isinstance(age, int) and age > 0 else None,
        organizer=", ".join(sorted(p for p in promoters if p)) or None,
        images=[i for i in images if i and i.startswith("https://")],
        tickets=tickets_of(event.get("cost")),
        extra={"purchase_url": url} if event.get("isTicketed") else {},
    )
