"""partiq (app.partiq.co) - a ticketing platform for parties and festivals, in Israel and abroad.

The app (a Lovable SPA) reads its own API, ``api.partiq.co/api``, with no sign-in for these calls:

* ``/parties/public?startDate=YYYY-MM-DD``: every published upcoming party from that day, 100 at most a
  call, soonest first. The scanner pages by moving ``startDate`` to the last date it got (109 parties
  from 49 producers on 3.12.2026). Each row: name, UTC start and end, venue, address, producer
  (``brand_name``), the media (cover first), the ticket rounds and the minimum age.
* ``/parties/<slug>/preview``: one party in full (one request each): its time zone (``timezone``: the
  app stores the local start converted to UTC, ``event_datetime``, and shows it in that zone), its
  category ("Nightlife/Club", "Festival"), the line-up (``lineup``: DJ name, photo, bio), the ticket
  types with prices per round (NIS / USD / THB / EUR), whether the place is secret, and
  ``is_private``.

Every slug: the sitemap (``/parties.xml``, 11) and each producer's list
(``/brands/<id>/parties/published``) add none over the public feed (checked 3.12.2026). A party
reachable only by its link (``is_published`` false, e.g. ``collective2026``) is read from other
sources' links (``link_hosts``) and the config's ``extra_slugs``.

The platform's own test / demo parties ("TEST", "wallets test", "Demo Party", producer "US Demo") are
skipped by title and producer (config ``skip_title_words``, ``skip_brands``). The country of a party
abroad comes from its time zone (an airport-based zone -> country index), the city from its address.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import AsyncIterator
from datetime import datetime
from decimal import Decimal
from functools import cache
from typing import Any
from urllib.parse import urlparse

from pydantic import Field

from partylinks.artists import ArtistProfile
from partylinks.config import RetentionSettings
from partylinks.countries import UNKNOWN_COUNTRY
from partylinks.models import ScrapedEvent, TicketTier, TierStatus
from partylinks.parsing import ParseError, clean_str, html_to_text, parse_iso, to_decimal, zone
from partylinks.places import city_zone, israeli_places
from partylinks.retention import is_current
from partylinks.scrapers.abroad import airports, country_code, local_zone
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.standupist import find_city

_FREE = ("חינם", "כניסה חופשית", "ללא עלות", "free")
_SLUG = re.compile(r"/party/([A-Za-z0-9_-]+)")
_SECRET = re.compile(
    r"(?<![a-z])secret(?![a-z])|סודי|יפורסם|disclosed to ticket", re.IGNORECASE
)  # "SECRET & CRAZY LOCATION"
_NO_PLACE = {"tba", "tbd", "secret", "secret location", "מיקום סודי", "יפורסם בהמשך"}


class PartiqSettings(SourceSettings):
    site_url: str = "https://app.partiq.co"
    api_url: str = "https://api.partiq.co/api"
    public_path: str = "/parties/public"
    preview_path: str = "/parties/{slug}/preview"
    page_size: int = 100  # the public feed's cap a call: a full page means more after its last date
    max_pages: int = 50  # a guard against a feed that never moves on
    # Producers whose parties are the platform's demos / tests (names as the feed writes them).
    skip_brands: list[str] = Field(default_factory=list)
    # Party slugs nothing lists (link-only parties), read like linked ones.
    extra_slugs: list[str] = Field(default_factory=list)


class PartiqScraper(BaseScraper[PartiqSettings]):
    reads_linked_urls = True
    name = "partiq"
    settings_model = PartiqSettings
    link_hosts = ("app.partiq.co", "partiq.co")

    def default_headers(self) -> dict[str, str]:
        return {"Origin": self.settings.site_url, "Referer": self.settings.site_url + "/"}

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        rows = await self._public_rows()
        known = {str(r.get("slug_id")) for r in rows}
        linked = [slug for slug in linked_slugs([*self.linked_urls, *s.extra_slugs]) if slug not in known]
        skip = {b.casefold() for b in s.skip_brands}
        wanted = [r for r in rows if not is_junk(r, s.skip_title_words, skip)]
        slugs = [str(r["slug_id"]) for r in wanted] + linked
        self.log.debug("%d parties in the feed, %d kept, %d linked", len(rows), len(wanted), len(linked))
        async for event in self.stream_isolated(slugs, self._party, label=lambda slug: slug):
            if event is not None:
                yield event

    async def _public_rows(self) -> list[dict[str, Any]]:
        s = self.settings
        start = datetime.now(zone(self.timezone)).date().isoformat()
        rows: dict[str, dict[str, Any]] = {}
        for _ in range(s.max_pages):
            page = parse_public(await self.get_json(f"{s.api_url}{s.public_path}?startDate={start}", expect=dict))
            for row in page:
                rows.setdefault(str(row.get("id")), row)
            last = max((str(r.get("event_datetime") or "")[:10] for r in page), default=start)
            if len(page) < s.page_size or last <= start:
                break
            start = last
        return sorted(rows.values(), key=lambda r: str(r.get("event_datetime") or ""))  # nearest first

    async def _party(self, slug: str) -> ScrapedEvent | None:
        s = self.settings
        data = await self.get_json(s.api_url + s.preview_path.format(slug=slug), expect=dict)
        party = data.get("party")
        if not isinstance(party, dict):
            raise ParseError(f"party {slug}: no party in the answer")
        skip = {b.casefold() for b in s.skip_brands}
        if is_junk(party, s.skip_title_words, skip):
            return None
        event = parse_party(party, s, self.timezone)
        if event is None or not is_current(
            event.start_at, event.end_at, RetentionSettings(), event.time_zone or self.timezone, time_known=True
        ):
            return None
        return event


def parse_public(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """The public feed's rows."""
    rows = payload.get("parties")
    if not isinstance(rows, list):
        raise ParseError("public parties: no parties list")
    return [r for r in rows if isinstance(r, dict) and r.get("slug_id")]


