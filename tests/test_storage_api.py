"""Persistence, retention and API against the test PostgreSQL database."""

from __future__ import annotations

import logging
import re
import time as clock
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from partylinks.api import create_app
from partylinks.config import Settings, get_settings
from partylinks.db import Database, EventRow, ImageRow, upsert_events
from partylinks.enrichment import Enricher
from partylinks.media import MediaStore
from partylinks.models import ScrapedEvent, TicketTier
from partylinks.retention import purge_expired


def settings_for(tmp_path: Path) -> Settings:
    return Settings(
        scheduler={"enabled": False},
        media={"download": False, "storage": "database"},
        geocoding={"enabled": True, "max_lookups_per_run": 0},  # never touch the network in tests
    )


def event(event_id: str, start: datetime, **extra: Any) -> ScrapedEvent:
    fields: dict[str, Any] = {
        "source": "test",
        "source_event_id": event_id,
        "url": f"https://example.com/{event_id}",
        "title": f"Techno night {event_id}",
        "start_at": start,
        "end_at": start + timedelta(hours=6),
        "address": "Tel Aviv-Yafo, Israel",
        "images": [f"https://example.com/{event_id}.jpg"],
        "tickets": [
            TicketTier(name="Free before 23:30", price=Decimal(0)),
            TicketTier(name="Entry", price=Decimal(80)),
        ],
    }
    return ScrapedEvent(**(fields | extra))


def seed(settings: Settings, events: list[ScrapedEvent]) -> Database:
    db = Database(settings.database.url)
    db.create_schema()
    enricher = Enricher(settings.enrichment, settings.timezone)
    with db.session() as session:
        upsert_events(session, [e for e in map(enricher.enrich, events) if e])
    return db


def test_retention_keeps_today_onwards_and_parties_still_in_progress(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    tz = ZoneInfo(settings.timezone)
    now = datetime.now(UTC)
    today = datetime.combine(now.astimezone(tz).date(), time.min, tzinfo=tz)
    db = seed(settings, [
        event("old", today - timedelta(days=4)),
        event("yesterday-show", today - timedelta(hours=3), end_at=today - timedelta(hours=1)),  # 21:00-23:00, over
        event("yesterday-no-end", today - timedelta(hours=3), end_at=None),  # the screenshot: no end time
        event("still-partying", now - timedelta(hours=3), end_at=now + timedelta(hours=3)),  # last night, still on
        event("season-listing", today - timedelta(days=20), end_at=now + timedelta(days=10)),  # far end date
        event("today", now + timedelta(hours=1), end_at=None),  # no end time, not started: kept
        event("started-4h-no-end", now - timedelta(hours=4), end_at=None),  # over after 3 hours (assumed_duration_hours)
        event("future", now + timedelta(days=2)),
    ])  # fmt: skip

    purge_expired(db, MediaStore(settings.media, db), settings.retention, settings.timezone)

    with db.session() as session:
        remaining = {row.id for row in session.query(EventRow)}
        assert session.query(ImageRow).count() == len(remaining)  # purged events' artwork rows go too
    # still-partying is current either way: started today, or last night and not over yet.
    assert remaining == {"test:still-partying", "test:today", "test:future"}


def test_a_name_found_only_in_a_description_is_marked(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    seed(settings, [
        event("u", future, title="Utopia Koh Phangan", artists=["Astrix"]),
        event("r", future, title="20 Years of Ritmo", description="Ritmo played with Astrix and Ace Ventura"),
    ])  # fmt: skip
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        items = client.get("/events", params={"q": "astrix"}).json()["items"]
        assert [(e["title"], e["in_text"]) for e in items] == [("Utopia Koh Phangan", False), ("20 Years of Ritmo", True)]
        items = client.get("/events", params={"q": "astrix tel aviv"}).json()["items"]
        assert not any(e["in_text"] for e in items)  # a place asked: its address match is what was asked


def test_api_filters_categories_and_stored_image(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [event("a", future), event("b", future, title="Hip hop night")])
    with db.session() as session:
        image = session.query(ImageRow).filter(ImageRow.event_id == "test:a").one()
        image.data, image.content_type, image.downloaded_at = b"\x89PNG", "image/png", datetime.now(UTC)
        image_id = image.id

    with TestClient(create_app(settings, start_scheduler=False)) as client:
        page = client.get("/events", params={"genre": "techno", "entry_type": "free_and_paid"}).json()
        assert [e["id"] for e in page["items"]] == ["test:a"]

        detail = client.get("/events/test:a").json()
        assert [t["kind"] for t in detail["tickets"]] == ["free", "paid"]
        assert detail["images"][0]["stored_url"] == f"/images/{image_id}"

        stored = client.get(f"/images/{image_id}")
        assert stored.status_code == 200 and stored.content == b"\x89PNG"

        categories = client.get("/categories").json()
        assert {"value": "free_and_paid", "events": 2} in categories["entry_types"]
        assert client.get("/sources").status_code == 200
        body = client.get("/ticket-sites").json()
        stores = body["stores"]
        assert body["total"] == 2  # real events, each once (not the sum of the stores' listings)
        assert stores and stores[0]["events"] > 0  # busiest first; enabled sources without events too, at 0
        assert {"goout", "airdrop"} <= {s["name"] for s in stores}
        assert not {"curated", "community"} & {s["name"] for s in stores}  # SPOTX's own lists are no store
        assert "חנויות הכרטיסים" in client.get("/stores").text


def test_seo_crawl_files_and_event_jsonld(tmp_path: Path) -> None:
    import json

    from partylinks.seo import event_jsonld

    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [event("a", future, title="Techno </script> night")])

    with db.session() as session:
        row = session.query(EventRow).one()
        data = event_jsonld(row, settings)
    assert data["@type"] == "Event" or data["@type"] == "MusicEvent"
    assert data["startDate"].endswith(("+02:00", "+03:00"))  # Israel time
    assert {o["price"] for o in data["offers"]} == {0.0, 80.0}
    assert data["location"]["address"]["addressCountry"] == "IL"
    # Google's recommended fields, from what we know: sale start or first seen, organizer (else the
    # venue), performer (the lineup, else the organizer), an end (else the event's day).
    assert all(o["validFrom"] for o in data["offers"]) and data["endDate"]
    assert data["organizer"]["name"] and data["organizer"]["url"].startswith("http")
    assert data["performer"] and all(p["name"] for p in data["performer"])
    # Google's Event rules: dates without microseconds,
    # availability InStock / SoldOut / PreOrder only.
    assert all("." not in o["validFrom"] for o in data["offers"])
    assert {o["availability"] for o in data["offers"]} <= {
        f"https://schema.org/{a}" for a in ("InStock", "SoldOut", "PreOrder")
    }
    # Nothing known: no made-up offer or logo image, and a description that doesn't repeat date or place.
    row.description, row.tickets, row.images, row.min_price, row.image_url = None, [], [], None, None
    bare = event_jsonld(row, settings)
    assert "offers" not in bare and "image" not in bare
    assert bare["description"].startswith(row.title) and str(future.year) not in bare["description"]
    json.dumps(data, ensure_ascii=False, default=str)

    with TestClient(create_app(settings, start_scheduler=False)) as client:
        robots = client.get("/robots.txt").text
        assert "Disallow: /admin" in robots and "Sitemap: http://localhost:8000/sitemap.xml" in robots
        assert "Disallow: /go/" in robots  # crawlers read our site, not the sellers' (the owner, 16.12.2026)
        index = client.get("/sitemap.xml").text
        # Israel's landing pages, then its events of the coming two weeks, then the rest.
        parts = re.findall(r"/sitemap-([^<]+)\.xml", index)
        assert "<sitemapindex" in index and parts[:2] == ["pages-1", "soon-1"] and "2" not in parts
        for gone in ("2", "0", "soon-2", "soon-0", "what-1", "soon", "-1"):
            assert client.get(f"/sitemap-{gone}.xml").status_code == 410, gone
        assert client.get("/event/party-2020-01-01-goout-0000").status_code == 410  # over and deleted: gone for good
        soon = client.get("/sitemap-soon-1.xml").text
        assert "/e/" in soon and "/event/" not in soon and "?lang=en</loc>" in soon  # short links
        for name in ("sitemap-pages-1", "sitemap-soon-1"):  # sitemaps.org's schema: its own tags alone, in its order
            xml = ElementTree.fromstring(client.get(f"/{name}.xml").content)
            ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
            assert xml.tag == f"{ns}urlset" and {e.tag for e in xml} == {f"{ns}url"}
            assert {tuple(e.tag for e in url) for url in xml} == {tuple(ns + t for t in ("loc", "lastmod", "changefreq", "priority"))}
        sitemap = client.get("/sitemap-pages-1.xml").text
        # Privacy and cookie policy: crawlable, and its contact comes from /site.
        assert "/privacy" in sitemap and "מדיניות פרטיות" in client.get("/privacy").text
        assert "/terms" in sitemap and "אינם אחראים" in client.get("/terms").text
        assert "email" in client.get("/site").json()["privacy"]
        assert "/partners" in sitemap and "שיתופי פעולה" in client.get("/partners").text
        assert "Contact us" in client.get("/contact?lang=en").text
        assert "Techno </script> night" in client.get("/llms.txt").text


def test_seo_landing_pages_with_live_faq(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    tz = ZoneInfo(settings.timezone)
    tonight = datetime.combine(datetime.now(tz).date(), time(23, 30), tzinfo=tz)
    # Free entry only (every ticket free): a 0 tier beside a paid one is "free + paid", not free (15f415d).
    free = [TicketTier(name="Free entry", price=Decimal(0))]
    seed(settings, [event(str(i), tonight + timedelta(days=i), tickets=free) for i in range(3)])

    app = create_app(settings, start_scheduler=False)
    with TestClient(app) as client:
        techno = client.get("/genre/techno")
        assert techno.status_code == 200 and '"FAQPage"' in techno.text
        assert (
            "כרגע יש 3 אירועים" in techno.text and "כן, 3 אירועים בכניסה חופשית" in techno.text
        )  # answers come from the listings
        assert client.get("/genre/karaoke").status_code == 410  # no events: no thin page
        assert "Techno night 0" in client.get("/tonight?lang=en").text
        assert "/genre/techno" in client.get("/sitemap-pages-1.xml").text and "/tonight" in client.get("/").text
        city = client.get("/city/tel-aviv")  # "Tel Aviv-Yafo, Israel" was stored as the canonical "תל אביב"
        assert city.status_code == 200 and "מה עושים בתל אביב" in city.text
        assert client.get("/city/haifa").status_code == 410
        assert client.get("/genre/techno/weekend").status_code in (200, 410)  # depends on today's weekday
        assert client.get("/genre/techno/someday").status_code == 410
        assert "/city/tel-aviv" in client.get("/sitemap-pages-1.xml").text
        # City x genre: its own page, linked from the city page (not the home page) and in the sitemap.
        city_techno = client.get("/city/tel-aviv/techno")
        assert city_techno.status_code == 200 and "טכנו בתל אביב" in city_techno.text and '"City"' in city_techno.text
        assert (
            'href="/city/tel-aviv/techno"' in city.text and "/city/tel-aviv/techno" in client.get("/sitemap-pages-1.xml").text
        )
        assert (
            client.get("/city/tel-aviv/karaoke").status_code == 410
            and client.get("/city/nowhere/techno").status_code == 410
        )
        assert client.get("/region/sharon").status_code == 410 and client.get("/abroad/greece").status_code == 410
        cheap = client.get("/price/under-50")  # the free events: a ticket up to 50
        assert (
            cheap.status_code == 200 and "אירועים עד ₪50" in cheap.text and 'href="/price/300-plus"' not in cheap.text
        )
        assert client.get("/price/300-plus").status_code == 410 and client.get("/price/cheap").status_code == 410
        key = settings.site.indexnow.key
        assert key and client.get(f"/{key}.txt").text == key and client.get("/llms.txt").status_code == 200
        info = client.get("/landing-info", params={"path": "/city/tel-aviv/techno", "lang": "en"}).json()
        assert (
            info["title"] == "Techno events in Tel Aviv"
            and {"path": "/city/tel-aviv", "label": "All events in Tel Aviv"} in info["links"]
        )
        # Cached pages (Hebrew paths, queries, 410s too) are answered before routing, so a threadpool
        # full of cold builds never delays them: with the database gone the cached copies still come back.
        paths = ["/", "/tonight?lang=en", "/city/tel-aviv", "/genre/karaoke", "/venue/בארבי", "/categories"]
        before = {p: client.get(p) for p in paths}
        db, app.state.db = app.state.db, None
        try:
            for p in paths:
                again = client.get(p)
                assert (again.status_code, again.content) == (before[p].status_code, before[p].content), p
                assert again.headers["content-type"] == before[p].headers["content-type"], p
        finally:
            app.state.db = db


def test_city_names_are_canonical() -> None:
    enricher = Enricher(settings_for(Path(".")).enrichment, "Asia/Jerusalem")
    assert enricher.canonical_city("Tel Aviv-Yafo", None) == "תל אביב"
    assert enricher.canonical_city("תל אביב-יפו", None) == "תל אביב"
    assert (
        enricher.canonical_city(None, "שדרות ירושלים 19, תל אביב-יפו, ישראל") == "תל אביב"
    )  # street named after a city
    assert enricher.canonical_city("השרון", "השרון 14, תל אביב-יפו") == "תל אביב"
    assert enricher.canonical_city("השרון", None, "מייז תל אביב | MAZE TLV") == "תל אביב"
    assert enricher.canonical_city("6473303", None) is None  # zip code
    assert enricher.canonical_city(None, None, "היכל התרבות עפולה") == "עפולה"  # a venue ending with its town
    assert enricher.canonical_city(None, None, "מגדל המים") is None  # a building, not the town מגדל
    assert enricher.canonical_city("Mitzpe Ramon", None) == "מצפה רמון"  # any Israeli town (GeoNames)
    assert enricher.canonical_city("Kalamata", None) == "Kalamata"  # unknown place kept
    assert enricher.canonical_city("Eilat", None) == "אילת"


def test_geocoding_reuses_known_places_and_rejects_vague_hits(tmp_path: Path) -> None:
    from partylinks.db import GeoCacheRow
    from partylinks.enrichment import Enricher
    from partylinks.geo import Geocoder, candidates, street_key

    assert street_key("דרך קיבוץ גלויות 52, תל אביב-יפו, ישראל") == "קיבוץ גלויות 52"
    assert street_key("אבן גבירול 30 קומה -1") == "אבן גבירול 30"
    assert street_key("בטבע היפה שלנו 🏕️") is None
    from partylinks.geo import venue_key

    assert venue_key("מועדון הבארבי") == venue_key("בארבי")
    assert venue_key("Jimmy who tel aviv") == venue_key("JIMMYWHO? Bar & Lounge")
    from partylinks.geo import venue_variants

    assert "מוזיאון תל אביב" in venue_variants("מוזיאון תל אביב, אולם אסיא")
    assert "הוואנה" in venue_variants("הוואנה מיוזיק קלאב")
    assert "אולם" not in venue_variants("אולם ברטונוב")  # a generic word alone would match any hall
    assert not any(v.endswith(" תל") for v in venue_variants("גריי תל אביב"))

    settings = settings_for(tmp_path)
    settings.geocoding.venues = {"gray club": (32.075175, 34.78205)}
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [
        event("barby", future, venue_name="בארבי", address="קיבוץ גלויות 52, תל אביב-יפו", latitude=32.0535, longitude=34.7744),
        event("selector", future, address="דרך קיבוץ גלויות 52, תל אביב-יפו, ישראל"),
        event("gray", future, venue_name="Gray Club תל אביב-יפו", address="אבן גבירול 30 קומה 1-"),
        event("hit", future, address="המרץ 2, תל אביב-יפו"),
        event("bnei-brak", future, address="Kibbutz Galuyot 52, Tel Aviv"),
        event("vague", future, address="Tel Aviv-Yafo, Israel"),
    ])  # fmt: skip
    with db.session() as session:
        rows = {r.source_event_id: r for r in session.query(EventRow)}
        cache = [
            GeoCacheRow(query=candidates(rows["hit"])[0], found=True, latitude=32.0519, longitude=34.7728, kind="amenity", city="תל־אביב–יפו"),
            GeoCacheRow(query=candidates(rows["bnei-brak"])[0], found=True, latitude=32.0754, longitude=34.8411, kind="road", city="בני ברק"),
            GeoCacheRow(query=candidates(rows["vague"])[0], found=True, latitude=32.0853, longitude=34.7818, kind="city", city="תל־אביב–יפו"),
        ]  # fmt: skip
        session.add_all(cache)

    enricher = Enricher(settings.enrichment, settings.timezone)
    geo = Geocoder(settings.geocoding, enricher.areas, settings.enrichment.target_city.aliases, db)
    stats = geo.locate_missing(network=False)

    with db.session() as session:
        located = {r.source_event_id: (r.latitude, r.area) for r in session.query(EventRow)}
    assert located["selector"] == (32.0535, "south")  # same street + number as Barby
    assert located["gray"][0] == 32.075175  # manual pin
    assert located["hit"][0] == 32.0519  # trusted cache hit
    assert located["bnei-brak"][0] is None  # wrong city
    assert located["vague"][0] is None  # city centroid is not a location
    assert stats.located == 3


def test_geocoder_drops_placeholder_and_out_of_city_source_points(tmp_path: Path) -> None:
    from partylinks.geo import Geocoder

    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    fallback = {"latitude": 32.0681, "longitude": 34.7622}  # one point a source gives every venue it can't place
    db = seed(settings, [
        event("negev", future, venue_name="JIMMYWHO", latitude=31.046, longitude=34.852),  # centre of Israel
        *(event(f"fb{i}", future, venue_name=name, **fallback) for i, name in enumerate(["Humble", "Kuli Alma", "Radio EPGB", "Teder"])),
        # No city, but known to be in Tel Aviv: a bare-name answer in Samaria is wrong.
        event("samaria", future, venue_name="Hakaron", latitude=32.0702, longitude=35.2795, address=None),
        # A kibbutz too small for the city list, on Tel Aviv's opera house.
        event("kibbutz", future, venue_name="פאב הפטריה", city="דן", address=None, latitude=32.0764, longitude=34.7845),
        # A pinned hall the seller put in Modi'in's centre; the pin wins over the city field.
        event("pinned", future, venue_name="היכל התרבות חבל מודיעין - איירפורט סיטי", city="מודיעין", address=None,
              latitude=31.899, longitude=35.015),
        event("real", future, venue_name="Barby", latitude=32.0535, longitude=34.7601),
        event("real2", future, venue_name="Barby", latitude=32.0535, longitude=34.7601),  # same venue twice is fine
    ])  # fmt: skip
    with db.session() as session:  # recompute_areas marks it from other events at that venue
        session.query(EventRow).filter_by(source_event_id="samaria").update({"in_target_city": True})
    enricher = Enricher(settings.enrichment, settings.timezone)
    geo = Geocoder(
        settings.geocoding, enricher.areas, settings.enrichment.target_city.aliases, db, settings.enrichment.cities
    )
    assert geo.drop_bad_points() == 8
    with db.session() as session:
        placed = {r.source_event_id for r in session.query(EventRow) if r.latitude is not None}
    assert placed == {"real", "real2"}
    geo.locate_missing(network=False)
    with db.session() as session:
        pinned = session.query(EventRow).filter_by(source_event_id="pinned").one()
        assert (pinned.latitude, pinned.longitude) == tuple(settings.geocoding.venues["היכל התרבות חבל מודיעין"])


def test_a_pinned_building_of_many_venues_is_no_placeholder(tmp_path: Path) -> None:
    from partylinks.geo import Geocoder

    # Holon's Mediatheque: the theatre, the Caricature Museum, a youth centre... one pinned point (Nov 2026).
    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    lat, lon = settings.geocoding.venues["מדיטק"]
    names = ["תיאטרון המדיטק", "מוזיאון הקריקטורה והקומיקס", "אליעזר מרכז צעירים", "ספריית חולון", "ביצה"]
    db = seed(settings, [
        *(event(f"m{i}", future, venue_name=n, city="חולון", address=None, latitude=lat, longitude=lon) for i, n in enumerate(names)),
        event("new", future, venue_name="מדיטק חולון", city="חולון", address=None),
    ])  # fmt: skip
    enricher = Enricher(settings.enrichment, settings.timezone)
    geo = Geocoder(
        settings.geocoding, enricher.areas, settings.enrichment.target_city.aliases, db, settings.enrichment.cities
    )
    assert geo.drop_bad_points() == 0
    geo.locate_missing(network=False)
    with db.session() as session:
        assert all(r.latitude == lat for r in session.query(EventRow))  # the new one placed on the pin too


def test_a_town_pin_holds_in_its_town_only(tmp_path: Path) -> None:
    from partylinks.geo import Geocoder

    # "אולם תרבות" is Harish's hall in Harish and Kiryat Gat's there: one pin per town (Nov 2026).
    settings = settings_for(tmp_path)
    settings.geocoding.city_venues = {"חריש": {"אולם תרבות": (32.4600, 35.0440)}, "קריית גת": {"אולם תרבות": (31.6100, 34.7710)}}
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [
        event("harish", future, venue_name="אולם תרבות", city="חריש", address=None),
        event("gat", future, venue_name="אולם תרבות", city="קריית גת", address=None),
        event("other", future, venue_name="אולם תרבות", city="דימונה", address=None),
    ])  # fmt: skip
    enricher = Enricher(settings.enrichment, settings.timezone)
    geo = Geocoder(
        settings.geocoding, enricher.areas, settings.enrichment.target_city.aliases, db, settings.enrichment.cities
    )
    geo.locate_missing(network=False)
    with db.session() as session:
        points = {r.source_event_id: (r.latitude, r.longitude) for r in session.query(EventRow)}
    assert points["harish"] == (32.46, 35.044) and points["gat"] == (31.61, 34.771)
    assert points["other"] == (None, None)  # no pin of its own town


