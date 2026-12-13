"""Ba-Li (ba-li.co.il): real pages of 13.12.2026: the home page, a show's page (Новогодний джаз: five performances,
one sold out), a stand-up tour, the Dead Sea festival's hotel packages and an ended show without a schedule."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.bali import BaliSettings, event_ids, linked_id, parse_day, parse_page

FIXTURES = Path(__file__).parent / "fixtures" / "bali"
TZ = "Asia/Jerusalem"
CONFIG = Settings()
SETTINGS = BaliSettings.model_validate(CONFIG.sources["bali"])
TODAY = date(2026, 12, 13)
JAZZ = "https://ba-li.co.il/ru/event/1350"


def _page(name: str, url: str = JAZZ, today: date = TODAY):
    return parse_page((FIXTURES / name).read_text(encoding="utf-8"), url, SETTINGS, TZ, today)


def test_home_page_lists_the_shows() -> None:
    ids = event_ids((FIXTURES / "home.html").read_text(encoding="utf-8"))
    assert len(ids) == 24 and "1350" in ids and "1329" in ids
    assert event_ids("") == []


def test_show_page_one_event_per_performance() -> None:
    events = _page("event_jazz.html")
    assert [e.source_event_id for e in events] == ["4440", "4443", "4437", "4431", "4434"]
    ashdod, motzkin, _, petah_tikva, ashkelon = events
    assert ashdod.title == "Новогодний джаз" and ashdod.start_at is not None
    assert ashdod.start_at.isoformat() == "2026-12-24T20:30:00+02:00" and ashdod.time_known
    assert (ashdod.venue_name, ashdod.city) == ("בית יד לבנים אשדוד", "אשדוד")
    assert (ashdod.latitude, ashdod.longitude) == (31.7925953, 34.6372901)  # OSM, not the site's own point
    assert ashdod.min_price == Decimal(130) and [t.price for t in ashdod.tickets] == [Decimal(130)]
    assert not ashdod.is_sold_out and ashdod.extra == {"purchase_url": JAZZ, "show_id": "1350"}
    assert ashdod.url.unicode_string() == JAZZ and ashdod.end_at is None  # enrichment's end rule
    assert ashdod.description is not None and "Big Zbang" in ashdod.description
    assert ashdod.images == []  # robots.txt disallows the site's picture folder
    assert (motzkin.city, motzkin.venue_name) == ("קריית מוצקין", "היכל התיאטרון קריית מוצקין")
    assert petah_tikva.is_sold_out and petah_tikva.min_price is None and petah_tikva.tickets == []
    assert petah_tikva.address == "אריה בראון 3, פתח תקווה" and petah_tikva.latitude is None  # geocoded
    assert ashkelon.start_at is not None and ashkelon.start_at.date() == date(2026, 12, 30)
    assert not ashkelon.is_sold_out and ashkelon.min_price == Decimal(110)
    enriched = Enricher(CONFIG.enrichment, TZ).enrich(ashdod)
    assert enriched is not None and {"live_show", "jazz"} <= set(enriched.genres)


def test_entertainment_category_and_title_words() -> None:
    events = _page("event_standup.html", "https://ba-li.co.il/ru/event/1329")
    first = events[0]
    assert first.start_at is not None and first.start_at.isoformat() == "2026-12-13T20:00:00+02:00"
    assert (first.venue_name, first.city) == ("תמוז בית המוזיקה", "באר שבע")
    assert first.source_genres == ["מופע", "סטנדאפ"]
    enriched = Enricher(CONFIG.enrichment, TZ).enrich(first)
    assert enriched is not None and "stand_up" in enriched.genres
    assert {e.city for e in events} == {"באר שבע", "חיפה", "נתניה", "ראשון לציון", "אשדוד"}


def test_past_performances_and_hotel_packages_are_left_out() -> None:
    assert [e.source_event_id for e in _page("event_jazz.html", today=date(2026, 12, 28))] == ["4431", "4434"]
    assert _page("event_packages.html", "https://ba-li.co.il/ru/event/1310") == []  # rooms, not performances
    assert _page("event_ended.html", "https://ba-li.co.il/ru/event/1129") == []  # no schedule


def test_year_from_the_weekday() -> None:
    start, known = parse_day("05 Mar Friday 20:00", TODAY) or (None, False)
    assert start is not None and start.isoformat() == "2027-03-05T20:00:00" and known
    assert parse_day("05 Mar Monday 20:00", TODAY) is None  # no year puts it on a Monday
    assert parse_day("10 Dec Thursday 20:00", TODAY) is None  # past: never moved to next year
    assert parse_day("24 дек Четверг 20:30", TODAY) == (parse_day("24 Dec Thursday 20:30", TODAY))
    assert parse_day("", TODAY) is None and parse_day("31 Feb Friday", TODAY) is None


def test_a_bare_zero_is_no_price() -> None:
    html = (FIXTURES / "event_jazz.html").read_text(encoding="utf-8").replace("₪130", "₪0", 1)
    ashdod = parse_page(html, JAZZ, SETTINGS, TZ, TODAY)[0]
    assert ashdod.min_price is None and ashdod.tickets == []


def test_links_from_other_sources() -> None:
    assert linked_id("https://ba-li.co.il/ru/event/1350") == "1350"
    assert linked_id("https://www.ba-li.co.il/event/1078?utm=x") == "1078"
    assert linked_id("https://ba-li.co.il/ru/home") is None and linked_id("https://ogo.co.il/event/12") is None


def test_changed_schema_page() -> None:
    assert parse_page("<html><body><h1>x</h1></body></html>", JAZZ, SETTINGS, TZ, TODAY) == []
