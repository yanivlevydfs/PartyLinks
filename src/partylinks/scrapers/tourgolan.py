"""Tour Golan (tourgolan.org.il, "תיירות גולן"): the Golan tourism board's events calendar: shows and open stages in
pubs, wine and chef evenings at wineries, lantern tours, workshops, talks and family days across the Golan.

WordPress with Modern Events Calendar (MEC). The REST API answers 401 and the iCal feed is off, so the calendar's own
monthly view is read: ``admin-ajax.php`` ``action=mec_monthly_view_load_month`` (POST, the page's own call) gives a
month's day list (``events_side``): per day (``data-mec-cell="YYYYMMDD"``) each event's card (``data-event-id``, page
link, title, the time line "21:00 - 23:00" or "18:00", the place line, picture) after its schema.org Event (text,
place, the offer's link and price, end date). A repeating event shows on each of its days; a multi-day event once, on
its first day (its end date is the JSON-LD's). The JSON-LD's ``url`` is the previous card's (an MEC bug): the card's
link is used. Months are read from this one on until two months in a row add no new event (``months_after_last``),
at most ``max_months``. A repeating event's days are kept ``series_days`` ahead (at least its next one): the forest
lantern tour lists every evening to 2029. Categories (no public archive pages): the same monthly call filtered by each
MEC category id, for the months where an event first shows.

The site has no addresses or points: an event's place is found in its place line, title or text by the ``places``
table (OSM points measured 12.12.2026, the official locality / regional council); an event naming no known place is
left out (counted). Times: an end clock before the start is the next day up to ``max_overnight_hours``; a longer
overnight span ("08:00 - 06:00", "21:00 - 11:00" on weekly bar deals) is no end (enrichment's end rule). A JSON-LD
price of 0 / empty is no price; free only when the text says so.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, tzinfo
from decimal import Decimal, InvalidOperation
from html import unescape
from typing import Any

from pydantic import BaseModel, Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import ParseError, clean_str, html_to_text, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings

_DAY = re.compile(r'data-mec-cell="(\d{8})"')
_LD = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.DOTALL)
_ARTICLE = re.compile(r"<article\b.*?</article>", re.DOTALL)
_EVENT_LINK = re.compile(r'data-event-id="(\d+)"\s+href="([^"]+)"[^>]*>([^<]*)</a>')
_TIME = re.compile(r'class="mec-event-time[^"]*"[^>]*>(?:<i[^>]*></i>)?\s*([^<]*)<')
_PLACE = re.compile(r'class="mec-event-loc-place"[^>]*>([^<]*)<')
_IMAGE = re.compile(r'<img[^>]+src="([^"]+)"')
_CLOCK = re.compile(r"\b(\d{1,2}):(\d{2})\b")
_FREE = re.compile(r"ללא עלות|ללא תשלום|כניסה חופשית|בחינם|\bחינם\b|free entry", re.IGNORECASE)
_PHONE_LINK = re.compile(r"^https?://0\d")


class Place(BaseModel):
    """A place the site names (its words, any of them) -> its venue, official locality and OSM point."""

    match: list[str]
    venue: str | None = None
    city: str
    latitude: float | None = None
    longitude: float | None = None
    address: str | None = None


class TourGolanSettings(SourceSettings):
    site_url: str = "https://tourgolan.org.il"
    ajax_path: str = "/wp-admin/admin-ajax.php"
    # The monthly view's own options (its page's atts), the minimum that gives the day list.
    view_options: dict[str, str] = Field(
        default_factory=lambda: {
            "atts[skin]": "monthly_view",
            "atts[show_past_events]": "0",
            "atts[sk-options][monthly_view][style]": "modern",
            "atts[sk-options][monthly_view][limit]": "60",
        }
    )
    max_months: int = Field(24, ge=1)
    months_after_last: int = Field(2, ge=1)  # stop after this many months in a row with no new event
    series_days: int = Field(60, ge=1)  # a repeating event's days this far ahead (at least its next one)
    max_overnight_hours: int = Field(12, ge=1)
    # MEC category id -> the site's category name; labels: a category name -> the words our genres read.
    categories: dict[str, str] = Field(default_factory=dict)
    labels: dict[str, list[str]] = Field(default_factory=dict)
    # Words in the title or place line -> the words our genres read (cards in no category: a gallery day, an open stage).
    title_labels: dict[str, list[str]] = Field(default_factory=dict)
    places: list[Place] = Field(default_factory=list)
    social_hosts: list[str] = Field(
        default_factory=lambda: ["instagram.com", "facebook.com", "fb.me", "wa.me", "whatsapp.com", "tiktok.com"]
    )


@dataclass
class Card:
    """One day's card of the monthly view, with the JSON-LD written before it (when its name matches)."""

    event_id: str
    day: date
    url: str
    title: str
    clock: str | None
    place: str | None
    image: str | None
    ld: dict[str, Any] = field(default_factory=dict)