def test_rescrape_tracks_offer_changes_and_unlists_vanished_events(tmp_path: Path) -> None:
    import time

    from partylinks.db import ScrapeRunRow, start_run
    from partylinks.service import ScrapeService

    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    same = event("same", future, source="selector")
    price = event("price", future, source="selector")
    gone = event("gone", future, source="selector")
    db = seed(settings, [same, price, gone])
    with db.session() as session:
        first = {r.id: r.offers_changed_at for r in session.query(EventRow)}
    time.sleep(0.01)

    service = ScrapeService(settings, db)
    with db.session() as session:
        run_id = start_run(session, "selector", "test").id
    time.sleep(0.01)
    # Next scrape: "price" got a new tier price, "same" is unchanged, "gone" is no longer listed.
    changed = price.model_copy(update={"tickets": [TicketTier(name="Entry", price=Decimal(120))]})
    with db.session() as session:
        upsert_events(session, [same, changed])
    service._track_changes("selector", run_id, "success")

    with db.session() as session:
        rows = {r.source_event_id: r for r in session.query(EventRow)}
        run = session.get(ScrapeRunRow, run_id)
        assert rows["same"].offers_changed_at == first["selector:same"]
        changed, before = rows["price"].offers_changed_at, first["selector:price"]
        assert changed is not None and before is not None and changed > before
        assert [t.price for t in rows["price"].tickets] == [Decimal(120)]  # tiers replaced, not appended
        assert rows["gone"].is_listed is False and rows["same"].is_listed is True
        assert run is not None and (run.events_changed, run.events_unlisted) == (1, 1)

    # Listed again -> back on the site.
    with db.session() as session:
        upsert_events(session, [gone])
        relisted = session.get(EventRow, "selector:gone")
        assert relisted is not None and relisted.is_listed is True
    service.shutdown()


def test_other_cities_are_purged_when_focusing_on_tel_aviv(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [
        event("tlv", future),
        event("haifa", future, address="Herzl 1, Haifa, Israel"),
        event("unknown", future, address=None),  # no location info: city unknown, kept
    ])  # fmt: skip
    media = MediaStore(settings.media, db)
    purge_expired(db, media, settings.retention, settings.timezone, drop_other_cities=True)
    with db.session() as session:
        assert {row.id for row in session.query(EventRow)} == {"test:tlv", "test:unknown"}


