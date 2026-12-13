"""Eli's Pub (elispub.com, "אליס פאב"), Haifa - a pub in the downtown (Yafo 33) with its own nightly line-up: live
bands (rock, covers, Israeli, acoustic, jazz / blues), jam sessions, Friday DJ nights, stand-up and open mic nights
(Hebrew and English), karaoke, New Year's parties.

A WordPress site whose events are plain posts shown by the pub's own calendar plugin ("Elis Events Calendar"):
1) ``/events/`` renders the current month, every night as a hidden popup (``div.eec-popup-inner``,
``id="eec-event-<post id>"``): the poster, the tags (the site's categories), the title, "📅 16.12.2026 🕘 21:00", the
price line ("🎟 חינם" / "🎟 25 ש"ח"), a cut excerpt and the post's link. Its ``data-months`` names the months that hold
events; each later one is read with ``?month=YYYY-MM`` (the page answers it as the plugin's own buttons do).
2) ``/wp-json/wp/v2/posts?include=...`` (one call) gives each post's whole text (the popup's is cut with "[…]").
The posts carry no date of their own (a post can be reused for a later night): the calendar's date is the night's,
so an event's id is the post's id and that date.

Every night is at the pub: venue, address and point come from the config. Free when the site's price line says
"חינם" (the pub's own label for free entry); a price in shekels is that price; any other line is no price. The
pub's closed day ("Sunday", a card with no hour, no price and no text) is no event. "18+" is the entry age, not a
genre. robots.txt allows all but the WooCommerce cart paths (the shop is the bar's menu, no events).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any
from urllib.parse import quote

from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_DATE = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})")
_CLOCK = re.compile(r"(\d{1,2}):(\d{2})")
_SHEKELS = re.compile(r"(\d+(?:\.\d{1,2})?)\s*(?:₪|ש\"ח|ש״ח|שח|nis)", re.IGNORECASE)
_BG_URL = re.compile(r"url\(['\"]?([^'\")]+)['\"]?\)")
_HELLIP = re.compile(r"\s*\[…\]\s*$")
_AGE_TAG = re.compile(r"^(\d{2})\+$")


class ElisPubSettings(SourceSettings):
    site_url: str = "https://elispub.com"
    calendar_path: str = "/events/"
    month_query: str = "?month={month}"
    posts_path: str = "/wp-json/wp/v2/posts?include={ids}&per_page=100&_fields=id,link,content"
    # The price line's word for free entry.
    free_words: list[str] = Field(default_factory=lambda: ["חינם", "כניסה חופשית", "free"])
    # The site's tags that name no genre of ours alone: the words that do (each tag is kept too).
    labels: dict[str, list[str]] = Field(default_factory=dict)
    venue_name: str
    address: str
    city: str
    latitude: float | None = None
    longitude: float | None = None


class Night(BaseModel):
    """One night of the calendar, as its popup shows it."""

    post_id: str
    title: str
    day: date
    clock: time | None = None
    price_line: str | None = None
    tags: list[str] = Field(default_factory=list)
    image: str | None = None
    excerpt: str | None = None
    link: str | None = None


class ElisPubScraper(BaseScraper[ElisPubSettings]):
    name = "elispub"
    settings_model = ElisPubSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        page = await self.get_text(s.site_url + s.calendar_path)
        nights = parse_calendar(page)
        active, months = calendar_months(page)
        for month in months:
            if active and month > active:  # the later months that hold events
                url = s.site_url + s.calendar_path + s.month_query.format(month=month)
                later = await self.optional(f"month {month}", self.get_text(url))
                nights += parse_calendar(later or "")
        today = datetime.now(zone(self.timezone)).date()  # Israel's day, never UTC's
        nights = sorted(
            {(n.post_id, n.day): n for n in nights if n.day >= today}.values(),
            key=lambda n: (n.day, n.clock or time(0)),
        )
        texts: dict[str, str] = {}
        ids = sorted({n.post_id for n in nights})
        if ids:
            posts = await self.optional(
                "post texts", self.get_json(s.site_url + s.posts_path.format(ids=",".join(ids)))
            )
            texts = post_texts(posts)
        retention = RetentionSettings()
        for night in nights:
            try:
                event = night_event(night, texts.get(night.post_id), s, self.timezone)
            except Exception as exc:  # noqa: BLE001 - one bad night must not cost the others
                self.record_failure(f"night {night.post_id} {night.day}", exc)
                continue
            if event and is_current(
                event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known
            ):
                yield event


def calendar_months(page_html: str) -> tuple[str | None, list[str]]:
    """The month the page shows and the months the calendar says hold events ("2026-06,...,2026-12")."""
    node = LexborHTMLParser(page_html).css_first(".eec-wrap")
    if node is None:
        return None, []
    months = [m.strip() for m in (node.attributes.get("data-months") or "").split(",") if m.strip()]
    return clean_str(node.attributes.get("data-active")), months


def _text(node: LexborNode | None) -> str | None:
    return clean_str(node.text(separator=" ", strip=True)) if node is not None else None


def parse_calendar(page_html: str) -> list[Night]:
    """Every night's popup on a calendar page."""
    nights = []
    for popup in LexborHTMLParser(page_html).css("div.eec-popup-inner"):
        post_id = (popup.attributes.get("id") or "").removeprefix("eec-event-")
        title = _text(popup.css_first(".eec-popup-title"))
        metas = [t for t in (_text(n) for n in popup.css(".eec-popup-meta-item")) if t]
        when = next((m for m in metas if _DATE.search(m)), None)
        found = _DATE.search(when or "")
        if not post_id.isdigit() or not title or found is None:
            continue
        day = date(int(found.group(3)), int(found.group(2)), int(found.group(1)))
        clock = _CLOCK.search(when[found.end() :]) if when else None
        thumb = popup.css_first(".eec-popup-thumb")
        image = _BG_URL.search((thumb.attributes.get("style") or "") if thumb is not None else "")
        link = popup.css_first("a.eec-popup-full-link")
        excerpt = _text(popup.css_first(".eec-popup-text"))
        nights.append(
            Night(
                post_id=post_id,
                title=title,
                day=day,
                clock=time(int(clock.group(1)), int(clock.group(2))) if clock else None,
                price_line=next((m.removeprefix("🎟").strip() for m in metas if m.startswith("🎟")), None),
                tags=[t for t in (_text(n) for n in popup.css(".eec-list-tag")) if t],
                image=image.group(1) if image else None,
                excerpt=_HELLIP.sub("", excerpt) if excerpt else None,
                link=clean_str(link.attributes.get("href")) if link is not None else None,
            )
        )
    return nights