class TourGolanScraper(BaseScraper[TourGolanSettings]):
    name = "tourgolan"
    settings_model = TourGolanSettings

    def default_headers(self) -> dict[str, str]:
        return {"X-Requested-With": "XMLHttpRequest", "Referer": self.settings.site_url + "/eventsgolan/"}

    async def _month(self, year: int, month: int, category: str = "") -> str:
        s = self.settings
        data = {
            "action": "mec_monthly_view_load_month",
            "mec_year": str(year),
            "mec_month": f"{month:02d}",
            **s.view_options,
            "atts[category]": category,
            "apply_sf_date": "0",
        }
        response = await self.request("POST", s.site_url + s.ajax_path, data=data)
        try:
            body = json.loads(response.text)
        except ValueError as exc:
            raise ParseError(f"month {year}-{month:02d}: no JSON") from exc
        if not isinstance(body, dict) or "events_side" not in body:
            raise ParseError(f"month {year}-{month:02d}: no events_side")
        return str(body.get("events_side") or "")

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        tz = zone(self.timezone)
        today = datetime.now(tz).date()
        cards: list[Card] = []
        first_month: dict[str, tuple[int, int]] = {}
        year, month, quiet = today.year, today.month, 0
        for _ in range(s.max_months):
            found = month_cards(await self._month(year, month))
            new = {c.event_id for c in found} - first_month.keys()
            for event_id in new:
                first_month[event_id] = (year, month)
            cards += found
            quiet = 0 if new else quiet + 1
            if quiet >= s.months_after_last:
                break
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        categories: dict[str, list[str]] = {}
        for cat_id, cat_name in s.categories.items():
            for y, m in sorted(set(first_month.values())):
                side = await self.optional(f"category {cat_name} {y}-{m:02d}", self._month(y, m, cat_id))
                for card in month_cards(side or ""):
                    categories.setdefault(card.event_id, [])
                    if cat_name not in categories[card.event_id]:
                        categories[card.event_id].append(cat_name)
        events, unplaced = build_events(cards, categories, s, tz, today, self.record_failure)
        if unplaced:
            self.log.debug("left out %d events naming no known place: %s", len(unplaced), ", ".join(unplaced))
        for event in events:
            if is_current(event.start_at, event.end_at, RetentionSettings(), self.timezone):
                yield event


def month_cards(side: str) -> list[Card]:
    """The day list's cards, each with the JSON-LD written just before it (kept only when its name is the card's)."""
    cards: list[Card] = []
    days = list(_DAY.finditer(side))
    for index, day_match in enumerate(days):
        end = days[index + 1].start() if index + 1 < len(days) else len(side)
        chunk = side[day_match.end() : end]
        try:
            day = datetime.strptime(day_match.group(1), "%Y%m%d").date()
        except ValueError:
            continue
        ld: dict[str, Any] = {}
        pos = 0
        while pos < len(chunk):
            next_ld = _LD.search(chunk, pos)
            next_card = _ARTICLE.search(chunk, pos)
            if next_card is None:
                break
            if next_ld is not None and next_ld.start() < next_card.start():
                try:
                    parsed = json.loads(next_ld.group(1), strict=False)
                    ld = parsed if isinstance(parsed, dict) else {}
                except ValueError:
                    ld = {}
                pos = next_ld.end()
                continue
            card = _card(next_card.group(0), day, ld)
            if card:
                cards.append(card)
            ld, pos = {}, next_card.end()
    return cards


def _card(article: str, day: date, ld: dict[str, Any]) -> Card | None:
    link = _EVENT_LINK.search(article)
    if not link:
        return None
    title = clean_str(unescape(unescape(link.group(3))))
    if not title:
        return None
    clock = _TIME.search(article)
    place = _PLACE.search(article)
    image = _IMAGE.search(article)
    same = clean_str(unescape(unescape(str(ld.get("name") or "")))) == title
    return Card(
        event_id=link.group(1),
        day=day,
        url=unescape(link.group(2)),
        title=title,
        clock=clean_str(clock.group(1)) if clock else None,
        place=clean_str(unescape(unescape(place.group(1)))) if place else None,
        image=unescape(image.group(1)) if image else None,
        ld=ld if same else {},
    )


def _clocks(line: str | None) -> tuple[time | None, time | None]:
    found = [time(int(h), int(m)) for h, m in _CLOCK.findall(line or "") if int(h) < 24 and int(m) < 60]
    return (found[0] if found else None), (found[1] if len(found) > 1 else None)


def _ld_date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def find_place(texts: list[str | None], places: list[Place]) -> Place | None:
    """The first place (in table order) any of the texts names, as a whole word (a Hebrew prefix letter allowed)."""
    for text in texts:
        if not text:
            continue
        for place in places:
            for word in place.match:
                if re.search(rf"(?<![א-ת\w])[ובהלמש]?{re.escape(word)}(?![א-ת\w])", text, re.IGNORECASE):
                    return place
    return None


