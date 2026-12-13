"""The Safari, Ramat Gan (safari.co.il, "הספארי ברמת גן"): the zoo's own activity board and guided tours.

An ASP.NET MVC site, server-rendered. Three reads, as the site's own pages make them:

1. The activity board ("לוח פעילויות", ``/Activities/item/52``): its calendar asks
   ``POST /Activities/GetMonthActiviteis/<yyyymm>`` (the typo is the site's) for the month's dates that have an
   activity (``.date-event`` values, ``MM/DD/YYYY``), and ``POST /Activities/Activites`` with ``date=YYYY-MM-DD``
   for that day's cards: title, date, a blurb ("הפעילויות יתקיימו בין השעות 15:00-10:00"), the picture and the
   link (a ``Product/item/<id>`` with a box office, or a ``GenericGrid/item/<id>`` information page). Months are
   read from this one on to ``months_ahead``; the Saturday programme runs months ahead (March 2027 on 13.12.2026).
2. Each linked page once: a product page's own box office lists every session (``.tour-date``: date, time, a
   note such as "לדוברי השפה הערבית") and its ticket types per session (``data-date-id`` = the session's
   ``data-id``, ``data-price``, the type's name), its text (``#first_container``) with the tour's length
   ("משך הסיור: 3 שעות"); an information page has its text (``#page_content``) and hours
   ("שעות הפעילות: 10:00-15:00").
3. Every ``Product/item`` the home page's menus link (tours, courses, the admission page): a product's sessions
   that the board does not show are events too. Courses and the admission / seat-reservation pages are
   skipped by title (``skip_title_words``).

One event per board card and day; a product card on a day with sessions is one event per session (its time and
prices). A card's time comes from its blurb's range, else the linked page's range, else the clock list under
the page's hours heading (the Saturday feeding talks, 10:00 to 14:45); none at all: the date only.

The Saturday programme ("שבתות חיות וחוויות", "מפגשים בספארי") is included in the entry ticket ("ללא תשלום נוסף
למבקרי הספארי"): no price of its own, never free. Every event is in the park: venue and pin from the config
(OSM). robots.txt answers 404 (no rules). ~12 month requests + one per board day + one per linked page.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from urllib.parse import urljoin

from pydantic import Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, to_decimal, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_MONTH_DATE = re.compile(r'date-event"\s+value="(\d{1,2})/(\d{1,2})/(\d{4})"')
_DAY = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")
_SESSION = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4}).*?בשעה\s*(\d{1,2}):(\d{2})\s*(?:-\s*(.+))?$", re.DOTALL)
_RANGE = re.compile(r"(\d{1,2}):(\d{2})\s*[-–]\s*(\d{1,2}):(\d{2})")
_CLOCK = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?![\d:])")
_ITEM = re.compile(r"(Product|GenericGrid)/item/(\d+)", re.IGNORECASE)
_LENGTH = re.compile(r"משך\s+(?:הסיור|הפעילות)?\s*:?\s*כ?\s*(שעה|שעתיים|\d+(?:\.\d+)?)\s*(?:שעות|שעה)?\s*(וחצי|ורבע)?")


class SafariSettings(SourceSettings):
    site_url: str = "https://www.safari.co.il"
    month_path: str = "/Activities/GetMonthActiviteis/{ym}"
    day_path: str = "/Activities/Activites"
    board_path: str = "/Activities/item/52"
    # The board's months read from this one on (the current month is the first).
    months_ahead: int = 12
    venue_name: str
    city: str
    address: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    organizer: str = "הספארי ברמת גן"
    # The site's own kind of item: a product page is a guided tour sold here, an information page a programme
    # in the park. A title word (first match) overrides both ("יום עיון": a conference).
    product_labels: list[str] = Field(default_factory=lambda: ["סיור"])
    page_labels: list[str] = Field(default_factory=lambda: ["משפחות"])
    title_labels: dict[str, list[str]] = Field(default_factory=dict)
    # The heading on an information page under which its clock list is the programme ("> 10:00 צב דורבני").
    hours_heading: str = "שעות הפעילות"


@dataclass
class Session:
    session_id: str
    start: datetime
    note: str | None
    tiers: list[TicketTier] = field(default_factory=list)


@dataclass
class Page:
    """A linked page: its kind (``product`` / ``page``), title, text, length, sessions and first picture."""

    kind: str
    item_id: str
    url: str
    title: str | None
    text: str | None
    length: timedelta | None
    sessions: list[Session]
    image: str | None
    hours: tuple[tuple[int, int], tuple[int, int]] | None


@dataclass
class Card:
    day: date
    title: str
    blurb: str | None
    link: str | None
    image: str | None


class SafariScraper(BaseScraper[SafariSettings]):
    name = "safari"
    settings_model = SafariSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        tz = zone(self.timezone)
        today = datetime.now(tz).date()  # Israel's day, never UTC's
        days: list[date] = []
        year, month = today.year, today.month
        for _ in range(s.months_ahead):
            ym = f"{year}{month:02d}"
            body = await self.optional(f"month {ym}", self._post(s.month_path.format(ym=ym), {}))
            days += [d for d in month_dates(body or "") if d >= today and d not in days]
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        days.sort()  # nearest first
        cards: list[Card] = []
        async for batch in self.stream_isolated(days, self._day, lambda d: f"day {d.isoformat()}"):
            cards += batch
        home = await self.optional("home page", self.get_text(s.site_url + "/")) or ""
        links = list(dict.fromkeys([*(c.link for c in cards if c.link), *menu_products(home, s.site_url)]))
        pages: dict[str, Page] = {}
        async for page in self.stream_isolated(links, self._page, lambda u: f"page {u}"):
            if page is not None:
                pages[page.url] = page
        events = build_events(cards, pages, s, self.timezone)
        retention = RetentionSettings()
        for event in sorted(events, key=lambda e: (e.start_at or datetime.max.replace(tzinfo=tz), e.source_event_id)):
            if is_current(event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known):
                yield event

    async def _post(self, path: str, data: dict[str, str]) -> str:
        # The site's IIS answers 411 to a POST with no length: an empty form still sends "Content-Length: 0".
        response = await self.request(
            "POST", self.settings.site_url + path, data=data or None, content=None if data else b""
        )
        response.raise_for_status()
        return response.text

    async def _day(self, day: date) -> list[Card]:
        return parse_day(await self._post(self.settings.day_path, {"date": day.isoformat()}), self.settings.site_url)

    async def _page(self, url: str) -> Page | None:
        return parse_page(await self.get_text(url), url, self.timezone, self.settings.hours_heading)


def month_dates(body: str) -> list[date]:
    """The month answer's dates with an activity (``value="12/19/2026"``: month first), each once, in order."""
    out: list[date] = []
    for month, day, year in _MONTH_DATE.findall(body):
        d = date(int(year), int(month), int(day))
        if d not in out:
            out.append(d)
    return sorted(out)


