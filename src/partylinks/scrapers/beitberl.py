"""Beit Berl Academic College (beitberl.ac.il, "המכללה האקדמית בית ברל"), by Kfar Saba - the college's public
events: study days, conferences, lectures, book launches, HaMidrasha's exhibitions, screenings and talks, culture
days.

WordPress with the college's own theme. The event sitemap (``/event-sitemap.xml``, every event since 2023 with
``<lastmod>``) is the listing: only pages modified in the last ``sitemap_days`` are read (the rest are past
events; a post is published weeks before its day). Each page (``/event/<slug>/``) gives the day(s) and hours
under "מתי האירוע?" (one day, several "מועד" lines, or a range "מועד ... / עד ..."), the place ("לאן להגיע": a
campus hall, or HaMidrasha's gallery in Tel Aviv), the organizer ("הגוף המארגן"), the text, its links and the
artwork.

The events page (``/events/``) loads its cards through admin-ajax (``action=get_posts_ajax``, the filter form
``events_time=future`` + ``faculty`` empty = every faculty, ``pt=event``, ``ppp`` cards a ``step``; an answer is
``{"html", "total", "success"}``, an empty one ``success: false``). The reader for it is here
(``ajax_listing``), but off: on 2.12.2026 the paid Israeli proxy's POSTs to admin-ajax were cut ("connection
closed abruptly") while its GETs were answered, and our VPN's exit was banned outright after a few requests.
With it on, the listing's upcoming cards are read first and their day, hours and artwork fill what a page lacks.

What is no public event is not imported: open days and enrolment evenings, ceremonies, the student union's
parties (``private_words``, ``private_organizers``), and Zoom-only events. The site has no prices and no ticket
links (entry is free or by registration); a registration form linked from the text is kept as the
``purchase_url``.

Requests per run: the sitemap + one GET per page modified in the last ``sitemap_days`` (~5-20), one at a time.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from html import unescape
from typing import Any
from urllib.parse import urljoin, urlsplit

from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent
from partylinks.parsing import ParseError, clean_str, html_to_text, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_DAY = re.compile(r"(?<!\d)(\d{1,2})[./](\d{1,2})[./](\d{4}|\d{2})(?!\d)")
_CLOCK = re.compile(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])")
_POST_ID = re.compile(r"\bpostid-(\d+)\b")  # the body's class: the post's id
_BG_URL = re.compile(r"url\(\s*['\"]?([^'\")]+)['\"]?\s*\)")
# Per <url> block: the site puts its hreflang <xhtml:link> lines between <loc> and <lastmod> (2.12.2026), so a
# lastmod right after the loc read every page as undated and the run found 0 events.
_LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")
_LASTMOD = re.compile(r"<lastmod>\s*([^<\s]+)\s*</lastmod>")
# NitroPack's CDN copy of an upload: the site's own path is the stable address (the CDN's revision changes).
_NITRO = re.compile(r"^https?://cdn-[^/]+\.nitrocdn\.com/.+?/(www\.beitberl\.ac\.il/wp-content/.+)$")


class Place(BaseModel):
    venue_name: str
    address: str | None = None
    city: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class BeitBerlSettings(SourceSettings):
    site_url: str = "https://www.beitberl.ac.il"
    ajax_path: str = "/wp-admin/admin-ajax.php"
    events_path: str = "/events/"
    sitemap_path: str = "/event-sitemap.xml"
    post_type: str = "event"
    per_page: int = Field(9, ge=1, le=100)
    max_pages: int = Field(60, ge=1)  # a guard against a listing that never ends, far above the site's size
    # Sitemap pages are read when modified in the last this many days.
    sitemap_days: int = Field(90, ge=0)
    # Read the events page's admin-ajax listing first (off: its POSTs are refused through our routes, Dec 2026).
    ajax_listing: bool = False
    # The "מתי האירוע?" / "לאן להגיע" / "הגוף המארגן" headings of an event page; "עד" opens a range's last day.
    when_heading: str = "מתי האירוע"
    where_heading: str = "לאן להגיע"
    organizer_heading: str = "הגוף המארגן"
    until_word: str = "עד"
    # An online event's place line or title: not imported.
    online_words: list[str] = Field(
        default_factory=lambda: ["זום", "zoom", "מקוון", "מקוונ", "online", "וובינר", "אונליין"]
    )
    # A title of an event that is not public: open days and enrolment evenings, ceremonies of the college's own
    # students and staff, camps.
    private_words: list[str] = Field(default_factory=list)
    # Organizers whose events are for the college's own students (the student union's parties).
    private_organizers: list[str] = Field(default_factory=list)
    # Links in an event's text that are no registration / seller page.
    social_hosts: list[str] = Field(
        default_factory=lambda: [
            "facebook.com", "instagram.com", "youtube.com", "youtu.be", "wa.me", "whatsapp.com", "tiktok.com",
            "x.com", "twitter.com", "linkedin.com", "zoom.us", "spotify.com",
        ]
    )  # fmt: skip
    # A place line -> the campus hall / gallery (first match wins); an unmatched campus line takes ``campus``.
    places: dict[str, Place] = Field(default_factory=dict)
    # Words of a place line on the campus (a building, a room, a hall).
    campus_words: list[str] = Field(default_factory=list)
    campus: Place
    city: str
    # A title / organizer / text word -> the categories declared beside it (our genres read them).
    labels: dict[str, list[str]] = Field(default_factory=dict)


@dataclass
class Card:
    """A listing card: what the events page shows of one event."""

    url: str
    title: str
    first: date
    last: date
    start: time | None = None
    end: time | None = None
    image: str | None = None


@dataclass
class Page:
    """An event page as read: the fields every date of it shares."""

    post_id: str | None
    title: str
    days: list[date] = field(default_factory=list)
    until: date | None = None  # a range's last day ("מועד 26/06/2024", "עד 13/07/2024")
    start: time | None = None
    end: time | None = None
    place: str | None = None
    organizer: str | None = None
    text: str | None = None
    image: str | None = None
    links: list[str] = field(default_factory=list)


class BeitBerlScraper(BaseScraper[BeitBerlSettings]):
    name = "beitberl"
    settings_model = BeitBerlSettings

    def default_headers(self) -> dict[str, str]:
        s = self.settings
        return {"Referer": s.site_url + s.events_path, "Origin": s.site_url}

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        today = datetime.now(zone(self.timezone)).date()
        cards = await self.paginate(self._listing_page, s.per_page, s.max_pages) if s.ajax_listing else []
        cards = sorted((c for c in cards if c.last >= today), key=lambda c: (c.first, c.start or time.min))
        by_url = {c.url: c for c in cards}
        # The sitemap is the listing when the ajax one is off: its failure fails the run.
        if s.ajax_listing:
            extra = await self.optional("event sitemap", self._sitemap_pages(set(by_url), today)) or []
        else:
            extra = await self._sitemap_pages(set(by_url), today)
        urls = [*by_url, *extra]
        async for events in self.stream_isolated(urls, lambda u: self._page(u, by_url.get(u)), lambda u: u):
            for event in events:
                yield event

    async def _listing_page(self, step: int) -> tuple[list[Card], int | None]:
        s = self.settings
        form = {"events_time": "future", "faculty": ""}
        data: dict[str, Any] = {
            "action": "get_posts_ajax",
            "step": str(step),
            "pt": s.post_type,
            "ppp": str(s.per_page),
        }
        for i, (key, value) in enumerate(form.items()):
            data[f"form[{i}][name]"], data[f"form[{i}][value]"] = key, value
        body = await self.post_json(
            s.site_url + s.ajax_path, data=data, headers={"X-Requested-With": "XMLHttpRequest"}, expect=dict
        )
        return parse_listing(body, s.site_url)

    async def _sitemap_pages(self, listed: set[str], today: date) -> list[str]:
        s = self.settings
        xml = await self.get_text(s.site_url + s.sitemap_path)
        if "<loc>" not in xml:
            raise ParseError("the event sitemap names no page")
        return sitemap_urls(xml, listed, today - timedelta(days=s.sitemap_days))

    async def _page(self, url: str, card: Card | None) -> list[ScrapedEvent]:
        html = await self.get_text(url)
        page = parse_page(html, self.settings.site_url, self.settings)
        if page is None:
            raise ParseError(f"no event block on {url}")
        if card is not None:
            fill_from_card(page, card)
        return current(build_events(page, url, self.settings, self.timezone), self.timezone)


def _year(value: str) -> int:
    year = int(value)
    return year + 2000 if year < 100 else year


def _day(text: str) -> date | None:
    for d, m, y in _DAY.findall(text):
        try:
            return date(_year(y), int(m), int(d))
        except ValueError:
            continue
    return None


def _image(url: str | None, base: str) -> str | None:
    if not url or url.startswith("data:"):
        return None
    url = urljoin(base, url.strip())
    if match := _NITRO.match(url):
        url = "https://" + match.group(1)
    return url if url.startswith(("http://", "https://")) else None


def parse_listing(body: dict[str, Any], base: str) -> tuple[list[Card], int | None]:
    """One admin-ajax answer: its cards and the listing's total (0 when the site has nothing to show)."""
    if not body.get("success") or not body.get("html"):
        return [], 0
    total = body.get("total")
    cards: list[Card] = []
    for li in LexborHTMLParser(str(body["html"])).css("li.ajaxEl"):
        link = li.css_first("a[href]")
        h3 = li.css_first("h3")
        badge = li.css_first(".badg")
        if link is None or h3 is None or badge is None:
            continue
        days = [d for span in badge.css("span") if (d := _day(span.text() or ""))]
        title = clean_str(unescape(h3.text() or ""))
        if not days or not title:
            continue
        clock = li.css_first(".clock")
        clocks = [time(int(h), int(m)) for h, m in _CLOCK.findall(clock.text() if clock else "")]
        bg = li.css_first(".bgimg")
        image = _BG_URL.search(bg.attributes.get("style") or "") if bg is not None else None
        cards.append(
            Card(
                url=urljoin(base, (link.attributes.get("href") or "").strip()),
                title=title,
                first=min(days),
                last=max(days),
                start=clocks[0] if clocks else None,
                end=clocks[1] if len(clocks) > 1 else None,
                image=_image(image.group(1), base) if image else None,
            )
        )
    return cards, int(total) if isinstance(total, int | str) and str(total).isdigit() else None


