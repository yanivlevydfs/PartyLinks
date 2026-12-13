"""PRES ticketing platform (pres.global) - Kupat Tel Aviv, Cameri, Habima, the Israeli Opera,
the Philharmonic, Beit Lessin, the Khan and other box offices on the same API.

Every configured host serves the same JSON API:

* Listing: ``GET /api/presentations/`` returns ``{presentations: [...]}``, every upcoming
  performance in one call (id, local ``dateTime``, feature id/name/categories, hall,
  venue/location name, city, ``soldout``, sale window). Some hosts keep old rows (Beit
  Lessin has 2021 VOD items), so performances that already started are dropped.
* Shows: ``GET /api/features/`` returns every show with its synopsis HTML and (on some
  hosts) ``imageData``, a CDN image URL. The ``featureIds`` filter is ignored by the
  server, so one call per host covers all shows. Hosts without ``imageData`` may serve
  artwork from a media path (``image_path``; Kupat's ``/api/features/<id>/media/...``).
* Artwork from the theatre's own site, for hosts with neither (Cameri, Habima, Opera, Khan):
  ``artwork_json`` is Habima's ``allShowsData.json`` (``presentations.he[featureId]`` lists
  presentation ids, ``shows.he[featureId].img`` the poster). ``artwork_index`` is a WP REST
  list of shows (``link``) or an HTML page whose show links match ``artwork_page_link``; each show page links its
  performances (``<host>/order/<presentationId>``) and carries the poster as ``og:image``.
  Exact by presentation id; skipped while every performance already has stored artwork.
* Prices: ``/api/presentations/<id>/ticketGroups`` returns price levels with their
  tickets (price, basePrice, serviceCharge). It is read once per show, from its next
  performance, and applied to all of that show's performances. Newer hosts answer GET;
  Kupat's older backend only POST (``ticket_groups_method``), with no seat hold.
* Buy page: ``https://<host>/order/<presentationId>``.

``source_event_id`` is ``<host key>:<presentation id>``. Kupat resells seats for other
venues, so the same performance can appear under two hosts; dedup merges them.
"""

from __future__ import annotations

import html as html_lib
import json
import re
from collections.abc import AsyncIterator, Iterable
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import quote, unquote

from pydantic import BaseModel, ConfigDict, Field

from partylinks.models import ScrapedEvent, TicketTier, TierStatus
from partylinks.parsing import (
    ParseError,
    clean_str,
    html_to_text,
    og_image,
    parse_iso,
    to_decimal,
    to_float,
    to_int,
    zone,
)
from partylinks.scrapers.base import (
    BaseScraper,
    SourceBlockedError,
    SourceSettings,
    gather_or_cancel,
)

# "ll=32.07%2C34.78" or "to=ll.32.09%2C34.79" in a Waze link.
_WAZE_LL = re.compile(r"ll[=.](-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)")
# Kupat flags retired category names with this prefix; the category text after it still applies.
_INACTIVE = re.compile(r"^\s*לא פעיל\s*")
# A 0 ticket is free only when named so ("הכניסה חופשית אנא הרשמו", Beit Gabriel 13.12.2026).
_FREE = re.compile(r"חינם|כניסה חופשית|ללא עלות|ללא תשלום|\bfree\b", re.IGNORECASE)