def linked_slugs(urls: list[str]) -> list[str]:
    """Party slugs in links to the app ("app.partiq.co/party/collective2026") or bare slugs."""
    found: list[str] = []
    for value in urls:
        if "/" not in value:
            found.append(value.strip())
        elif (urlparse(value).hostname or "").endswith("partiq.co") and (m := _SLUG.search(value)):
            found.append(m[1])
    return list(dict.fromkeys(f for f in found if f))


def is_junk(row: dict[str, Any], skip_words: list[str], skip_brands: set[str]) -> bool:
    """The platform's demos / tests: a title word or a producer the config names."""
    title = (clean_str(row.get("name")) or "").casefold()
    brand = (clean_str(row.get("brand_name")) or "").casefold()
    if brand in skip_brands:
        return True
    return any(re.search(rf"(?<!\w){re.escape(w.casefold())}(?!\w)", title) for w in skip_words)


@cache
def _zone_countries() -> dict[str, str]:
    """Time zone -> country: the country most of its airports are in (IANA zones are per country)."""
    votes: dict[str, Counter[str]] = {}
    for airport in airports().values():
        tz, country = airport.get("tz"), airport.get("country")
        if tz and country:
            votes.setdefault(tz, Counter())[country] += 1
    return {tz: counts.most_common(1)[0][0] for tz, counts in votes.items()}


def zone_country(tz: str | None) -> str | None:
    """ISO country of a time zone ("Europe/Belgrade" -> "RS"); None when unknown."""
    if tz in ("Asia/Jerusalem", "Asia/Tel_Aviv"):
        return "IL"
    return _zone_countries().get(tz or "")


def _parts(*texts: str | None) -> list[str]:
    return [p.strip(" .") for t in texts for p in re.split(r"[,\n|]", t or "") if p.strip(" .")]


def address_country(address: str | None, venue: str | None) -> str | None:
    """A country named as an address's last part ("Georgia", "France", "Belgrade, Serbia"): producers
    abroad often leave the party's time zone Israeli (Tbilisi, Val Thorens, 3.12.2026)."""
    for part in reversed(_parts(address, venue)):
        code = country_code(part)
        if code not in ("IL", UNKNOWN_COUNTRY) and len(part) > 2:  # "CA" is a state, not Canada
            return code
    return None


@cache
def _single_zone_countries() -> dict[str, str]:
    """Country -> its one time zone, for the countries all of whose airports share one."""
    zones: dict[str, set[str]] = {}
    for airport in airports().values():
        if airport.get("tz") and airport.get("country"):
            zones.setdefault(airport["country"], set()).add(airport["tz"])
    return {c: next(iter(z)) for c, z in zones.items() if len(z) == 1}


