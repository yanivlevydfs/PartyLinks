"""Coing (coing.co, "with"): the community platform municipalities and community centres run their event
pages on (Tel Aviv-Yafo's centres, Bat Yam, Giv'atayim's Kehilatayim, Ganei Tikva, Netanya's youth houses...),
also under white labels (events.kehilatayim.org.il, community.ganeytikva.org.il).

A community (``/<name>``) is a page whose lists the browser fills from one XHR,
``/site/communities/groups?cid=<id>&type=<list>&page=<n>`` (JSON ``{"items": [<li> card, ...]}``, four cards a
page, an empty page after the last):

- ``type=regular``: the community's dated events ("כל האירועים"), soonest first. Each card carries the event id
  (``data-key``), its start and end as Unix times (``data-date`` / ``data-ends``: the card's own date and hour
  text is in UTC, so it is not read), the tags (``data-tags``), the Google place (``data-location``: coordinates
  and address, when the organiser picked one), title, organiser line, plain-text description, artwork,
  badges ("האירוע מלא" = sold out), address and the price field ("40 ש"ח (תושב 30 ש"ח)", "כניסה חופשית",
  "10-20"). Everything an event needs: no event page is read for them.
- ``type=subcommunities`` / ``marked_subcommunities``: the community's child communities (centres, a
  festival, a library), read to find every community; a child inherits its parent's town.

A parent's events are not its children's (13 of Beit Frankfurt's 19 are in Kehila-NorthEast's 220, Nov 2026),
so every community's own list is read, an event once (by id) under the most specific community listing it.
Never read: ``type=checking`` (calls, WhatsApp groups, camps: no events), communities whose name is a class
catalogue, a kit loan, a WhatsApp list, jobs or scholarships (``skip_community_words``), and cards that run
for weeks (``max_span_days``: a playroom open all year, a term's course). Links other sources hold to Coing
events no list shows (``coing.co/u/<code>`` short links, a private event) are read from the event page.

Prices: the card's price field only. Free only when it (or a tag / badge) says so ("כניסה חופשית", "ללא
עלות"); a bare 0 or "אירוע בתשלום" is no price. robots.txt disallows ``/site/``: the owner chose to read the
listing XHR anyway (Nov 2026), one request at a time.
"""

from __future__ import annotations

import html
import json
import re
from collections import Counter
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, to_float, zone
from partylinks.places import PlaceIndex, israeli_places
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.text_prices import says_free, text_tickets

_COMMUNITY = re.compile(r"var community = (\{.*?\});\s*$", re.MULTILINE)
_GROUP = re.compile(r"var group = (\{.*?\});\s*$", re.MULTILINE)
_CID = re.compile(r"var cid = (\d+);")
_BG_URL = re.compile(r"url\(['\"]?([^'\")]+)['\"]?\)")
_CURRENCY = re.compile(r"₪|ש\"ח|ש״ח|שח|שקל|NIS|ILS", re.IGNORECASE)
_STREET = re.compile(r"^(?:רחוב|רח'|רח׳)\s+")
_STREET_NUMBER = re.compile(r"^(.*[^\d\s,]),\s*(\d+[א-ת]?)$")  # "רחוב אבנר, 1" -> "אבנר 1"
_EVENT_PATH = re.compile(r"^/([^/]+)/(\d+)/?$")
_SHORT_PATH = re.compile(r"^/u/[A-Za-z0-9]+/?$")
_GCAL = re.compile(r"dates=(\d{8}T\d{6}Z)/(\d{8}T\d{6}Z)")
_HEBREW = re.compile(r"[א-ת]")
_DIGIT = re.compile(r"\d")
# An organiser line that is a place: "מרכז קהילתי צהלה", "קאנטרי קהילתי נווה שרת", "מרכז הבמה היכל תרבות".
_PLACE_NAME = re.compile(r"^(?:מרכז (?:קהילתי|תרבות|הבמה|צעירים|הצעירים)|קאנטרי|בית (?!ה?ספר)|ספריי?ת|מתנ\"ס|היכל)\s")


