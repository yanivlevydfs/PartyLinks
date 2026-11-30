"""Cinema City (cinema-city.co.il) - the chain's eight multiplexes (Glilot, Rishon LeZion,
Jerusalem, Netanya, Kfar Saba, Hadera, Ashdod, Be'er Sheva).

The site is a Wix front end; its showtimes come from the chain's PRES ticketing host
(tickets.cinema-city.co.il), the same JSON API as the ``pres`` source:

* ``GET /api/presentations/`` - every upcoming screening of every branch in one call (~4,000
  rows, ~6 MB): id, local ``dateTime``, ``businessDate`` (a 00:15 show belongs to the evening
  before), feature id/name/rating/duration/category, hall, branch (``venueLocationId`` /
  ``locationName``), languages, ``soldout``, hall type. No addresses or coordinates.
* ``GET /api/features/`` - every movie with its synopsis HTML and ``imageData`` (poster URL).
  Optional: without it events still carry everything but synopsis and poster.
* ``GET /api/presentations/<id>/ticketGroups`` - prices (see ``pres``), once per event and hall
  type (``venueTypeId``: regular, VIP...), from its first such screening. A day's price can differ
  (promotion days) and so can a show's (``featureTypeId`` 3), hence per event, not per hall.

One event per (movie, branch, business day) within ``days_ahead`` days; ``start_at`` is that
day's first screening, every time is listed in the description and ``extra.showtimes``. The
movie page is ``www.cinema-city.co.il/movie/<featureId>``; branch addresses (from the site's
/locations JSON-LD) are a settings mapping. robots.txt of www allows everything but
``?lightbox=`` URLs; the tickets host has none (404).

Every section of the Wix site (now playing, coming soon, VIP, kids, the Cinema+ pages: stand-up,
shows, kids' shows, Onyx, Russian, horror, Israeli cinema...) lists features of this one feed.
Its live shows in the halls (a comedian, a kids' musical) carry the site's category "SHOW" /
"מופע/הצגה" (``show_categories``): that label is declared instead of "קולנוע".
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from partylinks.films import RELEASED, release_day
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import ParseError, clean_str, html_to_text, parse_iso, to_int, zone
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.pres import parse_ticket_groups, with_tiers

_MIN_AGE = re.compile(r"מגיל\s*(\d{1,2})")  # "הותר מגיל 16"; not "עד גיל 9 בליווי מבוגר"


class Branch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address: str | None = None
    city: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class CinemaCitySettings(SourceSettings):
    api_url: str
    presentations_path: str
    features_path: str
    ticket_groups_path: str = "/api/presentations/{id}/ticketGroups"
    movie_url: str  # formatted with ``id`` (the feature id)
    days_ahead: int = Field(3, ge=1)
    default_runtime_minutes: int = Field(120, ge=1)  # a screening without durationInMinutes
    # featureCategoryName parts that mark a live show in a hall (the Cinema+ SHOW / STAND-UP / KIDSHOW pages);
    # not "KIDSHOW", which every kids' film carries too.
    show_categories: list[str] = Field(default_factory=lambda: ["SHOW", "מופע/הצגה"])
    # venueLocationId -> address / city (the API names the branch only).
    branches: dict[str, Branch] = Field(default_factory=dict)


class CinemaCityScraper(BaseScraper[CinemaCitySettings]):
    name = "cinemacity"
    settings_model = CinemaCitySettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        listing = await self.get_json(s.api_url + s.presentations_path, expect=dict)
        features = await self.optional("features", self.get_json(s.api_url + s.features_path, expect=list))
        today = datetime.now(zone(self.timezone)).date()
        events = parse_presentations(listing, features or [], s, self.timezone, today)
        self.log.debug("listed %d movie-days", len(events))

        async def priced(event: ScrapedEvent) -> ScrapedEvent:
            kinds: dict[Any, Any] = {}
            for screening in event.extra["screenings"]:
                kinds.setdefault(screening["hall_type"], screening["id"])
            tiers: list[TicketTier] = []
            for presentation in kinds.values():
                url = s.api_url + s.ticket_groups_path.format(id=presentation)
                payload = await self.optional(f"prices {event.source_event_id}", self.get_json(url, expect=dict))
                tiers += parse_ticket_groups(payload or {})
            return with_tiers(event, tiers) if tiers else event

        async for event in self.stream_isolated(events, priced, lambda e: e.source_event_id):
            yield event


def parse_presentations(
    listing: dict[str, Any], features: list[Any], s: CinemaCitySettings, timezone: str, today: date
) -> list[ScrapedEvent]:
    rows = listing.get("presentations")
    if not isinstance(rows, list):
        raise ParseError("listing without presentations")
    last_day = today + timedelta(days=s.days_ahead - 1)
    groups: dict[tuple[str, str, date], list[tuple[datetime, dict[str, Any]]]] = defaultdict(list)
    for row in rows:
        if not isinstance(row, dict) or row.get("private"):
            continue
        start = parse_iso(row.get("dateTime"), timezone)
        movie, branch = clean_str(row.get("featureId")), clean_str(row.get("venueLocationId"))
        if not start or not movie or not branch:
            continue
        try:
            day = date.fromisoformat(str(row.get("businessDate")))
        except ValueError:
            day = start.date()
        if today <= day <= last_day:
            groups[(movie, branch, day)].append((start, row))
    by_id = {clean_str(f.get("id")): f for f in features if isinstance(f, dict)}
    events = [
        parse_movie_day(movie, branch, day, sorted(shows, key=lambda x: x[0]), by_id.get(movie) or {}, s)
        for (movie, branch, day), shows in groups.items()
    ]
    # Soonest first: prices go one request at a time (~2,250 a run, Nov 2026), in this order, so a run cut
    # midway (a deploy) must already have saved the next days' screenings, not the feed's movie order.
    return sorted(events, key=lambda e: e.start_at.timestamp() if e.start_at else float("inf"))  # undated last


def parse_movie_day(
    movie: str, branch: str, day: date, shows: list[tuple[datetime, dict[str, Any]]], feature: dict[str, Any],
    s: CinemaCitySettings,
) -> ScrapedEvent:  # fmt: skip
    first = shows[0][1]
    times = list(dict.fromkeys(start for start, _ in shows))
    synopsis = html_to_text(clean_str(feature.get("synopsis")))
    lines = [synopsis, "הקרנות: " + ", ".join(t.strftime("%H:%M") for t in times)]
    rating = clean_str(first.get("featureRatingName"))
    age = _MIN_AGE.search(rating or "")
    place = s.branches.get(branch) or Branch()
    image = clean_str(feature.get("imageData"))
    categories = [c.strip() for c in (clean_str(first.get("featureCategoryName")) or "").split(",")]
    live = [c.lower() for c in categories if c in s.show_categories]
    extra = {
        # A live show in a hall (a category of show_categories, or none at all: רעותי, מותק Forever, 30.11.2026):
        # partylinks.films never takes it for a film, even with a date an earlier run stored.
        "live_show": bool(live) or not any(categories),
        "showtimes": [t.isoformat() for t in times],
        "movie_id": movie,
        "branch_id": branch,
        "original_title": clean_str(first.get("featureAdditionalName")),
        "runtime_minutes": to_int(first.get("durationInMinutes")),
        "rating": rating,
        "movie_genres": [g for g in [clean_str(first.get("featureCategoryName"))] if g],
        "language": clean_str(first.get("languageISO")),
        "dubbed": clean_str(first.get("dubbedLanguageISO")),
        "subtitles": clean_str(first.get("subbedLanguageISO")),
        "halls": list(dict.fromkeys(h for _, r in shows if (h := clean_str(r.get("venueName"))))),
        "screenings": [
            {"start": t.isoformat(), "id": r.get("id"), "hall_type": r.get("venueTypeId")} for t, r in shows
        ],
        "trailer": clean_str(feature.get("trailer")),
        # Opening day in Israel; a feature with no category is a live show (רעותי, מותק Forever: 30.11.2026), not a film.
        RELEASED: None if live or not any(categories) else release_day(feature.get("dateStarted")),
    }
    return ScrapedEvent(
        source=CinemaCityScraper.name,
        source_event_id=f"{movie}:{branch}:{day.isoformat()}",
        url=s.movie_url.format(id=movie),
        title=clean_str(first.get("featureName")) or clean_str(feature.get("name")) or movie,
        description="\n\n".join(line for line in lines if line),
        start_at=times[0],
        # Until the last screening ends: with no end, the day's listing is over 3 h after its first one.
        end_at=times[-1] + timedelta(minutes=to_int(first.get("durationInMinutes")) or s.default_runtime_minutes),
        venue_name=clean_str(first.get("locationName")),
        address=place.address,
        city=place.city,
        latitude=place.latitude,
        longitude=place.longitude,
        # Movie genres ("קומדיה") would map to wrong categories; a live show is the site's show label.
        source_genres=live or ["קולנוע"],
        min_age=int(age.group(1)) if age else None,
        image_url=image,
        is_sold_out=all(r.get("soldout") for _, r in shows),
        extra={k: v for k, v in extra.items() if v not in (None, [])},
    )