def sitemap_urls(xml: str, listed: set[str], since: date) -> list[str]:
    """The event pages the listing does not show, modified since ``since`` (the newest first)."""
    rows: list[tuple[str, str]] = []
    for block in xml.split("</url>"):
        found, modified = _LOC.search(block), _LASTMOD.search(block)
        if not found:
            continue
        loc, lastmod = found.group(1), modified.group(1) if modified else ""
        if loc in listed or "/event/" not in loc or not lastmod or lastmod[:10] < since.isoformat():
            continue
        rows.append((lastmod, loc))
    return [loc for _, loc in sorted(rows, reverse=True)]


def _section(root: LexborNode, heading: str) -> LexborNode | None:
    """The block under the heading that names ``heading`` (its parent element)."""
    for node in root.css("h2, h3"):
        if heading in (node.text() or ""):
            return node.parent
    return None


def parse_page(html: str, base: str, s: BeitBerlSettings) -> Page | None:
    """An event page: title, the day(s) and hours under "מתי האירוע?", the place under "לאן להגיע", the
    organizer, the text, the artwork and the text's links."""
    tree = LexborHTMLParser(html)
    h1 = tree.css_first("h1")
    title = clean_str(unescape(h1.text())) if h1 is not None else None
    body = tree.css_first("#SingleEvent")
    if not title or body is None:
        return None
    for svg in body.css("svg"):
        svg.decompose()
    body_tag = tree.css_first("body")
    match = _POST_ID.search(body_tag.attributes.get("class") or "") if body_tag else None
    page = Page(post_id=match.group(1) if match else None, title=title)
    when = _section(body, s.when_heading)
    if when is not None:
        lines = [clean_str(li.text(separator=" ")) or "" for li in when.css("li")]
        for line in lines:
            day = _day(line)
            if day is None:
                continue
            if line.startswith(s.until_word):
                page.until = day
            else:
                page.days.append(day)
        clocks = [time(int(h), int(mi)) for line in lines if not _DAY.search(line) for h, mi in _CLOCK.findall(line)]
        if clocks:
            page.start = clocks[0]
            page.end = clocks[1] if len(clocks) > 1 else None
    page.days = sorted(set(page.days))
    if page.until and (not page.days or page.until <= page.days[0]):
        page.until = None
    for heading, attr in ((s.where_heading, "place"), (s.organizer_heading, "organizer")):
        block = _section(body, heading)
        if block is not None:
            setattr(page, attr, clean_str(" ".join(p.text(separator=" ") for p in block.css("p"))) or None)
    texts: list[str] = []
    for entry in body.css(".entry"):
        if _inside(entry, "accordion-panel"):  # the mobile copy of the organizer block
            continue
        if text := html_to_text(entry.html):
            texts.append(text)
        for link in entry.css("a[href]"):
            href = (link.attributes.get("href") or "").strip()
            if href.startswith(("http://", "https://")):
                page.links.append(href)
    page.text = "\n\n".join(texts) or None
    img = body.css_first(".inR_con img") or body.css_first("picture img")
    if img is not None:
        page.image = _image(img.attributes.get("data-src") or img.attributes.get("src"), base)
    return page


