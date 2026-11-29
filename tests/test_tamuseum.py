"""Tel Aviv Museum of Art: the events API's items and an event page, on trimmed real answers."""

from __future__ import annotations

import asyncio
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from partylinks.config import HttpSettings
from partylinks.scrapers.tamuseum import (
    TaMuseumScraper,
    TaMuseumSettings,
    exhibition_events,
    listing_event,
    opening_hours,
    page_details,
    parse_week,
)
from partylinks.venues import PLACE_LISTING

FIXTURES = Path(__file__).parent / "fixtures" / "tamuseum"
TZ = "Asia/Jerusalem"
SETTINGS = TaMuseumSettings(
    cron="53 7,19 * * *", venue_name="מוזיאון תל אביב לאמנות", address="שאול המלך 27", city="תל אביב-יפו"
)


def test_listing_items_become_events_with_category_and_series() -> None:
    days = json.loads((FIXTURES / "listing.json").read_text(encoding="utf-8"))["items"]
    items = [i for day in days.values() for i in day]
    events = [e for i in items if (e := listing_event(i, SETTINGS, TZ))]
    assert len(events) == len(items)
    concert = events[0]
    assert concert.title == "בדיאלוג: צליל וצבע / על הפיגורטיבי במוזיקה ואמנות"
    assert concert.start_at is not None
    assert concert.start_at.isoformat() == "2026-11-03T17:00:00+02:00"
    assert concert.source_genres == ["קונצרט", "בדיאלוג: צליל וצבע / 2027-2026"]
    assert str(concert.url).startswith("https://www.tamuseum.org.il/he/series/dialogue-sound-and-color-2026-2027/")
    # "<i>" tags in titles are dropped; one id on two dates is two events.
    assert all("<i>" not in e.title for e in events)
    # The API repeats an item (same id and start): the scraper keeps one per source_event_id.
    assert len({e.source_event_id for e in events}) == 7 < len(events)


def test_page_gives_artwork_and_the_event_ticket_not_admission() -> None:
    details = page_details((FIXTURES / "event.html").read_text(encoding="utf-8"), ["1366"])
    assert details["images"] and details["images"][0].startswith("https://storage.googleapis.com/tama-static/")
    assert details["tickets"] == "https://tickets.tamuseum.org.il/show/9197"


def _prices(name: str, fragment: str | None = None) -> list[tuple[str, Decimal]]:
    details = page_details((FIXTURES / name).read_text(encoding="utf-8"), ["1366"], fragment)
    return [(t.name, t.price) for t in details["prices"]]


def test_price_row_of_the_details_table() -> None:
    assert _prices("event.html") == [("כרטיס", Decimal(55))]


def test_one_tier_per_price_line_free_entry_included() -> None:
    assert _prices("event_several_prices.html") == [
        ("12/11 - כניסה למוזיאון", Decimal(0)),
        ('אירוע לקראת נעילת התערוכה "עולמות זעירים: מיניאטורות באמנות עכשווית"', Decimal(70)),
        ('סיור מודרך בתערוכה "אלכס ליבק: קופסא שחורה"', Decimal(55)),
    ]


def test_series_page_price_of_the_linked_event_only() -> None:
    assert _prices("series.html", "talk-art-music-avi-nesher-tom-oren") == [("כרטיס", Decimal(140))]
    assert _prices("series.html", "nope") == []


