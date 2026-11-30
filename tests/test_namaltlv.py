"""Tel Aviv Port: the events page's days + the REST posts -> one event per day, weekly hours, called-off days."""

from __future__ import annotations

import json
from datetime import date, time
from decimal import Decimal
from pathlib import Path

from partylinks.config import get_settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.namaltlv import (
    NamalTlvSettings,
    Post,
    called_off,
    clean_title,
    parse_listing,
    parse_row,
    slots,
    strip_boilerplate,
    text_clocks,
    weekly_hours,
)

FIX = Path(__file__).parent / "fixtures/namaltlv"
ROWS = {r["slug"]: r for r in json.loads((FIX / "events.json").read_text("utf-8"))}
TAGS = {t["id"]: t["name"] for t in json.loads((FIX / "event-tags.json").read_text("utf-8"))}
CARDS = parse_listing((FIX / "events.html").read_text("utf-8"))
S = NamalTlvSettings.model_validate(get_settings().sources["namaltlv"])
TZ = "Asia/Jerusalem"
TODAY = date(2026, 11, 30)


def _events(slug: str, media: dict[int, str] | None = None):
    return parse_row(ROWS[slug], CARDS, TAGS, media or {}, S, TZ, TODAY)


def _genres(event) -> list[str]:
    settings = get_settings()
    return Enricher(settings.enrichment, settings.timezone)._detect_genres(event)


def test_listing_gives_every_posts_days() -> None:
    assert len(CARDS) == 15
    card = CARDS["https://www.namal.co.il/events/hanuchrismes"]
    assert (card.first, card.last) == (date(2026, 12, 8), date(2026, 12, 10))
    assert CARDS["https://www.namal.co.il/events/siyur15-12"].last == date(2026, 12, 15)


def test_christmas_fair_one_event_a_day() -> None:
    events = _events("hanuchrismes")
    assert [e.start_at.isoformat() for e in events if e.start_at] == [
        "2026-12-08T16:00:00+02:00",
        "2026-12-09T16:00:00+02:00",
        "2026-12-10T16:00:00+02:00",
    ]
    e = events[0]
    assert e.source == "namaltlv" and e.source_event_id == "501679-2026-12-08"
    assert e.end_at is not None and e.end_at.isoformat() == "2026-12-08T21:00:00+02:00"
    assert e.title.startswith("אהרוני, מושיק רוט ואבי לוי") and e.url.unicode_string() == ROWS["hanuchrismes"]["link"]
    assert (e.venue_name, e.city, e.latitude, e.longitude) == ("נמל תל אביב", "תל אביב-יפו", 32.0972612, 34.7737655)
    assert e.address == "שוק הנמל, מבנה 12 נמל תל אביב"
    assert e.images and e.images[0].endswith("ללא-טקסט.jpg")  # the popup picture, not Yoast's site-wide photo
    assert e.tickets[0].is_free and e.min_price == Decimal(0)
    assert e.description and "לינק" not in e.description  # the WhatsApp-groups footer is gone
    genres = _genres(e)
    assert "christmas" in genres and "hanukkah" in genres


def test_weekly_hours_utc_start_and_text_end() -> None:
    # The candles: hours 14:00-20:00 (UTC start; the end is local) -> the text's 16:00–20:00.
    events = _events("hanuka")
    assert len(events) == 5 and events[0].start_at is not None
    assert events[0].start_at.isoformat() == "2026-12-06T16:00:00+02:00"
    assert events[0].end_at is not None and events[0].end_at.isoformat() == "2026-12-06T20:00:00+02:00"
    assert events[0].tickets and events[0].tickets[0].is_free  # "הכניסה וההשתתפות חופשיות"


def test_saturday_latin_dance_skips_the_called_off_day() -> None:
    days = [e.start_at.date() for e in _events("latin") if e.start_at]
    assert days == [date(2026, 12, 12), date(2026, 12, 19), date(2026, 12, 26)]  # 5.12 called off (rain)
    e = _events("latin")[0]
    assert e.start_at is not None and e.start_at.time() == time(15, 0)
    assert e.end_at is not None and e.end_at.time() == time(17, 0)  # the text's "17:00-15:00", right to left
    assert "latin_dance" in _genres(e)


