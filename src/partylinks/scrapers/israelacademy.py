"""The Israel Academy of Sciences and Humanities (academy.ac.il, "האקדמיה הלאומית הישראלית למדעים"), Jerusalem: its
public events at the Academy's house on Albert Einstein Square (Jabotinsky 43): the annual named lectures
(Einstein, Buber, Darwin), the "בשערי האקדמיה" discussion series, study evenings, prize ceremonies with their
lecture and international conventions. Free, with registration.

An ASP.NET site. The events board (/Index/?nodeId=741, "אירועים") lists the coming events first, in their own
repeater (``ctl00_content_futureEvents_*``), then the past ones (paged, not read). Each coming event's page
(/Index/Entry.aspx?nodeId=741&entryId=N) is read once: its "add to calendar" widget gives the start and end
(``atc_date_start`` / ``atc_date_end``, "MM/DD/YYYY HH:MM" in Asia/Jerusalem), the title and the place; the page
gives the whole text and the registration link; the board's row gives the picture.

Left out: events with no place but the live stream (none seen). The site states no price: no price (the
registration forms are free sign-ups, but the site does not say so on the page).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import datetime, tzinfo
from urllib.parse import parse_qs, urljoin, urlsplit

from pydantic import Field
from selectolax.lexbor import LexborHTMLParser

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent
from partylinks.parsing import ParseError, clean_str, html_to_text, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_STREAM_ONLY = re.compile(r"^\s*(?:ב?שידור חי|זום|zoom|online)", re.IGNORECASE)


class IsraelAcademySettings(SourceSettings):
    site_url: str = "https://www.academy.ac.il"
    listing_path: str = "/Index/?nodeId=741"
    # The Academy's house: a place naming one of these words is there.
    house_words: list[str] = Field(default_factory=lambda: ["בית האקדמיה", "ז׳בוטינסקי 43", "ז'בוטינסקי 43"])
    venue_name: str = "האקדמיה הלאומית הישראלית למדעים"
    address: str = "ז'בוטינסקי 43, ירושלים"
    city: str = "ירושלים"
    latitude: float | None = None
    longitude: float | None = None
    # Title word -> the site's kind of event (the site has no categories); every event is at least a lecture.
    kinds: dict[str, str] = Field(default_factory=dict)
    default_kind: str = "הרצאה"


class IsraelAcademyScraper(BaseScraper[IsraelAcademySettings]):
    name = "israelacademy"
    settings_model = IsraelAcademySettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        tz = zone(self.timezone)
        listing = parse_listing(await self.get_text(s.site_url + s.listing_path), s)
        self.log.debug("listed %d coming events", len(listing))
        for entry_id, url, image in listing:
            page = await self.optional(f"{url} page", self.get_text(url))
            if not page:
                continue
            try:
                event = parse_entry(entry_id, url, image, page, s, tz)
            except (ParseError, ValueError) as exc:
                self.record_failure(f"event {entry_id}", exc)
                continue
            if event is not None and is_current(event.start_at, event.end_at, RetentionSettings(), self.timezone):
                yield event


def parse_listing(page_html: str, s: IsraelAcademySettings) -> list[tuple[str, str, str | None]]:
    """The board's coming events as (entry id, page URL, picture URL), in the board's order (nearest first)."""
    out = []
    base = s.site_url + "/Index/"
    for cell in LexborHTMLParser(page_html).css('div[id^="ctl00_content_futureEvents_"]'):
        box = cell.parent.parent if cell.parent is not None and cell.parent.parent is not None else None
        link = (box.css_first("h3 a") if box is not None else None) or cell.css_first("a")
        href = clean_str(link.attributes.get("href")) if link else None
        if not href:
            continue
        url = urljoin(base, href)
        entry = (parse_qs(urlsplit(url).query).get("entryId") or [""])[0]
        img = cell.css_first("img")
        src = clean_str(img.attributes.get("src")) if img else None
        if entry:
            out.append((entry, url, urljoin(base, src) if src else None))
    return out


def _atc(tree: LexborHTMLParser, name: str) -> str | None:
    node = tree.css_first(f"var.atc_{name}")
    return clean_str(node.text()) if node else None


def _clock(value: str | None, tz: tzinfo) -> datetime | None:
    return datetime.strptime(value, "%m/%d/%Y %H:%M").replace(tzinfo=tz) if value else None


def parse_entry(
    entry_id: str, url: str, image: str | None, page_html: str, s: IsraelAcademySettings, tz: tzinfo
) -> ScrapedEvent | None:
    tree = LexborHTMLParser(page_html)
    title = _atc(tree, "title")
    if not title:
        heading = tree.css_first("#productPage h2")
        title = clean_str(heading.text()) if heading else None
    start = _clock(_atc(tree, "date_start"), tz)
    if not title or start is None:
        raise ParseError("entry without title or start")
    end = _clock(_atc(tree, "date_end"), tz)
    place = _atc(tree, "location")
    if place and _STREAM_ONLY.search(place):
        return None  # only the live stream: no place
    at_house = not place or any(word in place for word in s.house_words)
    signup = tree.css_first("#productPage .product-btns a.btn-danger")
    signup_url = clean_str(signup.attributes.get("href")) if signup else None
    text = _page_text(tree)
    kind = next((k for word, k in s.kinds.items() if word in title), s.default_kind)
    return ScrapedEvent(
        source="israelacademy",
        source_event_id=entry_id,
        url=url,
        title=title,
        description=text,
        start_at=start,
        end_at=end if end is not None and end > start else None,
        time_known=True,
        venue_name=s.venue_name if at_house or not place else place,
        address=s.address if at_house else place,
        city=s.city,
        latitude=s.latitude if at_house else None,
        longitude=s.longitude if at_house else None,
        source_genres=[kind.lower()],
        images=[image] if image else [],
        extra={"purchase_url": signup_url} if signup_url and signup_url.startswith("http") else {},
    )


def _page_text(tree: LexborHTMLParser) -> str | None:
    """The event page's own text: the subtitle, the date and place lines and the programme after the buttons."""
    node = tree.css_first("#productPage")
    if node is None:
        return None
    for junk in node.css("h2, .product-btns, .hidden-print, script, style, .addtocalendar"):
        junk.decompose()
    text = html_to_text(node.html)
    lines = [line for line in (text or "").splitlines() if line.strip() not in {"הקודם", "הבא", "ללוח האירועים המלא"}]
    return clean_str("\n".join(lines))
