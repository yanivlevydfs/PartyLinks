import asyncio
import copy
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from partylinks.config import HttpSettings, Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.liebling import (
    LieblingScraper,
    LieblingSettings,
    is_english_twin,
    parse_event,
    sitemap_slugs,
    warmup_events,
)

FIXTURES = Path(__file__).parent / "fixtures" / "liebling"
TZ = "Asia/Jerusalem"
SITE = "https://www.lieblinghaus.org"
PROD = Settings().sources["liebling"]  # the production block


def settings() -> LieblingSettings:
    return LieblingSettings.model_validate(PROD)


def listing_html() -> str:
    return (FIXTURES / "events.html").read_text(encoding="utf-8")


def rows() -> dict[str, dict[str, Any]]:
    return {r["slug"]: r for r in warmup_events(listing_html())}


def event(slug: str):
    parsed = parse_event(rows()[slug], settings(), TZ)
    assert parsed is not None, slug
    return parsed


def page_of(events: list[dict[str, Any]]) -> str:
    blob = json.dumps({"appsWarmupData": {"app": {"w": {"events": {"events": events}}}}}, ensure_ascii=False)
    return f'<html><script type="application/json" id="wix-warmup-data">{blob}</script></html>'


def test_warmup_events_reads_every_widget_once():
    slugs = [r["slug"] for r in warmup_events(listing_html())]
    assert len(slugs) == len(set(slugs)) == 9  # widget a's last event is repeated in widget b
    assert warmup_events("<html>no data</html>") == []


def test_ticketed_event_at_the_house():
    talk = event("1612heb")
    assert talk.title == "המכנה המשותף III :תרבות נגד חרם"
    assert talk.start_at is not None and talk.start_at.isoformat() == "2026-12-16T19:00:00+02:00"
    assert talk.end_at is not None and talk.end_at.isoformat() == "2026-12-16T21:30:00+02:00"
    assert (talk.venue_name, talk.address, talk.city) == ("בית ליבלינג", "אידלסון 29", "תל אביב-יפו")
    assert talk.latitude == 32.073284 and talk.longitude == 34.770401
    assert str(talk.url) == f"{SITE}/event-details/1612heb"
    assert talk.extra["purchase_url"] == f"{SITE}/event-details/1612heb"
    assert talk.min_price == talk.max_price == 50
    assert [t.price for t in talk.tickets] == [50] and not talk.tickets[0].is_free
    assert talk.images and talk.images[0].startswith("https://static.wixstatic.com/media/")


def test_rsvp_is_free_registration():
    evening = event("1412heb")
    assert evening.tickets and evening.tickets[0].is_free
    assert evening.min_price is None


def test_zero_price_without_rsvp_is_no_price():
    row = copy.deepcopy(rows()["1612heb"])
    row["registration"]["ticketing"]["lowestTicketPrice"] = {"amount": "0.00", "currency": "ILS"}
    row["registration"]["ticketing"]["highestTicketPrice"] = {"amount": "0.00", "currency": "ILS"}
    parsed = parse_event(row, settings(), TZ)
    assert parsed is not None
    assert parsed.tickets == [] and parsed.min_price is None and parsed.max_price is None


def test_school_of_the_city_workshop_links_to_its_shop():
    studio = event("stwdyw-ptwh-2026-12-05-10-00")
    assert studio.extra["purchase_url"].startswith("https://www.schoolofthecity.org/product-page/")
    assert "סדנה" in studio.source_genres
    assert studio.min_price == 40


def test_online_event_has_no_place():
    master = event("2812heb")
    assert master.venue_name == "zoom"
    assert master.address is None and master.city is None and master.latitude is None


def test_event_elsewhere_keeps_its_street():
    tour = event("threshold2511heb")
    assert tour.venue_name == tour.address == 'שדרות ח"ן & לטריס'
    assert tour.city == "תל אביב-יפו"
    assert "סיור מודרך" in tour.source_genres


