import asyncio
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from partylinks.config import HttpSettings, Settings
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent
from partylinks.scrapers.batsheva import BatshevaScraper, BatshevaSettings, parse_row, parse_show, schedule_rows

FIXTURES = Path(__file__).parent / "fixtures" / "batsheva"
TZ = "Asia/Jerusalem"
SITE = "https://batsheva.co.il"
PROD = Settings().sources["batsheva"]  # the production block
TODAY = date(2026, 12, 2)


def settings() -> BatshevaSettings:
    return BatshevaSettings.model_validate(PROD)


def page(name: str = "schedule.html") -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def rows(name: str = "schedule.html") -> dict[str, dict[str, Any]]:
    return {r["id"]: r for r in schedule_rows(page(name), TODAY)}


def event(run_id: str, name: str = "schedule.html", show: dict[str, Any] | None = None) -> ScrapedEvent:
    parsed = parse_row(rows(name)[run_id], show or {}, settings(), TZ)
    assert parsed is not None, run_id
    return parsed


def enrich(e: ScrapedEvent) -> ScrapedEvent:
    config = Settings()
    enriched = Enricher(config.enrichment, config.timezone).enrich(e)
    assert enriched is not None
    return enriched


def test_schedule_rows_date_each_row_and_roll_the_year():
    found = rows()
    assert len(found) == 7
    assert found["5327"]["date"] == date(2026, 12, 2) and found["5327"]["hour"] == (20, 30)
    assert found["5338"]["date"] == date(2027, 1, 3)  # January after December: the next year
    assert found["5325"]["date"] == date(2027, 5, 6)
    assert found["5338"]["title"] == "ZŌ (קאסט זאנה)"


def test_own_box_office_row_links_the_smarticket_event():
    e = event("5327")
    assert e.title == "טאבולה ראסה"
    assert e.start_at == datetime(2026, 12, 2, 20, 30, tzinfo=ZoneInfo(TZ))
    assert str(e.url) == f"{SITE}/tickets/?event_id=5327"
    assert e.extra["purchase_url"] == "https://batsheva.smarticket.co.il/event/5327"
    assert (e.venue_name, e.address, e.city) == ("אולם אריסון", "סעדיה גאון 7", "תל אביב")
    assert e.latitude and e.longitude
    assert e.country is None and e.time_zone is None
    assert "dance" in enrich(e).genres
    assert "live_show" not in enrich(e).genres  # "מופעים בארץ" is no label


def test_hall_box_office_row_keeps_its_link():
    e = event("5148")
    assert e.extra["purchase_url"] == "https://www.eventer.co.il/rpz3f"
    assert "/repertory/" in str(e.url)
    assert e.city == "תל אביב" and e.venue_name == "ביתן 1, אקספו תל אביב"


def test_row_not_on_sale_yet_is_still_an_event():
    e = event("5323")
    assert e.extra["purchase_url"] is None
    assert e.city == "ירושלים"
    assert not e.tickets and e.min_price is None


def test_family_row_is_kids_and_dance():
    genres = enrich(event("5347")).genres
    assert {"dance", "kids"} <= set(genres)


def test_every_row_gets_a_site_genre_and_a_city():
    for run_id, row in rows().items():
        e = parse_row(row, {}, settings(), TZ)
        assert e is not None and e.city, run_id
        assert enrich(e).genres, run_id


def test_repertory_page_gives_picture_text_and_length():
    show = parse_show(page("repertory.html"))
    assert show["image"] == f"{SITE}/wp-content/uploads/2026/08/GZ-BM-102-scaled.jpg"
    assert show["minutes"] == 75
    assert "שלוש יצירות אייקוניות" in show["description"]
    e = event("5327", show=show)
    assert e.end_at is not None and e.start_at is not None and e.end_at - e.start_at == timedelta(minutes=75)
    assert e.images == [show["image"]]