def parse_day(body: str, site_url: str) -> list[Card]:
    """One day's board answer -> its cards (title, the card's own date, blurb, link, picture)."""
    out: list[Card] = []
    for node in LexborHTMLParser(body).css("div.activity"):
        title_node, date_node = node.css_first("h4"), node.css_first(".sk-3")
        title = clean_str(title_node.text()) if title_node else None
        found = _DAY.search(date_node.text()) if date_node else None
        if not title or not found:
            continue
        day, month, year = (int(x) for x in found.groups())
        blurb_node = node.css_first("p.sk-4")
        link_node = node.css_first("a[href]")
        img = node.css_first("img[src]")
        out.append(
            Card(
                day=date(year, month, day),
                title=title,
                blurb=clean_str(blurb_node.text(separator=" ")) if blurb_node else None,
                link=_item_url(link_node.attributes.get("href"), site_url) if link_node else None,
                image=urljoin(site_url + "/", img.attributes.get("src") or "") if img else None,
            )
        )
    return out


def menu_products(home_html: str, site_url: str) -> list[str]:
    """Every ``Product/item/<id>`` the home page's menus link, each once, in page order."""
    out: list[str] = []
    for kind, item_id in _ITEM.findall(home_html):
        if kind.lower() == "product":
            url = f"{site_url}/Product/item/{item_id}"
            if url not in out:
                out.append(url)
    return out


