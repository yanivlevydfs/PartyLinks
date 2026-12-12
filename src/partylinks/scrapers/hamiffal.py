"""HaMiffal (hamiffal.com, "המפעל"), Jerusalem - an art house in an old building on HaMaaraviyim St: workshops,
open meetups, gallery talks, fairs, concerts and parties.

WordPress with its own ``event`` type (not in wp-json). The events page's calendar ("התרחשויות") is filled by
admin-ajax (``action=hm_load_month_events``, ``loadmonth=2027-1``, the page's ``load_events_nonce``): one month a
call, each day's occurrences as links to the event page with the day ("1.12"), the hour ("18:00"), the title and
subtitle. A weekly workshop has one page and one calendar entry per date, so the calendar is the list of
occurrences: the current month and the next ones, until ``empty_months`` months in a row list nothing (bounded by
``max_months``). Each event page (one request per page, not per date) gives the artwork, the text, the price
lines ("מחיר: 210₪", "כרטיסים" + "30 ₪ עד ה-17.12" / "50 ₪ מה-17.12 או בדלת", "הכניסה חופשית"), the hours
("שעות" + "10:00–16:00": the end, used only when it starts at the date's own hour and names no other weekday)
and an Eventer link when tickets are sold there (else registration is the page's own form, so the page is the
ticket link). No categories: genres come from the title and text, culture by default. robots.txt allows all.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from pydantic import Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.text_prices import says_free, text_prices

_NONCE = re.compile(r'"load_events_nonce"\s*:\s*"(\w+)"')
_EVENT_ID = re.compile(r"/event/(\d+)/?")
_DAY = re.compile(r"^(\d{1,2})\.(\d{1,2})$")
_CLOCK = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_RANGE = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)\s*[–—-]\s*([01]?\d|2[0-3]):([0-5]\d)")
_WEEKDAYS = ("שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון")  # Monday first (date.weekday())
_PRICE_HEADS = ("מחיר", "כרטיסים", "כרטיס")
# One price line holding two offers ("40 ש״ח למפגש או 200 ש״ח לשישה מפגשים").
_OR = re.compile(r"\s+או\s+")
# An offer for several meetings (a series package, a subscription, a punch card): not one date's price.
_PACKAGE = re.compile(
    r"ל-?\s*(?:\d+|שניים|שני|שלושה|שלוש|ארבעה|ארבע|חמישה|חמש|שישה|שש|שבעה|שבע|שמונה|תשעה|עשרה)\s+(?:מפגשים|הרצאות|סדנאות)"
    r"|מנוי|כרטיסיי?ה|לכל הסדרה|לסדרה"
)


class HamiffalSettings(SourceSettings):
    site_url: str = "https://hamiffal.com"
    events_path: str = "/events/"
    ajax_path: str = "/wp-admin/admin-ajax.php"
    ajax_action: str = "hm_load_month_events"
    # Months read after the current one stop after this many empty ones in a row, and at max_months in all.
    empty_months: int = 2
    max_months: int = 12
    # A calendar entry whose subtitle is one of these is a multi-meeting course, not an event ("קורס").
    course_subtitles: list[str] = Field(default_factory=lambda: ["קורס"])
    venue_name: str
    address: str
    city: str
    latitude: float | None = None
    longitude: float | None = None


@dataclass(frozen=True)
class Occurrence:
    post_id: str
    url: str
    day: date
    clock: time | None
    title: str
    subtitle: str | None


class HamiffalScraper(BaseScraper[HamiffalSettings]):
    name = "hamiffal"
    settings_model = HamiffalSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        page = await self.get_text(s.site_url + s.events_path)
        nonce = _NONCE.search(page)
        today = datetime.now(zone(self.timezone)).date()
        occurrences = calendar_occurrences(page, today.year, today.month)
        year, month, empty = today.year, today.month, 0
        for _ in range(s.max_months):
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
            if nonce is None:
                break
            html = await self.request(
                "POST",
                s.site_url + s.ajax_path,
                data={"action": s.ajax_action, "loadmonth": f"{year}-{month}", "load_events_nonce": nonce.group(1)},
            )
            found = calendar_occurrences(html.text, year, month)
            occurrences += found
            empty = 0 if found else empty + 1
            if empty >= s.empty_months:
                break
        courses = {c.casefold() for c in s.course_subtitles}
        coming = sorted(
            (
                o
                for o in dict.fromkeys(occurrences)
                if o.day >= today and (o.subtitle or "").strip().casefold() not in courses
            ),
            key=lambda o: (o.day, o.clock or time.min),
        )
        by_page: dict[str, list[Occurrence]] = {}
        for o in coming:
            by_page.setdefault(o.url, []).append(o)
        self.log.debug("%d coming dates on %d pages", len(coming), len(by_page))
        retention = RetentionSettings()

        async def read(url: str) -> list[ScrapedEvent]:
            return parse_page(await self.get_text(url), by_page[url], s, self.timezone)

        async for events in self.stream_isolated(list(by_page), read, label=lambda u: u):
            for event in events:
                if is_current(event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known):
                    yield event


def calendar_occurrences(html: str, year: int, month: int) -> list[Occurrence]:
    """The calendar's dated entries of one month (the page's own or an admin-ajax answer)."""
    tree = LexborHTMLParser(html)
    out: list[Occurrence] = []
    for a in tree.css("#wp-calendar .day-content a[href]"):
        href = (a.attributes.get("href") or "").strip()
        post = _EVENT_ID.search(href)
        day = _DAY.match(_text(a.css_first(".date")))
        title = clean_str(_text(a.css_first(".title")))
        if not post or not day or not title or int(day.group(2)) != month:
            continue  # a day of the next / previous month shown in the grid belongs to that month's call
        clock = _CLOCK.match(_text(a.css_first(".time")))
        hour = time(int(clock.group(1)), int(clock.group(2))) if clock else None
        out.append(
            Occurrence(
                post_id=post.group(1),
                url=href,
                day=date(year, month, int(day.group(1))),
                # "00:00" is the calendar's no-hour value (the New Year party, 31.12): the hour is unknown.
                clock=hour if hour != time(0, 0) else None,
                title=title,
                subtitle=clean_str(_text(a.css_first(".subtitle"))),
            )
        )
    return out


def _side_blocks(tree: LexborHTMLParser) -> list[list[str]]:
    """The side column's paragraphs, each as its lines ("<strong>שעות</strong><br>10:00–16:00" -> 2 lines)."""
    side = tree.css_first(".page-side")
    blocks: list[list[str]] = []
    if side is None:
        return blocks
    for p in side.css("p"):
        for br in p.css("br"):
            br.replace_with("\n")
        lines = [line for raw in p.text().split("\n") if (line := clean_str(raw))]
        if lines:
            blocks.append(lines)
    return blocks