def test_blog_posts_pages_feed_and_live_embeds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from partylinks import blog

    settings = settings_for(tmp_path)
    tz = ZoneInfo(settings.timezone)
    tonight = datetime.combine(datetime.now(tz).date(), time(23, 30), tzinfo=tz)
    seed(settings, [event(str(i), tonight + timedelta(days=i)) for i in range(3)])
    content = tmp_path / "blog"
    content.mkdir()
    (content / "guide.html").write_text(
        '---\ntitle: "מדריך טכנו"\ndescription: "תיאור"\ndate: 2026-01-01\ncategory: music\n'
        'faq:\n  - q: "שאלה?"\n    a: "תשובה."\n---\n<h2>הכי טוב</h2><p>שלום</p>\n<!--events genre=techno limit=2-->\n<p>סוף</p>',
        encoding="utf-8",
    )
    (content / "later.html").write_text(
        "---\ntitle: t\ndescription: d\ndate: 2999-01-01\n---\n<p>x</p>", encoding="utf-8"
    )
    (content / "gone.html").write_text(
        "---\ntitle: t\ndescription: d\ndate: 2026-01-01\nexpires: 2026-01-02\n---\n<p>x</p>", encoding="utf-8"
    )
    (content / "broken.html").write_text("---\ntitle: [\n---\n", encoding="utf-8")
    (content / "en").mkdir()
    (content / "en" / "guide.html").write_text(
        '---\ntitle: "Techno guide"\ndescription: "About"\n---\n<h2>The best</h2>\n<!--events genre=techno limit=2-->',
        encoding="utf-8",
    )

    posts = blog.load_posts(settings, content)
    assert [p.slug for p in posts] == ["guide"]  # future-dated, expired and broken posts are hidden
    assert blog.toc(posts[0]) == [{"id": "הכי-טוב", "title": "הכי טוב"}]
    assert [list(b) for b in blog.blocks(posts[0], settings)] == [["html"], ["events"], ["html"]]
    assert blog.blocks(posts[0], settings)[1]["events"] == {"page_size": "2", "genre": "techno"}
    english = blog.load_posts(settings, content, lang="en")[0]
    assert (english.lang, english.title, english.category, english.faq) == ("en", "Techno guide", "music", posts[0].faq)

    monkeypatch.setattr(blog, "CONTENT_DIR", content)
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        assert client.get("/posts").json()["items"][0]["category"]["key"] == "music"
        assert client.get("/posts/guide").json()["faq"] == [{"q": "שאלה?", "a": "תשובה."}]
        assert client.get("/posts/guide").json()["blocks"][1]["shown"] == 2  # its cards now: the page holds 2 places
        assert client.get("/posts/later").status_code == 410
        assert client.get("/posts/guide?lang=en").json()["toc"] == [{"id": "the-best", "title": "The best"}]
        assert "מדריך טכנו" in client.get("/blog/rss.xml").text
        assert "/blog/guide" in client.get("/sitemap-pages-1.xml").text and "/blog/guide.md" in client.get("/llms.txt").text
        assert client.get("/llms.txt").headers["content-type"].startswith("text/markdown")  # a cache hit too, not JSON
        for _ in range(2):  # built, then from the cache: Markdown both times
            md = client.get("/blog/guide.md")
            assert md.status_code == 200 and md.headers["content-type"].startswith("text/markdown")
        assert md.text.startswith("# מדריך טכנו\n\n> תיאור") and "## הכי טוב" in md.text
        assert "- [Techno night 0](http" in md.text  # the live list, written out with absolute links
        assert "### שאלה?\n\nתשובה." in md.text
        assert client.get("/blog/guide.md?lang=en").text.startswith("# Techno guide")
        assert client.get("/blog/nothing.md").status_code == 410  # nothing here: gone, like every 404
        page = client.get("/blog/guide")
        if page.status_code != 410:  # server-rendered pages need the React build (web/dist)
            assert '"BlogPosting"' in page.text and '"FAQPage"' in page.text
            assert '"speakable"' in page.text and '<p class="lede">תיאור</p>' in page.text
            assert 'type="text/markdown" href="/blog/guide.md"' in page.text
            assert "Techno night 0" in page.text and 'hreflang="en"' in page.text
            assert "Techno guide" in client.get("/blog/guide?lang=en").text


def test_blog_weekly_post_and_dated_embeds(tmp_path: Path) -> None:
    from partylinks import blog

    settings = settings_for(tmp_path)
    weekly = tmp_path / "blog" / "weekly"
    (weekly / "en").mkdir(parents=True)
    (weekly / "week.html").write_text(
        '---\ntitle: "השבוע {from}–{to}"\ndescription: "d"\ndate: 2026-01-04\nfaq:\n  - q: "מתי?"\n    a: "{from}"\n---\n'
        "<p>x</p>\n<!--events genre=techno from={from_iso} to={to_iso}-->",
        encoding="utf-8",
    )
    (weekly / "en" / "week.html").write_text('---\ntitle: "This week {from}–{to}"\ndescription: "d"\n---\n<p>x</p>', encoding="utf-8")
    on = date(2026, 11, 18)  # a Wednesday: the week is Sunday 15.11 to Saturday 21.11
    post = blog._weekly(weekly / "week.html", "he", on)
    assert post and (post.title, post.date, post.faq[0].a) == ("השבוע 15.11–21.11", date(2026, 11, 15), "15.11")
    assert blog.blocks(post, settings)[1]["events"] == {
        "page_size": "6", "genre": "techno", "date_from": "2026-11-15T00:00:00", "date_to": "2026-11-21T23:59:59",
    }  # fmt: skip
    sunday = blog._weekly(weekly / "week.html", "he", date(2026, 11, 15))
    assert sunday and sunday.date == date(2026, 11, 15)  # a Sunday: its own week
    english = blog._weekly(weekly / "week.html", "en", on)
    assert english and english.title == "This week 15.11–21.11" and english.lang == "en"
    assert blog.embed_params("from=12/2026 to=x", settings) == {"page_size": "6"}  # not a date: ignored
    assert blog.embed_params("country=de place=Berlin genre=techno", settings) == {
        "page_size": "6", "genre": "techno", "abroad": "true", "country": "DE", "city": "Berlin",
    }  # fmt: skip
    body = "<p>a<!--until 2026-12-05--> b<!--/until--> c</p>"
    dated = blog.Post(slug="d", title="t", description="d", date=date(2026, 1, 1), body=body)
    assert blog._dated(dated, date(2026, 12, 4)).body == "<p>a b c</p>"  # the festival is still ahead
    assert blog._dated(dated, date(2026, 12, 5)).body == "<p>a c</p>" and dated.body == body  # over; the cache kept


def test_blog_post_picture_looked_up_once_then_refreshed_behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from partylinks import blog

    settings = settings_for(tmp_path)
    post = blog.Post(slug="p", title="t", description="d", date=date(2026, 1, 1), body="<!--events genre=techno-->")
    calls: list[str] = []

    def cover(session: object, embed: str, cfg: object) -> str:
        calls.append(embed)
        return f"https://img/{len(calls)}"

    monkeypatch.setattr(blog, "_IMAGES", {})
    monkeypatch.setattr(blog, "_cover_of", cover)
    db = seed(settings, [])
    assert blog._image(None, post, settings, db) == "https://img/1"
    assert blog._image(None, post, settings, db) == "https://img/1" and calls == ["genre=techno"]  # cached
    blog._IMAGES["genre=techno"] = (0.0, "https://img/1")  # long stale: the old one at once, a new one behind
    assert blog._image(None, post, settings, db) == "https://img/1"
    for _ in range(100):
        if blog._IMAGES["genre=techno"][1] == "https://img/2":
            break
        clock.sleep(0.02)
    assert blog._IMAGES["genre=techno"][1] == "https://img/2"


def test_admin_scan_runs_all_enabled_or_the_chosen_sources(tmp_path: Path) -> None:
    from concurrent.futures import Future

    from partylinks.scrapers import configured_sources
    from partylinks.service import SourceBusyError

    settings = settings_for(tmp_path)
    app = create_app(settings, start_scheduler=False)
    with TestClient(app) as client:
        calls: list[str] = []

        def fake_start(name: str, trigger: str = "manual") -> Future:
            if name == "barby":
                raise SourceBusyError("barby is already running")
            calls.append(name)
            done: Future = Future()
            done.set_result(None)
            return done

        app.state.service.start_source = fake_start
        everything = client.post("/admin/api/scan").json()
        enabled = [n for n, s in configured_sources(settings).items() if s.enabled]
        assert set(everything["started"]) | set(everything["busy"]) == set(enabled) and everything["busy"] == ["barby"]
        calls.clear()
        assert client.post("/admin/api/scan", json={"sources": ["goout", "eventer"]}).json()["started"] == [
            "goout",
            "eventer",
        ]
        assert calls == ["goout", "eventer"]
        assert client.post("/admin/api/scan", json={"sources": ["nope"]}).status_code == 410


def test_logging_is_info_by_default_and_debug_logs_everything(tmp_path: Path) -> None:
    import logging

    from partylinks.logs import debug_enabled, set_debug

    def access(status: int) -> logging.LogRecord:
        return logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                                 ("1.2.3.4:0", "GET", "/images/1", "1.1", status), None)  # fmt: skip

    settings = settings_for(tmp_path)
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        log = logging.getLogger("uvicorn.access")
        assert not debug_enabled() and logging.getLogger().level == logging.INFO
        # Only server errors at INFO: a 410 (gone) or 401 (signed out) is a visitor's doing, noise.
        assert not log.filter(access(200)) and not log.filter(access(410)) and log.filter(access(500))
        assert not log.filter(access(503))  # the build gate's "busy" to bots: debug only
        assert log.isEnabledFor(logging.INFO)

        assert client.post("/admin/api/logging", json={"on": True}).json() == {"debug": True}
        assert logging.getLogger().level == logging.DEBUG and log.filter(access(200))
        assert client.get("/admin/api/logging").json() == {"debug": True}
        assert client.post("/admin/api/logging", json={"on": False}).json() == {"debug": False}
        assert not log.filter(access(200))
    set_debug(False)


def test_bare_venue_names_take_their_city_from_other_events(tmp_path: Path) -> None:
    from partylinks.service import ScrapeService

    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [
        event("addressed", future, venue_name="Ezra Bar", address="Ezra 5, Tel Aviv"),
        event("bare", future, venue_name="Ezra Bar", address=None),  # same venue, no address
        event("sarona", future, venue_name="Sarona Park", address=None),  # a Tel Aviv area keyword
        event("placed", future, venue_name="Somewhere", address=None, latitude=32.08, longitude=34.78),
        event("haifa", future, venue_name="Haifa Port Bar", address=None),
        event("unknown", future, venue_name="Nowhere", address=None),
    ])  # fmt: skip
    service = ScrapeService(settings, db)
    service.recompute_areas()
    with db.session() as session:
        rows = {r.source_event_id: (r.in_target_city, r.area) for r in session.query(EventRow)}
    service.shutdown()
    assert rows["bare"][0] is True and rows["sarona"] == (True, "business") and rows["placed"][0] is True
    assert rows["haifa"] == (False, "haifa") and rows["unknown"] == (None, None)


def test_an_israeli_event_with_a_point_and_no_city_takes_its_towns_city(tmp_path: Path) -> None:
    """pin_city: ~1,700 upcoming events had a point but no city (2.12.2026), off the city filters and pages."""
    from partylinks.service import ScrapeService

    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [
        event("tlv", future, venue_name="Somewhere", address=None, latitude=32.08, longitude=34.78),
        event("haifa", future, venue_name="Some hall", address=None, latitude=32.81, longitude=34.99),
        event("field", future, venue_name="A field", address=None, latitude=30.9, longitude=34.6),  # open country
        event("berlin", future, venue_name="Club", address=None, country="DE", latitude=52.52, longitude=13.40),
        event("abroad", future, venue_name="Hotel", address=None, country="JO", latitude=29.556, longitude=34.95),
    ])  # fmt: skip
    service = ScrapeService(settings, db)
    service.recompute_areas()
    with db.session() as session:
        rows = {r.source_event_id: (r.city, r.in_target_city) for r in session.query(EventRow)}
    service.shutdown()
    assert rows["tlv"] == ("תל אביב", True) and rows["haifa"] == ("חיפה", False)
    assert rows["field"][0] is None and rows["berlin"][0] is None and rows["abroad"][0] is None  # a country: untouched


