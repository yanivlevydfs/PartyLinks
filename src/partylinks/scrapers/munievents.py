"""Municipal and council event calendars on the A.S. Bina CMS (binaa.co.il): ~90 cities, councils,
matnasim and culture companies (rosh-haayin.muni.il, eshkol.info, herzliya-matnasim.org.il, ...).

Every site has ``/events/`` and, on most, the FullCalendar feed ``/events/json/?start=&end=``:
one row per occurrence with id, title, ISO start/end, url, pic, cancelled and, on newer installs,
locationName and categoryName (older ones give a category id only; the listing's
``select#category`` names it). Some installs ignore the date range and return every event since
2016; past ones are filtered here. A recurring event has a row per date and is kept once, at its
next date, so its id rolls forward instead of flooding the calendar. Where the feed is missing
(500 / HTML: Herzliya, Lod, Givat Shmuel, Eshkol, Ganei Tikva, ...) the listing page is parsed
instead: whatever the layout (``a.event-promo`` grid, ``.events-list``, council ``a.event`` cards,
month calendar, read month by month through its "חודש הבא" link), each link to ``./events/<id>/`` is a card, read for title, date, time, place and
tags. Each event's page ``/events/<id>/`` adds the description, the full-size image, the place
when the listing lacks it and, when the site sells tickets itself, a tickets row
("40 ₪ • אירוע בתשלום"); without one, the price its "הזמנת כרטיסים" button's seller page states
(Coing / Kehilatayim "מחיר" row, JSON-LD offers, Mevalim's buy button: seller_page), else the price or
free entry its text states
("מחיר לתושב 15 ש\"ח", "הכניסה חופשית", "ללא עלות"). Events linking off the site (a Smarticket hall, Tickchak, a news item) are
skipped: their seller has its own source. Undated events ("ללא תאריך", "עד ...") and cancelled ones
are skipped. Mostly no robots.txt (404); where there is one it allows ``/events/``. A bare user
agent is redirected to the host's abuse page (abuse.spd.co.il).
"""

from __future__ import annotations

import asyncio
import contextlib
import html
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from functools import cache
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings, get_settings
from partylinks.models import ScrapedEvent, TicketTier, TierStatus
from partylinks.parsing import clean_str, html_to_text, is_site_logo, zone
from partylinks.places import PlaceIndex, israeli_places
from partylinks.retention import is_current
from partylinks.run_priority.levels import Priority, by_priority
from partylinks.scrapers.base import BaseScraper, SourceBlockedError, SourceSettings
from partylinks.scrapers.seller_page import fetch_seller_page, seller_tiers
from partylinks.scrapers.text_prices import says_free

_DATE = re.compile(r"(\d{1,2})[./](\d{1,2})[./](\d{4})")
_MONTHS = ["ינואר", "פברואר", "מרץ", "אפריל", "מאי", "יוני", "יולי", "אוגוסט", "ספטמבר", "אוקטובר", "נובמבר", "דצמבר"]
_HEB_DATE = re.compile(r"(\d{1,2})\s+ב?(" + "|".join([*_MONTHS, "מרס"]) + r")(?:\s+(\d{4}))?")
# "18:00" or "18:00:00" (the show_cube grid: "29/11/2026 בשעה 18:00:00", Ma'ale Adumim, Nov 2026).
_CLOCK = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?::\d{2})?(?![\d:])")
_PRICE = re.compile(r"(\d+(?:\.\d+)?)\s*₪")
# Prices and free entry written in the text ("מחיר לתושב 15 ש\"ח", "הכניסה חופשית"); "50 ש\"ח הנחה" is no price.
_TEXT_PRICE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:₪|ש[\"״]ח|שקלים)(?!\s*הנחה)")
_LEFT = re.compile(r"נותרו רק (\d+)")
_EVENT_ID = re.compile(r"/events/(\d+)/?$")
_HEBREW = re.compile(r"[א-ת]")
_BG_URL = re.compile(r"url\(['\"]?([^'\")]+)")
# A box office's poster under the site's uploads path (Ma'ale Adumim's show_cube grid, Nov 2026): the inner URL.
_NESTED_URL = re.compile(r"./(https?://.+)$")


EMPTY_MONTHS = 3  # month pages in a row adding no event: the month view's end (Tamra: Dec 1, Jan 0, Feb 1, Nov 2026)
BROKEN_PAGES = 3  # event pages failing 5xx in a row: the site's page template is down, the rest from the listing