def test_undated_course_is_skipped():
    course = rows()["gynh-bbyt-sdnh-lhqlwt-bytyt-6-mpgsym-ymy-slysy-18-30-20-00"]
    assert parse_event(course, settings(), TZ) is None
    cancelled = copy.deepcopy(rows()["1612heb"])
    cancelled["status"] = 3
    assert parse_event(cancelled, settings(), TZ) is None


def test_every_event_gets_a_site_genre():
    config = Settings()
    enricher = Enricher(config.enrichment, config.timezone)
    for slug in (
        "1612heb",
        "1412heb",
        "stwdyw-ptwh-2026-12-05-10-00",
        "2812heb",
        "threshold2511heb",
        "urbantour1112heb",
    ):
        enriched = enricher.enrich(event(slug))
        assert enriched is not None and enriched.genres, slug
    tour = enricher.enrich(event("urbantour1112heb"))
    assert tour is not None and "tours" in tour.genres
    assert "mizrahi" not in tour.genres  # "עיר גנים ים-תיכונית" is a city, not music
    master = enricher.enrich(event("2812heb"))
    assert master is not None and "online" in master.genres


def test_sitemap_slugs_skip_old_pages_and_past_slug_dates():
    xml = (FIXTURES / "event-pages-sitemap.xml").read_text(encoding="utf-8")
    slugs = sitemap_slugs(xml, date(2026, 8, 4), date(2026, 12, 2))
    assert "terrazzo208" not in slugs  # modified in 2025
    assert "stwdyw-ptwh-2026-10-31-10-00" not in slugs  # its slug date is past
    assert {"161heb", "161eng", "1612heb", "zylwm-nqb-qamerah-wobeseqwrah-2026-12-18-10-00"} <= set(slugs)
    assert is_english_twin("161eng", slugs) and not is_english_twin("161heb", slugs)


def _shifted(row: dict[str, Any], start: datetime, slug: str | None = None) -> dict[str, Any]:
    row = copy.deepcopy(row)
    config = row["scheduling"]["config"]
    old = datetime.fromisoformat(config["startDate"])
    for key in ("startDate", "endDate"):
        if config.get(key):
            moment = datetime.fromisoformat(config[key]) - old + start
            config[key] = moment.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    if slug:
        row["slug"] = slug
        row["id"] = f"id-{slug}"
    return row


def test_scrape_reads_the_listing_then_new_sitemap_pages():
    now = datetime.now(ZoneInfo("UTC")).replace(microsecond=0)
    soon = now + timedelta(days=10)
    listed = rows()
    listing = page_of([_shifted(listed["1612heb"], soon), _shifted(listed["1612eng"], soon)])
    recent = (now - timedelta(days=3)).date().isoformat()
    xml = "".join(
        f"<url><loc>{SITE}/event-details/{slug}</loc><lastmod>{recent}</lastmod></url>"
        for slug in ("1612heb", "1612eng", "161heb", "161eng", "fresh1", f"old-{now.date() - timedelta(days=5)}-10-00")
    )
    tour = _shifted(listed["urbantour1112heb"], now + timedelta(days=40), slug="161heb")
    pages = {
        f"{SITE}/events": listing,
        f"{SITE}/event-pages-sitemap.xml": xml,
        f"{SITE}/event-details/161heb": page_of([tour]),
    }
    asked: list[str] = []

    async def get_text(url: str, **_: Any) -> str:
        asked.append(url)
        return pages[url]

    scraper = LieblingScraper(settings(), HttpSettings(), TZ)
    scraper.get_text = get_text  # type: ignore[method-assign]
    scraper.fresh_ids = frozenset({"fresh1"})

    async def run() -> list[Any]:
        return [e async for e in scraper.events()]

    events = asyncio.run(run())
    urls = sorted(str(e.url) for e in events)
    assert urls == [f"{SITE}/event-details/1612heb", f"{SITE}/event-details/161heb"]  # English twins skipped
    # listed pages, English twins, fresh pages and past-dated slugs are not fetched
    assert asked == [f"{SITE}/events", f"{SITE}/event-pages-sitemap.xml", f"{SITE}/event-details/161heb"]
    assert scraper.fresh_skipped == 1