class CoingCommunity(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str  # the community page: https://www.coing.co/TLV_BetFrankfurt, https://events.kehilatayim.org.il/...
    name: str  # its Hebrew name, shown on /stores: "מרכז קהילתי בית פרנקפורט"
    city: str  # the town; a regional council's name with ``regional``
    cid: int | None = None  # its community id (``var cid``); read from its page when not set
    venue: str | None = None  # a community that is one place (a youth house): its events' venue
    regional: bool = False  # the event's city is the locality its address names, else ``city``


class CoingSettings(SourceSettings):
    site_url: str = "https://www.coing.co"
    groups_path: str = "/site/communities/groups"
    tenants: list[CoingCommunity] = Field(min_length=1)
    # Hosts that serve Coing communities: coing.co and the white labels.
    hosts: list[str] = Field(
        default_factory=lambda: ["www.coing.co", "coing.co", "events.kehilatayim.org.il", "community.ganeytikva.org.il"]
    )
    discover: bool = True  # follow each community's child communities
    # A card that runs longer than this is an ongoing activity (a playroom all year, a term's course).
    max_span_days: float = 7
    # Child communities that hold no events: class catalogues, kit loans, WhatsApp lists, jobs...
    skip_community_words: list[str] = Field(
        default_factory=lambda: [
            "חוגים", "חוגי", "קטלוג", "וואטסאפ", "whatsapp", "ערכות כלים", "ערכת כלים", "משרות", "מלגות",
            "צרו איתנו קשר", "תקנון", "שיעורי ניסיון", "הגשת מועמדות", "חלל עבודה", "חללי עבודה", "השכרת",
            "השכרות", "ייעוץ משפטי", "קומפוסט", "מפת ", "הזמינו", "לוח שריון", "חנות", "רישום ל", "משמרות",
            "שיעורי ספורט", "משחקייה", "משחקיה", "מרחב התפתחותי", "טפטופיה", "קורסים", "קורסי ", "קייטנות", "למנהלי", "מועדון יותר לחינוך",
        ]
    )  # fmt: skip
    # A weekly class: a title one community lists this often on the same weekday and hour (the site lists a
    # recurring group's next five sessions), or this often in all (a studio's daily open hours).
    weekly_min: int = 4
    series_min: int = 8
    # Series that are public events all the same: the observatory's weekly public evening, a show's run.
    series_keep_words: list[str] = Field(
        default_factory=lambda: ["ערב קהל", "מופע", "הופעה", "הצגה", "קונצרט", "הדלקת נרות"]
    )
    # Tags the site adds for its own filters, not the event's.
    internal_tags: list[str] = Field(default_factory=lambda: ["today", "tomorrow", "week", "weekend", "month"])
    sold_out_words: list[str] = Field(
        default_factory=lambda: ["האירוע מלא", "הפעילות מלאה", "לא נשאר מקום", "אזל", "sold out"]
    )
    free_tags: list[str] = Field(default_factory=lambda: ["חינם", "ללא עלות", "כניסה חופשית"])
    page_limit: int = 2000  # a guard against a list that never ends, far above any community's (55, Nov 2026)


@dataclass
class Community:
    """A community to read: a configured one or a child found under it."""

    url: str
    tenant: CoingCommunity  # the configured community it is (or descends from): its town
    title: str
    cid: int | None = None
    depth: int = 0

    @property
    def key(self) -> str:
        return community_key(self.url)

    @property
    def host(self) -> str:
        return urlsplit(self.url).netloc


def community_key(url: str) -> str:
    """A community's name, any host: "tlv_betfrankfurt" for https://www.coing.co/TLV_BetFrankfurt (or an event
    of it, /TLV_BetFrankfurt/279971); "batyam_main" for a hub's community, https://www.coing.co/batya/BatYam_Main."""
    parts = [p for p in urlsplit(url).path.split("/") if p]
    if parts and parts[-1].isdigit():
        parts.pop()
    return parts[-1].lower() if parts else ""


def store_prefix(url: str) -> str:
    """Where a community's event pages live: its own path (https://www.coing.co/TLV_BetFrankfurt/), or its hub's
    for a community inside one (Bat Yam's https://www.coing.co/batya/BatYam_Main lists events at /batya/<id>)."""
    parts = urlsplit(url)
    path = [p for p in parts.path.split("/") if p]
    return f"{parts.scheme}://{parts.netloc}/{path[0]}/" if path else f"{parts.scheme}://{parts.netloc}/"


def _has(words: list[str], text: str) -> bool:
    folded = text.casefold()
    return any(w.casefold() in folded for w in words if w.strip())


def _text(node: LexborNode | None) -> str | None:
    return clean_str(" ".join(node.text(separator=" ").split())) if node else None


def _json_attr(value: str | None) -> Any:
    try:
        return json.loads(html.unescape(value or "")) if value else None
    except ValueError:
        return None


def parse_community_page(page_html: str) -> tuple[int | None, str | None]:
    """(cid, title) of a community page."""
    cid = _CID.search(page_html)
    m = _COMMUNITY.search(page_html)
    data = _json_attr(m[1]) if m else None
    title = clean_str(data.get("title")) if isinstance(data, dict) else None
    return (int(cid[1]) if cid else None), title


def parse_children(items: list[str]) -> list[tuple[str, str]]:
    """(url, title) of each child community card of a subcommunities page."""
    out = []
    for item in items:
        tree = LexborHTMLParser(item)
        link = tree.css_first("a.community-resource-link")
        href = clean_str(link.attributes.get("href")) if link else None
        if href:
            out.append((href, _text(tree.css_first(".h3")) or ""))
    return out


@cache
def _localities() -> PlaceIndex:
    return PlaceIndex(list(israeli_places(500)))


def _city(tenant: CoingCommunity, place: str | None) -> str:
    """The community's town; for a regional council the locality that ends a part of its address ("בית העם, ניר
    בנים"). Only a part's last words: a word search finds villages inside other names."""
    if not tenant.regional or not place:
        return tenant.city
    index = _localities()
    for part in reversed(re.split(r"\s*,\s*|\s+[-–]\s+", place)):
        words = part.split()
        for n in range(min(3, len(words)), 0, -1):
            tail = " ".join(words[-n:])
            if index.is_place(tail) and (hits := [c for _, c in index.find(tail) if _HEBREW.search(c)]):
                return hits[0]
    return tenant.city


def split_place(address: str | None, tenant: CoingCommunity) -> tuple[str | None, str | None]:
    """(venue, street address) of a card's address line: "מרכז פלאים, דרך האגמים, גני תקווה, ישראל" ->
    ("מרכז פלאים", "דרך האגמים, גני תקווה"); "רחוב אבנר, 1" -> (the community's venue, "אבנר 1"); "מרכז קהילתי
    שדה בוקר" -> ("מרכז קהילתי שדה בוקר", None)."""
    text = clean_str(address)
    if not text:
        return tenant.venue, None
    text = re.sub(r",\s*(?:ישראל|Israel)\s*$", "", text).strip(" ,")
    text = _STREET.sub("", text)
    if m := _STREET_NUMBER.match(text):
        text = f"{_STREET.sub('', m[1])} {m[2]}"
    first, _, rest = (p.strip(" ,") for p in text.partition(","))
    places = _localities()
    if _DIGIT.search(first) or places.is_place(first):  # a street address, or the town alone
        return tenant.venue, text
    return first, rest or None


def card_tiers(price: str | None, tags: list[str], free_tags: list[str]) -> list[TicketTier]:
    """Tiers from the card's price field: "40 ש"ח (תושב 30 ש"ח)", "10-20" (no currency: shekels), "כניסה
    חופשית". A bare 0 or "אירוע בתשלום" is no price; free only when the field or a tag says so."""
    text = clean_str(price) or ""
    if text and _DIGIT.search(text) and not _CURRENCY.search(text):
        text += ' ש"ח'
    if text:
        tiers = text_tickets("מחיר: " + text)
        if tiers or _DIGIT.search(text):
            return tiers
        if says_free(text) or _has(free_tags, text):
            return [TicketTier(name="כניסה חופשית", price=0, is_free=True)]
        return []
    if any(t in free_tags for t in tags):
        return [TicketTier(name="כניסה חופשית", price=0, is_free=True)]
    return []


def parse_card(item: str, community: Community, s: CoingSettings, timezone: str) -> ScrapedEvent | None:
    """One event card of a ``type=regular`` page; None for a card with no id, title or start, or one that runs
    longer than ``max_span_days``."""
    tree = LexborHTMLParser(item)
    li = tree.css_first("li")
    link = tree.css_first("a.community-resource-link")
    title = _text(tree.css_first(".activity-name"))
    if li is None or link is None or not title:
        return None
    attrs = li.attributes
    gid, href = clean_str(attrs.get("data-key")), clean_str(link.attributes.get("href"))
    start_unix, end_unix = to_float(attrs.get("data-date")), to_float(attrs.get("data-ends"))
    if not gid or not href or not start_unix:
        return None
    tz = zone(timezone)
    start = datetime.fromtimestamp(start_unix, UTC).astimezone(tz)
    end = datetime.fromtimestamp(end_unix, UTC).astimezone(tz) if end_unix and end_unix > start_unix else None
    if end and end - start > timedelta(days=s.max_span_days):
        return None
    tags = [t for t in _json_attr(attrs.get("data-tags")) or [] if isinstance(t, str)]
    tags = list(
        dict.fromkeys(t.strip() for t in tags if t.strip() and not t.startswith("_") and t not in s.internal_tags)
    )
    badges = [b for node in tree.css(".badge") if (b := _text(node))]
    location = _json_attr(attrs.get("data-location"))
    point = (location.get("geometry") or {}).get("location") if isinstance(location, dict) else None
    lat, lng = (to_float(point.get("lat")), to_float(point.get("lng"))) if isinstance(point, dict) else (None, None)
    line = _text(tree.css_first(".activity-address"))
    if not line and isinstance(location, dict):
        line = clean_str(location.get("formatted_address"))
    venue, address = split_place(line, community.tenant)
    leader = _text(tree.css_first(".leader-name"))
    if venue is None and leader and _PLACE_NAME.match(leader):  # a street address: the centre listing it
        venue = " ".join(leader.split())
    image_node = tree.css_first(".activity-item-image")
    image = _BG_URL.search(image_node.attributes.get("data-style") or "") if image_node else None
    image_url = image[1] if image and image[1].startswith("http") and "/static-icons/" not in image[1] else None
    sold_out = _has(s.sold_out_words, " | ".join(badges))
    genres = [*tags, *(b for b in badges if not _DIGIT.search(b) and not _has(s.sold_out_words, b))]
    description = tree.css_first("details.description")
    return ScrapedEvent(
        source=CoingScraper.name,
        source_event_id=gid,
        url=href,
        title=title,
        description=clean_str(description.text()) if description else None,
        start_at=start,
        end_at=end,
        time_known=start.timetz().replace(tzinfo=None).isoformat() != "00:00:00",
        venue_name=venue,
        address=address,
        city=_city(community.tenant, line),
        latitude=lat if lat and lng else None,
        longitude=lng if lat and lng else None,
        source_genres=[g.lower() for g in dict.fromkeys(genres)],
        organizer=community.title or community.tenant.name,
        image_url=image_url,
        tickets=card_tiers(_text(tree.css_first(".activity-price")), tags, s.free_tags),
        is_sold_out=sold_out,
        extra={"purchase_url": href},
    )


def weekly_classes(events: list[ScrapedEvent], s: CoingSettings) -> set[str]:
    """Titles of one community's list that are a weekly class or a studio's open hours, not events: listed
    ``weekly_min`` times on the same weekday and hour, or ``series_min`` times in all ("אגרוף תיאלנדי" every
    Sunday, "סטודיו פתוח יום שלישי בוקר"). A show's run or a public evening (``series_keep_words``) stays."""
    slots = Counter((e.title, e.start_at.weekday(), e.start_at.time()) for e in events if e.start_at)
    totals = Counter(e.title for e in events)
    weekly = {title for (title, _, _), n in slots.items() if n >= s.weekly_min}
    daily = {title for title, n in totals.items() if n >= s.series_min}
    return {title for title in weekly | daily if not _has(s.series_keep_words, title)}


def _info_cols(tree: LexborHTMLParser) -> dict[str, str]:
    out = {}
    for col in tree.css(".info-col"):
        label, value = _text(col.css_first(".info-col-label")), _text(col.css_first(".info-col-value"))
        if label and value:
            out[label] = value
    return out


def _gcal_time(value: str) -> datetime:
    return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)