def test_filter_by_ticket_site_matches_any_listing_of_the_event(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [
        event("party", future, source="goout"),
        event("party-z", future, source="zygo"),  # the same party, also sold on Zygo
        event("other", future, source="goout", title="Hip hop night"),
    ])  # fmt: skip
    with db.session() as session:  # as dedup leaves them: one group, Go-Out's listing primary
        row = session.get(EventRow, "zygo:party-z")
        assert row is not None
        row.group_id, row.is_primary = "goout:party", False

    with TestClient(create_app(settings, start_scheduler=False)) as client:
        assert [e["id"] for e in client.get("/events", params={"source": "zygo"}).json()["items"]] == ["goout:party"]
        sources = {f["value"]: f["events"] for f in client.get("/categories").json()["sources"]}
        assert sources == {"goout": 2, "zygo": 1}


def test_stored_events_abroad_get_a_country(tmp_path: Path) -> None:
    """Rows saved before countries were set: recompute moves them out of the Israeli feed."""
    from partylinks.service import ScrapeService

    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [
        event("belfast", future, source="tiktik", venue_name="SSE Arena", address=None, city="Belfast"),
        event("rome", future, address="Roma, Italy", latitude=41.9, longitude=12.5),
        event("tlv", future),
    ])  # fmt: skip
    with db.session() as session:  # as stored by the old code: no country anywhere
        for row in session.query(EventRow):
            row.country = None
    service = ScrapeService(settings, db)
    service.recompute_areas()
    with db.session() as session:
        countries = {r.source_event_id: r.country for r in session.query(EventRow)}
    service.shutdown()
    assert countries == {"belfast": "ZZ", "rome": "ZZ", "tlv": None}