def _end(hours: list[str], o: Occurrence) -> time | None:
    """The hours line's end, when it starts at the date's own hour and names no other weekday."""
    if o.clock is None:
        return None
    for line in hours:
        m = _RANGE.search(line)
        if not m:
            continue
        first, second = time(int(m.group(1)), int(m.group(2))), time(int(m.group(3)), int(m.group(4)))
        if second == o.clock and first > second:
            first, second = second, first  # "20:00–18:00": an RTL line typed end first
        if first != o.clock:
            continue
        named = [w for w in _WEEKDAYS if re.search(rf"(?<![א-ת]){w}(?![א-ת])", line)]
        if named and _WEEKDAYS[o.day.weekday()] not in named:
            continue  # "ימי שלישי, 10:00–14:00" on a Friday's date: not this date's hours
        return second
    return None


def _offers(line: str) -> list[str]:
    """A price line's offers: split on "או" only when every side has its own price ("50 ₪ מה-17.12 או בדלת" stays)."""
    parts = [part.strip() for part in _OR.split(line) if part.strip()]
    if len(parts) > 1 and all(text_prices(f"מחיר: {part}") for part in parts):
        return parts
    return [line]


def parse_page(html: str, dates: list[Occurrence], s: HamiffalSettings, timezone: str) -> list[ScrapedEvent]:
    """One event page -> an event per calendar date of it."""
    tree = LexborHTMLParser(html)
    tz = zone(timezone)
    heading = clean_str(_text(tree.css_first("#main h1")))
    subtitle = clean_str(_text(tree.css_first(".page-header .subtitle")))
    blocks = _side_blocks(tree)
    hours: list[str] = []
    price_lines: list[str] = []
    section = None  # the last heading ("<p><strong>שעות</strong></p>"): the lines after it are its own
    for lines in blocks:
        head = lines[0].rstrip(":").strip()
        if head in ("שעות", *_PRICE_HEADS):
            section, rest = head, lines[1:]
        elif any(lines[0].startswith(f"{h}:") for h in _PRICE_HEADS):
            section, rest = "מחיר", [lines[0].split(":", 1)[1].strip()]
        else:
            rest = lines
        if section == "שעות":
            hours += rest
        elif section in _PRICE_HEADS:
            price_lines += rest
    side_text = "\n".join(" ".join(lines) for lines in blocks)
    # "40 ש״ח למפגש או 200 ש״ח לשישה מפגשים": each date is one meeting, so a series package is not its price.
    parts = [part for line in price_lines for part in _offers(line)]
    tiers = [
        TicketTier(name=part, price=price)
        for part in parts
        if not _PACKAGE.search(part)
        for price in text_prices(f"מחיר: {part}")
    ]
    if says_free(side_text):
        tiers.insert(0, TicketTier(name="הכניסה חופשית", price=Decimal(0), is_free=True))  # the site says so
    prices = [t.price for t in tiers if t.price is not None]
    seller = next(
        (
            href
            for a in tree.css(".page-side a[href], .page-main a[href]")
            if "eventer.co.il" in (href := (a.attributes.get("href") or "").strip())
        ),
        None,
    )
    main = tree.css_first(".page-main")
    text = None
    if main is not None:
        for node in main.css("form, h2, script, style, .project-parent-li"):
            if node.tag != "h2" or "הרשמה" in node.text():
                node.decompose()
        text = html_to_text(main.html) if main.html else None
    image = tree.css_first(".page-thumbnail img[src]")
    images = [src] if image and (src := (image.attributes.get("src") or "").strip()).startswith("http") else []
    events = []
    for o in dates:
        start = datetime.combine(o.day, o.clock or time.min, tzinfo=tz)
        end_clock = _end(hours, o)
        end = datetime.combine(o.day, end_clock, tzinfo=tz) if end_clock else None
        if end is not None and end <= start:
            end += timedelta(days=1)  # "22:00–02:00": past midnight
        events.append(
            ScrapedEvent(
                source=HamiffalScraper.name,
                source_event_id=f"{o.post_id}-{start:%Y%m%d%H%M}",
                url=o.url,
                title=heading or o.title,
                description="\n\n".join(t for t in (subtitle or o.subtitle, text) if t) or None,
                start_at=start,
                end_at=end,
                time_known=o.clock is not None,
                venue_name=s.venue_name,
                address=s.address,
                city=s.city,
                latitude=s.latitude,
                longitude=s.longitude,
                source_genres=[],
                images=images,
                tickets=tiers,
                min_price=min(prices, default=None),
                max_price=max(prices, default=None),
                extra={"purchase_url": seller or o.url},
            )
        )
    return events


def _text(node: LexborNode | None) -> str:
    return node.text().strip() if node is not None else ""
