"""Eventer (eventer.co.il).

Listing: every event the site lists. ``/sliders/list.js`` describes the home page: its
"categories" slider names the categories (``/sliders/categories/<category>/events.js``)
and every other slider is read with ``/sliders/<linkName>/byLink.js``. Each returns its
complete slide list in one response. Only event slides are kept (sliders also hold
venues, artists, articles). ``categories`` from the config are always read as well, and
so is every event of each producer in ``users`` (``/user/<linkName>/getData``, the profile
page a producer embeds on its own site; e.g. toMix, whose shows are mostly not on sliders),
every page of each event container in ``containers`` (``/eventContainer/<type>/listByType.js``:
categories, productions) and every venue page of the venue catalog. Then the sitemap
(eventer_sitemap): its newest ``sitemap_newest`` pages, and on in batches until ``sitemap_gap``
pages in a row held no current event.
Details: ``/events/explainNames/<linkName>.js`` (event + JSON-LD) and
``/events/<id>/ticketTypes.js`` (all ticket tiers incl. free registrations).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import Field

from partylinks.artists import ArtistProfile
from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import (
    ParseError,
    clean_str,
    html_to_text,
    parse_iso,
    to_decimal,
    to_float,
    to_int,
)
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceBlockedError, SourceSettings
from partylinks.scrapers.eventer_sitemap import is_over, private_names, public_names
from partylinks.venue_profiles import VENUE_PROFILE
from partylinks.venue_profiles.eventer import eventer_venues

UNLIMITED = -1
# Event statuses the page answers "ticket sales for the event have ended" for (EVENT_CLOSED_MESSAGE in
# purchase.min.js; 2 is "sales currently closed", 1 on sale). Their JSON-LD says EventCancelled regardless.
SALES_ENDED = {3, 4}
CATEGORIES_SLIDER = 6  # sliderType of the home page's category tiles
EVENT_SLIDE = 5  # slideType of an event (1 artist, 2 venue, 3 production, 8 article...)


class EventerSettings(SourceSettings):
    base_url: str
    categories: list[str] = Field(default_factory=list)
    list_path: str
    # Read every category and slider the home page shows, not only `categories`.
    discover: bool = True
    sliders_path: str = "/sliders/list.js"
    slider_path: str = "/sliders/{link_name}/byLink.js"
    # Producer profiles (user linkNames) whose whole event list is read on top of the sliders.
    users: list[str] = Field(default_factory=list)
    user_events_path: str = "/user/{user}/getData"
    # Event container types whose every page's events are read (Category, Production; venues come with venues_path).
    containers: list[str] = Field(default_factory=list)
    container_list_path: str = "/eventContainer/{type}/listByType.js"
    container_path: str = "/{type}/{link_name}/byLink.js"
    # The sitemap's event pages, newest first, read on top of the rest (eventer_sitemap). Empty path = off.
    sitemap_path: str = ""
    robots_path: str = "/robots.txt"
    # Always read this many; past them, batches of sitemap_batch until sitemap_gap pages in a row held no
    # current event (0: stop at sitemap_newest).
    sitemap_newest: int = Field(6000, ge=0)
    sitemap_gap: int = Field(0, ge=0)
    sitemap_batch: int = Field(500, ge=1)
    # The newest private (robots.txt-listed, link-only) event names read too; 0 = off.
    private_newest: int = Field(3000, ge=0)
    event_details_path: str
    ticket_types_path: str
    # Event statuses whose ticket list is public: ticketTypes.js answers an empty 403 for every other one
    # (4, 5, 7: off sale), from any IP (Nov 2026) - and in production each such 403 moved the run to the next proxy.
    ticket_statuses: list[int] = Field(default_factory=lambda: [1])
    # Event statuses of a page the site does not show: its explainNames.js answers, its page is a 404. Never stored.
    # 5 (measured 10.12.2026 from production): all 154 listed events with it were a 404 on the site - 138 copies of
    # "Google Ads on Air" by one producer (all 40 pages of the "popular" sort's top), a "בדיקת 3DS" test page,
    # companies' in-house talks and parties; every status-1 page sampled opened (200).
    hidden_statuses: list[int] = Field(default_factory=lambda: [5])
    # This many ticket requests refused (403) in a row -> the rest of the run skips them (events saved without tiers).
    tickets_refused_limit: int = Field(20, ge=1)
    # The site's artist catalog (one request) and each artist's profile (social links). Empty = skip.
    artists_path: str = ""
    artist_path: str = "/Artist/{link_name}/byLink.js"
    artist_page_path: str = "/artists/{link_name}"
    # New artists whose profile is fetched per run; the rest are saved from the catalog alone.
    max_new_artists: int = Field(40, ge=0)
    # The site's venue catalog (logo, about, links; venue_profiles). Empty = skip.
    venues_path: str = ""
    venue_path: str = "/Venue/{link_name}/byLink.js"
    venue_page_path: str = "/venues/{link_name}"


class EventerScraper(BaseScraper[EventerSettings]):
    name = "eventer"
    settings_model = EventerSettings
    venue_events: tuple[str, ...] = ()  # event names on the venue pages (set by eventer_venues)

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        if self.settings.venues_path:  # first: each venue page lists its events too
            self.venue_profiles = await self.optional("venues", eventer_venues(self)) or []
        link_names, deeper = await self._list_link_names()
        self.log.debug("listed %d events", len(link_names))
        if self.settings.artists_path:
            self.artist_profiles = await self.optional("artists", self._list_artists()) or []
            self.log.debug("listed %d artists", len(self.artist_profiles))
        async for event in self.stream_isolated(link_names, self._fetch_event, label=lambda n: n):
            yield event
        if deeper is not None and self.settings.sitemap_gap:
            async for event in self._read_deeper(deeper, set(link_names)):
                yield event

    async def _read_deeper(self, names: AsyncIterator[str], skip: set[str]) -> AsyncIterator[ScrapedEvent]:
        """The sitemap past its newest pages, a batch at a time, until ``sitemap_gap`` pages in a row held no
        current event: season shows and next year's concerts put on sale months ago (~50 events between
        pages 6,000 and 15,000 on 23.11.2026; none sampled past 15,000 of 134,000)."""
        s = self.settings
        read = without = 0
        while without < s.sitemap_gap:
            batch = await self.optional("sitemap", _take(names, s.sitemap_batch))
            if not batch:
                break
            batch = [n for n in batch if n not in skip]
            found = 0
            async for event in self.stream_isolated(batch, self._fetch_event, label=lambda n: n):
                found += 1
                yield event
            read += len(batch)
            without = 0 if found else without + len(batch)
        self.log.debug("read %d sitemap pages past the newest %d", read, s.sitemap_newest)

    def is_gone(self, response: httpx.Response) -> bool:
        # A deleted event (old sitemap pages): 403 {"message":"Event does not exist"}.
        return response.status_code == 403 and b"does not exist" in response.content

    async def _list_link_names(self) -> tuple[list[str], AsyncIterator[str] | None]:
        """Every listed event name, and the sitemap's names past its newest ``sitemap_newest`` (None: no sitemap)."""
        s = self.settings
        categories, sliders = list(s.categories), []
        if s.discover:
            for slider in await self.optional("slider list", self.get_json(s.base_url + s.sliders_path, expect=list)) or []:
                if not isinstance(slider, dict):
                    continue
                if slider.get("sliderType") == CATEGORIES_SLIDER:
                    categories += [str(c["linkName"]) for c in slider.get("slides") or [] if isinstance(c, dict) and c.get("linkName")]
                elif slider.get("linkName"):
                    sliders.append(str(slider["linkName"]))
        listings = [(f"category {c}", s.base_url + s.list_path.format(category=c), dict) for c in dict.fromkeys(categories)]
        listings += [(f"slider {n}", s.base_url + s.slider_path.format(link_name=n), list) for n in dict.fromkeys(sliders)]
        # A profile set to open one event answers with that event's path ("/rc82f") instead.
        listings += [(f"user {u}", s.base_url + s.user_events_path.format(user=u), dict | str) for u in dict.fromkeys(s.users)]
        for kind in dict.fromkeys(s.containers):  # byLink.js: the page with its "events"
            url = s.base_url + s.container_list_path.format(type=kind)
            catalog = await self.optional(f"{kind} list", self.get_json(url, expect=dict)) or {}
            links = [str(c["linkName"]) for c in catalog.get("slides") or [] if isinstance(c, dict) and c.get("linkName")]
            listings += [
                (f"{kind} {n}", s.base_url + s.container_path.format(type=kind, link_name=quote(n)), dict)
                for n in dict.fromkeys(links)
            ]

        seen: dict[str, None] = dict.fromkeys(self.venue_events)
        for label, url, shape in listings:
            try:  # one renamed/broken listing must not hide the others
                payload = await self.get_json(url, expect=shape)
            except SourceBlockedError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.record_failure(label, exc)
                continue
            if isinstance(payload, str):
                if link := payload.strip("/"):
                    seen[link] = None
                continue
            if isinstance(payload, list):  # byLink.js: [slider]
                payload = payload[0] if payload and isinstance(payload[0], dict) else {}
            seen.update(
                (str(slide["linkName"]), None)
                for slide in payload.get("slides") or payload.get("events") or []  # user getData: events
                if isinstance(slide, dict) and slide.get("linkName") and slide.get("slideType", EVENT_SLIDE) == EVENT_SLIDE
            )
        deeper: AsyncIterator[str] | None = None
        if s.sitemap_path:
            private = await self.optional("robots", private_names(self, s.base_url, s.robots_path)) or []
            seen.update(dict.fromkeys(private[: s.private_newest]))
            deeper = public_names(self, s.base_url, s.sitemap_path, set(private))
            newest = await self.optional("sitemap", _take(deeper, s.sitemap_newest))
            if newest is None:  # the sitemap failed: nothing deeper either
                deeper = None
            seen.update(dict.fromkeys(newest or []))
        if not seen and self.failures:
            raise ParseError("every listing failed")
        return list(seen), deeper

    async def _fetch_event(self, link_name: str) -> ScrapedEvent | None:
        s = self.settings
        try:
            details = await self.get_json(s.base_url + s.event_details_path.format(link_name=link_name), expect=dict)
        except httpx.HTTPStatusError as exc:
            if self.is_gone(exc.response):  # deleted on the site: nothing to save, not a failure
                return None
            raise
        event = details.get("event")
        event_id = event.get("_id") if isinstance(event, dict) else None
        if not event_id:
            raise ParseError("event id missing")
        if is_over(event, self.timezone):  # most sitemap pages: dropped before their ticket request
            return None
        if event.get("status") in s.hidden_statuses:  # not on the site (a 404 page): nothing a visitor can open
            return None
        page_url = f"{s.base_url}/{link_name}"
        bare = parse_event(details, {}, page_url, self.timezone)
        if not is_current(bare.start_at, bare.end_at, RetentionSettings(), self.timezone, time_known=bare.time_known):
            return None  # began days ago, still open (a season's subscription sale, "בדיקה" test pages): never stored
        tickets = await self._tickets(link_name, event_id) if event.get("status") in s.ticket_statuses else {}
        return parse_event(details, tickets, page_url, self.timezone)

    async def _tickets(self, link_name: str, event_id: str) -> dict[str, Any]:
        """Ticket endpoint down -> the event is still saved, without tiers. Refused (403) for every event
        (2026-11-01: an empty 403 from the site itself, while event details still load) -> stop asking
        after ``tickets_refused_limit`` in a row instead of one wasted request and log line per event."""
        s = self.settings
        refused = getattr(self, "_tickets_refused", 0)
        if refused >= s.tickets_refused_limit:
            return {}
        try:
            payload = await self.get_json(s.base_url + s.ticket_types_path.format(event_id=event_id), expect=dict)
        except SourceBlockedError:
            raise
        except Exception as exc:  # noqa: BLE001
            refused = refused + 1 if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 403 else 0
            self._tickets_refused = refused
            if refused == s.tickets_refused_limit:
                self.record_failure("tickets", ParseError(f"refused {refused} times in a row: skipped for the rest of the run"))
            elif refused < s.tickets_refused_limit:
                self.record_failure(f"{link_name} tickets", exc)
            return {}
        self._tickets_refused = 0
        return payload


    async def _list_artists(self) -> list[ArtistProfile]:
        s = self.settings
        catalog = await self.get_json(s.base_url + s.artists_path, expect=dict)
        slides = [a for a in catalog.get("slides") or [] if isinstance(a, dict) and a.get("linkName") and a.get("title")]
        new = [a for a in slides if not set(map(str.casefold, artist_names(a["title"]))) <= self.known_artists.keys()]
        details: dict[str, dict[str, Any]] = {}
        for slide in new[: s.max_new_artists]:
            link = str(slide["linkName"])
            path = s.artist_path.format(link_name=quote(link))
            details[link] = await self.optional(f"artist {link}", self.get_json(s.base_url + path, expect=dict)) or {}
        return [p for a in slides for p in parse_artist(a, details.get(str(a["linkName"])) or {}, s.base_url + s.artist_page_path)]


