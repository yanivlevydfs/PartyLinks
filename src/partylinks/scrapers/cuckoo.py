"""The Cuckoo Theater (thecuckootheater.com, "תיאטרון הקוקיה"): an independent fringe theater that tours its
plays; its festival pages ("חשיפה לצפון 2026": fringe plays in the north's towns, 14-27.12.2026) list the
dated shows.

A WordPress (Elementor) site. Every page of the page sitemap (``/page-sitemap.xml``: 7 pages) is read; a
show on a page is a block with the play's name (a heading), the date line ("14.12 | 20:00 (60 דק׳)" and the
place on the next line: "יד לבנים, עמק הירדן"), its text and the ticket button ("לרכישת כרטיסים": Beit
Gavriel, Eventbuzz, a community center). The date has no year: the nearest one (``find_dates``). The length
in minutes gives the end. The picture is the block's background, set in the page's Elementor stylesheet
(``/wp-content/uploads/elementor/css/post-<page id>.css``), else the page's ``og:image``. A page without such
blocks (about, contact, the repertoire) gives none. The place line names the hall and its town; the
``places`` config maps a hall to its address and town when the line does not say it.

Not read: the plays' pages (``shows-sitemap.xml``, 34 plays: a play offered for booking, no dates and no
tickets), the play categories (``cat-show-sitemap.xml``: kids-family, adults-youth, archives: the same plays),
courses and workshops (``courses-sitemap.xml``: classes), the team pages.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import date, datetime, time, timedelta
from urllib.parse import unquote

from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent
from partylinks.parsing import clean_str, html_to_text, og_image, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.bgalil import find_dates

_CLOCK = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?![\d:])")
_MINUTES = re.compile(r"\((\d{2,3})\s*דק")
_BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)
_PAGE_ID = re.compile(r"\bpage-id-(\d+)\b")
_BACKGROUND = re.compile(r"\.elementor-element-([0-9a-f]{6,8})[^{]*\{[^}]*?background-image:\s*url\(\"?([^\")]+)\"?\)")


class CuckooPlace(BaseModel):
    venue: str | None = None  # the hall's name to show (the line's own words when unset)
    address: str | None = None
    city: str | None = None


class CuckooSettings(SourceSettings):
    site_url: str = "https://www.thecuckootheater.com"
    sitemap_path: str = "/page-sitemap.xml"
    css_path: str = "/wp-content/uploads/elementor/css/post-{id}.css"
    ticket_text: str = "לרכישת כרטיסים"  # the ticket button's label
    genres: list[str] = Field(default_factory=lambda: ["תיאטרון"])  # the site's own kind: a theater
    organizer: str = "תיאטרון הקוקיה"
    # A phrase of the place line (lower case) -> the hall; the first that matches wins.
    places: dict[str, CuckooPlace] = Field(default_factory=dict)


class CuckooScraper(BaseScraper[CuckooSettings]):
    name = "cuckoo"
    settings_model = CuckooSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        sitemap = await self.get_text(s.site_url + s.sitemap_path)
        pages = list(dict.fromkeys(unquote(u) for u in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", sitemap)))
        today = datetime.now(zone(self.timezone)).date()
        retention = RetentionSettings()
        seen: set[str] = set()

        async def one(url: str) -> list[ScrapedEvent]:
            page = await self.get_text(url)
            if s.ticket_text not in page:
                return []
            pictures: dict[str, str] = {}
            if m := _PAGE_ID.search(page):
                css = await self.optional(f"styles {url}", self.get_text(s.site_url + s.css_path.format(id=m.group(1))))
                pictures = backgrounds(css or "")
            return parse_page(page, url, pictures, s, self.timezone, today)

        events: list[ScrapedEvent] = []
        async for found in self.stream_isolated(pages, one, lambda u: f"page {u}"):
            for event in found:
                if event.source_event_id not in seen and is_current(
                    event.start_at, event.end_at, retention, self.timezone
                ):
                    seen.add(event.source_event_id)
                    events.append(event)
        for event in sorted(events, key=lambda e: e.start_at.isoformat() if e.start_at else ""):  # nearest first
            yield event


def backgrounds(css: str) -> dict[str, str]:
    """Each Elementor element's background picture in a page's stylesheet: element id -> URL."""
    return {m.group(1): m.group(2).strip() for m in _BACKGROUND.finditer(css)}


def _text(node: LexborNode | None) -> str | None:
    return clean_str(" ".join(node.text(separator=" ").split())) if node else None


def _element_id(node: LexborNode) -> str | None:
    return node.attributes.get("data-id")


def _picture(block: LexborNode, pictures: dict[str, str]) -> str | None:
    """The play's picture: the background of an element in its block's container (the block's sibling)."""
    parent = block.parent
    for node in [block, *(parent.iter() if parent is not None else [])]:
        key = _element_id(node)
        if key and key in pictures:
            return pictures[key]
    return None


def _place(line: str, s: CuckooSettings) -> CuckooPlace:
    low = line.lower()
    known = next((p for phrase, p in s.places.items() if phrase in low), None)
    if known:
        return CuckooPlace(venue=known.venue or line, address=known.address or line, city=known.city)
    return CuckooPlace(venue=line, address=line)


def parse_page(
    html: str, url: str, pictures: dict[str, str], s: CuckooSettings, timezone: str, today: date
) -> list[ScrapedEvent]:
    """The dated shows of one page: a block with a play's name, its date line and the place."""
    tree = LexborHTMLParser(html)
    page_image = og_image(html)
    tz = zone(timezone)
    events: list[ScrapedEvent] = []
    # Each play's name is a heading of its own level (h2 to h6 on north-2026): any heading whose block has a date line.
    for heading in tree.css(".elementor-widget-heading .elementor-heading-title"):
        block = heading.parent.parent if heading.parent is not None else None
        if block is None:
            continue
        title = _text(heading)
        texts = [
            n
            for n in block.css(".elementor-widget-text-editor")
            if n.parent is not None and n.parent.mem_id == block.mem_id
        ]
        if not title or not texts:
            continue
        when = texts[0]
        # Lines are split at <br> only: the bold date ("<strong>14.12</strong> | 20:00") is one line with its hour.
        lines = [clean_str(" ".join((html_to_text(part) or "").split())) for part in _BREAK.split(when.html or "")]
        lines = [line for line in lines if line]
        first = lines[0] if lines else ""
        days = find_dates(first, today)
        clock = _CLOCK.search(first)
        if not days or not clock or int(clock.group(1)) > 23:
            continue
        place = _place(", ".join(lines[1:]) if len(lines) > 1 else "", s)
        if not place.venue:
            continue
        start_clock = time(int(clock.group(1)), int(clock.group(2)))
        minutes = _MINUTES.search(first)
        buy = next(
            (
                clean_str(a.attributes.get("href"))
                for a in block.css("a.elementor-button")
                if s.ticket_text in (a.text() or "")
            ),
            None,
        )
        description = "\n\n".join(t for t in (_text(n) for n in texts[1:]) if t) or None
        images = [i for i in (_picture(block, pictures), page_image) if i]
        slug = unquote(url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]) or "home"
        for day in days:
            start = datetime.combine(day, start_clock, tz)
            events.append(
                ScrapedEvent(
                    source="cuckoo",
                    source_event_id=f"{slug}:{title}:{day.isoformat()}"[:120],
                    url=f"{url.split('#')[0]}#{day.isoformat()}-{start_clock:%H%M}",
                    title=title,
                    description=description,
                    start_at=start,
                    end_at=start + timedelta(minutes=int(minutes.group(1))) if minutes else None,
                    time_known=True,
                    venue_name=place.venue,
                    address=place.address,
                    city=place.city,
                    source_genres=[g.lower() for g in s.genres],
                    organizer=s.organizer,
                    images=list(dict.fromkeys(images)),
                    extra={"purchase_url": buy} if buy and buy.startswith("http") else {},
                )
            )
    return events
