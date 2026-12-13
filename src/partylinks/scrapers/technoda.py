"""Technoda (technoda.org.il, "טכנודע - המוזיאון הישראלי לרפואה ומדע"), Hadera: the guided tours of its Medicine Museum
that the public books, sold by the museum's own box office (tickets.technoda.org.il).

The box office is a small app whose pages read three JSON calls (``common.js``): ``/api/catalog/packages`` (what is
on sale: the package id, name, a note with the dates, the age, the picture, the lowest price, sold out),
``/api/catalog/events?packageId=`` (each session: id, ``dd/mm/yyyy`` date, start and end time, seats left, closed for
sale) and ``/api/catalog/prices?packageId=&date=&eventId=`` (the ticket types: adult, child 3-8, pensioner, Hadera
resident, family...; the app drops a negative price, and a 0 is no price here, never free). One request for the
packages, one per package and one per session (~7 on 13.12.2026: the two routes "לגעת בלב" / "המוח הגמיש" on
Fridays 18.12 and 25.12, 10:00 and 12:00). A session is one event; the package's own note ("בחופשת חנוכה:
6/12/2026 עד 11/12/2026 וימי שישי") is a sales blurb of its whole run, not this session, and is left out; its link is the app's own deep link
(``?pkg=&date=&ev=``), which opens that session.

The tours' text is the museum's page on the main site (``info_path``): its opening paragraph and each route's own
paragraph (the line after the route's name), read once a run. Everything is at the museum: venue, address and pin
from the config (OSM). robots.txt of both hosts allows everything.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any
from urllib.parse import urlencode, urljoin

from pydantic import Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier, TierStatus
from partylinks.parsing import clean_str, html_to_text, to_decimal, to_int, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_DATE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_CLOCK = re.compile(r"^(\d{1,2}):(\d{2})")


class TechnodaSettings(SourceSettings):
    tickets_url: str = "https://tickets.technoda.org.il"
    packages_path: str = "/api/catalog/packages"
    events_path: str = "/api/catalog/events"
    prices_path: str = "/api/catalog/prices"
    site_url: str = "https://www.technoda.org.il"
    info_path: str = "/visit/medicine-museum"
    # The heading word that opens the info page's text (its first paragraph after the page menu).
    info_start: str = "סיור מודרך"
    # Shown before the package's name ("לגעת בלב" alone does not say it is a museum tour).
    title_prefix: str = "סיור במוזיאון הרפואה: "
    labels: list[str] = Field(default_factory=lambda: ["סיור", "מוזיאון"])
    venue_name: str
    address: str | None = None
    city: str
    latitude: float | None = None
    longitude: float | None = None
    organizer: str = "טכנודע"


class TechnodaScraper(BaseScraper[TechnodaSettings]):
    name = "technoda"
    settings_model = TechnodaSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        packages = (await self.get_json(s.tickets_url + s.packages_path)).get("packages") or []
        info = await self.optional("info page", self.get_text(s.site_url + s.info_path)) or ""
        texts = info_texts(info, s.info_start, [package_name(p.get("packageName")) for p in packages])
        sessions: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for package in packages:
            pid = package.get("PackageId")
            rows = await self.optional(
                f"package {pid}", self.get_json(s.tickets_url + s.events_path, params={"packageId": pid})
            )
            sessions += [(package, row) for row in (rows or {}).get("events") or []]
        retention = RetentionSettings()

        async def one(item: tuple[dict[str, Any], dict[str, Any]]) -> ScrapedEvent | None:
            package, row = item
            params = {
                "packageId": package.get("PackageId"),
                "date": row.get("eventDate"),
                "eventId": row.get("eventId"),
            }
            prices = (await self.get_json(s.tickets_url + s.prices_path, params=params)).get("prices") or []
            return parse_session(package, row, prices, texts, s, self.timezone)

        events: list[ScrapedEvent] = []
        async for event in self.stream_isolated(sessions, one, lambda i: f"session {i[1].get('eventId')}"):
            if event is not None:
                events.append(event)
        for event in sorted(events, key=lambda e: (e.start_at, e.source_event_id)):
            if is_current(event.start_at, event.end_at, retention, self.timezone):
                yield event


def package_name(value: Any) -> str:
    """The app's own display name: spaces folded, a dash between words as " – "."""
    name = re.sub(r"\s+", " ", str(value or "")).strip()
    return re.sub(r"\s*-\s+|\s+-\s*", " – ", name)