def post_texts(posts: Any) -> dict[str, str]:
    """Post id -> its whole text, from the posts API's answer."""
    out: dict[str, str] = {}
    for post in posts if isinstance(posts, list) else []:
        if not isinstance(post, dict):
            continue
        content = post.get("content")
        text = html_to_text(content.get("rendered")) if isinstance(content, dict) else None
        if text:
            out[str(post.get("id"))] = text
    return out


def _tiers(price_line: str | None, s: ElisPubSettings) -> list[TicketTier]:
    line = (price_line or "").strip()
    if not line:
        return []
    if any(word.lower() == line.lower() for word in s.free_words):
        return [TicketTier(name=line, price=Decimal(0), currency="ILS", is_free=True)]
    amount = _SHEKELS.search(line)
    if amount and Decimal(amount.group(1)) > 0:
        return [TicketTier(name="כניסה", price=Decimal(amount.group(1)), currency="ILS")]
    return []  # a bare 0 or any other line: no price


def night_event(night: Night, text: str | None, s: ElisPubSettings, timezone: str) -> ScrapedEvent | None:
    """One calendar night -> the event at the pub; None for the closed day's card."""
    description = text or night.excerpt
    if night.clock is None and not night.price_line and not description:
        return None  # "Sunday": the pub's closed day, no hour, no price, no text
    tz = zone(timezone)
    start = datetime.combine(night.day, night.clock or time(0), tz)
    tiers = _tiers(night.price_line, s)
    prices = [t.price for t in tiers if t.price is not None]
    ages = [int(m.group(1)) for t in night.tags if (m := _AGE_TAG.match(t.strip()))]
    tags = [t.lower() for t in night.tags if not _AGE_TAG.match(t.strip())]
    genres = list(dict.fromkeys(w for tag in tags for w in [tag, *s.labels.get(tag, [])]))
    url = night.link or f"{s.site_url}/?p={night.post_id}"
    return ScrapedEvent(
        source=ElisPubScraper.name,
        source_event_id=f"{night.post_id}-{night.day.isoformat()}",
        url=url,
        title=night.title,
        description=description,
        start_at=start,
        time_known=night.clock is not None,
        venue_name=s.venue_name,
        address=s.address,
        city=s.city,
        latitude=s.latitude,
        longitude=s.longitude,
        source_genres=genres,
        min_age=max(ages) if ages else None,
        images=[quote(night.image, safe=":/%?=&")] if night.image else [],
        tickets=tiers,
        min_price=min(prices) if prices else None,
        max_price=max(prices) if prices else None,
    )
