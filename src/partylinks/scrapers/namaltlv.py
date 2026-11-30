"""Tel Aviv Port (namal.co.il, "נמל תל אביב") - the port's own what's-on: its free fairs, holiday festivals on the
water, open dance / yoga sessions on the deck, history tours and shows at Beit HaYotzer.

A WordPress site (Yoast, WPML) behind Cloudflare that answers Israeli IPs only. Two requests a run:

- ``/events/``: the events page (every published event as a card: ``<time datetime>`` first and last day). The
  dates are only here: most posts keep them in no field the REST API shows.
- ``/wp-json/wp/v2/events?per_page=100`` (paged to the end): each post's title, text, page, address (``acf.address``),
  weekly hours (``acf.hours``: site day 0 = Sunday, the start in UTC: "06:00" is the text's "8:00" in winter; the
end is not always UTC, so it is taken from the text's range that starts at the same clock), the
  popup artwork (``acf.popup_image``; the Yoast picture is one site-wide photo) and the event tags (one more call:
  ``/wp-json/wp/v2/event-tags``, their names).

Each post becomes one event per day: weekly hours give their weekdays between the first and last day; a post
without hours gives every day of a span up to ``max_span_days`` (a 3-day fair), longer spans with no hours are
promotions (a coffee deal, the WhatsApp groups, the fountain's hours) and are left out. The time is the post's
hours, else the first clock range of its text ("16:00–21:00"), else a clock after "בשעה" / "ב" (a tour's title
"15.12 ב10:30"). Days the text calls off ("ב 5.12 לא תתקיים הפעילות", "בתאריכים 30.11-3.12 לא תתקיים") are dropped.
Free only when the text says so ("הכניסה חופשית"). Every event is placed at the port's point with its address.
"""

from __future__ import annotations

import html
import re
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import urljoin

from pydantic import Field
from selectolax.lexbor import LexborHTMLParser

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import clean_str, html_to_text, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.text_prices import text_tickets

_CLOCK = r"([01]?\d|2[0-3]):([0-5]\d)"
_RANGE = re.compile(rf"(?<![\d:]){_CLOCK}\s*[-–—]\s*{_CLOCK}(?![\d:])")
_AT = re.compile(rf"(?:בשעה|בשעות|(?<![א-ת])ב-?)\s*{_CLOCK}(?![\d:])")
_WEEKDAYS = {"שני": 0, "שלישי": 1, "רביעי": 2, "חמישי": 3, "שישי": 4, "שבת": 5, "ראשון": 6}
_DAY_RANGE = re.compile(
    rf"(?<![א-ת])({'|'.join(_WEEKDAYS)})(?![א-ת])['\"׳]?\s*[|:,]?\s*{_CLOCK}\s*[-–—]\s*{_CLOCK}(?![\d:])"
)
# "5.12", "30.11-3.12", "6.12.26": day.month, a year optional; not a clock or a price.
_DATE = re.compile(
    r"(?<![\d.:])(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?(?:\s*[-–]\s*(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?)?(?![\d:])"
)
_SENTENCE = re.compile(r"\n|[!?]|(?<!\d)\.|\.(?!\d)")
_CALLED_OFF = re.compile(r"לא\s+(?:ת?תקיים|תתקים|יתקיים|יתקיימו|תהיה)|יבוטל|תבוטל|מבוטל")
_LEAD = re.compile(r"^[^\w\"'(]+")


class NamalTlvSettings(SourceSettings):
    site_url: str = "https://www.namal.co.il"
    listing_path: str = "/events/"
    events_api: str = "/wp-json/wp/v2/events"
    tags_api: str = "/wp-json/wp/v2/event-tags"
    media_api: str = "/wp-json/wp/v2/media"
    per_page: int = 100
    venue_name: str = "נמל תל אביב"
    address: str = "נמל תל אביב"
    city: str = "תל אביב-יפו"
    latitude: float | None = None
    longitude: float | None = None
    organizer: str = "נמל תל אביב"
    # A span with no weekly hours longer than this is a promotion or a place's hours, not an event.
    max_span_days: int = 14
    # Posts left out by slug, each with its reason in the config.
    skip_slugs: list[str] = Field(default_factory=list)
    # Tag names -> a label the genres know ("" = left out: "מה חדש" is on every post).
    tag_labels: dict[str, str] = Field(default_factory=dict)
    # Lines holding these are the site's footer of WhatsApp-group links ("כל הפעילויות בכניסה חופשית - לינק"): not
    # the event's text, and never its price.
    boilerplate_words: list[str] = Field(default_factory=lambda: ["לינק", "ווטסאפ", "וואטסאפ", "whatsapp"])
    # Free-entry wordings the shared phrase list does not know ("הכניסה וההשתתפות חופשיות": plural).
    free_phrases: list[str] = Field(default_factory=lambda: ["וההשתתפות חופשיות", "הכניסה חופשית לגמרי"])