async def _take(names: AsyncIterator[str], count: int) -> list[str]:
    """The next ``count`` names (fewer at the end); the iterator stays open for the next call."""
    out: list[str] = []
    while len(out) < count:
        try:
            out.append(await anext(names))
        except StopAsyncIteration:
            break
    return out


def artist_names(title: str) -> list[str]:
    """"בוריס ברצ'ה | Boris Brejcha" -> both spellings, so either one is spotted in event text."""
    return [n for part in title.split("|") if (n := clean_str(part))]


def parse_artist(slide: dict[str, Any], details: dict[str, Any], page_template: str) -> list[ArtistProfile]:
    images = details.get("images") or slide.get("images") or {}
    links = [
        u for key in ("instagramLink", "youtubeLink", "soundcloudLink", "facebookLink", "webSiteLink", "wikipediaLink")
        if isinstance(u := details.get(key), str) and u.startswith("http")
    ]
    return [
        ArtistProfile(
            name=name,
            source=EventerScraper.name,
            image_url=clean_str(images.get("imageSquare") or images.get("imageDefault")),
            profile_url=page_template.format(link_name=quote(str(slide["linkName"]))),
            links=links,
        )
        for name in artist_names(str(slide.get("title")))
    ]


def parse_event(details: dict[str, Any], tickets_payload: dict[str, Any], page_url: str, default_tz: str) -> ScrapedEvent:
    event = details.get("event") or {}
    if not event.get("_id"):
        raise ParseError("event missing")

    ld = details.get("jsonLdData") or {}
    location = event.get("location") or {}
    schedule = event.get("schedule") or {}
    tz = location.get("timezone") or default_tz
    currency = event.get("defaultCurrency") or "ILS"
    categories = event.get("eventCategories") or {}
    platform = event.get("ticketPlatform") or {}
    # The place per language when the plain one is blank (https://www.eventer.co.il/6kl4f: "" next to
    # he_IL "צוללת צהובה, הרכבים, ירושלים, ישראל"); Hebrew first.
    descriptions = event.get("locationDescriptions") or {}
    location_description = clean_str(event.get("locationDescription")) or next(
        (d for k in ("he_IL", *descriptions) if (d := clean_str(descriptions.get(k)))), None
    )
    if not location_description and not location.get("latitude") and not location.get("addressLocality"):
        # No place on the event at all: the producer's own address is it - a campsite's nights
        # (https://www.eventer.co.il/7ag2f: קיבוץ מעיין צבי, with coordinates). ponytail: a producer
        # whose office is not the venue would mislead; only events with no place of their own get it.
        contact = (event.get("producer") or {}).get("contactDetails") or {}
        location = {**location, **(contact.get("address") or {})}
        location_description = clean_str(contact.get("addressDescription"))

    tickets = [_parse_ticket(t, currency) for t in tickets_payload.get("ticketTypes") or [] if isinstance(t, dict)]
    # Every tier sold out: the face values still say what the event costs.
    priced = [t.price for t in tickets if t.price is not None and t.is_active] or [t.price for t in tickets if t.price is not None]

    return ScrapedEvent(
        source=EventerScraper.name,
        source_event_id=str(event["_id"]),
        url=page_url,
        title=clean_str(event.get("name")) or clean_str(platform.get("name")) or "",
        description=html_to_text(event.get("eventDesc")),
        start_at=parse_iso(ld.get("startDate")) or parse_iso(schedule.get("start"), tz),
        end_at=parse_iso(ld.get("endDate")) or parse_iso(schedule.get("end"), tz),
        venue_name=location_description.split(",")[0].strip() if location_description else None,
        address=location_description,
        city=clean_str(location.get("addressLocality")),
        latitude=to_float(location.get("latitude")),
        longitude=to_float(location.get("longitude")),
        event_types=[
            c for c in [categories.get("topEventCategoryString"), *(categories.get("subEventCategoryStrings") or [])] if c
        ],
        min_age=to_int(event.get("ageLimit")),
        organizer=clean_str((event.get("producer") or {}).get("publicName")),
        images=_images(event),
        currency=currency,
        min_price=min(priced, default=None),
        max_price=max(priced, default=None),
        is_sold_out=tickets_payload.get("totalRemaining") == 0
        or event.get("status") in SALES_ENDED
        or (bool(tickets) and all(t.is_sold_out for t in tickets)),
        tickets=tickets,
        extra={
            "link_name": event.get("linkName"),
            "status": event.get("status"),
            "open_doors": schedule.get("openDoors"),
            "allow_multiple_tickets": tickets_payload.get("allowMultipleTickets"),
            # The site's own venue (its catalog page): ties our venue name to its logo and about (venue_profiles).
            VENUE_PROFILE: next((f"{EventerScraper.name}-{v}" for v in platform.get("venues") or [] if v), None),
        },
    )