class MuniSite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str  # https://www.rosh-haayin.muni.il  (the listing is <url>/events/, the feed <url>/events/json/)
    city: str  # Hebrew locality; for a regional council its name, used when the place names no locality
    regional: bool = False  # regional council: the event's city is the locality its place names
    organizer: str | None = None  # default "עיריית <city>"
    feed: bool = True  # false where /events/json/ is missing (500 / HTML): read the listing page only
    category: str = "קהילה"  # for events the site files under no category
    # Hosts of the box offices its calendar links every event to, which another source reads (yavne.muni.il ->
    # yavne-matnasim.smarticket.co.il): off-site links are skipped here, so the stores page counts those
    # hosts' upcoming events for this site instead of a misleading 0, and the empty-site check passes it.
    sold_by: list[str] = Field(default_factory=list)
    # Every other route fails on the site (ariel, nahariya, lod..., Nov 2026): its feed, listing and event pages go
    # through the paid `http.municipal_proxy` first, this source's own route (the VPN) behind it. Off-site seller
    # pages stay on the own route: the one paid IP carries these sites only.
    municipal_proxy: bool = False
    # Its turn in the run (partylinks.run_priority): high sites are read first, low ones (blocked on every route,
    # each waiting out its timeouts) last. Unset: the source's own level.
    run_priority: Priority | None = None


class MuniEventsSettings(SourceSettings):
    sites: list[MuniSite] = Field(min_length=1)
    feed_days: int = Field(365, ge=1)  # feed window each way: a season that began last autumn still runs
    # Not events: a course or a weekly class listed on the city's calendar ("קורס NLP / ימי ד'").
    skip_title_words: list[str] = Field(default_factory=list)
    # Ticket sellers whose page states no price before a purchase wizard (Rehovot's info-cloud) or a form.
    seller_skip_hosts: list[str] = Field(default_factory=lambda: ["info-cloud.co.il", "docs.google.com"])


@dataclass
class Card:
    """One listed event, before its page is read."""

    url: str
    event_id: str
    title: str
    start: datetime | None
    end: datetime | None
    place: str | None = None
    image: str | None = None
    tags: list[str] = field(default_factory=list)
    ribbon: str | None = None
    last_day: date | None = None  # the last day it runs (a season's end), for leaving out past ones
    undated: bool = False  # listed as "ללא תאריך" / "עד ...": its page's date is not a start either