def build_events(
    cards: list[Card],
    categories: dict[str, list[str]],
    s: TourGolanSettings,
    tz: tzinfo,
    today: date,
    on_error: Callable[[str, BaseException], None] | None = None,
) -> tuple[list[ScrapedEvent], list[str]]:
    """The cards -> events, nearest first: one per event and day; a repeating event's days up to ``series_days``."""
    by_id: dict[str, dict[date, Card]] = {}
    for card in cards:
        by_id.setdefault(card.event_id, {}).setdefault(card.day, card)
    events: list[ScrapedEvent] = []
    unplaced: list[str] = []
    horizon = today + timedelta(days=s.series_days)
    for days in by_id.values():
        series = len(days) > 1
        upcoming = sorted(d for d in days if d >= today)
        keep = [d for d in upcoming if not series or d <= horizon] or upcoming[:1]
        for day in keep:
            try:
                event = parse_card(days[day], series, categories.get(days[day].event_id, []), s, tz)
            except Exception as exc:  # noqa: BLE001 - one odd card never drops the others
                if on_error is not None:
                    on_error(f"event {days[day].event_id} {day}", exc)
                continue
            if event is None:
                if days[day].title not in unplaced:
                    unplaced.append(days[day].title)
                continue
            events.append(event)
    events.sort(key=lambda e: e.start_at or datetime.max.replace(tzinfo=tz))
    return events, unplaced


def parse_card(
    card: Card, series: bool, categories: list[str], s: TourGolanSettings, tz: tzinfo
) -> ScrapedEvent | None:
    """One day's card -> its event; None when it names no known place."""
    ld = card.ld
    location = ld.get("location") if isinstance(ld.get("location"), dict) else {}
    place_line = card.place or clean_str(unescape(unescape(str(location.get("name") or ""))))
    description = html_to_text(unescape(str(ld.get("description") or "")))
    place = find_place([place_line, card.title, description], s.places)
    if place is None:
        return None
    begin, finish = _clocks(card.clock)
    start = datetime.combine(card.day, begin or time(0), tzinfo=tz)
    end = None
    if begin and finish:
        end = datetime.combine(card.day, finish, tzinfo=tz)
        last = _ld_date(ld.get("endDate"))
        first = _ld_date(ld.get("startDate"))
        if not series and first == card.day and last and 0 < (last - card.day).days <= 7:
            end = datetime.combine(last, finish, tzinfo=tz)  # a multi-day event: its own end date
        elif end <= start:
            end += timedelta(days=1)
            if end - start > timedelta(hours=s.max_overnight_hours):
                end = None  # "08:00 - 06:00" on a weekly card: no real end
        if end is not None and end <= start:
            end = None
    offers = ld.get("offers") if isinstance(ld.get("offers"), dict) else {}
    link = clean_str(str(offers.get("url") or ""))
    extra: dict[str, Any] = {}
    if (
        link
        and link.startswith(("http://", "https://"))
        and s.site_url.split("//", 1)[-1] not in link
        and not _PHONE_LINK.match(link)
        and not any(host in link for host in s.social_hosts)
    ):
        extra["purchase_url"] = link
    tickets: list[TicketTier] = []
    price = _price(offers.get("price"))
    free = bool(_FREE.search(description or ""))
    if price:
        tickets = [TicketTier(name="כרטיס", price=price, currency="ILS")]
    elif free:
        tickets = [TicketTier(name="כניסה חופשית", price=Decimal(0), currency="ILS", is_free=True)]
    words: list[str] = []
    for name in categories:
        words += [name, *s.labels.get(name, [])]
    named = f"{card.title} {place_line or ''}"
    for phrase, labels in s.title_labels.items():
        if phrase in named:
            words += labels
    image = clean_str(str(ld.get("image") or "")) or card.image
    return ScrapedEvent(
        source=TourGolanScraper.name,
        source_event_id=f"{card.event_id}:{card.day:%Y%m%d}",
        url=card.url,
        title=card.title,
        description=description,
        start_at=start,
        end_at=end,
        time_known=begin is not None,
        venue_name=place.venue or place_line,
        address=place.address,
        city=place.city,
        latitude=place.latitude if place.longitude is not None else None,
        longitude=place.longitude if place.latitude is not None else None,
        source_genres=list(dict.fromkeys(w.lower() for w in words if w.strip())),
        images=[image] if image and image.startswith(("http://", "https://")) else [],
        tickets=tickets,
        min_price=tickets[0].price if tickets else None,
        max_price=tickets[0].price if tickets else None,
        currency="ILS",
        extra=extra,
    )


def _price(value: Any) -> Decimal | None:
    """The offer's price; a 0 or empty one is no price (never "free")."""
    try:
        price = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None
    return price if price > 0 else None
