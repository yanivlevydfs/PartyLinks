"""An event page's place in the site (partylinks.event_hubs): its landing pages, breadcrumb, schema type, answer."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from partylinks.db import EventRow
from partylinks.event_hubs import answer, breadcrumbs, event_type, hubs
from tests.test_storage_api import event, seed, settings_for


def test_an_event_page_links_its_city_genre_and_country_pages(tmp_path: Path) -> None:
    from partylinks.seo import event_jsonld, event_page

    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [event(e, future + timedelta(hours=i), venue_name="Barby") for i, e in enumerate("abcd")])
    with db.session() as session:
        row = session.get(EventRow, "test:a")
        assert row and row.city == "תל אביב" and "techno" in row.genres
        links = dict(hubs(session, settings, "he", row))
        # Most specific first: techno in Tel Aviv, its umbrella there, Tel Aviv, then techno in Israel.
        assert list(links)[:3] == ["/city/tel-aviv/techno", "/city/tel-aviv/electronic", "/city/tel-aviv"]
        assert links["/city/tel-aviv/techno"] == "טכנו בתל אביב" and "/genre/techno" in links
        assert breadcrumbs(session, settings, "he", row) == [
            ("תל אביב", "/city/tel-aviv"),
            ("טכנו בתל אביב", "/city/tel-aviv/techno"),
        ]
        page = event_page(session, settings, "he", "test:a")
        assert page and 'href="/city/tel-aviv/techno"' in page.body and "תל אביב" in page.title
        crumb = next(d for d in page.jsonld if d.get("@type") == "BreadcrumbList")
        assert [i["name"] for i in crumb["itemListElement"]] == ["SPOTX", "תל אביב", "טכנו בתל אביב", "Techno night a"]
        # The answer an engine quotes: what, where, when, price.
        lead = answer(row, settings, "he")
        assert lead.startswith("Techno night a (טכנו) מתקיים בBarby, תל אביב ב") and page.body.count(lead) == 1
        assert event_jsonld(row, settings)["@type"] == "MusicEvent"
        json.dumps(page.jsonld, ensure_ascii=False)


def test_the_schema_type_follows_the_category(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    db = seed(settings, [event("a", datetime.now(UTC) + timedelta(days=2))])
    with db.session() as session:
        row = session.get(EventRow, "test:a")
        assert row
        for genres, kind in (
            (["stand_up"], "ComedyEvent"), (["musicals"], "TheaterEvent"), (["kids", "live_show"], "ChildrensEvent"),
            (["psytrance"], "MusicEvent"), (["festival", "techno"], "Festival"), (["cinema"], "ScreeningEvent"),
            (["lectures"], "EducationEvent"), ([], "Event"),
        ):  # fmt: skip
            row.genres, row.lineup = genres, []
            assert event_type(row, settings) == kind, genres
        row.lineup = ["Someone"]
        assert event_type(row, settings) == "MusicEvent"  # a lineup, no category: music


def test_no_link_to_a_page_that_does_not_exist(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    db = seed(settings, [event("a", datetime.now(UTC) + timedelta(days=2), venue_name="Barby")])
    with db.session() as session:  # one techno event: below genre_page_min, no techno pages
        row = session.get(EventRow, "test:a")
        assert row
        paths = [p for p, _ in hubs(session, settings, "he", row)]
        assert not any("techno" in p for p in paths)
        assert all(not p.startswith("/city/") or p.count("/") == 2 for p in paths)


def test_a_venue_named_after_its_town_says_the_town_once(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    db = seed(settings, [event("a", datetime.now(UTC) + timedelta(days=2), venue_name="L1 תל אביב")])
    with db.session() as session:
        row = session.get(EventRow, "test:a")
        assert row and row.city == "תל אביב"
        lead = answer(row, settings, "he")
        assert "בL1 תל אביב ב" in lead and "תל אביב, תל אביב" not in lead


def test_a_holiday_genre_only_near_its_holiday(tmp_path: Path) -> None:
    from partylinks.enrichment import Enricher

    settings = settings_for(tmp_path)
    enricher = Enricher(settings.enrichment, settings.timezone)
    november = event("a", datetime(2026, 11, 28, 20, tzinfo=UTC), title="אפטר טכנו בפורים")
    march = event("b", datetime(2027, 3, 20, 20, tzinfo=UTC), title="אפטר טכנו בפורים")
    assert "purim" not in enricher.genres_of(november)  # a party's name, months from Purim
    assert "purim" in enricher.genres_of(march)  # Purim 2027: 19-24 March