def info_texts(page_html: str, start: str, names: list[str]) -> dict[str, str]:
    """The info page -> ``{"": its opening paragraph, "<route name>": the line after the route's heading}`` (the
    heading is the name with an emoji before it: "❤️  לגעת בלב")."""
    text = html_to_text(page_html) or ""
    lines = [x for x in (clean_str(line) for line in text.split("\n")) if x]
    out: dict[str, str] = {}
    for i, line in enumerate(lines):
        if "" not in out and line.startswith(start):
            out[""] = line
        bare = re.sub(r"^[^\w\u0590-\u05ff]+", "", line)
        if bare in names and bare not in out and i + 1 < len(lines) and "" in out:
            out[bare] = lines[i + 1]
    return out


def _tiers(prices: list[dict[str, Any]], sold_out: bool) -> list[TicketTier]:
    out = []
    for row in prices:
        name = clean_str(row.get("VisitorDescriptionHE"))
        price = to_decimal(row.get("Price"))
        if not name or price is None or price < 0:
            continue
        out.append(
            TicketTier(
                source_ticket_id=str(row.get("PriceId") or "") or None,
                name=name,
                price=price or None,  # a 0 is no price, never "free"
                currency="ILS",
                is_sold_out=sold_out,
                status=TierStatus.SOLD_OUT if sold_out else TierStatus.ON_SALE,
            )
        )
    return out


def parse_session(
    package: dict[str, Any],
    row: dict[str, Any],
    prices: list[dict[str, Any]],
    texts: dict[str, str],
    s: TechnodaSettings,
    timezone: str,
) -> ScrapedEvent | None:
    """One package session -> the tour at the museum; None without a date or a start time."""
    tz = zone(timezone)
    day = _DATE.match(str(row.get("eventDate") or "").strip())
    clock = _CLOCK.match(str(row.get("eventTime") or "").strip())
    if not day or not clock:
        return None
    d, m, y = (int(x) for x in day.groups())
    start = datetime(y, m, d, int(clock.group(1)), int(clock.group(2)), tzinfo=tz)
    end_clock = _CLOCK.match(str(row.get("eventEndTime") or "").strip())
    end = start.replace(hour=int(end_clock.group(1)), minute=int(end_clock.group(2))) if end_clock else None
    if end is not None and end <= start:
        end = None
    name = package_name(package.get("packageName"))
    left = to_int(row.get("quantity"))
    sold_out = str(package.get("soldOut")).lower() == "true"  # a bool or the string "True"
    sold_out = sold_out or bool(to_int(row.get("closeForSale"))) or left == 0
    tiers = _tiers(prices, sold_out)
    amounts = [t.price for t in tiers if t.price is not None]
    age = clean_str(package.get("note1"))
    text = "\n\n".join(x for x in (texts.get(""), texts.get(name), age) if x) or None
    url = f"{s.tickets_url}/?" + urlencode(
        {"pkg": package.get("PackageId"), "date": row.get("eventDate"), "ev": row.get("eventId")}
    )
    image = package.get("image")
    return ScrapedEvent(
        source=TechnodaScraper.name,
        source_event_id=str(row.get("eventId")),
        url=url,
        title=s.title_prefix + name,
        description=text,
        start_at=start,
        end_at=end,
        venue_name=s.venue_name,
        address=s.address,
        city=s.city,
        latitude=s.latitude,
        longitude=s.longitude,
        source_genres=list(s.labels),
        organizer=s.organizer,
        images=[urljoin(s.tickets_url + "/", str(image))] if image else [],
        tickets=tiers,
        min_price=min(amounts) if amounts else None,
        max_price=max(amounts) if amounts else None,
        is_sold_out=sold_out,
        extra={"purchase_url": url, **({"seats_left": left} if left is not None else {})},
    )