class PresHost(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    url: str
    # The box office's name on the stores page (default: ``venue``, else its host).
    name: str | None = None
    # Fallbacks for hosts whose rows only name the hall ("אולם 2") or omit the city.
    venue: str | None = None
    city: str | None = None
    address: str | None = None
    # Kupat's ``venueLocation`` is "region, city", not a street address.
    use_venue_location: bool = True
    ticket_groups_method: Literal["GET", "POST"] = "GET"
    # Artwork path for shows without ``imageData``, formatted with ``feature_id``.
    image_path: str | None = None
    # Artwork from the theatre's own site (see the module docstring).
    artwork_json: str | None = None
    artwork_index: str | list[str] | None = None
    artwork_page_link: str | None = None  # show-page links in an HTML ``artwork_index``
    # Poster ``src`` on show pages without an ``og:image`` (Cameri's guest shows).
    artwork_image: str | None = None
    # Added to every show's categories: a museum host's shows are not the source's default (theatre).
    source_genres: list[str] = Field(default_factory=list)
    # A cinema hall that also sells shows (Beit Gabriel): its film categories ("דרמה", "ישראלי", "לכל המשפחה")
    # read as theatre / kids / Israeli music. A show with one of these categories is a screening: these
    # categories are replaced by ``film_label``; ``film_keep`` ones stay too ("לכל המשפחה": a family film).
    film_categories: list[str] = Field(default_factory=list)
    film_keep: list[str] = Field(default_factory=list)
    film_label: str = "סרט"
    # The host's own event link, formatted with ``id`` (presentation) and ``feature_id``, when its
    # ``/order/{id}`` page fails: Kupat's shows "תקלה בהצגת נתוני האירוע" there (25.11.2026) and its own site links
    # to /booking/features/{feature_id}?display=list&prsntId={id}. Default: the source's ``event_page_path``.
    event_page_path: str | None = None


class PresSettings(SourceSettings):
    hosts: list[PresHost]
    presentations_path: str
    features_path: str
    ticket_groups_path: str
    event_page_path: str
    # Titles containing any of these are box-office items, not shows (tests, voucher charges).
    skip_titles: list[str] = Field(default_factory=list)


Show = tuple[PresHost, dict[str, Any] | None, list[dict[str, Any]]]  # host, feature, its performances


def _now(timezone: str) -> datetime:
    return datetime.now(zone(timezone))


class PresScraper(BaseScraper[PresSettings]):
    name = "pres"
    settings_model = PresSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        # Every host's listing first, then the shows of all hosts by their next performance: a run cut
        # half-way already holds every host's nearest week, not the first hosts' whole season (Nov 2026).
        work: list[Show] = []
        for host in self.settings.hosts:
            try:
                shows, features = await self._list_host(host)
            except SourceBlockedError:
                raise
            except Exception as exc:  # noqa: BLE001 - one host down never drops the others
                self.record_failure(f"{host.key} listing", exc)
                continue
            self.log.debug(
                "%s: listed %d performances of %d shows",
                host.key,
                sum(map(len, shows.values())),
                len(shows),
            )
            work += [(host, features.get(fid), rows) for fid, rows in shows.items()]
        async for events in self.stream_isolated(
            shows_soonest_first(work, self.timezone),
            self._show_events,
            label=lambda item: f"{item[0].key} show {item[2][0].get('featureId')}",
        ):
            for event in events:
                yield event

    async def _show_events(self, item: Show) -> list[ScrapedEvent]:
        """Every upcoming performance of one show, priced from its next performance."""
        host, feature, performances = item
        payload = await self.optional(
            f"{host.key} prices {performances[0]['featureId']}",
            self._ticket_groups(host, performances[0]["id"]),
        )
        tiers = parse_ticket_groups(payload) if payload else []
        events = []
        for p in performances:
            try:
                events.append(parse_event(p, feature, tiers, host, self.settings, self.timezone))
            except Exception as exc:  # noqa: BLE001 - one bad row never drops its show
                self.record_failure(f"{host.key}:{p.get('id')}", exc)
        return events

    async def _list_host(self, host: PresHost) -> tuple[dict[str, list[dict[str, Any]]], dict[str, dict[str, Any]]]:
        s = self.settings
        listing, features = await gather_or_cancel(
            [
                self.get_json(host.url + s.presentations_path, expect=dict),
                self.optional(
                    f"{host.key} features",
                    self.get_json(host.url + s.features_path, expect=list),
                ),
            ]
        )
        shows = upcoming_shows(
            (listing or {}).get("presentations") or [],
            s.skip_titles,
            _now(self.timezone),
            self.timezone,
        )
        by_id = {str(f["id"]): f for f in features or [] if isinstance(f, dict) and f.get("id") is not None}
        missing = [
            fid for fid, rows in shows.items()
            if not clean_str((by_id.get(fid) or {}).get("imageData"))
            and any(f"{host.key}:{r['id']}" not in self.known_images for r in rows)
        ]  # fmt: skip
        if missing and not host.image_path and (host.artwork_json or host.artwork_index):
            posters = await self.optional(f"{host.key} artwork", self._site_artwork(host)) or {}
            feature_of = {str(r["id"]): fid for fid, rows in shows.items() for r in rows}
            for pid, image in posters.items():
                if (fid := feature_of.get(pid)) in missing:
                    by_id.setdefault(fid, {})["imageData"] = image
        return shows, by_id

    async def _site_artwork(self, host: PresHost) -> dict[str, str]:
        """Poster URL per presentation id, from the theatre's own site."""
        if host.artwork_json:
            data = await self.get_json(host.artwork_json, expect=dict)
            shows = (data.get("shows") or {}).get("he") or {}
            return {
                str(pid): quote(img, safe=":/%?=&")
                for fid, pids in ((data.get("presentations") or {}).get("he") or {}).items()
                if (img := clean_str((shows.get(fid) or {}).get("img")))
                for p in pids or []
                if (pid := p.get("id") if isinstance(p, dict) else p) is not None
            }
        if not host.artwork_index:
            return {}
        pages: list[str] = []
        indexes = [host.artwork_index] if isinstance(host.artwork_index, str) else host.artwork_index
        for url in indexes:
            # A past page number (WP answers 400 once the list shrinks) only loses that page.
            index = await self.optional(f"{host.key} artwork index {url}", self.get_text(url)) or "[]"
            try:  # a WP REST list of shows
                pages += [link for item in json.loads(index) if isinstance(item, dict) and (link := item.get("link"))]
            except ValueError:  # an HTML listing page
                pages += re.findall(host.artwork_page_link, index) if host.artwork_page_link else []
        pages = list(dict.fromkeys(pages))
        fallback = re.compile(host.artwork_image) if host.artwork_image else None
        order = re.compile(re.escape(host.url) + r"/order/(\d+)")
        posters: dict[str, str] = {}
        async for page, html in self.stream_isolated(
            pages, self._page, label=lambda url: f"{host.key} artwork page {url}"
        ):
            if image := og_image(html) or _poster(fallback, html):
                posters.update(dict.fromkeys(order.findall(html), image))
        return posters

    async def _page(self, url: str) -> tuple[str, str]:
        return url, await self.get_text(url)

    async def _ticket_groups(self, host: PresHost, presentation_id: Any) -> Any:
        url = host.url + self.settings.ticket_groups_path.format(id=presentation_id)
        if host.ticket_groups_method == "POST":
            return await self.post_json(url, json={}, expect=dict)
        return await self.get_json(url, expect=dict)


def _poster(pattern: re.Pattern[str] | None, page_html: str) -> str | None:
    """The poster ``src`` an ``artwork_image`` pattern finds on a page, percent-encoded."""
    m = pattern.search(page_html) if pattern else None
    return quote(html_lib.unescape(m.group(1)), safe=":/%?=&") if m else None


def shows_soonest_first(work: list[Show], timezone: str) -> list[Show]:
    """Shows of all hosts by their next performance (rows are soonest first): stream_isolated fetches
    in input order."""
    last = datetime.max.replace(tzinfo=UTC)
    return sorted(work, key=lambda show: parse_iso(show[2][0].get("dateTime"), timezone) or last)


def upcoming_shows(
    presentations: list[Any], skip_titles: list[str], now: datetime, timezone: str
) -> dict[str, list[dict[str, Any]]]:
    """Performances that have not started, grouped by show (feature id), soonest first."""
    shows: dict[str, list[dict[str, Any]]] = {}
    rows = [p for p in presentations if isinstance(p, dict) and p.get("id") is not None and p.get("featureId") is not None]
    for p in sorted(rows, key=lambda p: str(p.get("dateTime"))):
        start = parse_iso(p.get("dateTime"), timezone)
        title = str(p.get("featureName") or "")
        if start is None or start < now or any(skip in title for skip in skip_titles):
            continue
        shows.setdefault(str(p["featureId"]), []).append(p)
    return shows


def parse_ticket_groups(payload: dict[str, Any]) -> list[TicketTier]:
    """One tier per price level at its full price; concession tickets (seniors, students,
    card-holder vouchers) need proof or a code and are left out.

    ponytail: the show's next performance stands for all of them; per-date pricing would
    need one request per performance.
    """
    groups = payload.get("ticketGroups") or {}
    tiers = []
    for group in groups.values() if isinstance(groups, dict) else groups:
        priced = [(p, t) for t in (group or {}).get("tickets") or [] if (p := to_decimal(t.get("price"))) is not None]
        if not priced:
            continue
        price, full = max(priced, key=lambda pt: pt[0])
        base = to_decimal(full.get("basePrice"))
        fee = to_decimal(full.get("serviceCharge"))
        if base is not None and fee and base + fee == price:  # cinema hosts: price = basePrice + fee
            price = base
        name = clean_str(group.get("name")) or clean_str(full.get("name")) or "כרטיס"
        free = False
        if price == 0:  # a bare 0 is no price; free only when the group or ticket names it (29.11.2026 rule)
            ticket_name = clean_str(full.get("name"))
            free = bool(_FREE.search(f"{name} {ticket_name or ''}"))
            name = ticket_name if free and ticket_name else name  # "רגיל" / "הכניסה חופשית אנא הרשמו"
        tiers.append(
            TicketTier(
                source_ticket_id=clean_str(group.get("id")),
                name=name,
                price=None if price == 0 else price,
                original_price=base if base and base > price else None,
                service_fee=fee or None,
                is_free=free,
            )
        )
    return tiers


def with_tiers(event: ScrapedEvent, tiers: Iterable[TicketTier]) -> ScrapedEvent:
    """``event`` with these tiers (one per name and price) and its min / max price."""
    unique = list({(t.name, t.price): t for t in tiers}.values())
    priced = [t.price for t in unique if t.price is not None]
    return event.model_copy(
        update={"tickets": unique, "min_price": min(priced, default=None), "max_price": max(priced, default=None)}
    )


def parse_event(
    p: dict[str, Any],
    feature: dict[str, Any] | None,
    tiers: list[TicketTier],
    host: PresHost,
    s: PresSettings,
    timezone: str,
) -> ScrapedEvent:
    presentation_id, feature_id = clean_str(p.get("id")), clean_str(p.get("featureId"))
    if not presentation_id or not feature_id:
        raise ParseError("presentation/feature id missing")
    feature = feature or {}
    sold_out = bool(p.get("soldout"))
    sale_start = parse_iso(p.get("ticketSaleStart"), timezone)
    status = (
        TierStatus.SOLD_OUT
        if sold_out
        else TierStatus.COMING_SOON
        if sale_start and sale_start > _now(timezone)
        else TierStatus.ON_SALE
    )
    tickets = [t.model_copy(update={"status": status, "sale_start": sale_start}) for t in tiers]
    priced = [t.price for t in tickets if t.price is not None]
    image = clean_str(feature.get("imageData")) or (
        host.url + host.image_path.format(feature_id=feature_id) if host.image_path else None
    )
    lat, lon = _waze_coordinates(p.get("locationWazeUrl"))
    categories = p.get("featureCategoryName") or feature.get("categoryName") or ""
    return ScrapedEvent(
        source=PresScraper.name,
        source_event_id=f"{host.key}:{presentation_id}",
        url=host.url + (host.event_page_path or s.event_page_path).format(id=presentation_id, feature_id=feature_id),
        title=clean_str(p.get("featureName")) or clean_str(feature.get("name")) or "",
        description=html_to_text(feature.get("synopsis")),
        start_at=parse_iso(p.get("dateTime"), timezone),
        venue_name=_one_line(p.get("locationName")) or host.venue or _one_line(p.get("venueName")),
        address=(_one_line(p.get("venueLocation")) if host.use_venue_location else None) or host.address,
        city=_one_line(p.get("venueCity")) or host.city,
        latitude=lat,
        longitude=lon,
        source_genres=_genres(categories, host),
        images=[image] if image else [],
        min_price=min(priced, default=None),
        max_price=max(priced, default=None),
        is_sold_out=sold_out,
        tickets=tickets,
        extra={
            "host": host.key,
            "feature_id": feature_id,
            "hall": _one_line(p.get("venueName")),
            "subtitle": clean_str(p.get("featureAdditionalName")),
            "duration_minutes": to_int(p.get("durationInMinutes")),
            "avail_ratio": to_float(p.get("availRatio")),
            "sale_end": clean_str(p.get("ticketSaleStop")),
        },
    )


def _genres(categories: Any, host: PresHost) -> list[str]:
    """The show's categories (comma separated) and the host's own; a film's categories become ``film_label``."""
    labels = [c for raw in str(categories).split(",") if (c := _INACTIVE.sub("", raw).strip())]
    if any(c in host.film_categories for c in labels):
        kept = [c for c in labels if c not in host.film_categories or c in host.film_keep]
        labels = [host.film_label, *kept]
    return [*labels, *host.source_genres]


def _one_line(value: Any) -> str | None:
    return clean_str(" ".join(str(value).split())) if value is not None else None


class PresIsraelScraper(PresScraper):
    """PRES box offices that answer Israeli IPs only (Beit Lessin, the IPO: 403 to Railway's and the
    proxy's IPs, Nov 2026): same API, their own source so only they go through the Israeli proxies."""

    name = "pres_il"

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        async for event in super().scrape():
            event.source = self.name
            yield event


def _waze_coordinates(url: Any) -> tuple[float | None, float | None]:
    m = _WAZE_LL.search(unquote(str(url or "")))
    return (float(m.group(1)), float(m.group(2))) if m else (None, None)