_STREET = re.compile(r"\b(bulevar|ulica|street|st|rd|road|ave|avenue|kej|blvd|lane)\b", re.IGNORECASE)


def abroad_city(address: str | None, venue: str | None, country: str, tz: str) -> str | None:
    """The town of a party abroad: a part of its address or venue that is a known city ("Ruzveltova 39,
    Beograd"; venue "Tbilisi" beside address "Georgia"), else the first address part that is no street,
    number, plus code or country ("14117 Bottle Rock Rd, Kelseyville, California" -> Kelseyville; the venue's
    when the address names only the country: "Val Thorens" / "France"), else its one-zone country's zone city
    (a Belgrade street alone -> Belgrade)."""
    countries = {country_code(p) for p in _parts(address, venue)}
    for part in _parts(address, venue):
        for name in (part, part.split()[-1]):
            if country_code(name) not in countries - {UNKNOWN_COUNTRY} and city_zone(name, country):
                return name
    places = [p for p in _parts(address) if country_code(p) != country]
    for part in places or _parts(venue):
        part = re.sub(r"^[A-Z0-9]{4}\+[A-Z0-9]{2,3}\s+", "", part)  # a plus code before the town
        part = re.sub(r"\s+District$", "", part).strip()
        if not part or re.search(r"\d", part) or _STREET.search(part) or part.casefold() in _NO_PLACE:
            continue
        return part
    if _single_zone_countries().get(country) == tz:
        return tz.rsplit("/", 1)[-1].replace("_", " ")
    return None


_KIBBUTZ = re.compile(r"(?:קיבוץ|מושב|כפר)\s+([א-ת\"׳'\- ]+)")


def israel_city(address: str | None, venue: str | None) -> str | None:
    """The town of a party in Israel: a town the address names, else the kibbutz / moshav it names
    ("יוליאן מק - קיבוץ רמת השופט" -> רמת השופט), else an address's last part that is a known place."""
    if city := find_city(address, venue):
        return city
    small = _small_places()
    for text in (address, venue):  # a known place only: "קמא כפר נופש" names no village "נופש"
        if (m := _KIBBUTZ.search(text or "")) and (name := m[1].strip(" -")) in small:
            return name
    # "..., ניר דוד"; a beach by its place: "חוף חוקוק" -> חוקוק
    names = (p.removeprefix("חוף ").strip() for p in reversed(_parts(address, venue)))
    return next((p for p in names if p in small), None)


@cache
def _small_places() -> frozenset[str]:
    """Every Israeli place by its Hebrew name, kibbutzim and moshavim too (find_city reads the larger ones)."""
    return frozenset(p.he for p in israeli_places(0))


_TITLE_DATE = re.compile(r"(?<!\d)(\d{1,2})[./](\d{1,2})[./](\d{2}|\d{4})(?!\d)")


def stale_title_date(title: str, start: datetime) -> bool:
    """A title that names a full date other than the party's: a past party copied as a template with a new
    date ("מסיבתה פורים 5.3.26" dated 5.3.2027, "...12.9.2026" dated 12.9.2027, 3.12.2026)."""
    dates = []
    for day, month, year in _TITLE_DATE.findall(title):
        full = int(year) + (2000 if len(year) == 2 else 0)
        dates.append((full, int(month), int(day)))
    return bool(dates) and (start.year, start.month, start.day) not in dates


def _tiers(party: dict[str, Any]) -> list[TicketTier]:
    tiers: list[TicketTier] = []
    for round_ in party.get("ticket_rounds") or []:
        if (
            not isinstance(round_, dict)
            or round_.get("is_deleted")
            or round_.get("is_archived")
            or round_.get("hide_from_ui")
        ):
            continue
        for ticket in round_.get("tickets") or []:
            if not isinstance(ticket, dict) or ticket.get("should_skip_display"):
                continue
            name = clean_str(ticket.get("name")) or clean_str(round_.get("name")) or "כרטיס"
            price = to_decimal(ticket.get("price"))
            free = any(w in name.casefold() for w in _FREE)
            if price is not None and price <= 0:
                price = Decimal(0) if free else None  # a bare 0 is no price
            open_now = bool(ticket.get("sales_window_open")) and not ticket.get("sale_ended")
            if ticket.get("is_sold_out") or round_.get("is_sold_out"):
                status = TierStatus.SOLD_OUT
            elif open_now:
                status = TierStatus.ON_SALE
            elif ticket.get("sales_window_ended") or round_.get("sales_window_ended") or ticket.get("sale_ended"):
                status = TierStatus.CLOSED
            else:
                status = TierStatus.COMING_SOON
            if price is None and not free:
                continue
            tiers.append(
                TicketTier(
                    name=name,
                    price=price,
                    currency=clean_str(ticket.get("currency")) or "ILS",
                    is_free=free,
                    status=status,
                )
            )
    return tiers