def _inside(node: LexborNode, css_class: str) -> bool:
    parent = node.parent
    while parent is not None:
        if css_class in (parent.attributes.get("class") or "").split():
            return True
        parent = parent.parent
    return False


def fill_from_card(page: Page, card: Card) -> None:
    """What the page lacks, from its listing card (the card's day, hours and artwork)."""
    if not page.days:
        page.days = [card.first]
        if card.last > card.first:
            page.until = card.last
    if page.start is None and card.start is not None:
        page.start, page.end = card.start, card.end
    page.image = page.image or card.image


def resolve_place(line: str | None, s: BeitBerlSettings) -> Place | None:
    """The hall or gallery of a place line; a campus line no hall matches is the campus; None: elsewhere."""
    if not line:
        return s.campus
    folded = line.casefold()
    for word, place in s.places.items():
        if word.casefold() in folded:
            return place
    if any(w.casefold() in folded for w in s.campus_words):
        return s.campus
    return None


def declared(title: str, organizer: str | None, text: str | None, s: BeitBerlSettings) -> list[str]:
    """The categories a title (or, failing that, the organizer and the text's first lines) names, by ``labels``."""
    out: list[str] = []
    for source in (title, f"{organizer or ''} {(text or '')[:300]}"):
        folded = source.casefold()
        for word, labels in s.labels.items():
            if word.casefold() in folded:
                out += [word.casefold(), *(label.casefold() for label in labels)]
        if out:
            break
    return list(dict.fromkeys(out))