def test_umbrella_genre_includes_its_sub_genres(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    settings.enrichment.genre_families = {"electronic": ["techno", "house"], "israeli": ["mizrahi"]}
    settings.enrichment.genre_groups = {"g_parties": ["electronic", "hip_hop"], "g_live": ["israeli"]}
    future = datetime.now(UTC) + timedelta(days=2)
    seed(settings, [
        event("techno", future),
        event("house", future, title="Deep house sunset"),
        event("hiphop", future, title="Hip hop night"),
        event("mizrahi", future, title="ערב מזרחית"),
    ])  # fmt: skip

    with TestClient(create_app(settings, start_scheduler=False)) as client:
        ids = lambda genre: {e["id"] for e in client.get("/events", params={"genre": genre}).json()["items"]}
        assert ids("electronic") == {"test:techno", "test:house"}
        assert ids("techno") == {"test:techno"}  # a sub-genre stays narrow
        assert ids("israeli") == {"test:mizrahi"}
        # A wildcard is a letter (security audit 5.12.2026): "%" matched every listing, "_" any one letter.
        assert ids("%") == set() and ids("_") == set() and ids("hip%") == set()
        assert ids("hip_hop") == {"test:hiphop"}  # a real "_" still matches itself
        counts = {g["value"]: g["events"] for g in client.get("/categories").json()["genres"]}
        assert counts["electronic"] == 2 and counts["israeli"] == 1
        # A family: its members and a member umbrella's sub-genres, each event counted once.
        assert ids("g_parties") == {"test:techno", "test:house", "test:hiphop"}
        groups = {g["value"]: g["events"] for g in client.get("/categories").json()["genre_groups"]}
        assert groups == {"g_parties": 3, "g_live": 1}
        assert client.get("/genre/g_parties").status_code == 200  # picking a family lands on its own page


def test_a_search_matches_eight_free_words_at_most(tmp_path: Path) -> None:
    """Security audit 5.12.2026: each free word is ~20 OR'd lexemes; 33 words of a 100-character q made one huge
    tsquery. Words past the eighth are left out (real searches have 1-4)."""
    settings = settings_for(tmp_path)
    seed(settings, [event("house", datetime.now(UTC) + timedelta(days=2), title="Deep house sunset")])
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        found = lambda q: {e["id"] for e in client.get("/events", params={"q": q}).json()["items"]}
        assert found("deep house zzqx") == set()  # every word counts
        assert found(" ".join(["deep"] * 8 + ["zzqx"] * 5)) == {"test:house"}  # the ninth on: left out


def test_every_genre_sits_in_a_filter_family() -> None:
    enrichment = get_settings().enrichment
    grouped = set(enrichment.expand_genres(list(enrichment.genre_groups)))
    genres = {*enrichment.genres, *enrichment.declared_genres, *enrichment.genre_families}
    assert genres - grouped == set()


def test_only_committed_writes_count_as_data_changes(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    start = datetime.now(UTC) + timedelta(days=1)
    db = seed(settings, [event("a", start)])
    before = Database.changes
    with db.session() as session:
        session.scalars(select(EventRow)).all()
    assert Database.changes == before
    with pytest.raises(RuntimeError), db.session() as session:
        session.execute(update(EventRow).values(title="rolled back"))
        raise RuntimeError
    assert Database.changes == before
    with db.session() as session:
        session.execute(update(EventRow).values(title="renamed"))
    assert Database.changes == before + 1


def test_cached_responses_follow_writes_and_map_returns_located_events(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    start = datetime.now(UTC) + timedelta(days=1)
    db = seed(settings, [event("a", start, latitude=32.0636, longitude=34.7749)])
    with TestClient(create_app(settings)) as client:
        assert client.get("/events").json()["total"] == 1
        enricher = Enricher(settings.enrichment, settings.timezone)
        with db.session() as session:
            upsert_events(session, [e for e in [enricher.enrich(event("b", start, address=None))] if e])
        # Younger than min_fresh: a write does not send the page back to the database.
        cache = client.app.state.response_cache  # type: ignore[attr-defined]
        refresh, rebuilds = cache._refresh, []
        cache._refresh = lambda key, build: rebuilds.append(key)
        assert client.get("/events").json()["total"] == 1 and not rebuilds
        cache._refresh, cache.min_fresh = refresh, 0
        # The page cached before the write is served at once while it is rebuilt in the background.
        assert client.get("/events").json()["total"] == 1
        deadline = clock.monotonic() + 10
        while client.get("/events").json()["total"] != 2:
            assert clock.monotonic() < deadline, "stale page never rebuilt"
            clock.sleep(0.05)
        answer = client.get("/events/map")
        assert answer.headers["x-body-length"] == str(len(answer.content))  # the map's real percent
        again = client.get("/events/map")  # served by CachedPages, before the route: the header too
        assert again.headers["x-body-length"] == str(len(again.content))
        pins = answer.json()
        assert "test:a" in [p["id"] for p in pins["items"]] and len(pins["items"]) + pins["unplaced"] == 2
        assert set(pins["items"][0]) == {
            "id",
            "slug",
            "code",
            "title",
            "start_at",
            "end_at",
            "time_known",
            "time_zone",
            "local_date",
            "venue_name",
            "latitude",
            "longitude",
            "source",
            "sources",
        }


def test_seller_links_leave_only_through_the_rate_limited_redirect(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    start = datetime.now(UTC) + timedelta(days=1)
    seed(
        settings,
        [event("a", start, url="https://seller.example/a", extra={"purchase_url": "https://seller.example/buy"})],
    )
    with TestClient(create_app(settings), headers={"user-agent": "Mozilla/5.0"}) as client:
        pages = [client.get(p).text for p in ("/events", "/events/test:a", "/events/map", "/changes", "/event/test:a")]
        assert not [p for p in pages if "seller.example" in p]
        page = client.get("/events/test:a").json()
        assert page["url"] == f"/go/{page['code']}"  # the short code, like the page's /e/<code>
        go = client.get(f"/go/{page['code'].upper()}?at=buy", follow_redirects=False)
        assert go.status_code == 302 and go.headers["location"].startswith("https://seller.example/a?utm_source=spotx&")
        assert "utm_content=buy" in go.headers["location"]
        assert client.get("/go/test%3Aa?at=alt", follow_redirects=False).status_code == 302  # older links still work
        client.get("/go/test%3Aa?at=nonsense", follow_redirects=False)
        client.get("/go/missing", follow_redirects=False)  # gone: the home page, not counted
        stats = client.get("/admin/api/clicks?days=7").json()
        assert stats["total"] == stats["today"] == stats["per_day"][-1]["clicks"] == 3
        assert len(stats["per_day"]) == 7
        assert stats["per_placement"] == {"buy": 1, "alt": 1, "unknown": 1}
        assert stats["top_events"] == [
            {"event_id": "test:a", "title": stats["top_events"][0]["title"], "source": "test", "clicks": 3}
        ]
    limit = settings.security.go_rate_limit_per_minute
    with TestClient(create_app(settings), headers={"user-agent": "Mozilla/5.0"}, client=("203.0.113.9", 1)) as client:
        codes = [client.get("/go/test%3Aa", follow_redirects=False).status_code for _ in range(limit + 1)]
        assert codes[:limit] == [302] * limit and codes[-1] == 429


def test_searches_are_counted_for_the_admin(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    seed(settings, [event("a", datetime.now(UTC) + timedelta(days=1))])
    with TestClient(create_app(settings), headers={"user-agent": "Mozilla/5.0"}) as client:
        client.get("/events?q=tech&sponsored=true")  # still typing
        client.get("/events?q=Techno&sponsored=true")
        client.get("/events?q=techno&sponsored=true&page=2")  # same search, next page: not counted
        client.get("/events?q=techno&free_entry=true")  # a side count with the same words: not counted
        client.get("/events?q=zzzz&sponsored=true")
        client.get(
            "/events?q=techno&sponsored=true", headers={"authorization": "Bearer x"}
        )  # the admin's own: not counted
        stats = client.get("/admin/api/searches?days=7").json()
        assert (stats["total"], stats["today"], stats["distinct"], stats["no_results"]) == (2, 2, 2, 1)
        assert stats["top"] == [
            {"q": "techno", "searches": 1, "results": 1},
            {"q": "zzzz", "searches": 1, "results": 0},
        ]
        assert stats["top_misses"] == [{"q": "zzzz", "searches": 1}]


def test_a_search_answered_from_the_cache_is_counted(tmp_path: Path) -> None:
    """CachedPages answers a repeated search before the route runs; it counts it itself (the admin's searches
    tab undercounted popular searches, 1.12.2026)."""
    settings = settings_for(tmp_path)
    seed(settings, [event("a", datetime.now(UTC) + timedelta(days=1))])
    with TestClient(create_app(settings), headers={"user-agent": "Mozilla/5.0"}) as client:
        for _ in range(3):
            assert client.get("/events?q=techno&sponsored=true").status_code == 200
        client.get("/events?q=techno&sponsored=true&page=2")  # cached or not: a later page is not a search
        client.get("/events?q=techno&sponsored=true", headers={"authorization": "Bearer x"})  # the admin's own
        deadline = clock.monotonic() + 5
        while (top := client.get("/admin/api/searches?days=7").json()["top"]) != [
            {"q": "techno", "searches": 3, "results": 1}
        ] and clock.monotonic() < deadline:
            clock.sleep(0.1)  # the cached answers are recorded off the loop
        assert top == [{"q": "techno", "searches": 3, "results": 1}]


def test_geocoder_takes_a_venue_point_only_from_the_same_city(tmp_path: Path) -> None:
    from partylinks.geo import Geocoder

    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [
        # the Cameri in Tel Aviv is placed; a touring "הקאמרי" show in Rishon must not take its point
        event("tlv", future, venue_name="תיאטרון הקאמרי", city="תל אביב", latitude=32.0790, longitude=34.7870),
        event("rishon", future, venue_name="תיאטרון הקאמרי", city="ראשון לציון"),
        # another Tel Aviv show of the Cameri does
        event("tlv2", future, venue_name="הקאמרי", city="תל אביב"),
        # a spelling in another city: no match ("סינמטק" in Tel Aviv is not "סינמטק הרצליה")
        event("hall", future, venue_name="תיאטרון הקאמרי אולם 1", city="ראשון לציון"),
    ])  # fmt: skip
    enricher = Enricher(settings.enrichment, settings.timezone)
    geo = Geocoder(
        settings.geocoding, enricher.areas, settings.enrichment.target_city.aliases, db, settings.enrichment.cities
    )
    geo.locate_missing(network=False)
    with db.session() as session:
        placed = {r.source_event_id: r.latitude for r in session.query(EventRow)}
    assert placed["rishon"] is None and placed["tlv2"] == 32.0790 and placed["hall"] is None


def test_geocoder_places_events_abroad_at_their_city(tmp_path: Path) -> None:
    from partylinks.db import GeoCacheRow, utcnow
    from partylinks.geo import Geocoder

    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    # Four venues in Berlin share the city point: not mistaken for a placeholder and dropped.
    db = seed(
        settings,
        [event(f"b{i}", future, venue_name=f"Club {i}", address=None, city="ברלין", country="DE") for i in range(4)],
    )
    with db.session() as session:
        session.add(
            GeoCacheRow(
                query="ברלין @DE", found=True, latitude=52.52, longitude=13.4, kind="city", looked_up_at=utcnow()
            )
        )
    enricher = Enricher(settings.enrichment, settings.timezone)
    geo = Geocoder(
        settings.geocoding, enricher.areas, settings.enrichment.target_city.aliases, db, settings.enrichment.cities
    )
    geo.locate_missing(network=False)
    geo.locate_missing(network=False)
    with db.session() as session:
        assert {r.latitude and round(r.latitude, 1) for r in session.query(EventRow)} == {52.5}  # one city point (GeoNames' Berlin)


def test_city_abroad_is_the_geonames_city_not_a_village_of_that_name(tmp_path: Path) -> None:
    """Nominatim's first "Freiburg" in Germany was Freiburg on the Elbe (53.8, 9.3), 600 km from
    Freiburg im Breisgau: Tiktik's Freiburg shows got its weather. GeoNames' city wins and fixes them;
    a venue's own point from the seller stays."""
    from partylinks.db import GeoCacheRow, utcnow
    from partylinks.geo import Geocoder

    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [
        event("old", future, venue_name="Europa-Park Stadion", address=None, city="Freiburg", country="DE"),
        event("new", future, venue_name="Europa-Park Stadion", address=None, city="Freiburg", country="DE"),
        event("venue", future, venue_name="Jazzhaus", address=None, city="Freiburg", country="DE"),
    ])  # fmt: skip
    with db.session() as session:
        session.add(
            GeoCacheRow(
                query="Freiburg @DE",
                found=True,
                latitude=53.825248,
                longitude=9.28872,
                kind="town",
                looked_up_at=utcnow(),
            )
        )
        session.get_one(EventRow, "test:old").latitude, session.get_one(EventRow, "test:old").longitude = 53.825248, 9.28872
        session.get_one(EventRow, "test:venue").latitude, session.get_one(EventRow, "test:venue").longitude = (
            47.9947988,
            7.8404909,
        )
    enricher = Enricher(settings.enrichment, settings.timezone)
    geo = Geocoder(
        settings.geocoding, enricher.areas, settings.enrichment.target_city.aliases, db, settings.enrichment.cities
    )
    geo.locate_missing(network=False)
    with db.session() as session:
        point = lambda i: (round(session.get_one(EventRow, i).latitude or 0, 2), round(session.get_one(EventRow, i).longitude or 0, 2))
        assert point("test:old") == point("test:new") == (48.0, 7.85)  # moved / placed at Freiburg im Breisgau
        assert point("test:venue") == (47.99, 7.84)  # the seller's venue point: untouched
        assert round(session.get_one(GeoCacheRow, "Freiburg @DE").latitude or 0, 1) == 48.0  # the cache says so too


def test_small_namesake_city_abroad_stays_with_nominatim(tmp_path: Path) -> None:
    """GeoNames lists towns of 15,000+ only: its Rosemont is California's (22k), the Rosemont Theatre is in
    Rosemont, Illinois (4k). Under SURE_CITY_POPULATION GeoNames doesn't decide; a centre an older rule took
    from GeoNames is dropped so Nominatim looks it up again."""
    from partylinks.db import GeoCacheRow, utcnow
    from partylinks.geo import GEONAMES_KIND, Geocoder

    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(
        settings, [event("r", future, venue_name="Rosemont Theatre", address=None, city="Rosemont", country="US")]
    )
    with db.session() as session:
        session.add(
            GeoCacheRow(
                query="Rosemont @US",
                found=True,
                latitude=38.55185,
                longitude=-121.36467,
                kind=GEONAMES_KIND,
                looked_up_at=utcnow(),
            )
        )
        session.get_one(EventRow, "test:r").latitude, session.get_one(EventRow, "test:r").longitude = 38.55185, -121.36467
    enricher = Enricher(settings.enrichment, settings.timezone)
    geo = Geocoder(
        settings.geocoding, enricher.areas, settings.enrichment.target_city.aliases, db, settings.enrichment.cities
    )
    geo.locate_missing(network=False)
    with db.session() as session:
        assert session.get_one(EventRow, "test:r").latitude is None  # unplaced: Nominatim's turn on the next pass
        assert session.get(GeoCacheRow, "Rosemont @US") is None


def test_web_city_list_mirrors_the_config() -> None:
    import re

    ts = (Path(__file__).parents[1] / "web" / "src" / "i18n.ts").read_text(encoding="utf-8")
    block = ts.split("export const CITIES")[1].split("};")[0]
    web = dict(re.findall(r'^\s*"?([a-z-]+)"?: \{ he: "([^"]+)"', block, re.MULTILINE))
    assert web == {c.key: c.he for c in Settings().enrichment.cities}


def test_genre_labels_and_icons_match_across_web_server_and_config() -> None:
    import re

    from partylinks import seo
    from partylinks.bot.core.menu import GROUP_ICONS

    web = Path(__file__).parents[1] / "web" / "src"
    i18n = (web / "i18n.ts").read_text(encoding="utf-8")
    pairs = lambda block: dict(re.findall(r'(\w+):\s*"([^"]*)"', block))
    he = pairs(i18n.split("genre: <Record<string, string>>{")[1].split("\n    },")[0])
    en = pairs(i18n.split("const EN_GENRE_FIX: Record<string, string> = {")[1].split("};")[0])
    assert he == seo.GENRES_HE
    assert en == seo.GENRES_EN_FIX
    filters = (web / "Filters.tsx").read_text(encoding="utf-8")
    assert pairs(filters.split("export const GROUP_ICON: Record<string, string> = {")[1].split("};")[0]) == GROUP_ICONS
    s = Settings().enrichment
    keys = {*s.genres, *s.declared_genres, *s.fallback_genres, *s.genre_families, *s.genre_groups}
    keys |= {g for members in [*s.genre_families.values(), *s.genre_groups.values()] for g in members}
    assert not keys - set(seo.GENRES_HE), "genres with no Hebrew label"
    assert set(s.genre_groups) == set(GROUP_ICONS), "groups with no icon"


def test_region_filter_mixes_tel_aviv_with_regions_and_locate_finds_them(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    seed(settings, [
        event("tlv", future, venue_name="Ezra Bar", address="Ezra 5, Tel Aviv"),
        event("haifa", future, venue_name="Haifa Port Bar", address=None),
        event("eilat", future, venue_name="Eilat Beach Bar", address="Eilat"),
    ])  # fmt: skip
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        ids = lambda qs: {e["id"].split(":")[1] for e in client.get(f"/events?{qs}").json()["items"]}
        assert ids("region=tel_aviv&region=haifa") == {"tlv", "haifa"}
        assert ids("region=eilat") == {"eilat"}
        # The facets follow the filters: the wizard's next question only offers what is left.
        regions = {f["value"] for f in client.get("/categories?region=haifa").json()["regions"]}
        assert regions == {"haifa"}
        assert client.get("/locate?lat=32.08&lng=34.78").json()["region"] == "tel_aviv"
        assert client.get("/locate?lat=32.80&lng=35.00").json() == {"region": "haifa", "city": "חיפה"}


def test_sponsored_rails_show_upcoming_picks_in_admin_order(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    start = datetime.now(UTC) + timedelta(days=1)
    seed(settings, [event(n, start) for n in ("a", "b", "c", "d")])
    with TestClient(create_app(settings)) as client:
        assert client.get("/events/sponsored").json() == {"right": [], "left": [], "rotate": {"right": 6.0, "left": 7.5}}
        picks = [
            {"event_id": "test:b", "side": "right"},
            {"event_id": "test:a", "side": "left"},
            {"event_id": "test:c", "side": "right"},
            {"event_id": "test:d", "side": "left", "until": (datetime.now(UTC) - timedelta(hours=1)).isoformat()},
        ]
        assert client.put("/admin/api/sponsored", json=picks).json() == {"saved": 4}
        assert client.get("/events/sponsored").json() == {"right": [], "left": [], "rotate": {"right": 6.0, "left": 7.5}}  # switched off by default
        assert client.post("/admin/api/sponsored/enabled", json={"on": True}).json() == {"enabled": True}
        rails = client.get("/events/sponsored").json()
        assert [e["id"] for e in rails["right"]] == ["test:b", "test:c"]
        assert [e["id"] for e in rails["left"]] == ["test:a"]  # d's campaign is over
        listed = client.get("/admin/api/sponsored").json()
        assert listed["enabled"] is True
        assert [(s["event_id"], s["live"]) for s in listed["items"]] == [
            ("test:a", True),
            ("test:d", False),
            ("test:b", True),
            ("test:c", True),
        ]
        assert client.put("/admin/api/sponsored", json=[{"event_id": "test:nope", "side": "left"}]).status_code == 410
        assert client.put("/admin/api/sponsored", json=picks[:1] * 2).status_code == 422
        assert client.get("/events/test:a").status_code == 200  # the slug route still works
        def hit(event_id: str, kind: str, visitor: str = "Mozilla/5.0 one") -> Any:
            body = {"event_id": event_id, "kind": kind}
            return client.post("/events/sponsored/hit", json=body, headers={"user-agent": visitor})

        assert hit("test:b", "view").status_code == 204
        hit("test:b", "view")  # the same visitor again the same day: not counted (a loop inflated the report)
        hit("test:b", "view", "Mozilla/5.0 two"), hit("test:b", "click"), hit("test:c", "view")
        hit("test:b", "click", "Mozilla/5.0 (compatible; Googlebot/2.1)")  # a crawler: not counted
        hit("test:nope", "click"), hit("test:b", "nonsense")  # unknown event / kind: not counted
        report = client.get("/admin/api/sponsored/stats?days=7").json()
        assert (report["views"], report["clicks"]) == (3, 1)
        assert [(e["event_id"], e["views"], e["clicks"]) for e in report["events"]] == [
            ("test:b", 2, 1),
            ("test:c", 1, 0),
        ]
        client.post("/admin/api/sponsored/enabled", json={"on": False})
        assert client.get("/events/sponsored").json() == {"right": [], "left": [], "rotate": {"right": 6.0, "left": 7.5}}  # every ad hidden
        hit("test:b", "click", "Mozilla/5.0 four")  # nothing on show: not counted
        assert client.get("/admin/api/sponsored/stats").json()["clicks"] == 1


def test_busy_towns_outside_the_config_get_city_pages(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    tz = ZoneInfo(settings.timezone)
    start = datetime.combine(datetime.now(tz).date(), time(21, 0), tzinfo=tz) + timedelta(days=1)
    shoham = [event(f"s{i}", start + timedelta(days=i), address="שהם, ישראל") for i in range(10)]
    yavne = [event(f"y{i}", start + timedelta(days=i), address="יבנה, ישראל") for i in range(5)]
    seed(settings, [*shoham, *yavne])

    with TestClient(create_app(settings, start_scheduler=False)) as client:
        page = client.get("/city/shoham")  # a GeoNames town with 10 upcoming events
        assert page.status_code == 200 and "מה עושים בשהם" in page.text
        assert client.get("/city/yavne").status_code == 410  # 5 events: too few for a town page
        assert "/city/shoham" in client.get("/sitemap-pages-1.xml").text
        assert client.get("/landing-info", params={"path": "/city/shoham"}).json()["city"]["he"] == "שהם"


def test_stored_events_take_genres_added_to_the_config(tmp_path: Path) -> None:
    from partylinks.service import ScrapeService

    settings = settings_for(tmp_path)
    db = seed(settings, [event("a", datetime.now(UTC) + timedelta(days=1), title="SINNERS FETISH PLAY PARTY")])
    with db.session() as session:  # scraped before the genre existed
        session.execute(update(EventRow).values(genres=[]))
    service = ScrapeService(settings, db)
    try:
        assert service.recompute_genres() == 1
        with db.session(write=False) as session:
            assert "kink" in session.scalars(select(EventRow.genres)).one()
        assert service.recompute_genres() == 0  # same config: nothing re-read
    finally:
        service.shutdown()


def test_recomputed_genres_keep_a_holiday_genre_off_its_season(tmp_path: Path) -> None:
    """The re-read had no start date, so the off-season check kept every holiday genre: "טכנו בפורים" in December
    became a Purim party after any genre config change (1.12.2026)."""
    from partylinks.service import ScrapeService

    settings = settings_for(tmp_path)
    db = seed(settings, [event("p", datetime.now(UTC) + timedelta(days=10), title="טכנו בפורים", genres=["techno"])])
    with db.session(write=False) as session:
        assert "purim" not in session.scalars(select(EventRow.genres)).one()  # as scraped: off season
    service = ScrapeService(settings, db)
    try:
        service.recompute_genres(force=True)
        with db.session(write=False) as session:
            assert "purim" not in session.scalars(select(EventRow.genres)).one()
    finally:
        service.shutdown()


def test_artist_page_lists_their_shows_abroad_too(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(
        settings, [event("rome", future, address="Roma, Italy", latitude=41.9, longitude=12.5), event("tlv", future)]
    )
    with db.session() as session:  # lineups come from curated artists only: set it as stored
        for row in session.query(EventRow):
            row.lineup = ["flashcookie"] if row.source_event_id == "rome" else []
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        ids = lambda q: [e["source_event_id"] for e in client.get(f"/events?{q}").json()["items"]]
        assert ids("artist=flashcookie") == ["rome"]
        assert ids("artist=flashcookie&abroad=false") == []
        assert "rome" not in ids("")  # the main feed stays in Israel
    from partylinks.seo import artist_page

    with db.session() as session:  # the server-rendered page too (it was Israel only: empty, noindex)
        page = artist_page(session, settings, "he", "flashcookie")
        assert page.body.count("<li>") == 1 and not page.noindex
        # Google reads each listed show as an Event of its own: it needs a location (Search Console).
        assert all(e["location"]["name"] and e["description"] for e in page.jsonld[0]["performerIn"])


def test_artist_page_is_the_whole_name_any_case_once_per_event(tmp_path: Path) -> None:
    from partylinks.seo import _names, artist_page

    settings = settings_for(tmp_path)
    settings.site.artists_verified_only = False  # these names have no profile: the count is what is checked
    future = datetime.now(UTC) + timedelta(days=2)
    lineups = {"adam": ["Adam"], "upper": ["ADAM", "Noa"], "ten": ["Adam Ten"], "omer": ["Omer Adam"],
               "quote": ['DJ "Q"'], "copy": ["Adam"]}  # fmt: skip
    db = seed(settings, [event(i, future) for i in lineups])
    with db.session() as session:  # lineups as stored; "copy" is another site's listing of "adam"
        for row in session.query(EventRow):
            row.lineup = lineups[row.source_event_id]
            if row.source_event_id == "copy":
                row.group_id, row.is_primary = "test:adam", False

    with TestClient(create_app(settings, start_scheduler=False)) as client:
        ids = lambda **p: {e["source_event_id"] for e in client.get("/events", params=p).json()["items"]}
        assert ids(artist="adam") == {"adam", "upper"}  # not Adam Ten's or Omer Adam's shows
        assert ids(artist='DJ "Q"') == {"quote"}
        lineup = {
            f["value"]: f["events"] for f in client.get("/categories", params={"anywhere": "true"}).json()["lineup"]
        }
        assert lineup["Adam"] == 2  # the index's count is the page's

    with db.session() as session:
        assert artist_page(session, settings, "he", "Adam").body.count("<li>") == 2  # one listing per event
        names = _names(session, "artists")
        assert names[0] == "Adam" and "ADAM" not in names  # one page and sitemap URL per artist


def test_artist_page_finds_a_hebrew_name(tmp_path: Path) -> None:
    # The lineup JSON stores Hebrew escaped ("\u05e9..."): a plain LIKE on the text never matched.
    settings = settings_for(tmp_path)
    db = seed(settings, [event("show", datetime.now(UTC) + timedelta(days=2))])
    with db.session() as session:
        session.query(EventRow).one().lineup = ["שלומי שבן", "Balkan Beat Box"]
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        ids = lambda q: [e["source_event_id"] for e in client.get(f"/events?{q}").json()["items"]]
        assert ids("artist=שלומי שבן") == ["show"]
        assert ids("artist=balkan beat BOX") == ["show"]
        assert ids("artist=balkan") == []  # the whole name: "Adam" is not "Adam Ten"
        assert ids("artist=שלומי כהן") == []
        assert "שלומי שבן" in client.get("/artist/שלומי שבן").text
        # The page's "about" line is written from the listings, also for the web app (artist_bio.py).
        assert "ל־שלומי שבן יש הופעה קרובה אחת" in client.get("/artist/שלומי שבן").text
        info = client.get("/landing-info", params={"path": "/artist/%D7%A9%D7%9C%D7%95%D7%9E%D7%99%20%D7%A9%D7%91%D7%9F", "lang": "en"})
        assert info.json()["intro"].startswith("שלומי שבן has 1 upcoming show on")


def test_smart_search_reads_places_genres_prices_and_covers_abroad(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    pricey = [TicketTier(name="Entry", price=Decimal(120))]
    seed(settings, [
        event("rome", future, address="Roma, Italy", latitude=41.9, longitude=12.5, tickets=pricey),
        event("tlv", future, tickets=pricey),
        event("haifa", future, title="Jazz club", address="Haifa, Israel", tickets=[TicketTier(name="Entry", price=Decimal(50))]),
    ])  # fmt: skip
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        ids = lambda q: sorted(e["source_event_id"] for e in client.get("/events", params={"q": q}).json()["items"])
        assert ids("techno") == ["rome", "tlv"]  # search covers abroad too
        assert ids("טכנו roma") == ["rome"]
        assert ids("ג׳אז בחיפה") == ids("jazz haifa") == ["haifa"]
        assert ids("night עד 100") == []
        assert ids("עד 100") == ["haifa"]
        assert ids("abroad") == ["rome"]
        assert ids("nothing like this") == []


def test_techno_is_music_and_technology_is_hi_tech(tmp_path: Path) -> None:
    # "טכנו" / "techno" is a genre word: a whole word only, never "טכנולוגית" / "technology" (and back).
    settings = settings_for(tmp_path)
    soon = datetime.now(UTC) + timedelta(days=1)
    seed(settings, [
        event("he_talk", soon, title="מבינה מלאכותית לחקר החלל: חדשנות טכנולוגית", description="הרצאה"),
        event("en_talk", soon, title="Space and technology", description="A lecture"),
        event("nature", soon, title="TECHNO NATURE"), event("melodic", soon, title="טכנו מלודי"),
        event("prefixed", soon, title="ערב קיץ", description="לילה שלם והטכנו לא נגמר"),
        event("hitech", soon, title="Product meetup", description="hi-tech evening"),
    ])  # fmt: skip
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        ids = lambda q: sorted(e["source_event_id"] for e in client.get("/events", params={"q": q}).json()["items"])
        party = ["melodic", "nature", "prefixed"]
        assert ids("טכנו") == ids("techno") == ids("בטכנו") == party
        for q in ("טכנולוגיה", "טכנולוגית", "technology"):  # the hi-tech category, no party
            assert {"he_talk", "hitech"} <= set(ids(q)) and not set(party) & set(ids(q)), q


def test_a_city_abroad_is_one_city_in_hebrew_and_english(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    seed(settings, [
        event("he", future, title="ג'ונגל", address="ברצלונה, ספרד", city="ברצלונה", country="ES", latitude=41.39, longitude=2.17),
        event("en", future, title="Deep house", address="Barcelona, Spain", city="Barcelona", country="ES", latitude=41.39, longitude=2.17),
        event("en2", future, title="Rave", address="Barcelona, Spain", city="Barcelona", country="ES", latitude=41.39, longitude=2.17),
        event("tennis", future, title="רולאן גארוס", address="Paris, France", city="Paris", country="FR", source_genres=["טניס"],
              latitude=48.85, longitude=2.35),
    ])  # fmt: skip
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        ids = lambda **p: sorted(
            e["source_event_id"] for e in client.get("/events", params={"abroad": "true", **p}).json()["items"]
        )
        assert ids(q="ברצלונה") == ids(q="barcelona") == ["en", "en2", "he"]  # either language finds both
        assert ids(city="ברצלונה") == ids(city="Barcelona") == ["en", "en2", "he"]
        assert ids(q="טניס") == ["tennis"]  # the site's own category
        cities = {
            c["value"]: c["events"] for c in client.get("/categories", params={"abroad": "true"}).json()["cities"]
        }
        assert cities == {"Barcelona": 3, "Paris": 1}  # one entry, in its most used spelling


def test_search_lists_title_matches_first_then_lineup_and_venue(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    soon = datetime.now(UTC) + timedelta(days=1)
    seed(settings, [
        event("talk", soon, title="A lecture", description="about moonlight raves"),  # soonest, text only
        event("club", soon + timedelta(days=1), title="Friday", venue_name="Moon Club"),
        event("party", soon + timedelta(days=2), title="Moon party"),
    ])  # fmt: skip
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        ids = lambda qs: [e["source_event_id"] for e in client.get(f"/events?{qs}").json()["items"]]
        assert ids("q=moon") == ["party", "club", "talk"]
        assert ids("q=lecture") == ["talk"]


def test_an_artist_is_found_by_its_name_in_the_other_alphabet(tmp_path: Path) -> None:
    from partylinks.search import skeleton

    assert skeleton("אינפקטד מאשרום") == skeleton("Infected Mushroom")
    assert skeleton("אסטרל פרוג'קשן") == skeleton("Astral Projection")
    settings = settings_for(tmp_path)
    db = seed(settings, [
        event("im", datetime.now(UTC) + timedelta(days=1), title="Psy night"),
        event("other", datetime.now(UTC) + timedelta(days=1), title="Something else"),
    ])  # fmt: skip
    with db.session() as session:  # lineups come from curated artists only: set it as stored
        session.execute(update(EventRow).where(EventRow.source_event_id == "im").values(lineup=["Infected Mushroom"]))
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        ids = lambda q: [e["source_event_id"] for e in client.get("/events", params={"q": q}).json()["items"]]
        assert ids("אינפקטד מאשרום") == ["im"]
        assert ids("infected mushroom") == ["im"]


def test_a_typo_of_a_known_name_still_finds_it(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    seed(settings, [
        event("fest", datetime.now(UTC) + timedelta(days=1), title="Summer festival"),
        event("other", datetime.now(UTC) + timedelta(days=1), title="Quiet evening"),
    ])  # fmt: skip
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        ids = lambda q: [e["source_event_id"] for e in client.get("/events", params={"q": q}).json()["items"]]
        assert ids("festivl") == ["fest"]
        assert ids("quiet") == ["other"]


def test_search_knows_weeks_months_weekdays_and_holidays() -> None:
    from datetime import date

    from partylinks.search import date_ranges, holiday_words

    r = date_ranges(date(2026, 10, 27), holiday_words(get_settings()))  # a Tuesday
    assert r["השבוע"] == (date(2026, 10, 27), date(2026, 11, 2))
    assert r["החודש"] == (date(2026, 10, 27), date(2026, 10, 31))
    assert r["בדצמבר"] == (date(2026, 12, 1), date(2026, 12, 31))
    assert r["ינואר"] == (date(2027, 1, 1), date(2027, 1, 31))  # next year's
    assert "יוני" not in r and "ראשון" not in r  # a name, and ראשון לציון
    assert r["ביום שישי"] == r["friday"] == (date(2026, 10, 30), date(2026, 10, 30))
    assert r["חנוכה"] == (date(2026, 12, 4), date(2026, 12, 12))
    assert r["פורים"] == (date(2027, 3, 19), date(2027, 3, 24))
    assert r["סילבסטר"] == (date(2026, 12, 28), date(2027, 1, 1))
    assert r["יום העצמאות"] == (date(2027, 5, 11), date(2027, 5, 12))


def test_a_search_that_finds_nothing_suggests_a_close_name(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    db = seed(settings, [event("im", datetime.now(UTC) + timedelta(days=1), title="Psy night")])
    with db.session() as session:  # lineups come from curated artists only: set it as stored
        session.execute(update(EventRow).where(EventRow.source_event_id == "im").values(lineup=["Infected Mushroom"]))
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        page = lambda q: client.get("/events", params={"q": q}).json()
        missed = page("infected mushrron")  # a consonant off: not even a sound-alike
        assert missed["total"] == 0 and missed["did_you_mean"] == "Infected Mushroom"
        assert page("psy")["did_you_mean"] is None  # found: nothing to suggest
        assert page("zzzqqq")["did_you_mean"] is None  # nothing close


def test_a_search_that_finds_nothing_is_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    settings = settings_for(tmp_path)
    seed(settings, [event("party", datetime.now(UTC) + timedelta(days=1), title="Moon party")])
    with (
        TestClient(create_app(settings, start_scheduler=False)) as client,
        caplog.at_level(logging.INFO, "partylinks.api"),
    ):
        client.get("/events?q=moon")
        client.get("/events?q=zzzqqq")
    assert [r.getMessage() for r in caplog.records if "search miss" in r.getMessage()] == ["search miss: 'zzzqqq'"]


def test_a_city_abroad_has_its_page_under_its_country(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    seed(settings, [
        event("p1", future, title="Paris night", city="Paris", country="FR", address=None, source_genres=["techno"]),
        event("p2", future, title="Paris rave", city="פריז", country="FR", address=None, source_genres=["techno"]),
        event("p3", future, title="Paris late", city="פריז, צרפת", country="FR", address=None, source_genres=["techno"]),
        event("lyon", future, title="Lyon night", city="Lyon", country="FR", address=None),
        *(event(f"tlv{i}", future, title=f"Tel Aviv night {i}") for i in range(3)),
    ])  # fmt: skip
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        paris = client.get("/abroad/france/paris")
        assert paris.status_code == 200 and "מה עושים בפריז" in paris.text and '"City"' in paris.text
        assert "Paris night" in paris.text and "Paris late" in paris.text and "Lyon night" not in paris.text
        assert client.get("/abroad/france/lyon").status_code == 410  # one event: no thin page
        assert "What's on in Paris" in client.get("/abroad/france/paris?lang=en").text
        info = client.get("/landing-info", params={"path": "/abroad/france/paris"}).json()
        assert info["country"] == "FR" and info["city"]["en"] == "Paris"
        assert info["zone"] == "Europe/Paris" and round(info["center"][0]) == 49  # the forecast strip's point
        # Its sub-pages, as an Israeli city's: a genre with enough events; tonight has none (they are in 2 days).
        techno = client.get("/abroad/france/paris/techno")
        assert techno.status_code == 200 and "בפריז" in techno.text and "Paris night" in techno.text
        assert "/abroad/france/paris/techno" in [link["path"] for link in info["links"]]
        assert client.get("/abroad/france/paris/karaoke").status_code == 410
        assert client.get("/abroad/france/paris/tonight").status_code == 410
        assert client.get("/landing-info", params={"path": "/city/tel-aviv"}).json()["zone"] == settings.timezone
        assert "/abroad/france" in [link["path"] for link in info["links"]]
        assert 'href="/abroad/france/paris"' in client.get("/abroad/france").text
        assert "/abroad/france/paris" in client.get("/sitemap-1.xml").text
        index = client.get("/cities-index", params={"lang": "en"}).json()
        assert index[0]["code"] == "IL" and index[0]["cities"][0]["path"] == "/city/tel-aviv"
        assert index[1] == {"code": "FR", "name": "France", "path": "/abroad/france", "events": 4,
                            "cities": [{"path": "/abroad/france/paris", "name": "Paris", "events": 3}]}  # fmt: skip
        page = client.get("/cities")
        assert page.status_code == 200 and 'href="/abroad/france/paris"' in page.text and 'href="/city/tel-aviv"' in page.text


def test_abroad_filters_come_from_the_stored_events(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    seed(settings, [
        event("berlin", future, title="Berlin night", city="ברלין", country="DE", address=None),
        event("paris", future, title="Paris night", city="פריז", country="FR", address=None),
        event("later", future + timedelta(days=10), title="Paris later", city="פריז", country="FR", address=None),
        event("home", future, title="Tel Aviv night"),
    ])  # fmt: skip
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        facets = client.get("/categories?abroad=true").json()
        assert {f["value"]: f["events"] for f in facets["countries"]} == {"FR": 2, "DE": 1}
        cities = client.get("/categories?abroad=true&country=FR").json()["cities"]
        assert [c["value"] for c in cities] == ["פריז"]
        until = (future + timedelta(days=1)).date().isoformat()
        page = client.get(f"/events?abroad=true&city=פריז&date_to={until}T23:59:59").json()
        assert [e["title"] for e in page["items"]] == ["Paris night"]


def test_geocoder_never_asks_for_just_the_town_or_a_generic_hall_name() -> None:
    from types import SimpleNamespace

    from partylinks.geo import candidates

    def queries(venue: str, city: str | None) -> list[str]:
        return candidates(SimpleNamespace(venue_name=venue, city=city, address=None, in_target_city=None))

    # "רעננה, רעננה" answered with a park: every Ra'anana hall landed there, then was cleared, every run.
    assert queries("רעננה", "רעננה") == []
    # Unknown city: "היכל התרבות" + the Tel Aviv default put other cities' halls on Tel Aviv's.
    assert queries("היכל התרבות", None) == []
    assert "היכל התרבות, תל אביב" not in queries("היכל התרבות מעלה אדומים", None)
    # With its city, or a name that carries one, a hall is specific.
    assert queries("היכל התרבות", "רעננה") == ["היכל התרבות, רעננה"]
    assert "מרכז המוסיקה רעננה, רעננה" in queries("מרכז המוסיקה רעננה", "רעננה")


def test_one_complex_under_many_names_is_not_a_placeholder_point() -> None:
    from partylinks.geo import distinct_venues, venue_key

    # Real production points (Oct 2026): halls and spellings of one place, cleared every pass before.
    for names in (
        ["תיאטרון ירושלים", "תאטרון ירושלים אולם שרובר", "אולם שרובר", "אולם שרובר תיאטרון ירושלים"],
        ["המשכן לאמנויות הבמה באר שבע", "אולם 1 המשכן לאמנויות הבמה באר שבע", "בית האופרה המשכן לאמנויות הבמה"],
        ["קאמרי", "תיאטרון הקאמרי", "תיאטרון הקאמרי אולם 1", "תיאטרון הקאמרי אולם 3"],
    ):
        assert distinct_venues({venue_key(n) or "" for n in names}) == 1, names
    # A real placeholder (one point sent for unrelated clubs) still counts each.
    assert distinct_venues({venue_key(n) or "" for n in ("בארבי", "גגרין", "הבלוק", "לבונטין 7")}) == 4


def test_a_generic_hall_name_never_lends_its_point_to_another_city_s_hall() -> None:
    from partylinks.geo import _venue_match, venue_key

    known: dict[Any, dict[str, tuple[float, float]]] = {venue_key("היכל התרבות"): {"תל אביב": (32.073, 34.78)}, venue_key("הקאמרי"): {"תל אביב": (32.077, 34.784)}}
    assert _venue_match(known, "היכל התרבות מנשה בגן שמואל", None) is None  # took Tel Aviv's hall before
    assert _venue_match(known, "תיאטרון הקאמרי אולם 1", "תל אביב") == (32.077, 34.784)  # a real name still matches


def test_tel_aviv_is_assumed_only_for_events_known_to_be_there() -> None:
    from types import SimpleNamespace

    from partylinks.geo import candidates

    unknown = candidates(
        SimpleNamespace(venue_name="היכל התרבות מנשה בגן שמואל", city=None, address=None, in_target_city=None)
    )
    assert not any("תל אביב" in q for q in unknown)  # was answered with Tel Aviv's culture hall
    known = candidates(SimpleNamespace(venue_name="בארבי", city=None, address=None, in_target_city=True))
    assert known == ["בארבי, תל אביב"]


def test_a_point_its_own_text_contradicts_teaches_no_other_event(tmp_path: Path) -> None:
    from partylinks.geo import Geocoder, _venue_match

    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    # A wrong Tel Aviv point on a hall the name places in the Sharon ("מנשה בגן שמואל").
    db = seed(settings, [event("wrong", future, venue_name="היכל התרבות מנשה בגן שמואל", address=None,
                               latitude=32.0734714, longitude=34.7800344)])  # fmt: skip
    enricher = Enricher(settings.enrichment, settings.timezone)
    geo = Geocoder(
        settings.geocoding, enricher.areas, settings.enrichment.target_city.aliases, db, settings.enrichment.cities
    )
    with db.session(write=False) as session:
        rows = geo._placed_rows(session)
    known, _ = geo._known(rows)
    assert _venue_match(known, "היכל התרבות מנשה בגן שמואל", None) is None


def test_placed_points_survive_the_next_pass(tmp_path: Path) -> None:
    """The pass placed points drop_bad_points cleared on the next pass ("region"): the same 188 events
    were placed and dropped again, many times an hour (Oct 2026). Placed now = still there next pass."""
    from partylinks.geo import Geocoder

    settings = settings_for(tmp_path)
    tlv = (32.0734714, 34.7800344)
    settings.geocoding.venues = {"קיבוץ הגושרים": tlv, "בארבי": (32.0535, 34.7627)}
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [event("galilee", future, venue_name="קיבוץ הגושרים", address=None),
                         event("barby", future, venue_name="בארבי")])  # fmt: skip
    enricher = Enricher(settings.enrichment, settings.timezone)
    geo = Geocoder(
        settings.geocoding, enricher.areas, settings.enrichment.target_city.aliases, db, settings.enrichment.cities
    )
    first, second = geo.locate_missing(network=False), geo.locate_missing(network=False)
    with db.session() as session:
        placed = {r.source_event_id: r.latitude for r in session.query(EventRow)}
    assert placed == {"galilee": None, "barby": 32.0535}  # a Tel Aviv point for a Galilee kibbutz: never placed
    assert (first.located, second.located, second.missing) == (1, 0, 1)  # barby stayed placed


def test_region_words_that_are_also_names_or_streets_do_not_contradict_a_point() -> None:
    from partylinks.config import Settings

    areas = Enricher(Settings().enrichment, "Asia/Jerusalem").areas
    # Real production points (Oct 2026), all correct, cleared every pass before.
    for venue, lat, lng in (
        ("אולם גולן, בית יד לבנים", 32.1465, 34.8406),
        ("תיאטרון הצפון", 32.8217, 35.0744),
        ("האנגר גשר- אילת 11 תא-יפו", 32.0984, 34.7745),
        ("גלרית הפוסט, שדרות ויצמן 27", 32.1389, 34.8183),
    ):
        assert not areas.contradicts(None, venue, None, lat, lng), venue
    assert areas.contradicts("שדרות", "מועדון", None, 32.08, 34.78)  # the city field still counts
    assert areas.contradicts(None, "קיבוץ הגושרים", None, 31.25, 34.79)  # an unambiguous place still does


def test_an_event_in_israel_placed_abroad_loses_the_point() -> None:
    from partylinks.config import Settings

    areas = Enricher(Settings().enrichment, "Asia/Jerusalem").areas
    assert not areas.in_israel(41.706, -7.642)  # beatradar's "North", in Portugal
    assert areas.in_israel(29.532, 34.94) and areas.in_israel(32.08, 34.78)  # Eilat, Tel Aviv


def test_old_addresses_move_to_the_domain_only_once_base_url_is_the_domain(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    settings.security.redirect_hosts = ["www.spotx.fun"]
    settings.site.base_url = "https://www.spotx.fun"  # base_url is that host: nothing moves
    with TestClient(create_app(settings), headers={"user-agent": "Mozilla/5.0"}) as client:
        assert client.get("/health", headers={"host": "www.spotx.fun"}).status_code == 200
        assert client.get("/robots.txt", headers={"host": "www.spotx.fun"}, follow_redirects=False).status_code == 200
    settings.site.base_url = "https://spotx.fun"
    with TestClient(create_app(settings), headers={"user-agent": "Mozilla/5.0"}) as client:
        r = client.get("/events?q=techno", headers={"host": "www.spotx.fun"}, follow_redirects=False)
        assert r.status_code == 301 and r.headers["location"] == "https://spotx.fun/events?q=techno"
        assert client.get("/health", headers={"host": "www.spotx.fun"}).status_code == 200  # Railway's probe


def test_contact_addresses_never_appear_as_text(tmp_path: Path) -> None:
    import base64

    settings = settings_for(tmp_path)
    address = "someone@example.com"
    settings.site.email = settings.site.privacy.email = settings.site.accessibility.email = address
    settings.site.accessibility.coordinator = "Coordinator"
    with TestClient(create_app(settings), headers={"user-agent": "Mozilla/5.0"}) as client:
        site = client.get("/site")
        assert "@" not in site.text and "example" not in site.text  # nothing for a harvester to match
        assert base64.b64decode(site.json()["email"]).decode()[::-1] == address  # the page decodes it on a click
        for path in ("/contact", "/partners", "/privacy", "/accessibility"):
            page = client.get(path, headers={"user-agent": "Googlebot"})
            assert address not in page.text, path


def test_search_knows_kinds_regions_and_ticket_sites_by_everyday_names(tmp_path: Path) -> None:
    from partylinks.search import _vocabulary

    vocab = _vocabulary(settings_for(tmp_path))
    for name in ("מסיבה", "מסיבת טבע", "הופעה", "ג'אז", "ג׳אז", "ראפ", "גוש דן", "בצפון", "zygo", "גו אאוט", "תיאטרון"):
        assert name in vocab, name


def test_search_by_area_does_not_rank_titles_holding_its_words(tmp_path: Path) -> None:
    from partylinks.search import relevance

    cfg = settings_for(tmp_path)
    assert relevance("גוש דן", cfg) is None
    assert relevance("zygo", cfg) is None
    assert relevance("טכנו בגוש דן", cfg) is not None
    # A site name with sound-alike artists: no words left, so no empty "WHEN  THEN" (prod 500 on q=chillz).
    from sqlalchemy.dialects import postgresql

    rank = relevance("chillz", cfg, ["Ekloz"])
    assert rank is not None
    sql = str(rank.compile(dialect=postgresql.dialect()))
    assert "WHEN  THEN" not in sql and "lineup" in sql


def test_a_served_page_has_one_title() -> None:
    from partylinks.seo import _strip_title

    # The template's static title says what the home's injected one says: still only one stays.
    for static in ("<title>SPOTX · כל האירועים בישראל</title>", "<title>old</title>"):
        html = _strip_title(f"<head>{static}\n<title>SPOTX · כל האירועים בישראל</title></head>", "")
        assert html.count("<title>") == 1 and "כל האירועים בישראל" in html


def test_event_page_lists_more_at_its_venue(tmp_path: Path) -> None:
    from partylinks.seo import event_page

    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [event(e, future + timedelta(hours=i), venue_name="Barby") for i, e in enumerate("abc")])
    with db.session() as session:  # a thin event page left out of Google's index: its venue's other events
        page = event_page(session, settings, "he", "test:a")
        assert page and "עוד בBarby" in page.body and "Techno night b" in page.body and "Techno night a</a>" not in page.body  # not in its own list
        settings.site.related_events = 0
        assert "עוד ב" not in event_page(session, settings, "he", "test:a").body  # type: ignore[union-attr]


def test_a_daily_place_is_one_page_its_venue(tmp_path: Path) -> None:
    from partylinks.seo import event_page, sitemap_urls

    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [event("bar", future, venue_name="Radler", extra={"happy_hour": True}), event("gig", future)])
    with db.session() as session:  # a new listing each day it is open: canonical and sitemap are the venue page
        assert event_page(session, settings, "he", "test:bar").path == "/venue/Radler"  # type: ignore[union-attr]
        urls = "".join(sitemap_urls(session, settings))
        gig, bar = (session.get(EventRow, i) for i in ("test:gig", "test:bar"))
        assert gig and bar and gig.code and bar.code
        assert f"/e/{gig.code}" in urls and f"/e/{bar.code}" not in urls and "/venue/Radler" in urls


def test_a_listing_with_no_point_takes_its_duplicates(tmp_path: Path) -> None:
    """DECISION at Gagarin, 2026-11-12: one listing had no point, its duplicates did (665 such events)."""
    from partylinks.geo import Geocoder

    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [
        event("pinned", future, title="Decision", venue_name="Gagarin", latitude=32.0535, longitude=34.7744),
        event("bare", future, title="Decision festival", city="תל אביב"),
        event("alone", future, title="Elsewhere", city="תל אביב"),
    ])  # fmt: skip
    with db.session() as session:
        rows = {r.source_event_id: r for r in session.query(EventRow)}
        rows["bare"].group_id = rows["pinned"].group_id
        rows["bare"].is_primary = False
    enricher = Enricher(settings.enrichment, settings.timezone)
    geo = Geocoder(settings.geocoding, enricher.areas, settings.enrichment.target_city.aliases, db)
    assert geo._from_duplicates() == 1
    with db.session() as session:
        points = {r.source_event_id: (r.latitude, r.longitude) for r in session.query(EventRow)}
    assert points["bare"] == (32.0535, 34.7744) and points["alone"] == (None, None)


def test_a_city_abroad_is_named_in_hebrew_not_yiddish() -> None:
    from partylinks.places import city_abroad
    from partylinks.seo import hebrew_city_name

    names = {city: hebrew_city_name(city_abroad(city, code)[1]) for city, code in  # type: ignore[index]
             [("Barcelona", "ES"), ("Paris", "FR"), ("London", "GB"), ("New York City", "US"), ("Dubai", "AE")]}  # fmt: skip
    assert names == {"Barcelona": "ברצלונה", "Paris": "פריז", "London": "לונדון", "New York City": "ניו יורק", "Dubai": "דובאי"}


def test_every_routed_json_answer_carries_its_size_before_gzip(tmp_path: Path) -> None:
    """x-body-length on a cache miss too (CachedPages._body_length): every page's loader shows a real percent."""
    settings = settings_for(tmp_path)
    seed(settings, [event("a", datetime.now(UTC) + timedelta(days=1), description="x" * 3000)])
    with TestClient(create_app(settings)) as client:
        for path in ("/events?q=nothing-cached", "/events/test:a"):
            answer = client.get(path, headers={"Accept-Encoding": "gzip"})
            assert answer.status_code == 200, path
            assert answer.headers["x-body-length"] == str(len(answer.content)), path


def test_map_reads_the_ticket_sites_in_chunks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every event at once passed Postgres's 65,535 parameters in one IN list (68k groups, 25.11.2026: a 500)."""
    import partylinks.api

    monkeypatch.setattr(partylinks.api, "_IN_CHUNK", 1)  # one group per query: every chunk read
    settings = settings_for(tmp_path)
    start = datetime.now(UTC) + timedelta(days=1)
    seed(settings, [event(i, start, latitude=32.06 + n / 100, longitude=34.77) for n, i in enumerate("abc")])
    with TestClient(create_app(settings)) as client:
        pins = client.get("/events/map").json()["items"]
    assert sorted(p["id"] for p in pins) == ["test:a", "test:b", "test:c"]


def test_compact_map_carries_the_same_pins_in_columns(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    start = datetime.now(UTC) + timedelta(days=1)
    seed(settings, [event(i, start, latitude=32.06 + n / 100, longitude=34.77) for n, i in enumerate("ab")])
    with TestClient(create_app(settings)) as client:
        full = client.get("/events/map").json()
        compact = client.get("/events/map?compact=true").json()
    fields = compact["fields"]
    assert compact["unplaced"] == full["unplaced"] and len(compact["rows"]) == len(full["items"])
    for pin, row in zip(full["items"], compact["rows"], strict=True):
        got = dict(zip(fields, row, strict=True))
        assert (got["id"], got["code"], got["title"]) == (pin["id"], pin["code"], pin["title"])
        assert got["slug"] is None if pin["code"] else got["slug"] == pin["slug"]  # eventPath: the code first
        start_at = datetime.fromisoformat(pin["start_at"]).replace(microsecond=0)  # the test's start has microseconds
        assert datetime.fromtimestamp(got["start"], UTC) == start_at
        assert (got["lat"], got["lng"]) == (round(pin["latitude"], 5), round(pin["longitude"], 5))
        assert compact["site_sets"][got["sites"]] == pin["sources"]
        assert (compact["venues"][got["venue"]] if got["venue"] is not None else None) == pin["venue_name"]
        assert got["local_date"] == pin["local_date"] and bool(got["time_known"]) == pin["time_known"]


def test_a_cached_list_refreshes_with_the_time_of_its_refresh(tmp_path: Path) -> None:
    """The filters hold the time as SQL literals and the cache refreshes a stale entry with the route's stored
    build: "open now" stayed at its first build's moment and never listed an event that started after it
    (1.12.2026)."""
    settings = settings_for(tmp_path)
    settings.api.cache_ttl_seconds, settings.api.cache_min_fresh_seconds = 0.5, 0
    with TestClient(create_app(settings), headers={"user-agent": "Mozilla/5.0"}) as client:
        starts = datetime.now(UTC) + timedelta(seconds=4)  # after the app's startup, however slow the machine
        seed(settings, [event("soon", starts)])
        assert client.get("/events?open_now=true").json()["total"] == 0  # not started yet
        while datetime.now(UTC) < starts + timedelta(seconds=1):
            clock.sleep(0.2)
        deadline = clock.monotonic() + 10
        total = 0
        while not total and clock.monotonic() < deadline:  # a stale copy first, then the refreshed one
            total = client.get("/events?open_now=true").json()["total"]
            clock.sleep(0.3)
        assert total == 1


def test_a_crawlers_search_is_not_counted(tmp_path: Path) -> None:
    """Crawlers' searches filled the admin's searches tab, built or from the cache (1.12.2026)."""
    settings = settings_for(tmp_path)
    seed(settings, [event("a", datetime.now(UTC) + timedelta(days=1))])
    bot = {"user-agent": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"}
    with TestClient(create_app(settings), headers={"user-agent": "Mozilla/5.0"}) as client:
        for _ in range(2):  # built, then from the cache
            assert client.get("/events?q=techno&sponsored=true", headers=bot).status_code == 200
        client.get("/events?q=jazz&sponsored=true")  # a visitor's: counted
        deadline = clock.monotonic() + 5
        while (top := client.get("/admin/api/searches?days=7").json()["top"]) == [] and clock.monotonic() < deadline:
            clock.sleep(0.1)
        clock.sleep(0.5)  # any late write of the crawler's
        top = client.get("/admin/api/searches?days=7").json()["top"]
    assert [t["q"] for t in top] == ["jazz"]


def test_an_event_beyond_the_green_line_outside_israeli_towns_is_off_the_site(tmp_path: Path) -> None:
    """The owner's rule (2.12.2026): an event pinned in a Palestinian town (Ramallah) is never shown, in lists or on
    the map; one in an Israeli town there (Ariel) is, with its city."""
    from partylinks.service import ScrapeService

    settings = settings_for(tmp_path)
    soon = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [
        event("ramallah", soon, address=None, city=None, latitude=31.9038, longitude=35.2034, title="Night in Ramallah"),
        event("ariel", soon, address=None, city=None, latitude=32.1061, longitude=35.1878, title="Night in Ariel"),
    ])  # fmt: skip
    service = ScrapeService(settings, db)
    try:
        service.recompute_areas()
    finally:
        service.shutdown()
    with TestClient(create_app(settings), headers={"user-agent": "Mozilla/5.0"}) as client:
        listed = {e["title"]: e for e in client.get("/events?page_size=50").json()["items"]}
        pins = {e["title"] for e in client.get("/events/map").json()["items"]}
    assert "Night in Ramallah" not in listed and "Night in Ramallah" not in pins
    assert listed["Night in Ariel"]["city"] == "אריאל" and "Night in Ariel" in pins
