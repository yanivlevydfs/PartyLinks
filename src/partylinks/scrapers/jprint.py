"""The Jerusalem Print Workshop (jerusalemprintworkshop.org, "סדנת ההדפס ירושלים"), Shivtei Israel 38, Jerusalem:
exhibition openings, guided tours and gallery talks, print-buying evenings at the workshop's gallery.

WordPress (Elementor + WPML) with its own ``events`` type in wp-json: one call lists every event post with its
featured picture (``_embed=wp:featuredmedia``; 5 posts on 13.12.2026, the site deletes old ones). The date and
hour are written in the post's title, "שלישי | 15.12.26 | 18:00 | סיור מודרך ושיח גלריה..." (weekday | date |
hour | title); a post without a date there is no event (a course announcement, "חדש! קורס הדפס רשת על בדים").
Each coming event's page (one request) gives the text (the "ee-unfold" block) and any price it writes. The site
states no end. Not read: the exhibitions type (no dates on the posts or their pages), the shop (WooCommerce
prints and books), the courses (``workshops``), the English copies (the same events, ``lang=en``). robots.txt
allows all.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import date, datetime, time
from typing import Any

from selectolax.lexbor import LexborHTMLParser

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent
from partylinks.parsing import clean_str, html_to_text, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.text_prices import text_tickets

_DATE = re.compile(r"^(\d{1,2})[./](\d{1,2})[./](\d{4}|\d{2})$")
_CLOCK = re.compile(r"^([01]?\d|2[0-3])[:.]([0-5]\d)$")


class JprintSettings(SourceSettings):
    site_url: str = "https://jerusalemprintworkshop.org"
    events_api: str = "/wp-json/wp/v2/events"
    per_page: int = 100
    max_pages: int = 20  # a guard: 5 posts on 13.12.2026
    venue_name: str
    address: str
    city: str
    latitude: float | None = None
    longitude: float | None = None


class JprintScraper(BaseScraper[JprintSettings]):
    name = "jprint"
    settings_model = JprintSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        today = datetime.now(zone(self.timezone)).date()
        rows = await self.wp_rows(
            s.site_url + s.events_api,
            s.per_page,
            params={"_embed": "wp:featuredmedia", "_fields": "id,link,title,_links,_embedded"},
            max_pages=s.max_pages,
        )
        posts = [r for r in rows if isinstance(r, dict)]
        dated = [(when, p) for p in posts if (when := title_date(p)) and when[0] >= today]
        coming = [p for when, p in sorted(dated, key=lambda x: (x[0][0], x[0][1] or time.min))]
        self.log.debug("%d event posts, %d coming", len(posts), len(coming))
        retention = RetentionSettings()

        async def read(post: dict[str, Any]) -> ScrapedEvent | None:
            return parse_event(post, await self.get_text(str(post.get("link") or "")), s, self.timezone)

        async for event in self.stream_isolated(coming, read, label=lambda p: str(p.get("id"))):
            if event and is_current(
                event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known
            ):
                yield event


def _title(post: dict[str, Any]) -> str:
    title = post.get("title")
    rendered = title.get("rendered") if isinstance(title, dict) else title
    return html_to_text(str(rendered or "")) or ""


def title_date(post: dict[str, Any]) -> tuple[date, time | None, str] | None:
    """(day, hour, title) from "שלישי | 15.12.26 | 18:00 | <title>"; None when the title names no date."""
    parts = [part.strip() for part in _title(post).split("|")]
    day: date | None = None
    clock: time | None = None
    rest: list[str] = []
    for part in parts:
        if day is None and (m := _DATE.match(part)):
            year = int(m.group(3)) + (2000 if len(m.group(3)) == 2 else 0)
            try:
                day = date(year, int(m.group(2)), int(m.group(1)))
            except ValueError:
                return None
        elif day is not None and clock is None and (m := _CLOCK.match(part)):
            clock = time(int(m.group(1)), int(m.group(2)))
        elif day is not None:
            rest.append(part)
    title = clean_str(" | ".join(rest))
    if day is None or not title:
        return None
    return day, clock, title


def _image(post: dict[str, Any]) -> str | None:
    media = (post.get("_embedded") or {}).get("wp:featuredmedia") or []
    first = media[0] if media and isinstance(media[0], dict) else {}
    src = str(first.get("source_url") or "").strip()
    return src if src.startswith("http") else None


def parse_event(post: dict[str, Any], html: str, s: JprintSettings, timezone: str) -> ScrapedEvent | None:
    """An event post and its page -> the event (None when its title names no date)."""
    when = title_date(post)
    url = str(post.get("link") or "").strip()
    if when is None or not url:
        return None
    day, clock, title = when
    tree = LexborHTMLParser(html)
    body = tree.css_first(".ee-unfold__content")
    text = html_to_text(body.html) if body is not None and body.html else None
    tiers = text_tickets(text)
    prices = [t.price for t in tiers if t.price is not None]
    image = _image(post)
    return ScrapedEvent(
        source=JprintScraper.name,
        source_event_id=f"{post.get('id')}-{day:%Y%m%d}",
        url=url,
        title=title,
        description=text,
        start_at=datetime.combine(day, clock or time.min, tzinfo=zone(timezone)),
        time_known=clock is not None,
        venue_name=s.venue_name,
        address=s.address,
        city=s.city,
        latitude=s.latitude,
        longitude=s.longitude,
        source_genres=[],
        images=[image] if image else [],
        tickets=tiers,
        min_price=min(prices, default=None),
        max_price=max(prices, default=None),
        extra={"purchase_url": url},
    )