@dataclass
class Card:
    """One card of the events page: the post's page and its first and last day."""

    url: str
    first: date
    last: date


@dataclass
class Slot:
    """One day of an event: its date, start and end clock (None = not given)."""

    day: date
    start: time | None = None
    end: time | None = None


@dataclass
class Post:
    """What the parser needs of one post, whichever port's site wrote it."""

    id: str
    url: str
    title: str
    text: str
    first: date
    last: date
    weekly: dict[int, tuple[time, time | None]] = field(default_factory=dict)  # Python weekday -> local start / end
    clock: time | None = None  # a start clock the site sets (namalyafo's acf.time)


class NamalTlvScraper(BaseScraper[NamalTlvSettings]):
    name = "namaltlv"
    settings_model = NamalTlvSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        cards = parse_listing(await self.get_text(urljoin(s.site_url, s.listing_path)))
        tags = await self.optional("event tags", self._tag_names()) or {}
        rows: list[dict[str, Any]] = []
        page = 1
        while True:
            batch = await self.get_json(
                urljoin(s.site_url, s.events_api), params={"per_page": s.per_page, "page": page}, expect=list
            )
            rows += [r for r in batch if isinstance(r, dict)]
            if len(batch) < s.per_page:
                break
            page += 1
        today = datetime.now(zone(self.timezone)).date()
        media = (
            await self.optional("artwork", media_urls(self, urljoin(s.site_url, s.media_api), media_ids(rows))) or {}
        )
        events: list[ScrapedEvent] = []
        for row in rows:
            try:
                events += parse_row(row, cards, tags, media, s, self.timezone, today)
            except Exception as exc:  # noqa: BLE001 - one bad post must not cost the others
                self.record_failure(f"event {row.get('id')}", exc)
        far = datetime.max.replace(tzinfo=zone(self.timezone))
        events.sort(key=lambda e: e.start_at or far)  # nearest first
        retention = RetentionSettings()
        for event in events:
            if is_current(event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known):
                yield event

    async def _tag_names(self) -> dict[int, str]:
        s = self.settings
        rows = await self.get_json(urljoin(s.site_url, s.tags_api), params={"per_page": 100}, expect=list)
        return {r["id"]: html.unescape(r["name"]) for r in rows if isinstance(r, dict) and "id" in r and r.get("name")}


def media_ids(rows: Iterable[dict[str, Any]]) -> list[int]:
    """The featured pictures of posts with no popup picture."""
    ids = []
    for row in rows:
        acf = row.get("acf") if isinstance(row.get("acf"), dict) else {}
        if not isinstance(acf.get("popup_image"), dict) and isinstance(row.get("featured_media"), int):
            ids.append(row["featured_media"])
        if isinstance(acf.get("image"), int):  # namalyafo: the picture is only an id
            ids.append(acf["image"])
    return [i for i in dict.fromkeys(ids) if i > 0]


async def media_urls(scraper: BaseScraper[Any], api: str, ids: list[int]) -> dict[int, str]:
    """WordPress media ids -> their full-size file, 100 a request."""
    urls: dict[int, str] = {}
    for i in range(0, len(ids), 100):
        chunk = ids[i : i + 100]
        rows = await scraper.get_json(
            api, params={"include": ",".join(map(str, chunk)), "per_page": len(chunk)}, expect=list
        )
        for r in rows:
            if isinstance(r, dict) and isinstance(r.get("id"), int) and (url := clean_str(r.get("source_url"))):
                urls[r["id"]] = url
    return urls


def strip_boilerplate(text: str, words: Iterable[str]) -> str:
    """The text without the lines naming any of ``words`` (the site's WhatsApp-group footer)."""
    marks = [w.casefold() for w in words if w]
    lines = text.splitlines()
    return "\n".join(line for line in lines if not any(w in line.casefold() for w in marks)).strip()


def parse_listing(page_html: str) -> dict[str, Card]:
    """The events page's cards by their page URL (with and without the trailing slash)."""
    tree = LexborHTMLParser(page_html)
    cards: dict[str, Card] = {}
    for node in tree.css("div.event-item"):
        link = node.css_first("a[href]")
        days = [_iso_day(t.attributes.get("datetime")) for t in node.css("time[datetime]")]
        days = [d for d in days if d]
        if link is None or not days:
            continue
        url = (link.attributes.get("href") or "").strip()
        if url:
            cards[url.rstrip("/")] = Card(url=url, first=days[0], last=max(days[-1], days[0]))
    return cards