def test_friday_yoga() -> None:
    events = _events("yoga", media={128568: "https://www.namal.co.il/wp-content/uploads/2022/05/yoga.jpg"})
    assert [e.start_at.isoformat() for e in events if e.start_at][:2] == [
        "2026-12-04T08:00:00+02:00",
        "2026-12-11T08:00:00+02:00",
    ]
    assert events[0].images == ["https://www.namal.co.il/wp-content/uploads/2022/05/yoga.jpg"]  # featured picture
    assert "yoga_wellness" in _genres(events[0])


def test_tour_time_from_its_title() -> None:
    [e] = _events("siyur15-12")
    assert e.start_at is not None and e.start_at.isoformat() == "2026-12-15T10:30:00+02:00" and e.end_at is None
    assert e.tickets[0].is_free  # "ההשתתפות ללא תשלום, בהרשמה מראש"
    assert "tours" in _genres(e)


def test_left_out() -> None:
    assert _events("minigolf") == []  # its text calls off 30.11-3.12, the rest of its span
    assert _events("sport") == []  # skip_slugs: the classes' umbrella
    for slug in ("coffee", "links", "mizraka"):  # long spans with no hours: promotions, a fountain's hours
        assert _events(slug) == []
    assert _events("over") == [] and _events("spot") == []  # past


def test_called_off_days() -> None:
    first, last = date(2026, 11, 15), date(2026, 12, 3)
    text = "בתאריכים 30.11-3.12 לא תתקים פעילות מיני גולף\nבתאריך 9.12 (יום ד') לא תתקיים פעילות, *במקרה של גשם"
    off = called_off(text, first, last)
    assert date(2026, 11, 30) in off and date(2026, 12, 3) in off and date(2026, 12, 9) in off
    assert date(2026, 11, 29) not in off
    assert called_off("ב 5.12 לא תתקיים הפעילות בשל הגשם הצפוי.", date(2026, 10, 31), date(2026, 12, 31)) == {
        date(2026, 12, 5)
    }
    assert called_off("*במקרה של גשם הפעילות תבוטל", first, last) == set()


def test_text_clocks() -> None:
    assert text_clocks("", "מתי? 6–10 בדצמבר 2026, 16:00–20:00") == (time(16), time(20), {})
    start, end, per_day = text_clocks("", "רביעי 10:00-21:30 10.12 חמישי 10:00-21:30 11.12 שישי 10:00-16:00")
    assert (start, end) == (time(10), time(21, 30)) and per_day[4] == (time(10), time(16))
    assert text_clocks("סיור | 15.12 ב10:30", "") == (time(10, 30), None, {})
    assert text_clocks("", "בלי שעה") == (None, None, {})


def test_slots_span_and_weekly() -> None:
    post = Post(id="1", url="u", title="t", text="", first=date(2026, 12, 1), last=date(2026, 12, 31))
    assert slots(post, 14, TODAY) == []  # a month with no hours
    weekly = weekly_hours([{"day": "6", "start_hour": "13:00", "end_hour": ""}], TZ, TODAY)
    assert weekly == {5: (time(15), None)}  # site day 6 = Saturday, 13:00 UTC = 15:00 in winter
    post.weekly = weekly
    assert [s.day for s in slots(post, 14, TODAY)][:2] == [date(2026, 12, 5), date(2026, 12, 12)]


def test_footer_alone_is_not_free() -> None:
    row = {**ROWS["siyur15-12"], "content": {"rendered": "<p>סיור.</p><p>💫כל הפעילויות בכניסה חופשית- לינק</p>"}}
    [e] = parse_row(row, CARDS, TAGS, {}, S, TZ, TODAY)
    assert e.tickets == [] and e.min_price is None


def test_titles_and_footer() -> None:
    assert clean_title("🎁 יריד יד2 ומתנות ב&quot;דה ספוט&quot; 🎁") == 'יריד יד2 ומתנות ב"דה ספוט"'
    assert clean_title("⭐נמל אחד- ים של אטקרציות") == "נמל אחד- ים של אטקרציות"
    assert strip_boilerplate("שורה\n💫כל הפעילויות בכניסה חופשית- לינק\nעוד", S.boilerplate_words) == "שורה\nעוד"