def parse_event_page(page_html: str, url: str, community: Community | None, s: CoingSettings, timezone: str) -> ScrapedEvent | None:  # fmt: skip
    """An event's own page (a link another source holds): ``var group`` (id, name, artwork), the info rows
    (address, price), the tag groups and the Google Calendar link's UTC start and end."""
    group_m = _GROUP.search(page_html)
    group = _json_attr(group_m[1]) if group_m else None
    gcal = _GCAL.search(html.unescape(page_html))
    if not isinstance(group, dict) or not group.get("id") or not clean_str(group.get("name")) or not gcal:
        return None
    tz = zone(timezone)
    start, end = _gcal_time(gcal[1]).astimezone(tz), _gcal_time(gcal[2]).astimezone(tz)
    if end - start > timedelta(days=s.max_span_days):
        return None
    tree = LexborHTMLParser(page_html)
    info = _info_cols(tree)
    _, title = parse_community_page(page_html)
    tenant = community.tenant if community else None
    line = info.get("כתובת")
    venue, address = split_place(line, tenant) if tenant else (line, None)
    tags = [t for node in tree.css(".tag-group .tags-list li") if (t := _text(node))]
    body = tree.css_first("#ev-desc-description")
    page_text = " ".join(_text(n) or "" for n in tree.css(".spreader .badge, .badge-group .badge"))
    image = clean_str(group.get("image_cover")) or clean_str(group.get("image_thumbnail"))
    return ScrapedEvent(
        source=CoingScraper.name,
        source_event_id=str(group["id"]),
        url=url,
        title=clean_str(group.get("name")) or "",
        description=html_to_text(body.html) if body else None,
        start_at=start,
        end_at=end if end > start else None,
        time_known=start.timetz().replace(tzinfo=None).isoformat() != "00:00:00",
        venue_name=venue,
        address=address,
        city=_city(tenant, line) if tenant else None,
        source_genres=[t.lower() for t in dict.fromkeys(tags)],
        organizer=(community.title if community else None) or title,
        image_url=image if image and image.startswith("http") else None,
        tickets=card_tiers(info.get("מחיר"), tags, s.free_tags),
        is_sold_out=_has(s.sold_out_words, page_text),
        extra={"purchase_url": url},
    )