def _parse_ticket(ticket: dict[str, Any], currency: str) -> TicketTier:
    price = to_decimal(ticket.get("price"))
    # -1: this tier is sold out (the page: "הכרטיסים מסוג זה אזלו"); originalPrice keeps the face value.
    sold_out = price is not None and price < 0
    if sold_out:
        price = to_decimal(ticket.get("originalPrice"))
    remaining = to_int(ticket.get("remaining"))
    remaining = None if remaining in (None, UNLIMITED) else remaining
    return TicketTier(
        source_ticket_id=clean_str(ticket.get("_id")),
        name=clean_str(ticket.get("name")) or "Ticket",
        description=clean_str(ticket.get("description")),
        price=price,
        original_price=to_decimal(ticket.get("originalPrice")),
        currency=currency,
        is_free=price == 0,
        is_active=not ticket.get("isPurchaseWithCouponOnly", False),
        is_sold_out=sold_out or remaining == 0,
        remaining=remaining,
        sale_end=parse_iso(ticket.get("toDate")),
    )


def _images(event: dict[str, Any]) -> list[str]:
    """Marketing artwork first (default/wide/square/mobile), then page photos."""
    platform_images = (event.get("ticketPlatform") or {}).get("images") or {}
    candidates = [
        *(platform_images.get(k) for k in ("imageDefault", "imageWide", "imageSquare", "imageMobile")),
        *(event.get(k) for k in ("fbPhoto", "mobilePhoto", "thumbnail", "background", "mobileBackground")),
    ]
    return [c for c in candidates if isinstance(c, str) and c.startswith("http")]
