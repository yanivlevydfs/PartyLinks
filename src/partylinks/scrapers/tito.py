"""Tito (ti.to) - a self-service box office used mostly by tech conferences (Core C++, PyCon Israel, Reversim).

The site has no catalogue: no discover page, no sitemap, and the API (``api.tito.io/v3``) needs the
organiser's token. Each organiser has an account, ``ti.to/<account>``, and events at
``ti.to/<account>/<event>``. Events are found from:

- the account's own list, ``checkout.tito.io/<account>.json`` (``upcoming`` and ``unscheduled``; only what
  the organiser chooses to list: Reversim Summit 2026 is not on it);
- ``<account>/<year>`` and ``<account>/<next year>`` of every account (Reversim names its editions by year);
- the configured ``events`` and every ti.to link in another source's text (``linked_urls``).

Per event three requests: the event page (title, the venue with its address and coordinates in the map
link, banner, description), ``<event>.json`` (currency, the ticket releases with their price and state)
and ``checkout.tito.io/<event>?format=ics`` (the dates in the event's zone: one VEVENT for the event, one
per schedule session). With a schedule, one event per day of it (start of its first session to end of its
last); without one, the event's own span. Only events in Israel are kept (the venue's address, the
Asia/Jerusalem zone or ILS prices); online events are left out. A release priced 0 is free only when Tito
says so (pricing type / label "free"); a bare 0 is no price.
"""

from __future__ import annotations

import html
import re
from collections.abc import AsyncIterator
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import unquote_plus

from icalendar import Calendar
from pydantic import Field
from selectolax.lexbor import LexborHTMLParser

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, og_image, to_decimal, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_LINK = re.compile(
    r"(?:ti\.to|checkout\.tito\.io)/([A-Za-z0-9_-]+)(?:/([A-Za-z0-9_.-]+))?(?=[/\"'\s<>?#),]|$)", re.IGNORECASE
)
_COORDS = re.compile(r"[?&]q=(-?\d+(?:\.\d+)?)(?:%2C|,)(-?\d+(?:\.\d+)?)(?:\+%28(.*?)%29)?(?:&|$)")
_BRACKET = re.compile(r"^\[[^\]]*\]\s*")


class TitoSettings(SourceSettings):
    site_url: str = "https://ti.to"
    checkout_url: str = "https://checkout.tito.io"
    # Accounts read every run; others join from linked_urls.
    accounts: list[str] = Field(default_factory=list)
    # Event paths ("<account>/<event>") no account list names.
    events: list[str] = Field(default_factory=list)
    # Also try "<account>/<this year>" and "<account>/<next year>" (unlisted yearly editions).
    year_slugs: bool = True
    # ti.to/<word> paths that are no account (the marketing site, the API docs, sign-in).
    not_accounts: list[str] = Field(
        default_factory=lambda: [
            "home", "about", "developers", "features", "pricing", "privacy", "terms", "docs", "signup", "users",
            "events", "blog", "global", "us", "uk", "eu", "de", "ie", "ca", "asiapac", "_nuxt", "assets",
            "favicon.ico", "notches", "api",
        ]
    )  # fmt: skip
    # Event-path words that are no event ("ti.to/<account>/with/...", a release link).
    not_events: list[str] = Field(default_factory=lambda: ["with", "en", "he", "registrations", "releases"])
    home_country_names: list[str] = Field(default_factory=lambda: ["israel", "ישראל"])
    home_zone: str = "Asia/Jerusalem"
    home_currency: str = "ILS"
    online_words: list[str] = Field(default_factory=lambda: ["online", "virtual", "zoom", "אונליין"])
    free_words: list[str] = Field(default_factory=lambda: ["free", "חינם", "ללא עלות", "כניסה חופשית"])
    # Release states with no ticket left to sell (an ended or closed release is no tier at all).
    closed_states: list[str] = Field(default_factory=lambda: ["expired", "off_sale"])
    # A run of more days than this without a schedule is a placeholder range, not a festival.
    max_span_days: int = 31