class CoingScraper(BaseScraper[CoingSettings]):
    reads_linked_urls = True
    name = "coing"
    settings_model = CoingSettings
    link_hosts = ("coing.co", "events.kehilatayim.org.il", "community.ganeytikva.org.il")

    def default_headers(self) -> dict[str, str]:
        return {"X-Requested-With": "XMLHttpRequest"}  # the listing XHR answers JSON to it

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s, retention = self.settings, RetentionSettings()
        seen: set[str] = set()
        found: dict[str, Community] = {}
        # The configured communities in config order (a centre before the district that repeats its events:
        # an event two lists show belongs to the first), then (``discover``) every child community found under
        # them. Each one's events are yielded as soon as its list is read.
        queue = [Community(url=t.url, tenant=t, title=t.name, cid=t.cid) for t in s.tenants]
        while queue:
            community = queue.pop(0)
            if community.key in found:
                continue
            if community.cid is None:
                page = await self.optional(community.url, self.get_text(community.url))
                community.cid, title = parse_community_page(page) if page else (None, None)
                community.title = community.title or title or ""
                if community.cid is None:
                    continue
            found[community.key] = community
            for event in await self._events(community, seen):
                if is_current(event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known):
                    yield event
            if s.discover:
                queue += await self._children(community, found)
        self.log.debug("%d communities", len(found))
        by_key = dict(found)
        for community in found.values():  # a hub's event pages (/batya/<id>) belong to its first community
            by_key.setdefault(community_key(store_prefix(community.url)), community)
        linked = [u for u in dict.fromkeys(self.linked_urls) if self._linked_target(u, seen)]
        async for event in self.stream_isolated(linked, lambda u: self._linked(u, by_key, seen), label=lambda u: u):
            if is_current(event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known):
                yield event

    async def _events(self, community: Community, seen: set[str]) -> list[ScrapedEvent]:
        """A community's events no list read before gave, its weekly classes left out."""
        s = self.settings
        cards = await self.optional(f"{community.url} events", self._list(community, "regular")) or []
        events = []
        for item in cards:
            try:
                event = parse_card(item, community, s, self.timezone)
            except Exception as exc:  # noqa: BLE001 - one bad card must not cost the others
                self.record_failure(f"{community.url} card", exc)
                continue
            if event:
                events.append(event)
        classes = weekly_classes(events, s)
        fresh = [e for e in events if e.source_event_id not in seen and e.title not in classes]
        seen.update(e.source_event_id for e in events)
        return fresh

    async def _children(self, community: Community, found: dict[str, Community]) -> list[Community]:
        """The child communities a community lists, but those that hold no events (class catalogues...)."""
        s, children = self.settings, []
        for kind in ("subcommunities", "marked_subcommunities"):
            items = await self.optional(f"{community.url} {kind}", self._list(community, kind)) or []
            for href, title in parse_children(items):
                host = urlsplit(href).netloc.lower()
                if host not in s.hosts or community_key(href) in found or _has(s.skip_community_words, title):
                    continue
                children.append(Community(url=href, tenant=community.tenant, title=title, depth=community.depth + 1))
        return children

    def _linked_target(self, url: str, seen: set[str]) -> bool:
        """A link to a Coing event page no list gave: /<community>/<id> with an unseen id, or a /u/ short link."""
        parts = urlsplit(url)
        if parts.netloc.lower().removeprefix("www.") not in {h.removeprefix("www.") for h in self.settings.hosts}:
            return False
        m = _EVENT_PATH.match(parts.path)
        return bool(m and m[2] not in seen) or bool(_SHORT_PATH.match(parts.path))

    async def _linked(self, url: str, by_key: dict[str, Community], seen: set[str]) -> ScrapedEvent | None:
        # To our XHR header Coing redirects with "x-redirect" and no Location, which is not followed: a short link
        # to its event page, or an ended event to its community (30 "skipped ... 302 Found", 30.11.2026). A short
        # link to an event that ended takes both hops (4 "skipped" left after the first fix, 1.12.2026).
        for _ in range(3):
            try:
                response = await self.request("GET", url)
                break
            except httpx.HTTPStatusError as exc:
                target = urljoin(url, exc.response.headers.get("x-redirect") or "")
                if not exc.response.is_redirect or target == url:
                    raise
                if not _EVENT_PATH.match(urlsplit(target).path):
                    return None  # the event is gone: its community's page
                url = target
        else:
            return None  # redirects all the way: no page to read
        final = str(response.url)
        event = parse_event_page(response.text, final, by_key.get(community_key(final)), self.settings, self.timezone)
        if event is None or event.source_event_id in seen:
            return None
        seen.add(event.source_event_id)
        return event

    async def _list(self, community: Community, kind: str) -> list[str]:
        """Every card of one of a community's lists, page by page to the empty one."""
        items: list[str] = []
        for page in range(1, self.settings.page_limit + 1):
            data = await self.get_json(
                f"https://{community.host}{self.settings.groups_path}",
                params={"cid": community.cid, "type": kind, "view": "auto", "gid": 0, "page": page},
            )
            batch = [i for i in (data.get("items") or []) if isinstance(i, str)] if isinstance(data, dict) else []
            if not batch:
                return items
            items += batch
        self.log.warning("%s %s: stopped at %d pages", community.url, kind, self.settings.page_limit)
        return items