def _iso_day(value: str | None) -> date | None:
    try:
        return date.fromisoformat((value or "").strip()[:10])
    except ValueError:
        return None


def weekly_hours(hours: Any, timezone: str, on: date) -> dict[int, tuple[time, time | None]]:
    """``acf.hours`` ([{"day": "6", "start_hour": "13:00", "end_hour": "15:00"}], day 0 = Sunday, UTC clocks) as
    Python weekdays -> local start / end on the date ``on`` (its offset: winter or summer)."""
    out: dict[int, tuple[time, time | None]] = {}
    for item in hours if isinstance(hours, list) else []:
        if not isinstance(item, dict):
            continue
        try:
            site_day = int(str(item.get("day")).strip())
        except ValueError:
            continue
        start = _utc_clock(item.get("start_hour"), timezone, on)
        if start is None or not 0 <= site_day <= 6:
            continue
        out[(site_day - 1) % 7] = (start, _utc_clock(item.get("end_hour"), timezone, on))
    return out


def _utc_clock(value: Any, timezone: str, on: date) -> time | None:
    match = re.fullmatch(_CLOCK, (clean_str(value) or "").strip())
    if not match:
        return None
    moment = datetime.combine(on, time(int(match[1]), int(match[2])), tzinfo=UTC).astimezone(zone(timezone))
    return moment.time().replace(tzinfo=None)


def _year_near(day: int, month: int, year: str | None, first: date, last: date) -> date | None:
    """A "5.12" date written in the text, in the year that puts it nearest the event's days."""
    try:
        if year:
            y = int(year)
            return date(y + 2000 if y < 100 else y, month, day)
        options = [date(y, month, day) for y in (first.year - 1, first.year, last.year, last.year + 1)]
    except ValueError:
        return None
    middle = first + (last - first) / 2
    return min(options, key=lambda d: abs((d - middle).days))


def called_off(text: str, first: date, last: date) -> set[date]:
    """Days a sentence of the text calls off ("ב 5.12 לא תתקיים הפעילות", "בתאריכים 30.11-3.12 לא תתקיים")."""
    off: set[date] = set()
    for sentence in _SENTENCE.split(text):
        if not _CALLED_OFF.search(sentence):
            continue
        for m in _DATE.finditer(sentence):
            start = _year_near(int(m[1]), int(m[2]), m[3], first, last)
            end = _year_near(int(m[4]), int(m[5]), m[6], first, last) if m[4] else start
            if start is None or end is None or end < start or (end - start).days > 366:
                continue
            off.update(start + timedelta(days=i) for i in range((end - start).days + 1))
    return off


def text_clocks(title: str, text: str) -> tuple[time | None, time | None, dict[int, tuple[time, time]]]:
    """The start / end the words give: per weekday ("רביעי 10:00-21:30"), else the first range ("16:00–21:00",
    an end before its start is the right-to-left "17:00-15:00"), else a clock after "בשעה" / "ב"."""
    per_day: dict[int, tuple[time, time]] = {}
    for m in _DAY_RANGE.finditer(text):
        a, b = sorted((time(int(m[2]), int(m[3])), time(int(m[4]), int(m[5]))))
        per_day.setdefault(_WEEKDAYS[m[1]], (a, b))
    for words in (text, title):
        if m := _RANGE.search(words):
            a, b = sorted((time(int(m[1]), int(m[2])), time(int(m[3]), int(m[4]))))
            return a, b, per_day
    for words in (title, text):
        if m := _AT.search(words):
            return time(int(m[1]), int(m[2])), None, per_day
    return None, None, per_day


def slots(post: Post, max_span_days: int, today: date) -> list[Slot]:
    """The post's days from today on: its weekly days, or each day of a short span, less the days called off."""
    off = called_off(post.text, post.first, post.last)
    first = max(post.first, today)
    days = [first + timedelta(days=i) for i in range((post.last - first).days + 1)]
    start, end, per_day = text_clocks(post.title, post.text)
    if post.weekly:
        # The hours' start is right (UTC), their end is not always (the candles' "20:00" is the text's 20:00, local):
        # the end only from the text's own range that starts at the same clock.
        out = []
        for d in days:
            if d.weekday() in post.weekly and d not in off:
                a = post.weekly[d.weekday()][0]
                b = per_day.get(d.weekday(), (start, end))
                out.append(Slot(d, a, b[1] if b[0] == a else None))
        return out
    if (post.last - post.first).days > max_span_days:
        return []
    if post.clock is not None:
        start, end = post.clock, None
    out: list[Slot] = []
    for d in days:
        if d in off:
            continue
        a, b = per_day.get(d.weekday(), (start, end)) if post.clock is None else (start, end)
        out.append(Slot(d, a, b))
    return out