def split_link(link: str, s: TitoSettings) -> tuple[str | None, str | None]:
    """(account, event) of a ti.to link; (None, None) for the marketing site's own pages."""
    match = _LINK.search(link)
    if not match:
        return None, None
    account, event = match.group(1), match.group(2) or None
    if account.lower() in {w.lower() for w in s.not_accounts}:
        return None, None
    if event and event.lower().endswith(".json"):
        event = event[: -len(".json")]
    if event and event.lower() in s.not_events:
        event = None
    return account, event


def discover(texts: list[str], s: TitoSettings) -> tuple[list[str], list[str]]:
    """(accounts, event paths): the configured ones, then every one named in ``texts``, once each, in order."""
    accounts = list(s.accounts)
    paths = [p.strip("/") for p in s.events]
    for text in texts:
        for match in _LINK.finditer(text):
            account, event = split_link(match.group(0), s)
            if account:
                accounts.append(account)
                if event:
                    paths.append(f"{account}/{event}")
    accounts += [p.split("/")[0] for p in paths]
    return _once(accounts), _once(paths)


def _once(items: list[str]) -> list[str]:
    """Each item once, in order, case-insensitively (Tito's slugs are; the first spelling is kept)."""
    seen: dict[str, str] = {}
    for item in items:
        seen.setdefault(item.lower(), item)
    return list(seen.values())


def account_paths(data: Any, s: TitoSettings) -> list[str]:
    """The upcoming and unscheduled events an account lists (``<account>.json``), in its own order."""
    events = data.get("events") if isinstance(data, dict) else None
    if not isinstance(events, dict):
        return []
    paths = []
    for key in ("upcoming", "unscheduled"):
        for row in events.get(key) or []:
            if isinstance(row, dict):
                account, event = split_link(str(row.get("url") or ""), s)
                if account and event:
                    paths.append(f"{account}/{event}")
    return paths


def _clock(value: Any, timezone: str) -> tuple[datetime | None, bool]:
    """(aware datetime, has a time) of an ICS DTSTART / DTEND."""
    dt = getattr(value, "dt", None)
    if isinstance(dt, datetime):
        return (dt if dt.tzinfo else dt.replace(tzinfo=zone(timezone))), True
    if isinstance(dt, date):
        return datetime.combine(dt, time(), tzinfo=zone(timezone)), False
    return None, True


def parse_ics(ics: str, timezone: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]], bool]:
    """(the event's own VEVENT, its schedule sessions, the feed is in ``timezone``) as plain dicts.

    The event's UID is the prefix of every session's ("8gH5Lw" / "8gH5Lw1102926")."""
    calendar = Calendar.from_ical(ics)
    zones = {str(c.get("TZID") or "") for c in calendar.walk("VTIMEZONE")}
    rows: list[dict[str, Any]] = []
    for component in calendar.walk("VEVENT"):
        start, timed = _clock(component.get("DTSTART"), timezone)
        if start is None:
            continue
        end, _ = _clock(component.get("DTEND"), timezone)
        rows.append(
            {
                "uid": str(component.get("UID") or ""),
                "summary": clean_str(str(component.get("SUMMARY") or "")),
                "location": clean_str(str(component.get("LOCATION") or "")),
                "start": start,
                "end": end,
                "timed": timed,
            }
        )
    if not rows:
        return None, [], timezone in zones
    main = min(rows, key=lambda r: len(r["uid"]))
    sessions = [r for r in rows if r is not main and r["uid"].startswith(main["uid"])]
    return main, sessions, timezone in zones