def _item_url(href: str | None, site_url: str) -> str | None:
    found = _ITEM.search(href or "")
    if not found:
        return None
    kind = "Product" if found.group(1).lower() == "product" else "GenericGrid"
    return f"{site_url}/{kind}/item/{found.group(2)}"


def parse_page(page_html: str, url: str, timezone: str, hours_heading: str = "שעות הפעילות") -> Page | None:
    """A product or information page -> its title, text, length, sessions with their tiers, picture and hours."""
    found = _ITEM.search(url)
    if not found:
        return None
    kind = "product" if found.group(1).lower() == "product" else "page"
    tree = LexborHTMLParser(page_html)
    if kind == "product":
        title_node = tree.css_first("#zero_container h2") or tree.css_first("title")
        body = tree.css_first("#first_container")
    else:
        title_node = tree.css_first("#page_title h3") or tree.css_first("title")
        body = _join(tree.css_first("#page_content"), tree.css_first("#page_list"))
    text = html_to_text(body) if isinstance(body, str) else (html_to_text(body.html) if body else None)
    img = None
    if body is not None and not isinstance(body, str):
        img_node = body.css_first("img[src]")
        img = img_node.attributes.get("src") if img_node else None
    if img is None:
        gallery = tree.css_first("#image_gallery img[src], #mobile_image_gallery img[src]")
        img = gallery.attributes.get("src") if gallery else None
    return Page(
        kind=kind,
        item_id=found.group(2),
        url=url,
        title=clean_str(title_node.text()) if title_node else None,
        text=text,
        length=tour_length(text or ""),
        sessions=parse_sessions(tree, timezone) if kind == "product" else [],
        image=urljoin(url, img) if img else None,
        hours=page_hours(text or "", hours_heading),
    )


def _join(*nodes: LexborNode | None) -> str | None:
    parts = [n.html for n in nodes if n is not None and n.html]
    return "".join(parts) or None


def parse_sessions(tree: LexborHTMLParser, timezone: str) -> list[Session]:
    """The product's box office: each ``.tour-date`` session with the ticket types priced for its id."""
    tz = zone(timezone)
    prices: dict[str, list[TicketTier]] = {}
    for row in tree.css("#variant_table tr[data-date-id]"):
        date_id = row.attributes.get("data-date-id") or ""
        price = to_decimal(row.attributes.get("data-price"))
        name_node = row.css_first("td div")
        name = clean_str(name_node.text()) if name_node else None
        if not date_id or not name:
            continue
        # A 0 is no price (the site's own placeholder rows carry "0"), never "free".
        prices.setdefault(date_id, []).append(TicketTier(name=name, price=price if price else None, currency="ILS"))
    out = []
    for node in tree.css(".tour-date[data-id]"):
        found = _SESSION.search(clean_str(node.text(separator=" ")) or "")
        if not found:
            continue
        day, month, year, hour, minute, note = found.groups()
        session_id = node.attributes.get("data-id") or ""
        out.append(
            Session(
                session_id=session_id,
                start=datetime(int(year), int(month), int(day), int(hour), int(minute), tzinfo=tz),
                note=clean_str(note),
                tiers=prices.get(session_id, []),
            )
        )
    return out


def tour_length(text: str) -> timedelta | None:
    """ "משך הסיור: 3 שעות" / "כשעתיים ורבע" -> the length; None when the page does not say."""
    found = _LENGTH.search(text)
    if not found:
        return None
    amount, extra = found.groups()
    hours = {"שעה": 1.0, "שעתיים": 2.0}.get(amount) or float(amount)
    hours += {"וחצי": 0.5, "ורבע": 0.25}.get(extra or "", 0.0)
    return timedelta(hours=hours) if 0 < hours <= 12 else None


def page_hours(text: str, heading: str) -> tuple[tuple[int, int], tuple[int, int]] | None:
    """A page's hours: its "10:00-15:00" ranges (written either way round; a study day's programme has one per
    session), earliest to latest, else the clocks listed after ``heading`` up to the next blank paragraph
    ("> 10:00 ..." to "> 14:45 ..."), first to last."""
    clocks = [(int(h), int(m)) for found in _RANGE.findall(text) for h, m in (found[:2], found[2:]) if int(h) < 24]
    if clocks:
        return (min(clocks), max(clocks))
    at = text.find(heading)
    if at < 0:
        return None
    block = text[at + len(heading) :].split("\n\n")[0]
    clocks = [(int(h), int(m)) for h, m in _CLOCK.findall(block) if int(h) < 24 and int(m) < 60]
    return (min(clocks), max(clocks)) if clocks else None