def _lineup(party: dict[str, Any]) -> list[dict[str, Any]]:
    return [d for d in party.get("lineup") or [] if isinstance(d, dict) and clean_str(d.get("dj_name"))]


def parse_party(party: dict[str, Any], settings: PartiqSettings, timezone: str) -> ScrapedEvent | None:
    """One party's preview; None for a private, deleted, draft or unpublished-and-ended one."""
    if party.get("is_private") or party.get("is_deleted") or party.get("is_draft"):
        return None
    slug, title = clean_str(party.get("slug_id")), clean_str(party.get("name"))
    if not slug or not title:
        raise ParseError("party without slug or name")
    venue = clean_str(party.get("venue_name"))
    address = clean_str(", ".join(_parts(party.get("venue_address"))))
    if (address or "").casefold() in _NO_PLACE:
        address = None
    tz = clean_str(party.get("timezone")) or timezone
    country = zone_country(tz) or "IL"
    if country == "IL" and (named := address_country(address, venue)):
        country, tz = named, local_zone(named, timezone, venue)  # an Israeli producer's party abroad
    abroad = country != "IL"
    start = parse_iso(party.get("event_datetime"), "UTC")  # the app stores the local start as UTC
    if start is None:
        raise ParseError(f"party {slug}: no start")
    start = start.astimezone(zone(tz))
    if stale_title_date(title, start):
        return None
    end = parse_iso(party.get("event_end_datetime"), "UTC")
    end = end.astimezone(zone(tz)) if end and end > start and not party.get("event_end_unknown") else None
    secret = (
        bool(party.get("is_location_secret"))
        or bool(_SECRET.search(venue or ""))
        or (venue or "").casefold() in _NO_PLACE
    )
    city = abroad_city(address, venue, country, tz) if abroad else israel_city(address, venue)
    media = sorted(
        (
            m
            for m in party.get("media") or []
            if isinstance(m, dict) and m.get("media_type") == "image" and not m.get("is_deleted")
        ),
        key=lambda m: (not m.get("is_cover"), m.get("order_index") or 0),
    )
    lineup = _lineup(party)
    tiers = _tiers(party)
    paid = [t.price for t in tiers if t.price is not None and t.price > 0]
    age = party.get("minimum_age") or party.get("min_age")
    category = clean_str(party.get("category"))
    return ScrapedEvent(
        source=PartiqScraper.name,
        source_event_id=slug,
        url=f"{settings.site_url}/party/{slug}",
        title=title,
        description=html_to_text(str(party.get("description") or "")) or None,
        start_at=start,
        end_at=end,
        time_known=True,
        time_zone=tz if abroad else None,
        country=country if abroad else None,
        venue_name=None if secret else venue,
        address=None if secret else address,
        city=city,
        organizer=clean_str(party.get("brand_name")) or clean_str(party.get("organizer_name")),
        source_genres=[category.lower()] if category else [],
        artists=[str(clean_str(d.get("dj_name"))) for d in lineup],
        artist_profiles=[
            ArtistProfile(
                name=str(clean_str(d.get("dj_name"))),
                source=PartiqScraper.name,
                image_url=clean_str(d.get("dj_image_url")),
            )
            for d in lineup
            if clean_str(d.get("dj_image_url"))
        ],
        images=[str(m["url"]) for m in media if isinstance(m.get("url"), str) and m["url"].startswith("http")],
        tickets=tiers,
        currency=tiers[0].currency if tiers else "ILS",
        min_price=min(paid) if paid else None,
        max_price=max(paid) if paid else None,
        is_sold_out=bool(tiers) and all(t.status is TierStatus.SOLD_OUT for t in tiers),
        min_age=age if isinstance(age, int) and age > 0 else None,
    )