def clean_title(value: Any) -> str | None:
    """The title without the leading emoji the site puts on some ("⭐", "🎁 ... 🎁")."""
    text = clean_str(html.unescape(str(value or "")))
    if not text:
        return None
    text = _LEAD.sub("", text)
    return re.sub(r"[^\w\"').!?]+$", "", text).strip() or None


def build_events(
    post: Post,
    base: dict[str, Any],
    s: Any,
    timezone: str,
    today: date,
) -> list[ScrapedEvent]:
    """One ScrapedEvent per day of the post; ``base`` holds the fields every day shares."""
    tz = zone(timezone)
    words = f"{post.title}\n{post.text}"
    tickets = text_tickets(words)
    if not any(t.is_free for t in tickets) and any(p in words for p in s.free_phrases):
        tickets.insert(0, TicketTier(name="כניסה חופשית", price=Decimal(0), is_free=True))
    prices = [t.price for t in tickets if t.price is not None]
    events: list[ScrapedEvent] = []
    for slot in slots(post, s.max_span_days, today):
        start = datetime.combine(slot.day, slot.start or time.min, tzinfo=tz)
        end = (
            datetime.combine(slot.day, slot.end, tzinfo=tz)
            if slot.start and slot.end and slot.end > slot.start
            else None
        )
        events.append(
            ScrapedEvent(
                source_event_id=f"{post.id}-{slot.day.isoformat()}",
                url=post.url,
                title=post.title,
                start_at=start,
                end_at=end,
                time_known=slot.start is not None,
                tickets=[t.model_copy() for t in tickets],
                min_price=min(prices) if prices else None,
                max_price=max(prices) if prices else None,
                **base,
            )
        )
    return events


def _term_names(ids: Iterable[Any], names: dict[int, str]) -> list[str]:
    return [names[i] for i in ids if isinstance(i, int) and i in names]


def parse_row(
    row: dict[str, Any],
    cards: dict[str, Card],
    tags: dict[int, str],
    media: dict[int, str],
    s: NamalTlvSettings,
    timezone: str,
    today: date,
) -> list[ScrapedEvent]:
    """One REST post -> its events (none for a post the events page does not date, or a skipped one)."""
    url = clean_str(row.get("link"))
    title = clean_title((row.get("title") or {}).get("rendered"))
    slug = clean_str(row.get("slug"))
    if not url or not title or row.get("status") not in (None, "publish") or slug in s.skip_slugs:
        return []
    acf = row.get("acf") if isinstance(row.get("acf"), dict) else {}
    card = cards.get(url.rstrip("/"))
    first = card.first if card else _iso_day(acf.get("start_date"))
    last = card.last if card else _iso_day(acf.get("end_date")) or first
    if first is None or last is None:
        return []
    text = strip_boilerplate(html_to_text((row.get("content") or {}).get("rendered")) or "", s.boilerplate_words)
    post = Post(
        id=str(row.get("id")),
        url=url,
        title=title,
        text=text,
        first=first,
        last=max(first, last),
        weekly=weekly_hours(acf.get("hours"), timezone, max(first, today)),
    )
    genres = [s.tag_labels.get(n, n) for n in _term_names(row.get("event-tags") or [], tags)]
    popup = acf.get("popup_image") if isinstance(acf.get("popup_image"), dict) else {}
    image = clean_str(popup.get("url")) or media.get(row.get("featured_media") or 0)
    address = clean_str((clean_str(acf.get("address")) or "").strip(" ,"))
    if address and s.venue_name not in address and "נמל תל-אביב" not in address:
        address = f"{address}, {s.address}"
    base: dict[str, Any] = {
        "source": NamalTlvScraper.name,
        "description": text or None,
        "venue_name": s.venue_name,
        "address": address or s.address,
        "city": s.city,
        "latitude": s.latitude,
        "longitude": s.longitude,
        "source_genres": [g.lower() for g in dict.fromkeys(genres) if g],
        "organizer": s.organizer,
        "images": [image] if image and image.startswith(("http://", "https://")) else [],
        "extra": {"purchase_url": url},
    }
    return build_events(post, base, s, timezone, today)