def _labels(title: str, kind: str, s: SafariSettings) -> list[str]:
    for word, labels in s.title_labels.items():
        if word in title:
            return list(labels)
    return list(s.product_labels if kind == "product" else s.page_labels)


def build_events(cards: list[Card], pages: dict[str, Page], s: SafariSettings, timezone: str) -> list[ScrapedEvent]:
    """Board cards and the products' own sessions -> one event per card and day, or per product session."""
    tz = zone(timezone)
    out: dict[str, ScrapedEvent] = {}
    for card in cards:
        page = pages.get(card.link or "")
        sessions = [x for x in page.sessions if x.start.date() == card.day] if page else []
        if page is not None and sessions:
            for session in sessions:
                event = _session_event(page, session, s, card.title, card.image)
                out.setdefault(event.source_event_id, event)
            continue
        hours = _RANGE.search(card.blurb or "")
        span = page_hours(card.blurb or "", s.hours_heading) if hours else (page.hours if page else None)
        start = datetime(card.day.year, card.day.month, card.day.day, tzinfo=tz)
        end = None
        if span:
            start = start.replace(hour=span[0][0], minute=span[0][1])
            if span[1] > span[0]:
                end = start.replace(hour=span[1][0], minute=span[1][1])
        kind, item = (page.kind, page.item_id) if page else ("card", re.sub(r"\W+", "-", card.title))
        event_id = f"{kind}-{item}-{card.day.strftime('%Y%m%d')}"
        url = card.link or s.site_url + s.board_path
        out.setdefault(
            event_id,
            _event(
                event_id=event_id,
                url=url,
                title=card.title,
                text=(page.text if page else None) or card.blurb,
                start=start,
                end=end,
                time_known=span is not None,
                labels=_labels(card.title, page.kind if page else "page", s),
                image=card.image or (page.image if page else None),
                tiers=[],
                s=s,
            ),
        )
    for page in pages.values():
        for session in page.sessions:
            event = _session_event(page, session, s, page.title or "", None)
            out.setdefault(event.source_event_id, event)
    return [e for e in out.values() if not _skipped(e.title, s)]


def _skipped(title: str, s: SafariSettings) -> bool:
    return any(word in title for word in s.skip_title_words)


def _session_event(page: Page, session: Session, s: SafariSettings, title: str, image: str | None) -> ScrapedEvent:
    name = title or page.title or ""
    # The session's note ("לדוברי השפה הערבית": a session guided in Arabic) heads the text, not the title: a
    # title word would read as a music genre.
    text = "\n\n".join(x for x in (session.note, page.text) if x) or None
    return _event(
        event_id=f"product-{page.item_id}-{session.session_id}",
        url=page.url,
        title=name,
        text=text,
        start=session.start,
        end=session.start + page.length if page.length else None,
        time_known=True,
        labels=_labels(name, page.kind, s),
        image=image or page.image,
        tiers=session.tiers,
        s=s,
    )


def _event(
    *,
    event_id: str,
    url: str,
    title: str,
    text: str | None,
    start: datetime,
    end: datetime | None,
    time_known: bool,
    labels: list[str],
    image: str | None,
    tiers: list[TicketTier],
    s: SafariSettings,
) -> ScrapedEvent:
    prices = [t.price for t in tiers if t.price is not None]
    return ScrapedEvent(
        source=SafariScraper.name,
        source_event_id=event_id,
        url=url,
        title=title,
        description=text,
        start_at=start,
        end_at=end,
        time_known=time_known,
        venue_name=s.venue_name,
        address=s.address,
        city=s.city,
        latitude=s.latitude,
        longitude=s.longitude,
        source_genres=labels,
        organizer=s.organizer,
        images=[image] if image else [],
        tickets=tiers,
        min_price=min(prices) if prices else None,
        max_price=max(prices) if prices else None,
        extra={"purchase_url": url} if "/Product/" in url else {},
    )