def parse_page(page_html: str) -> dict[str, Any]:
    """Title, venue, address, coordinates, location line, artwork and description of an event page."""
    tree = LexborHTMLParser(page_html)

    def text(selector: str) -> str | None:
        node = tree.css_first(selector)
        return clean_str(html.unescape(node.text(separator=" "))) if node else None

    location_link = tree.css_first(".tito-event-homepage--basic-info-location a")
    venue_link = tree.css_first("ul.tito-venues li a")
    venue_text = text("ul.tito-venues li span")
    latitude = longitude = None
    for link in (venue_link, location_link):
        href = html.unescape(link.attributes.get("href") or "") if link else ""
        match = _COORDS.search(href)
        if match:
            latitude, longitude = float(match.group(1)), float(match.group(2))
            venue_text = venue_text or (clean_str(unquote_plus(match.group(3))) if match.group(3) else None)
            break
    images = []
    banner = tree.css_first("img.event-banner")
    shared = og_image(page_html)
    for src in (banner.attributes.get("src") or "" if banner else "", shared or ""):
        if src.startswith("http"):
            images.append(src)
    logo = tree.css_first("img.event-logo")
    logo_src = (logo.attributes.get("src") or "") if logo else ""
    if not images and logo_src.startswith("http"):
        images.append(logo_src)  # the event's own logo only when it has no banner
    description_node = tree.css_first(".tito-description")
    return {
        "title": text("h1.event-title"),
        "location": text(".tito-event-homepage--basic-info-location"),
        "venue": venue_text,
        "latitude": latitude,
        "longitude": longitude,
        "images": list(dict.fromkeys(images)),
        "description": html_to_text(description_node.html) if description_node else None,
    }


def _place(address: str | None, home_names: list[str]) -> tuple[str | None, str | None]:
    """(venue, city) of "Expo Tel Aviv, Hall 10, Rokach Blvd 101, Tel Aviv-Yafo, Israel"."""
    parts = [p.strip() for p in (address or "").split(",") if p.strip()]
    if parts and parts[-1].lower() in home_names:
        parts = parts[:-1]
    if not parts:
        return None, None
    return parts[0], parts[-1] if len(parts) > 1 else None


def _tiers(releases: list[dict[str, Any]], currency: str, s: TitoSettings) -> list[TicketTier]:
    tiers = []
    for release in releases:
        if str(release.get("state") or "") in s.closed_states:
            continue
        name = clean_str(release.get("title")) or "Ticket"
        label = (clean_str(release.get("price_html")) or "").lower()
        price = to_decimal(release.get("price"))
        price = price.quantize(Decimal("0.01")) if price is not None else None
        free = str(release.get("pricing_type") or "") == "free" or any(
            w in label or w in name.lower() for w in s.free_words
        )
        if price == 0 or str(release.get("pricing_type") or "") == "donation":
            price = Decimal(0) if free else None  # a bare 0 / a pay-what-you-like release is no price
        tiers.append(
            TicketTier(
                source_ticket_id=str(release.get("id") or "") or None,
                name=name,
                description=clean_str(release.get("description")),
                price=price,
                currency=currency,
                is_free=free and price in (None, Decimal(0)),
            )
        )
    return tiers


def _is_sold_out(releases: list[dict[str, Any]], s: TitoSettings) -> bool:
    open_ = [r for r in releases if str(r.get("state") or "") not in s.closed_states]
    return bool(open_) and all(r.get("state") == "sold_out" or r.get("waiting_list") for r in open_)


