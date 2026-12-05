"""Batsheva Dance Company (batsheva.co.il), Tel Aviv: the company's performance schedule in Israel and abroad.

A WordPress site (Yoast; robots.txt allows everything). ``/schedule/`` is one server-rendered table of every
coming performance (~50 rows, Dec 2026 - May 2027 on 2.12.2026): one ``<tr data-run-id ...>`` per performance
with the show (``data-show``), the category (``data-type``: "מופעים בארץ", "מופעים לכל המשפחה", "מופעים בחו"ל",
"בת־שבע מארחת"), the place (``data-location``), the day and month ("02 דצמבר"; the year comes from the month
filter's ``<optgroup label="2026">``, rows run in date order), the hour, the ticket link and the show's
repertory page. The site prints the abroad category's quote unescaped (``data-type="מופעים בחו" ל"=""``), so an
abroad row is known by its place: "Teatros del Canal, Calle de Cea Bermúdez, 1, 28003 Madrid, Spain" ends in
its country; its hour is the venue's local time.

Tickets: "batsheva.co.il/tickets/?event_id=<id>" embeds the company's Smarticket box office
(``batsheva.smarticket.co.il``, already read by the ``smarticket`` source): its page is the listing's url and the
Smarticket event its purchase link, so dedup joins the two. Other rows link the hall's box office (Eventer, toMix,
Herzliya's or Karmiel's Smarticket...). The schedule has no prices (the box offices price): an event is free only
when its row says so (``free_words``). Each show's repertory page (one per show, ~9 a run) adds the picture
(og:image), the text and the length ("משך המופע: כ-75 דקות" -> the end).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from functools import cache
from typing import Any
from urllib.parse import parse_qsl, urlparse

from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import get_settings
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.parsing import ParseError, clean_str, og_image, zone
from partylinks.places import PlaceIndex, all_cities
from partylinks.retention import RetentionSettings, is_current
from partylinks.scrapers.abroad import country_code, local_zone
from partylinks.scrapers.base import BaseScraper, SourceSettings

MONTHS = {
    "ינואר": 1, "פברואר": 2, "מרץ": 3, "מרס": 3, "אפריל": 4, "מאי": 5, "יוני": 6, "יולי": 7, "אוגוסט": 8,
    "ספטמבר": 9, "אוקטובר": 10, "נובמבר": 11, "דצמבר": 12, "january": 1, "february": 2, "march": 3,
    "april": 4, "may": 5, "june": 6, "july": 7, "august": 8, "september": 9, "october": 10, "november": 11,
    "december": 12,
}  # fmt: skip
_DAY = re.compile(r"(\d{1,2})\s+(\S+)")
_HOUR = re.compile(r"\b(\d{1,2}):(\d{2})\b")
_MINUTES = re.compile(r"(\d{2,3})\s*(?:דקות|דק'|minutes|min)")
_POSTCODE = re.compile(r"[\d-]{3,}")
_LATIN = re.compile(r"[A-Za-z]")


class Location(BaseModel):
    venue_name: str
    address: str | None = None
    city: str | None = None
    latitude: float | None = None
    longitude: float | None = None


class BatshevaSettings(SourceSettings):
    site_url: str = "https://batsheva.co.il"
    schedule_path: str = "/schedule/"
    tickets_path: str = "/tickets/"  # ?event_id=<smarticket id>: the company's own box office page
    smarticket_event: str = "https://batsheva.smarticket.co.il/event/{id}"
    organizer: str = "להקת מחול בת־שבע"
    # Every performance is a dance show: its label beside the site's category.
    label: str = "מחול"
    # The site's category -> the label it is given ("" = none: "מופעים" alone would read as live music). A
    # category not listed is passed as it is, so a new one shows in check_source's declared list.
    type_labels: dict[str, str] = Field(default_factory=dict)
    # data-location (the Hebrew schedule's place) -> the hall, its address, town and point.
    locations: dict[str, Location] = Field(default_factory=dict)
    # Row words that say the entry is free; nothing else makes it free (the schedule has no prices).
    free_words: list[str] = Field(default_factory=lambda: ["כניסה חופשית", "כניסה חינם", "ללא תשלום", "free entry"])
    sold_out_words: list[str] = Field(default_factory=lambda: ["אזלו הכרטיסים", "אזל", "sold out"])
    # Towns that name an Israeli place nobody configured ("היכל התרבות כרמיאל"): read from the place.
    find_city: bool = True


class BatshevaScraper(BaseScraper[BatshevaSettings]):
    name = "batsheva"
    settings_model = BatshevaSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        today = datetime.now(zone(self.timezone)).date()
        # Once more after the backoff when the page comes back without its table (5.12.2026, 07:07 Israel time:
        # one such answer after a restart, the next fetch had it).
        rows = await self.again_on_parse_error(lambda: self._schedule(today))
        shows: dict[str, dict[str, Any]] = {}
        for link in dict.fromkeys(r["info_url"] for r in rows if r.get("info_url")):
            shows[link] = await self.optional(f"show {link}", self._show(link)) or {}
        self.log.debug("schedule: %d performances, %d shows", len(rows), len(shows))
        for row in rows:
            try:
                event = parse_row(row, shows.get(row.get("info_url") or "") or {}, s, self.timezone)
            except Exception as exc:  # noqa: BLE001 - one bad row must not cost the others
                self.record_failure(f"performance {row.get('id')}", exc)
                continue
            if event and is_current(
                event.start_at, event.end_at, RetentionSettings(), event.time_zone or self.timezone
            ):
                yield event

    async def _schedule(self, today: date) -> list[dict[str, Any]]:
        s = self.settings
        page = await self.get_text(s.site_url + s.schedule_path)
        rows = schedule_rows(page, today)
        if not rows and "table-events" not in page:
            raise ParseError(f"batsheva: the schedule page has no performance table ({len(page)} characters)")
        return rows

    async def _show(self, url: str) -> dict[str, Any]:
        return parse_show(await self.get_text(url))


def _text(node: LexborNode | None) -> str:
    return (clean_str(node.text(separator=" ")) or "") if node is not None else ""


def schedule_rows(page_html: str, today: date) -> list[dict[str, Any]]:
    """Every performance row of the schedule, dated (the year from the month filter's groups, rows in date order)."""
    tree = LexborHTMLParser(page_html)
    first_year = next(
        (
            int(label)
            for g in tree.css("select#runMonth optgroup")
            if (label := g.attributes.get("label") or "").isdigit()
        ),
        None,
    )
    year = first_year or today.year
    previous = 0
    rows: list[dict[str, Any]] = []
    for tr in tree.css("table.table-events tr"):
        cells = tr.css("td")
        if len(cells) < 5:
            continue  # the header row
        found = _DAY.search(_text(cells[0]))
        month = MONTHS.get((found[2] if found else "").lower())
        if not found or not month:
            continue
        if month < previous:
            year += 1  # rows run in date order: December, then January of the next year
        previous = month
        try:
            day = date(year, month, int(found[1]))
        except ValueError:
            continue
        if first_year is None and day < today - timedelta(days=31):
            day, year = day.replace(year=year + 1), year + 1
        hour = _HOUR.search(_text(cells[3]))
        heading = cells[2].css_first("h3")
        title = " ".join(_text(heading).split())
        subtitle = " ".join(_text(cells[2]).split()).removeprefix(title).strip()
        links = cells[-1].css("a")
        tickets = next(
            (a.attributes.get("href") for a in links if "repertory" not in (a.attributes.get("href") or "")), None
        )
        info = next(
            (a.attributes.get("href") for a in links if "/repertory/" in (a.attributes.get("href") or "")), None
        )
        attrs = tr.attributes
        kind = clean_str(attrs.get("data-type"))
        if kind and kind.endswith("בחו"):  # the site's unescaped quote cuts "מופעים בחו\"ל"
            kind += '"ל'
        hall = _HOUR.sub(" ", _text(cells[-1].css_first("p.mobile-only")))
        rows.append(
            {
                "id": clean_str(attrs.get("data-run-id")),
                "show": clean_str(attrs.get("data-show")) or title,
                "title": title,
                "subtitle": subtitle,
                "type": kind,
                "location": clean_str(attrs.get("data-location")) or _text(cells[4]),
                "hall": clean_str(hall),
                "date": day,
                "hour": (int(hour[1]), int(hour[2])) if hour else None,
                "tickets_url": clean_str(tickets),
                "info_url": clean_str(info),
                "row_text": _text(tr),
            }
        )
    return rows


def parse_show(page_html: str) -> dict[str, Any]:
    """A repertory page: its picture, text and length in minutes."""
    tree = LexborHTMLParser(page_html)
    text = "\n".join(t for node in tree.css("div.content-theme") if (t := clean_str(node.text(separator=" "))))
    minutes = None
    for item in tree.css("ul.list-aside li"):
        label = _text(item.css_first("span"))
        if label in ("משך המופע", "Duration") and (found := _MINUTES.search(_text(item))):
            minutes = int(found[1])
    image = og_image(page_html)
    return {"image": image, "description": text or None, "minutes": minutes}


def _abroad(place: str) -> tuple[str, str | None] | None:
    """(ISO country, town) of a place abroad: "Venue, Street, 28003 Madrid, Spain"; None for Israel."""
    parts = [p.strip() for p in place.split(",") if p.strip()]
    if len(parts) < 2 or not _LATIN.search(parts[-1]):
        return None
    code = country_code(parts[-1])
    if not code or len(code) != 2 or code == "IL":
        return None
    town = clean_str(_POSTCODE.sub(" ", parts[-2]))
    return code, town


def _place(location: str, settings: BatshevaSettings) -> Location:
    known = settings.locations.get(location)
    if known:
        return known
    hits = _places().find(location) if settings.find_city else []
    return Location(venue_name=location, city=hits[-1][1] if hits else None)


@cache
def _places() -> PlaceIndex:
    # The configured cities first, so "ירושלים" is Jerusalem and not one of GeoNames' other names for it.
    enrichment = get_settings().enrichment
    return PlaceIndex(all_cities(enrichment.cities, enrichment.places_min_population))


def _tickets(text: str, settings: BatshevaSettings) -> list[TicketTier]:
    """A free tier only when the row says so; else none: the schedule never prices (a 0 is no price)."""
    lower = text.lower()
    if any(word.lower() in lower for word in settings.free_words):
        return [TicketTier(name="כניסה חופשית", price=None, is_free=True)]
    return []


def own_box_office_id(url: str | None, settings: BatshevaSettings) -> str | None:
    """The Smarticket event id of a link to the company's own tickets page (``/tickets/?event_id=5327``)."""
    if not url:
        return None
    parsed = urlparse(url)
    if parsed.netloc.removeprefix("www.") != urlparse(settings.site_url).netloc or not parsed.path.endswith(
        settings.tickets_path
    ):
        return None
    found = dict(parse_qsl(parsed.query)).get("event_id", "")
    return found if found.isdigit() else None


def parse_row(
    row: dict[str, Any], show: dict[str, Any], settings: BatshevaSettings, timezone: str
) -> ScrapedEvent | None:
    """One schedule row -> one performance; None without a title or an hour."""
    title = clean_str(row.get("title")) or clean_str(row.get("show"))
    day: date | None = row.get("date")
    hour = row.get("hour")
    location = clean_str(row.get("location")) or ""
    if not title or day is None or hour is None:
        return None
    abroad = _abroad(location)
    country, time_zone = None, None
    if abroad:
        country, town = abroad
        time_zone = local_zone(country, timezone, town)
        parts = [p.strip() for p in location.split(",")]
        place = Location(venue_name=parts[0], address=", ".join(parts[1:-1]) or None, city=town)
    else:
        place = _place(location, settings)
    start = datetime(day.year, day.month, day.day, hour[0], hour[1], tzinfo=zone(time_zone or timezone))
    minutes = show.get("minutes")
    tickets_url = clean_str(row.get("tickets_url"))
    tickets_url = tickets_url if tickets_url and tickets_url.startswith("http") else None
    own_id = own_box_office_id(tickets_url, settings)
    info_url = clean_str(row.get("info_url"))
    run_id = clean_str(row.get("id"))
    source_id = run_id or f"{row.get('show') or title}:{day.isoformat()}:{hour[0]:02d}{hour[1]:02d}"
    url = tickets_url if own_id else info_url or settings.site_url + settings.schedule_path
    purchase = settings.smarticket_event.format(id=own_id) if own_id else tickets_url
    row_text = clean_str(row.get("row_text")) or ""
    tickets = _tickets(row_text, settings)
    subtitle = clean_str(row.get("subtitle"))
    description = "\n".join(t for t in (subtitle, show.get("description")) if t) or None
    sold_out = any(w.lower() in row_text.lower() for w in settings.sold_out_words)
    kind = clean_str(row.get("type"))
    labels = [settings.label, *([settings.type_labels.get(kind, kind)] if kind else [])]
    image = show.get("image")
    return ScrapedEvent(
        source=BatshevaScraper.name,
        source_event_id=source_id,
        url=url,
        title=title,
        description=description,
        start_at=start,
        end_at=start + timedelta(minutes=minutes) if minutes else None,
        venue_name=place.venue_name,
        address=place.address,
        city=place.city,
        latitude=place.latitude,
        longitude=place.longitude,
        country=country,
        time_zone=time_zone,
        source_genres=list(dict.fromkeys(label for label in labels if label)),
        organizer=settings.organizer,
        images=[image] if isinstance(image, str) and image.startswith("http") else [],
        is_sold_out=sold_out,
        tickets=tickets,
        extra={
            "purchase_url": purchase,
            "hall": clean_str(row.get("hall")),
            "show": clean_str(row.get("show")),
            "category": kind,
            "duration_minutes": minutes,
        },
    )


__all__ = ["BatshevaScraper", "parse_row", "parse_show", "schedule_rows"]