def test_walk_steps_past_total_count_until_a_page_adds_nothing() -> None:
    """total_count is short and pages overlap: the offset steps by page_size until no new id+date."""

    def item(n: int) -> dict:
        return {"id": n, "title": f"אירוע {n}", "date": f"2027-03-{n:02d}T19:00:00", "url": f"/he/events/e{n}/"}

    pages = {0: [1, 2, 3], 16: [3, 4], 32: [4, 5], 48: [5], 64: [9]}  # 48 adds nothing: 64 is never read
    asked: list[int] = []

    async def fake_get_json(url: str, *, params: dict | None = None, **_: object) -> dict:
        if params is None:  # the exhibitions list
            return {"meta": {"total_count": 0}, "items": []}
        asked.append(params["offset"])
        return {"meta": {"total_count": 2}, "items": {"day": [item(n) for n in pages.get(params["offset"], [])]}}

    async def fake_get_text(url: str, **_: object) -> str:
        return "<html></html>"

    scraper = TaMuseumScraper(SETTINGS, HttpSettings(), TZ)
    scraper.get_json = fake_get_json  # type: ignore[method-assign]
    scraper.get_text = fake_get_text  # type: ignore[method-assign]

    async def run() -> list[str]:
        return [e.title async for e in scraper.scrape()]

    assert sorted(asyncio.run(run())) == [f"אירוע {n}" for n in range(1, 6)]
    assert asked == [0, 16, 32, 48]


def test_exhibition_is_a_place_card_each_open_day_with_the_museums_hours() -> None:
    item = {
        "id": 4264,
        "title": "מרים קאהן: פקודת חלום",
        "url": "/he/exhibition/miriam-cahn-dream-command/",
        "type": "Exhibition",
        "start_date": "2026-12-14",
        "end_date": "2027-05-15",
        "for_children": "family",
        "image": [
            {"media_rule": "(max-width: 768px)", "url": "https://storage.googleapis.com/tama-static/images/s.jpg"},
            {"media_rule": "", "url": "https://storage.googleapis.com/tama-static/images/l.jpg"},
        ],
    }
    week = parse_week({"monday": "10:00-18:00", "tuesday": "10:00-21:00", "friday": "10:00-14:00"})
    events = exhibition_events(item, SETTINGS, TZ, date(2026, 12, 11), week)  # opens Monday 14.12
    # The museum's open days only, from the opening (Monday 14, Tuesday 15; Friday 18 is past the 7 days).
    assert [e.start_at.date().isoformat() for e in events if e.start_at] == ["2026-12-14", "2026-12-15"]
    e = events[0]
    assert str(e.url) == "https://www.tamuseum.org.il/he/exhibition/miriam-cahn-dream-command/"
    assert e.start_at and e.end_at and (e.start_at.hour, e.end_at.hour) == (10, 18)  # Monday's hours
    assert e.source_genres == ["תערוכה", "לכל המשפחה"] and e.extra[PLACE_LISTING] is True
    assert e.images == ["https://storage.googleapis.com/tama-static/images/l.jpg"]  # the largest size
    assert "purchase_url" not in e.extra  # one admission ticket for all: it would merge them in dedup
    assert exhibition_events(item, SETTINGS, TZ, date(2027, 6, 1), week) == []  # over
    assert exhibition_events(item | {"end_date": "soon"}, SETTINGS, TZ, date(2026, 12, 14), week) == []
    assert exhibition_events(item, SETTINGS, TZ, date(2026, 12, 14), {}) == []  # no hours known: none


def test_visit_page_hours_closed_days_left_out() -> None:
    page = (
        "<html><body><h2>Opening hours — Museum</h2><p>Sunday</p><p>Closed</p><p>Monday</p><p>10:00-18:00</p>"
        "<p>Tuesday</p><p>10:00–21:00</p><p>Wednesday</p><p>10:00–18:00</p><p>Thursday</p><p>10:00–21:00</p>"
        "<p>Friday</p><p>10:00–14:00</p><p>Saturday</p><p>10:00–18:00</p><h2>Art Library</h2><p>Sunday</p>"
        "<p>10:00-16:00</p></body></html>"
    )
    week = opening_hours(page, "Opening hours — Museum")
    assert sorted(week) == [0, 1, 2, 3, 4, 5]  # Sunday (6) closed, not the library's Sunday below
    assert (week[1][1].hour, week[4][1].hour) == (21, 14)
    assert opening_hours("<html><body>nothing</body></html>", "Opening hours — Museum") == {}
