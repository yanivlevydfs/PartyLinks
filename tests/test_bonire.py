"""Bonire: the category grid's JSON, a movie page's screenings and an event page's JSON-LD, on trimmed
real answers (26.11.2026)."""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.bonire import BonireSettings, grid_events, locale_url, page_events, wall_clock

FIXTURES = Path(__file__).parent / "fixtures" / "bonire"
TZ = "Asia/Jerusalem"
SETTINGS = BonireSettings(cron="7 2,14 * * *")


def _rows() -> dict[str, dict[str, Any]]:
    grid = json.loads((FIXTURES / "grid.json").read_text(encoding="utf-8"))
    return {item["data"]["id"]: item["data"] for item in grid["items"]}


def _page(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_party_from_the_grid() -> None:
    row = _rows()["5846f26c-536e-495b-a48c-e8d840fb934d"]
    (event,) = grid_events(row, {"parties", "music"}, {}, SETTINGS, TZ)
    assert event.title == "Lushi"
    assert event.start_at is not None and event.start_at.isoformat() == "2026-11-26T00:00:00+02:00"
    assert event.venue_name and event.city
    assert event.latitude is not None and event.longitude is not None
    assert "מסיבות" in event.source_genres and "מוזיקה" in event.source_genres
    assert event.extra["purchase_url"] == row["ticketUrl"]
    assert event.images and all(i.startswith("https://bonire.live/api/images/") for i in event.images)
    assert event.artists
    assert str(event.url) == "https://bonire.live/he/event/e-5846f26c-536e-495b-a48c-e8d840fb934d"


def test_sitemap_url_is_the_event_page() -> None:
    row = _rows()["5846f26c-536e-495b-a48c-e8d840fb934d"]
    page = "https://bonire.live/he/event/lushi-5846f26c-536e-495b-a48c-e8d840fb934d"
    (event,) = grid_events(row, {"parties"}, {row["id"]: page}, SETTINGS, TZ)
    assert str(event.url) == page


def test_show_gives_one_event_per_date_on_its_show_page() -> None:
    row = _rows()["12d753a0-cee4-4608-9f93-ea9f090c8308"]
    events = grid_events(row, {"kids"}, {}, SETTINGS, TZ)
    assert [e.source_event_id for e in events] == [o["id"] for o in row["occurrences"]]
    route = row["showRoute"]
    assert all(str(e.url) == f"https://bonire.live/he/show/{route['slug']}-{route['publicId']}" for e in events)
    assert all(e.end_at is None for e in events)  # a show's run end is no date's end
    assert "ילדים" in events[0].source_genres


def test_exhibition_keeps_its_run_end_and_free_entry_is_price_zero() -> None:
    rows = _rows()
    (exhibition,) = grid_events(rows["5d7cc577-cb05-4bc7-afe4-491cd5e73682"], {"exhibitions"}, {}, SETTINGS, TZ)
    assert exhibition.end_at is not None and exhibition.start_at is not None and exhibition.end_at > exhibition.start_at
    assert "תערוכות" in exhibition.source_genres
    (free,) = grid_events(rows["b52a4c96-9b4e-497a-9d11-64604385ae92"], {"exhibitions"}, {}, SETTINGS, TZ)
    assert free.min_price == Decimal(0)


def test_movie_page_screenings() -> None:
    url = "https://bonire.live/he/movie/vagabond-004e40014170"
    events = page_events(_page("movie.html"), url, SETTINGS, TZ)
    assert events
    first = events[0]
    assert first.title == "עוברת אורח"
    assert first.source_event_id == "f05fe26d-ee88-4439-b5a2-e30d700141f7"
    assert first.start_at is not None and first.start_at.isoformat() == "2026-12-03T21:00:00+02:00"
    assert first.end_at is not None and first.end_at.isoformat() == "2026-12-03T22:46:00+02:00"
    assert first.venue_name == "בית רדיקל" and first.city == "תל אביב"
    assert first.latitude is not None
    assert str(first.url) == url
    assert first.extra["purchase_url"] == "https://radical.org.il/product/vagabond/"
    assert first.min_price == Decimal(40)
    assert "קולנוע" in first.source_genres


def test_event_page() -> None:
    url = "https://bonire.live/he/event/adam-ten-darco-roots-reading-3-d9c30042-e7b2-4972-b6c3-817c1fd394ac"
    (event,) = page_events(_page("event.html"), url, SETTINGS, TZ)
    assert event.source_event_id == "d9c30042-e7b2-4972-b6c3-817c1fd394ac"
    assert event.title == "Adam Ten • Darco | Reading 3 | 27.11"
    assert event.start_at is not None and event.start_at.isoformat() == "2026-11-27T23:00:00+02:00"
    assert event.venue_name == "Reading 3" and event.city == "תל אביב"
    assert event.extra["purchase_url"] == "https://muzi.co.il/event/adam-ten-darco-reading-3/"
    assert event.min_price == Decimal(199) and event.max_price == Decimal(530)
    assert event.artists == ["אדם טן", "Darco"]
    assert "מוזיקה" in event.source_genres


def test_hour_24_is_read_by_its_offset() -> None:
    # bonire.live, 10.12.2026: a screening 22:45 on the 10th to 00:18; then the next one at midnight (after 23:55).
    start, timed = wall_clock("2026-12-10T22:45:00+02:00", TZ)
    end, _ = wall_clock("2026-12-11T24:18:00+26:00", TZ)
    assert timed and start is not None and end is not None
    assert end.isoformat() == "2026-12-11T00:18:00+02:00" and end - start == timedelta(hours=1, minutes=33)
    midnight, _ = wall_clock("2026-12-11T24:00:00+26:00", TZ)
    assert midnight is not None and midnight.isoformat() == "2026-12-11T00:00:00+02:00"
    plain, _ = wall_clock("2026-12-11T01:03:00+02:00", TZ)  # a normal offset is unchanged
    assert plain is not None and plain.isoformat() == "2026-12-11T01:03:00+02:00"
    no_offset, _ = wall_clock("2026-12-11T20:00", TZ)  # no offset: the wall clock in the zone
    assert no_offset is not None and no_offset.isoformat() == "2026-12-11T20:00:00+02:00"
    day, timed = wall_clock("2026-12-01", TZ)
    assert not timed and day is not None and day.date().isoformat() == "2026-12-01"
    assert wall_clock("soon", TZ) == (None, False)


def test_locale_copies_fold_to_the_hebrew_page() -> None:
    for url in (
        "https://bonire.live/artist/x-1",
        "https://bonire.live/ru/artist/x-1",
        "https://bonire.live/he/artist/x-1",
    ):
        assert locale_url(url, SETTINGS) == "https://bonire.live/he/artist/x-1"


def test_enrichment_gives_site_genres() -> None:
    enricher = Enricher(Settings().enrichment, TZ)
    rows = _rows()
    events = [
        *grid_events(rows["5846f26c-536e-495b-a48c-e8d840fb934d"], {"parties"}, {}, SETTINGS, TZ),
        *page_events(_page("movie.html"), "https://bonire.live/he/movie/vagabond-004e40014170", SETTINGS, TZ),
    ]
    for event in events:
        enriched = enricher.enrich(event)
        assert enriched is not None and enriched.genres, event.title


def test_a_zero_price_without_price_is_free_is_no_price() -> None:
    """The guide's 0 is "no price": 96 of its "free" dates were paid at the seller (29.11.2026)."""
    row = _rows()["5846f26c-536e-495b-a48c-e8d840fb934d"]

    def priced(**fields: Any) -> dict[str, Any]:  # an occurrence's own fields win over the row's
        return row | fields | {"occurrences": [o | fields for o in row.get("occurrences") or []]}

    (event,) = grid_events(priced(priceMinAmount=0, priceMaxAmount=0, priceIsFree=False), {"parties"}, {}, SETTINGS, TZ)
    assert event.min_price is None and event.max_price is None
    (free,) = grid_events(priced(priceMinAmount=0, priceMaxAmount=0, priceIsFree=True), {"parties"}, {}, SETTINGS, TZ)
    assert free.min_price == Decimal(0)


def test_a_sites_own_card_or_logo_is_not_artwork() -> None:
    """OGO's afisha-og.jpg and SVG logos came in as artwork (29.11.2026)."""
    row = _rows()["5846f26c-536e-495b-a48c-e8d840fb934d"]
    urls = ["https://www.ogo.co.il/images/afisha-og.jpg", "https://cdn.x/logo.svg", "/api/images/real.jpg"]
    (event,) = grid_events(row | {"imageUrls": urls}, {"parties"}, {}, SETTINGS, TZ)
    assert [str(i) for i in event.images] == ["https://bonire.live/api/images/real.jpg"]


def test_pass_3_reads_pages_a_chunk_at_a_time_and_skips_events_read_since_a_cut_run() -> None:
    # 29.11.2026: ~10,000 pages read before any of their events, ~3 h, and deploys cut every run since 26.11.
    import asyncio

    from partylinks.config import HttpSettings
    from partylinks.scrapers.bonire import BonireScraper

    ids = [f"{n:08d}-0000-4000-8000-000000000000" for n in range(1, 6)]
    site = "https://bonire.live"
    artists = [f"{site}/he/artist/a{n}" for n in range(3)]
    texts = {
        f"{site}/sitemap.xml": f"<loc>{site}/sitemap/artists.xml</loc><loc>{site}/sitemap/events-music.xml</loc>",
        f"{site}/sitemap/artists.xml": "".join(f"<loc>{u}</loc>" for u in artists),
        f"{site}/sitemap/events-music.xml": f"<loc>{site}/he/event/x-{ids[0]}</loc>",
        artists[0]: f'<a href="/he/event/a-{ids[1]}"></a><a href="/he/event/b-{ids[0]}"></a>',
        artists[1]: f'<a href="/he/event/c-{ids[2]}"></a>',
        artists[2]: f'<a href="/he/event/d-{ids[3]}"></a><a href="/he/event/e-{ids[4]}"></a>',
    }
    asked: list[str] = []
    scraper = BonireScraper(
        BonireSettings(cron="7 2,14 * * *", categories={}, page_sitemaps=["artists"], pages_per_chunk=2),
        HttpSettings(),
        TZ,
    )
    scraper.fresh_ids = frozenset({ids[3]})  # read since the run a deploy cut

    async def fake_get_text(url: str, **_: object) -> str:
        asked.append(url)
        return texts.get(url, "")

    scraper.get_text = fake_get_text  # type: ignore[method-assign]
    scraper.optional = lambda _what, coro: coro  # type: ignore[method-assign, assignment]

    async def run() -> None:
        async for _ in scraper.scrape():
            pass

    asyncio.run(run())
    event_pages = [u for u in asked if "/event/" in u]
    # The sitemap's event first; then pages 1-2 and their events, then page 3 and its new one (ids[3] skipped).
    assert event_pages[0].endswith(ids[0])
    assert asked.index(artists[1]) < asked.index(f"{site}/he/event/e-{ids[1]}") < asked.index(artists[2])
    assert any(u.endswith(ids[4]) for u in event_pages) and not any(u.endswith(ids[3]) for u in event_pages)
    assert sum(u.endswith(ids[0]) for u in event_pages) == 1  # each event page once
    assert scraper.fresh_skipped == 1