def test_tour_abroad_has_country_zone_and_town():
    found = rows("schedule-abroad.html")
    madrid = parse_row(found["5226"], {}, settings(), TZ)
    assert madrid is not None
    assert (madrid.country, madrid.time_zone, madrid.city) == ("ES", "Europe/Madrid", "Madrid")
    assert madrid.venue_name == "Teatros del Canal"
    assert madrid.start_at == datetime(2026, 10, 15, 20, 0, tzinfo=ZoneInfo("Europe/Madrid"))
    assert madrid.extra["category"] == 'מופעים בחו"ל'  # the site's unescaped quote, mended
    assert madrid.source_genres == ["מחול"]
    vienna = next(e for r in found.values() if (e := parse_row(r, {}, settings(), TZ)) and e.country == "AT")
    assert vienna.city == "St. Pölten" and vienna.time_zone == "Europe/Vienna"


def test_a_zero_without_a_free_word_is_no_price():
    row = dict(rows()["5327"], row_text="טאבולה ראסה 0 ₪ כרטיסים")
    e = parse_row(row, {}, settings(), TZ)
    assert e is not None and not e.tickets and e.min_price is None
    assert enrich(e).has_free_entry is False


def test_a_free_word_makes_it_free():
    row = dict(rows()["5347"], row_text="חג של מחול לכל המשפחה - כניסה חופשית")
    e = parse_row(row, {}, settings(), TZ)
    assert e is not None and e.tickets and e.tickets[0].is_free
    assert enrich(e).has_free_entry is True


def test_empty_schedule_gives_no_rows():
    empty = '<table class="table-events"><tr class="mobile-hide header"><th>תאריך</th></tr></table>'
    assert schedule_rows(empty, TODAY) == []


def test_changed_schema_rows():
    html = page().replace('data-run-id="5327" ', "")  # an older page had no run ids
    first = schedule_rows(html, TODAY)[0]
    e = parse_row(first, {}, settings(), TZ)
    assert e is not None and e.source_event_id == "טאבולה ראסה:2026-12-02:2030"
    # a month name we do not know, and a row without an hour, are skipped
    assert all(r["id"] != "5148" for r in schedule_rows(page().replace("</span> דצמבר", "</span> Dezember"), TODAY))
    assert parse_row(dict(rows()["5148"], hour=None), {}, settings(), TZ) is None


def test_unknown_israeli_place_reads_its_town():
    e = parse_row(dict(rows()["5148"], location="היכל התרבות נתניה"), {}, settings(), TZ)
    assert e is not None and e.city == "נתניה" and e.venue_name == "היכל התרבות נתניה"


def _future_page() -> str:
    year = datetime.now(ZoneInfo(TZ)).year
    return page().replace('label="2027"', f'label="{year + 2}"').replace('label="2026"', f'label="{year + 1}"')


def test_scrape_reads_the_schedule_and_each_show_once():
    listing = _future_page()
    repertory = page("repertory.html")
    asked: list[str] = []

    async def get_text(url: str, **_: Any) -> str:
        asked.append(url)
        if url == f"{SITE}/schedule/":
            return listing
        if "%d7%90%d7%a0%d7%90%d7%a4%d7%90%d7%96%d7%94" in url:  # Anafaza's page fails: its row is kept
            raise RuntimeError("boom")
        return repertory

    scraper = BatshevaScraper(settings(), HttpSettings(), TZ)
    scraper.get_text = get_text  # type: ignore[method-assign]

    async def run() -> list[ScrapedEvent]:
        return [e async for e in scraper.events()]

    events = asyncio.run(run())
    assert len(events) == 7
    assert asked[0] == f"{SITE}/schedule/"
    assert len(asked) == len(set(asked)) == 1 + 4  # the schedule + one page per show
    anafaza = next(e for e in events if e.title == "אנאפאזה")
    assert anafaza.images == [] and anafaza.extra["purchase_url"]


def test_page_without_the_table_fails():
    async def get_text(url: str, **_: Any) -> str:
        return "<html><body>maintenance</body></html>"

    scraper = BatshevaScraper(settings(), HttpSettings(), TZ)
    scraper.get_text = get_text  # type: ignore[method-assign]

    async def run() -> list[ScrapedEvent]:
        return [e async for e in scraper.scrape()]

    with pytest.raises(ValueError):
        asyncio.run(run())