def is_public(page: Page, s: BeitBerlSettings) -> bool:
    folded = f"{page.title} {page.place or ''}".casefold()
    if any(w.casefold() in folded for w in s.online_words):
        return False
    if page.organizer and any(w.casefold() in page.organizer.casefold() for w in s.private_organizers):
        return False
    return not any(w.casefold() in page.title.casefold() for w in s.private_words)


def build_events(page: Page, url: str, s: BeitBerlSettings, timezone: str) -> list[ScrapedEvent]:
    """One event per day of the page; a range ("מועד" ... "עד") is one run, its first day to its last."""
    if not page.days or not is_public(page, s):
        return []
    tz = zone(timezone)
    place = resolve_place(page.place, s)
    venue = place.venue_name if place else page.place
    address = (place.address if place else page.place) or None
    city = (place.city or s.city) if place else None
    lat = place.latitude if place else None
    lng = place.longitude if place else None
    genres = declared(page.title, page.organizer, page.text, s)
    own_host = urlsplit(s.site_url).hostname or ""
    purchase = next(
        (
            u
            for u in page.links
            if (host := urlsplit(u).hostname)
            and not host.endswith(own_host.removeprefix("www."))
            and not any(host == h or host.endswith("." + h) for h in s.social_hosts)
        ),
        None,
    )
    extra: dict[str, Any] = {"purchase_url": purchase} if purchase else {}
    if page.place:
        extra["room"] = page.place
    base_id = page.post_id or urlsplit(url).path.strip("/").rsplit("/", 1)[-1]
    events: list[ScrapedEvent] = []
    for day in page.days:
        start = datetime.combine(day, page.start or time.min, tzinfo=tz)
        if page.until:
            end = datetime.combine(page.until, page.end or time(23, 59), tzinfo=tz)
        else:
            end = datetime.combine(day, page.end, tzinfo=tz) if page.start and page.end else None
        if end and end <= start:
            end += timedelta(days=1)
        events.append(
            ScrapedEvent(
                source="beitberl",
                source_event_id=f"{base_id}-{day:%Y%m%d}" if len(page.days) > 1 else base_id,
                url=url,
                title=page.title,
                description=page.text,
                start_at=start,
                end_at=end,
                time_known=page.start is not None,
                venue_name=venue,
                address=address,
                city=city,
                latitude=lat,
                longitude=lng,
                source_genres=genres,
                images=[page.image] if page.image else [],
                image_url=page.image,
                organizer=page.organizer or "המכללה האקדמית בית ברל",
                extra=dict(extra),
            )
        )
    return events


def current(events: list[ScrapedEvent], timezone: str) -> list[ScrapedEvent]:
    """The events that are not over (today's past hours too)."""
    retention = RetentionSettings()
    return [e for e in events if is_current(e.start_at, e.end_at, retention, timezone, time_known=e.time_known)]