def build_events(
    path: str, page: dict[str, Any], data: Any, ics: str, s: TitoSettings, timezone: str
) -> list[ScrapedEvent]:
    """The events of one Tito event: one per schedule day, or the event's own span. [] abroad / online."""
    event = data.get("event") if isinstance(data, dict) else None
    event = event if isinstance(event, dict) else {}
    if data.get("test_mode") if isinstance(data, dict) else False:
        return []
    main, sessions, home_zone = parse_ics(ics, s.home_zone)
    if main is None:
        return []
    sold_in = clean_str(event.get("currency"))
    currency = sold_in or s.home_currency
    where = " ".join(x for x in (page.get("venue"), page.get("location"), main.get("location")) if x).lower()
    if not page.get("venue") and (not where or any(w in where for w in s.online_words)):
        return []  # online, or no place at all
    home = any(n in where for n in s.home_country_names) or home_zone or sold_in == s.home_currency
    if not home:
        return []
    title = page.get("title") or clean_str(event.get("title")) or main.get("summary")
    if not title:
        return []
    releases = [r for r in event.get("releases") or [] if isinstance(r, dict)]
    venue, city = _place(page.get("venue"), s.home_country_names)
    if not city:
        _, city = _place(page.get("location") or main.get("location"), s.home_country_names)
        city = city or clean_str((page.get("location") or "").split(",")[0])
    url = f"{s.site_url}/{path}"

    days: list[tuple[datetime, datetime | None, bool, list[str]]] = []
    by_day: dict[date, list[dict[str, Any]]] = {}
    for session in sessions:
        by_day.setdefault(session["start"].astimezone(zone(timezone)).date(), []).append(session)
    if by_day:
        for _day, rows in sorted(by_day.items()):
            ends = [r["end"] for r in rows if r["end"] is not None]
            names = [_BRACKET.sub("", r["summary"] or "") for r in rows]
            days.append((min(r["start"] for r in rows), max(ends) if ends else None, rows[0]["timed"], names))
    else:
        start, end = main["start"], main["end"]
        if end is not None and (end <= start or end - start > timedelta(days=s.max_span_days)):
            end = None
        days.append((start, end, main["timed"], []))

    all_names = {n.lower() for d in days for n in d[3] if n}
    events = []
    for start, end, timed, names in days:
        own = {n.lower() for n in names if n}
        # A release named after another day's session ("Day 2") is not sold for this day.
        day_releases = [
            r for r in releases if not ((t := str(r.get("title") or "").strip().lower()) in all_names and t not in own)
        ]
        tiers = _tiers(day_releases, currency, s)
        prices = [t.price for t in tiers if t.price is not None]
        local = start.astimezone(zone(timezone))
        events.append(
            ScrapedEvent(
                source=TitoScraper.name,
                source_event_id=f"{path}/{local.date().isoformat()}" if len(days) > 1 else path,
                url=url,
                title=title,
                description=page.get("description"),
                start_at=start,
                end_at=end if end is not None and end > start else None,
                time_known=timed,
                venue_name=venue,
                address=page.get("venue"),
                city=city,
                latitude=page.get("latitude"),
                longitude=page.get("longitude"),
                images=page.get("images") or [],
                tickets=tiers,
                currency=currency,
                min_price=min(prices) if prices else None,
                max_price=max(prices) if prices else None,
                is_sold_out=_is_sold_out(day_releases, s),
                organizer=path.split("/")[0],
                extra={"purchase_url": url},
            )
        )
    return events


class TitoScraper(BaseScraper[TitoSettings]):
    reads_linked_urls = True
    name = "tito"
    settings_model = TitoSettings
    link_hosts = ("ti.to", "checkout.tito.io")

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        retention = RetentionSettings()
        accounts, paths = discover(self.linked_urls, s)
        year = datetime.now(zone(self.timezone)).year
        for account in accounts:
            listed = await self.optional(f"account {account}", self.get_json(f"{s.checkout_url}/{account}.json"))
            paths += account_paths(listed, s)
            if s.year_slugs:
                paths += [f"{account}/{year}", f"{account}/{year + 1}"]
        found: list[ScrapedEvent] = []

        async def read(path: str) -> list[ScrapedEvent]:
            try:
                data = await self.get_json(f"{s.site_url}/{path}.json")
            except Exception as exc:  # noqa: BLE001 - a guessed year slug that is no event
                self.record_failure(f"event {path}", exc)
                return []
            page = parse_page(await self.get_text(f"{s.site_url}/{path}"))
            ics = await self.get_text(f"{s.checkout_url}/{path}", params={"format": "ics"})
            return build_events(path, page, data, ics, s, self.timezone)

        async for batch in self.stream_isolated(_once(paths), read, lambda p: p):
            found += [
                e for e in batch if is_current(e.start_at, e.end_at, retention, self.timezone, time_known=e.time_known)
            ]
        # Every event is read before the first is yielded: accounts list theirs per account, not overall.
        for event in sorted(found, key=lambda e: e.start_at.timestamp() if e.start_at else float("inf")):
            yield event