class MuniEventsScraper(BaseScraper[MuniEventsSettings]):
    name = "munievents"
    settings_model = MuniEventsSettings

    def is_blocked(self, response: httpx.Response) -> bool:
        return response.url.host.startswith("abuse.")

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        tz = zone(self.timezone)
        today = datetime.now(tz).date()
        days = self.settings.feed_days
        window = f"start={today - timedelta(days)}&end={today + timedelta(days)}"
        # Every site's listing first, then all their event pages soonest first: site by site, a run cut
        # short (a deploy, Nov 2026) held the first sites' whole season and nothing of the rest.
        work: list[tuple[Card, Callable[[Card], Awaitable[ScrapedEvent | None]]]] = []
        sites_broken: list[tuple[str, dict[str, int]]] = []
        own = self.settings.run_priority or get_settings().run_priority.default
        for site in by_priority(self.settings.sites, lambda s: s.run_priority or own):
            # A site done (or given up) is progress: 11 sites no route answers, ~2.5 min each, ran back to back
            # with no answer between them and the run was stopped as stuck after 15 min (1.12.2026 08:51).
            self.progress()
            # The site's own requests: through the municipal proxy where it is set (a route per site, so one
            # dead site moving to the VPN leaves the next on the proxy), else on this source's route.
            net = (self.via_municipal_proxy() if site.municipal_proxy else None) or self
            feed_url = f"{site.url}/events/json/?{window}"
            feed = None
            if site.feed:
                try:
                    feed = await net.get_json(feed_url, expect=list)
                except SourceBlockedError:
                    raise
                except httpx.TransportError as exc:
                    # No answer at all (ariel, shomron, rng... drop our VPN's IP, Nov 2026): the listing would
                    # wait out the same retries (8 x 20 s a site), so the site is skipped for this run.
                    self.record_failure(f"{site.url} unreachable", exc)
                    continue
                except Exception as exc:  # noqa: BLE001 - a broken feed: the listing page instead
                    self.record_failure(f"{site.url} feed", exc)
            page = await self.optional(f"{site.url} listing", net.get_text(site.url + "/events/")) or ""
            listed = parse_listing(page, site.url, self.timezone, today)
            if not feed:
                listed += await self._later_months(page, site, today, net)
            if feed:
                cards = parse_feed(feed, site.url, parse_categories(page), self.timezone, today)
                tags = {c.url: c.tags for c in listed}  # the grid's #tags add to the feed's category
                for card in cards:
                    card.tags = list(dict.fromkeys([*card.tags, *tags.get(card.url, [])]))
            else:
                cards = listed
            cards = [c for c in cards if not any(w in c.title for w in self.settings.skip_title_words)]
            self.log.debug("%s: %d upcoming events (%s)", site.url, len(cards), "feed" if feed else "listing")
            # Event pages answering 5xx in a row (maale-adummim: every page 500, Nov 2026, 75 log lines a run):
            # after BROKEN_PAGES the site's other events are kept from the listing alone, reported once.
            # Until one page answers, one at a time: parallel requests would all be sent before the first 500.
            broken, probe = {"in_a_row": 0, "listing_only": 0, "answered": 0}, asyncio.Lock()

            async def page_of(
                card: Card, broken: dict[str, int] = broken, probe: asyncio.Lock = probe, net: BaseScraper[Any] = net
            ) -> str | None:
                async with probe if not broken["answered"] else contextlib.nullcontext():
                    if broken["in_a_row"] >= BROKEN_PAGES:
                        broken["listing_only"] += 1
                        return None
                    try:
                        detail = await net.get_text(card.url)
                    except SourceBlockedError:
                        raise
                    except Exception as exc:  # noqa: BLE001 - the event is still kept from its card
                        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code >= 500:
                            broken["in_a_row"] += 1
                        self.record_failure(card.url, exc)
                        return None
                    broken["in_a_row"], broken["answered"] = 0, 1
                    return detail

            async def fetch(
                card: Card, site: MuniSite = site, page_of: Callable[[Card], Awaitable[str | None]] = page_of
            ) -> ScrapedEvent | None:
                listed_only = build_event(card, None, site, self.timezone)
                if listed_only is not None and not is_current(
                    listed_only.start_at, listed_only.end_at, RetentionSettings(), self.timezone, time_known=listed_only.time_known
                ):
                    return None  # a season that began already (שנת תשפ"ז): the service never stores it, skip its page
                if listed_only is not None and not self.wanted(listed_only):
                    return listed_only
                detail = await page_of(card)
                seller = ticket_link(detail, site.url, self.settings.seller_skip_hosts) if detail else None
                seller_html = await fetch_seller_page(self, seller) if seller else None
                offers = seller_tiers(seller_html, seller) if seller_html else []
                return build_event(card, detail, site, self.timezone, offers)

            work += [(card, fetch) for card in cards]
            sites_broken.append((site.url, broken))
        work.sort(key=lambda w: by_start(w[0]))
        async for event in self.stream_isolated(work, lambda w: w[1](w[0]), label=lambda w: w[0].url):
            yield event
        for url, broken in sites_broken:
            if broken["listing_only"]:
                self.log.warning("%s: event pages answer 5xx; %d events kept from the listing only", url, broken["listing_only"])


    async def _later_months(self, page: str, site: MuniSite, today: date, net: BaseScraper[Any]) -> list[Card]:
        """A month-view listing (Givat Shmuel, Eshkol, Tamra, Sha'ar HaNegev: "חודש הבא") shows this month only:
        the next months' pages, up to ``feed_days`` ahead, until EMPTY_MONTHS in a row add no event."""
        seen = {c.url for c in parse_listing(page, site.url, self.timezone, today)}
        cards: list[Card] = []
        empty = 0
        for _ in range(self.settings.feed_days // 30):
            url = next_month(page, site.url)
            if not url or empty >= EMPTY_MONTHS:
                break
            page = await self.optional(f"{url} listing", net.get_text(url)) or ""
            new = [c for c in parse_listing(page, site.url, self.timezone, today) if c.url not in seen]
            seen |= {c.url for c in new}
            cards += new
            empty = 0 if new else empty + 1
        return cards


def next_month(page_html: str, base: str) -> str | None:
    """The month view's "חודש הבא" link (``./events/?category=0&y=2026&m=12``), absolute."""
    if not page_html:
        return None
    for a in LexborHTMLParser(page_html).css('a[href*="m="]'):
        if "חודש הבא" in _text(a):
            return urljoin(base + "/", a.attributes.get("href") or "")
    return None


def by_start(card: Card) -> datetime:
    """Fetch order: soonest start first, undated cards last."""
    return card.start or datetime.max.replace(tzinfo=UTC)


def _text(node: LexborNode | None) -> str:
    return " ".join((node.text() if node else "").split())


def _unescape(value: Any) -> str | None:
    """Feed text is escaped once or twice ("מתנ&amp;quot;ס")."""
    text = str(value or "")
    while (plain := html.unescape(text)) != text:
        text = plain
    return clean_str(text)


def _local_event(href: str | None, base: str, feed_id: Any = None) -> tuple[str, str] | None:
    """(absolute url, id) of a link to one of the site's own event pages. The site with or without "www."
    is one site. A feed row (``feed_id``) may link a page of the site that is no /events/<id>/ page: Be'er
    Tuvia's feed links https://beer-tuvia.org.il/899/ (its own og:url) from www.beer-tuvia.org.il; the row's
    id names it. Listing anchors never do: every menu link would be an event."""
    url = urljoin(base + "/", href or "")
    parts = urlsplit(url)
    if not href or parts.netloc.lower().removeprefix("www.") != urlsplit(base).netloc.lower().removeprefix("www."):
        return None
    if found := _EVENT_ID.search(parts.path):
        return url, found.group(1)
    if feed_id is not None and str(feed_id).strip() and parts.path.strip("/"):
        return url, str(feed_id)
    return None


def _iso(value: Any, tz: Any) -> datetime | None:
    text = str(value or "")
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        try:
            moment = datetime.fromisoformat(text[:10])  # "2026-11-14T2026-11-14+00:00": its day
        except ValueError:
            return None
    # Older installs stamp local times "+00:00"; no Israeli council means UTC.
    return moment.replace(tzinfo=tz) if not moment.utcoffset() else moment


def parse_categories(page_html: str) -> dict[str, str]:
    """Category id -> name, from the listing's category filter."""
    if not page_html:
        return {}
    options = LexborHTMLParser(page_html).css("select#category option")
    return {o.attributes.get("value") or "": _text(o) for o in options if (o.attributes.get("value") or "0") != "0"}


def parse_feed(rows: list[Any], base: str, categories: dict[str, str], timezone: str, today: date) -> list[Card]:
    """The feed's own upcoming events, each at its next date; links off the site are left out."""
    tz = zone(timezone)
    cards: dict[str, Card] = {}
    dated = [(start, r) for r in rows if isinstance(r, dict) and (start := _iso(r.get("start"), tz))]
    for start, row in sorted(dated, key=lambda x: x[0]):
        link = _local_event(row.get("url"), base, row.get("id"))
        title = _unescape(row.get("title"))
        if not link or not title or link[0] in cards or str(row.get("cancelled") or "0") not in ("0", ""):
            continue
        end = _iso(row.get("end"), tz)
        last_day = max(start, end or start).date()
        if last_day < today:
            continue
        if end and (end <= start or end.time() in (time(), time(23, 59, 59))):  # an end day, not an hour
            end = None
        category = _unescape(row.get("categoryName")) or categories.get(str(row.get("category")))
        pic = clean_str(row.get("pic"))
        cards[link[0]] = Card(
            url=link[0],
            event_id=str(row.get("id") or link[1]),
            title=title,
            start=start,
            end=end,
            place=_unescape(row.get("locationName")),
            image=urljoin(base + "/", pic) if pic and "no-pic" not in pic else None,
            tags=[category] if category else [],
            last_day=last_day,
        )
    return list(cards.values())


def _card_node(a: LexborNode, href: str) -> LexborNode:
    """The largest element around the link that holds no other link: the event's card."""
    node = a
    while (parent := node.parent) is not None and parent.tag not in ("body", "html"):
        if any((x.attributes.get("href") or "") != href for x in parent.css("a[href]")):
            break
        node = parent
    return node


def _days(text: str, today: date) -> list[date]:
    """Every date in the text: 01.11.2026, 01/11/2026 or "6 באוקטובר 2026" (no year: the next one)."""
    found: list[tuple[int, date]] = []
    for m in _DATE.finditer(text):
        try:
            found.append((m.start(), date(int(m.group(3)), int(m.group(2)), int(m.group(1)))))
        except ValueError:
            continue
    for m in _HEB_DATE.finditer(text):
        month = _MONTHS.index(m.group(2)) + 1 if m.group(2) in _MONTHS else 3
        year = int(m.group(3) or today.year)
        try:
            day = date(year, month, int(m.group(1)))
        except ValueError:
            continue
        if not m.group(3) and day < today - timedelta(60):  # "5 ינואר" read in October
            day = day.replace(year=year + 1)
        found.append((m.start(), day))
    return [d for _, d in sorted(found, key=lambda x: x[0])]


def parse_listing(page_html: str, base: str, timezone: str, today: date | None = None) -> list[Card]:
    """The listing's own cards, whatever the layout; links off the site are left out."""
    if not page_html:
        return []
    tz = zone(timezone)
    today = today or datetime.now(tz).date()
    cards: dict[str, Card] = {}
    for a in LexborHTMLParser(page_html).css("a[href]"):
        href = a.attributes.get("href") or ""
        link = _local_event(href, base)
        if not link or link[0] in cards:  # a recurring event: its first card is the next date
            continue
        card = _card_node(a, href)
        heading = card.css_first(".name, h2, h3, h4, .title")
        title = clean_str(_text(heading) or _text(a))
        if not title:
            continue
        date_nodes = card.css(".date, .date_time, .icon, .day")
        date_text = " ".join(
            [_text(n) for n in date_nodes] + [n.attributes.get("title") or "" for n in date_nodes]
        ) or _text(card)
        undated = date_text.startswith(("עד", "ללא תאריך"))
        # A ".date" badge without the year ("29/11" on the show_cube grid): the card's full date elsewhere.
        days = [] if undated else _days(date_text, today) or _days(_text(card), today)
        clock_text = " ".join(
            _text(n.parent if "fa" in (n.attributes.get("class") or "") else n)
            for n in card.css(".time, .fa-clock, .fa-clock-o")
        )
        clocks = [time(int(h) % 24, int(m)) for h, m in _CLOCK.findall(clock_text)]
        if not clocks:
            clocks = [time(int(h) % 24, int(m)) for h, m in _CLOCK.findall(date_text)][:1]
        start = datetime.combine(days[0], clocks[0] if clocks else time(), tz) if days else None
        end = datetime.combine(days[0], clocks[1], tz) if days and len(clocks) > 1 else None
        if days and max(days) < today:
            continue
        place = card.css_first(".place, .location")
        marker = card.css_first(".fa-map-marker, .fa-location-arrow, .fa-location-dot")
        img = card.css_first(".pic img, img")
        src = img.attributes.get("src") if img else None
        if not src and (bg := card.css_first(".pic[style]")):  # show_cube: the poster is the background
            src = m.group(1) if (m := _BG_URL.search(bg.attributes.get("style") or "")) else None
        if src and (nested := _NESTED_URL.search(src)):  # "uploads/n/https://mama.smarticket.co.il/...": 404
            src = nested.group(1)
        tag_nodes = card.css(".badge, .category, .info > div:not([class]), a.event > div:not([class])")
        tags = [t.lstrip("#") for t in (_text(n) for n in tag_nodes) if t and len(t) <= 40 and not _days(t, today)]
        cards[link[0]] = Card(
            url=link[0],
            event_id=link[1],
            title=title,
            start=start,
            end=end,
            place=clean_str(_text(place) or (_text(marker.parent) if marker and marker.parent else "")),
            image=urljoin(base + "/", src) if src else None,
            tags=list(dict.fromkeys(tags)),
            ribbon=clean_str(_text(card.css_first(".ribbon"))),
            last_day=max(days) if days else None,
            undated=undated,
        )
    return list(cards.values())


_PHONE = re.compile(r"[\d\s()+*-]{7,}")


def _split_place(place: str | None) -> tuple[str | None, str | None]:
    """Venue and address of "מרכז פיס תורני - רח' המתמיד 23"; several places stay whole.

    A phone after a "|" is no place ("מרכז מטאור, אלתרמן 33 | 050-9166345", herzliya-matnasim, Nov 2026:
    the number was the venue's name on every source grouped with it): dropped.
    """
    if place and "|" in place:
        parts = [p for p in (clean_str(p) for p in place.split("|")) if p and not _PHONE.fullmatch(p)]
        if len(parts) == 2 and re.search(r"\d", parts[1]) and not re.search(r"\d", parts[0]):
            return parts[0], parts[1]  # "הבית הקהילתי|הרצוג 14|0522742205": venue | address
        place = " | ".join(parts)
    if not place or "|" in place:
        return place or None, None
    venue, *address = re.split(r"\s+-\s+|,\s+", place, maxsplit=1)
    return clean_str(venue), clean_str(address[0]) if address else None


@cache
def _localities() -> PlaceIndex:
    return PlaceIndex(list(israeli_places(500)))


def _city(site: MuniSite, place: str | None) -> str:
    """The site's city; for a regional council the locality its place names ("בית האומנויות - נאות סמדר").

    A town inside the council's own name is no locality: "היכל התרבות חבל מודיעין" (Airport City) is not in
    Modiin, a hall of "חבל יבנה" not in Yavne. A village of the council's very name ("באר טוביה") still counts.
    """
    if not site.regional:
        return site.city
    council = site.city.removeprefix("מועצה אזורית").strip()
    named = bool(council and place and council in place)
    found = _localities().find(place.replace(council, " ") if named and place else place)
    if named and not found:  # only the council's name: a village of that very name, nothing else
        found = [(at, name) for at, name in _localities().find(place) if name == council]
    hits = [name for _, name in found if _HEBREW.search(name)]
    return hits[0] if hits else site.city  # GeoNames' Hebrew name for some towns is a transliteration


def _in_side_box(node: Any) -> bool:
    """Inside a grid column of the page (``.row > .col-*``), not the page's own text."""
    parent = node.parent
    while parent is not None and parent.tag not in ("main", "body"):
        if any(c.startswith("col-") for c in (parent.attributes.get("class") or "").split()):
            return True
        parent = parent.parent
    return False


def _detail(page: LexborHTMLParser, base: str, tz: Any) -> dict[str, Any]:
    """What an event page adds: description, image, place, tickets, and the date when unlisted."""
    content = page.css_first("#event-page-content .rich-content") or page.css_first(".rich-content")
    paragraphs = [] if content else (page.css_first(".page-content-body") or page.css_first("main") or page).css("p")
    # Not the "add to calendar" paragraph, nor the when / where box beside the text (Herzliya's page:
    # "ביום חמישי, 12 בנובמבר 2026", "בשעה: 20:00", the place), which the card already gives.
    body = content.html if content else "".join(
        p.html or "" for p in paragraphs if len(_text(p)) > 20 and not p.css_first(".addtocalendar") and not _in_side_box(p)
    )
    pic = page.css_first(".event-item-pic img")
    bg = page.css_first(".event-item-pic .pic")
    # Herzliya puts the poster in the text itself (<p><img src="/uploads/n/...">); its og:image is the site logo.
    body_img = next(
        (i for i in (content or page.css_first(".page-content-body") or page).css('img[src*="uploads/"]')
         if not _in_side_box(i)),
        None,
    )
    og = page.css_first('meta[property="og:image"]')
    og_src = og.attributes.get("content") if og else None
    image = (
        (pic.attributes.get("src") if pic else None)
        or (m.group(1) if bg and (m := _BG_URL.search(bg.attributes.get("style") or "")) else None)
        or (body_img.attributes.get("src") if body_img else None)
        or og_src
    )
    image = None if is_site_logo(image) else image
    gcal = page.css_first('a[href*="calendar.google.com"]')
    gcal_place = parse_qs(urlsplit(gcal.attributes.get("href") or "").query).get("location", [""])[0] if gcal else ""
    place = (
        _text(page.css_first(".event-item-row.where .event-item-value"))
        or _text(page.css_first(".atc_location"))
        or gcal_place
    )
    start = _iso(_text(page.css_first(".atc_date_start")).replace(" ", "T"), tz)
    end = _iso(_text(page.css_first(".atc_date_end")).replace(" ", "T"), tz)
    tickets = page.css_first(".event-item-row.tickets")
    return {
        "description": html_to_text(body),
        "image": urljoin(base + "/", image) if image and "no-pic" not in image else None,
        "place": clean_str(place),
        "start": start,
        "end": end if start and end and end > start else None,
        "price_text": _text(tickets.css_first(".event-item-value")) if tickets else None,
        "sold_out": bool(tickets) and "הכרטיסים אזלו" in _text(tickets),
    }


def ticket_link(detail_html: str, base: str, skip_hosts: list[str]) -> str | None:
    """The seller page behind an event page's "הזמנת כרטיסים" / "להרשמה" button, when the page sells no
    tickets itself (no tickets row): Coing, Kehilatayim, Mevalim, a Tickchak white label."""
    page = LexborHTMLParser(detail_html)
    if page.css_first(".event-item-row.tickets"):
        return None
    for a in (page.css_first("main") or page).css("a.btn[href]"):
        href = a.attributes.get("href") or ""
        host = urlsplit(href).hostname or ""
        if (
            href.startswith("http")
            and any(w in _text(a) for w in ("כרטיס", "הרשמה", "להרשמה"))
            and host != urlsplit(base).hostname
            and not any(host == h or host.endswith("." + h) for h in skip_hosts)
        ):
            return href
    return None


def build_event(
    card: Card, detail_html: str | None, site: MuniSite, timezone: str, seller_offers: list[TicketTier] | None = None
) -> ScrapedEvent | None:
    """The card plus what its page adds; None when it has no start date or is cancelled."""
    tz = zone(timezone)
    extra = _detail(LexborHTMLParser(detail_html), site.url, tz) if detail_html else {}
    start, end = card.start, card.end
    page_start = extra.get("start")
    if page_start is not None and page_start.second:  # the page's clock ("now"), not a date it was given
        page_start = None
    page_end = extra.get("end") if page_start and page_start.time() != time() else None  # no hour: no end
    if start is None and not card.undated:
        start, end = page_start, page_end
    elif start and page_start and start.time() == time() and page_start.date() == start.date():
        start, end = page_start, end or page_end  # listed by day only: the page has the hour
    # Cancelled: the ribbon says so, or the title of a calendar copy (Gderot: "האירוע בוטל: ...").
    if start is None or "בוטל" in (card.ribbon or "") or card.title.startswith("האירוע בוטל"):
        return None
    sold_out = card.ribbon == "אזל המלאי" or bool(extra.get("sold_out"))
    price_text = extra.get("price_text")
    prices = [Decimal(p) for p in _PRICE.findall(price_text or "")]
    left = _LEFT.search(card.ribbon or "")
    status = TierStatus.SOLD_OUT if sold_out else TierStatus.ON_SALE
    tiers = [
        TicketTier(name="כרטיס", price=p, status=status, remaining=int(left.group(1)) if left else None) for p in prices
    ]
    if not prices and seller_offers:  # its "הזמנת כרטיסים" seller's page
        tiers = seller_offers
        prices = [t.price for t in tiers if t.price is not None]
    elif not prices:  # the site sells no tickets itself: its text may say "מחיר 15 ש\"ח" or "הכניסה חופשית"
        # ponytail: any price-like number in the text counts (a prize in ש"ח too); per-line tier names if it misleads.
        text = extra.get("description") or ""
        prices = sorted({Decimal(p) for p in _TEXT_PRICE.findall(text)} | ({Decimal(0)} if says_free(text) else set()))
        tiers = [
            TicketTier(name="כניסה חופשית" if p == 0 else "כרטיס", price=p, is_free=p == 0, status=status) for p in prices
        ]
    if not tiers and price_text:  # "אירוע בהרשמה מראש": registration, price not stated
        tiers = [TicketTier(name="הרשמה", status=status)]
    place = card.place or extra.get("place")
    venue, address = _split_place(place)
    host = urlsplit(site.url).netloc.removeprefix("www.").split(".")[0]  # rosh-haayin
    city = _city(site, place)
    return ScrapedEvent(
        source=MuniEventsScraper.name,
        source_event_id=f"{host}:{card.event_id}",
        url=card.url,
        title=card.title,
        description=extra.get("description"),
        start_at=start,
        end_at=end,
        venue_name=venue,
        address=address,
        city=city,
        source_genres=card.tags or [site.category],
        organizer=site.organizer or (site.city if site.regional else f"עיריית {site.city}"),
        # The page's full size, else the listing's thumbnail; never the site's logo / "no-pic" placeholder.
        image_url=extra.get("image") or (None if is_site_logo(card.image) else card.image),
        min_price=min(prices) if prices else None,
        max_price=max(prices) if prices else None,
        is_sold_out=sold_out,
        tickets=tiers,
    )
