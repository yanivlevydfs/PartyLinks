"""Parser tests against trimmed real payloads captured from each site."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from partylinks.artistdb import ArtistBook
from partylinks.artists import ArtistProfile
from partylinks.db import Database
from partylinks.models import TicketKind, TierStatus
from partylinks.scrapers import barby, eventer, goout, grayclub, hulyo, mevalim, selector, tickchak, zygo

FIXTURES = Path(__file__).parent / "fixtures"
TZ = "Asia/Jerusalem"


def load(name: str) -> Any:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def test_goout_reads_every_ticket_tier_with_rounds_fee_and_status() -> None:
    templates = ["https://images.go-out.co/events/{event_id}{cover_timestamp}_coverImage.jpg"]
    event = goout.parse_event(
        load("goout_event"), "https://www.go-out.co/event/1792399854329", TZ, load("goout_tickets"), templates
    )

    assert event.source_event_id == "6ad5d9db4b18d81c2451751b"
    assert event.start_at is not None and event.start_at.utcoffset() is not None
    assert [(t.name, t.price, t.status) for t in event.tickets] == [
        ("כרטיסים מוזלים למקדימים", Decimal(15), TierStatus.SOLD_OUT),
        ("כרטיס כניסה", Decimal(30), TierStatus.ON_SALE),
        ("הזדמנות אחרונה", Decimal(50), TierStatus.ON_SALE),
    ]
    entry = event.tickets[1]
    assert entry.service_fee == Decimal("1.50") and entry.total_price == Decimal("31.50")
    assert entry.kind is TicketKind.PAID
    assert event.min_price == Decimal(30) and event.max_price == Decimal(50)
    assert event.image_url == "https://images.go-out.co/events/6ad5d9db4b18d81c2451751b1792403787340_coverImage.jpg"


def test_goout_venue_from_short_address_only_when_geocoded_to_a_numbered_street() -> None:
    venue = goout._venue_from_address
    assert venue("Moonchild - מון צ'ילד, Tel Aviv-Yafo, ישראל", "Post box 6371 Hangar 23, Tel Aviv port, Israel") == (
        "Moonchild - מון צ'ילד"
    )
    assert venue("GOAT TLV, שדרות רוטשילד, תל אביב-יפו, ישראל", "Rothschild Blvd 24, Tel Aviv, Israel") == "GOAT TLV"
    assert venue("ברקת, פתח תקווה, ישראל", "Bareket St, Petah Tikva, Israel") is None
    assert venue("Theaterplein 1, Anvers, Belgique", "Theaterplein 1, 2000 Antwerpen, Belgium") is None
    assert venue("Tulum, Quintana Roo, Mexico", "Tulum, Quintana Roo, Mexico") is None
    assert venue("שדרות רוטשילד 33, תל אביב-יפו, ישראל", None) is None
    assert venue("Corso d'Italia, 96b, Rome, Italy", "Corso d'Italia, 96b, 00198 Roma RM, Italy") is None
    assert venue("2819 Nicollet Avenue, Minneapolis, MN, USA", "2819 Nicollet Ave, Minneapolis, USA") is None


def test_goout_falls_back_to_schema_offers_without_ticket_api() -> None:
    event = goout.parse_event(load("goout_event"), "https://www.go-out.co/event/1792399854329", TZ, {"status": False})
    assert event.tickets and all(t.price is not None for t in event.tickets)


def test_eventer_free_and_paid_tiers() -> None:
    event = eventer.parse_event(load("eventer_event"), load("eventer_tickets"), "https://www.eventer.co.il/m302f", TZ)

    kinds = {t.kind for t in event.tickets}
    assert kinds == {TicketKind.FREE, TicketKind.PAID}
    assert event.min_price == 0 and event.max_price == Decimal(109)
    assert event.venue_name and event.city and event.latitude
    assert event.extra["venue_profile"] == "eventer-63f0a9f4cd384f30dba03a2e"  # the site's venue (logo, about)
    assert len(event.images) >= 2


def test_eventer_sold_out_tier_keeps_face_value() -> None:
    tickets = {"ticketTypes": [{"_id": "a", "name": "רמה 1", "price": 399}, {"_id": "b", "name": "יציע", "price": -1, "originalPrice": 199}]}
    event = eventer.parse_event(load("eventer_event"), tickets, "https://www.eventer.co.il/vlf2f", TZ)

    sold_out = event.tickets[1]  # price -1 = this tier sold out
    assert sold_out.price == Decimal(199) and sold_out.status is TierStatus.SOLD_OUT
    assert event.min_price == event.max_price == Decimal(399)


def test_zygo_tickets_and_location() -> None:
    event = zygo.parse_event(load("zygo_event"), "https://zygo.co.il/event/x/zygo")

    assert event.tickets and all(t.price is not None for t in event.tickets)
    assert event.city == "Tel Aviv-Yafo"
    assert event.description and "<" not in event.description


def test_tickchak_section_items() -> None:
    items = load("tickchak_section")["events"]
    events = [tickchak.parse_event(item, "https://live.tickchak.co.il") for item in items]

    assert events and all(e.url.host == "live.tickchak.co.il" for e in events)
    assert all(e.min_price is not None and e.extra["provider"] for e in events)
    # 0 / 0 is "no price known" (a phone-only, sold-out lecture), never free entry.
    unpriced = tickchak.parse_event({**items[0], "minPrice": 0, "maxPrice": 0}, "https://live.tickchak.co.il")
    assert (unpriced.min_price, unpriced.max_price) == (None, None)


def test_tickchak_artist_profiles_merge_into_artist_book(tmp_path: Path) -> None:
    items = load("tickchak_section")["events"]
    profiles = [p for item in items for p in tickchak.parse_event(item, "https://live.tickchak.co.il").artist_profiles]
    balishag = next(p for p in profiles if p.name == "Balishag")
    assert balishag.profile_url == "https://live.tickchak.co.il/balishag"
    assert balishag.spotify_url and "spotify.com" in balishag.spotify_url

    db = Database(os.environ["PARTYLINKS_DATABASE__URL"])
    db.create_schema()
    book = ArtistBook(db)
    book.save_profiles([ArtistProfile("Balishag", "goout", image_url="https://img/b.jpg")])
    book.save_profiles([balishag])  # a sparser profile from another source keeps the photo
    stored = book.profiles()["balishag"]
    assert stored.image_url is None and stored.spotify_url == balishag.spotify_url  # never the site's URL
    assert book.pending_photos("goout", ["balishag"], timedelta(0), None) == [("balishag", "https://img/b.jpg")]


def test_tickchak_discovers_sections_from_page_layout() -> None:
    page = {
        "pageDesign": {
            "sections": [
                {"sectionId": 2, "type": "promotedSlider"},
                {"sectionId": 4, "type": "eventSlider"},
                {"sectionId": 5, "type": "loopSections", "content": "event"},
                {"sectionId": 6, "type": "artistSlider"},
            ]
        },
        "sectionsData": {"loopSections": {"5": {"sliders": [{"id": "thisWeek"}, {"id": "weekend"}]}}},
    }
    assert tickchak.discover_section_ids(page) == ["4", "5_thisWeek", "5_weekend"]


def test_selector_ticket_tiers() -> None:
    event = selector.parse_event(load("selector_event"), "https://selector.org.il/e/{event_link}")

    assert str(event.url).startswith("https://selector.org.il/e/")
    assert event.tickets
    assert all(t.admits >= 1 and t.price is not None for t in event.tickets)


def test_barby_sequential_tiers_and_single_price() -> None:
    from partylinks.config import Settings
    from partylinks.scrapers import barby

    cfg = barby.BarbySettings.model_validate(Settings().sources["barby"])
    shows = load("barby_shows")

    rounds = barby.parse_event(**{k: shows["2"][k] for k in ("listed", "details", "tiers")}, s=cfg, timezone=TZ)
    assert [t.status for t in rounds.tickets] == [TierStatus.SOLD_OUT, TierStatus.ON_SALE]
    assert rounds.tickets[0].price_rounds == [85.0, 105.0]
    assert rounds.min_price == Decimal(105) and rounds.city and rounds.images

    single = barby.parse_event(**{k: shows["1"][k] for k in ("listed", "details", "tiers")}, s=cfg, timezone=TZ)
    assert len(single.tickets) == 1 and single.tickets[0].price == Decimal(245)


def test_barby_skips_the_placeholder_show_0() -> None:
    import asyncio

    from partylinks.config import HttpSettings, Settings
    from partylinks.scrapers import barby

    cfg = barby.BarbySettings.model_validate(Settings().sources["barby"])
    scraper = barby.BarbyScraper(cfg, HttpSettings(), TZ)
    asked: list[Any] = []

    async def fake_get_json(url: str, **_: object) -> Any:
        if url.endswith(cfg.list_path):
            return {"returnShow": {"show": [{"showId": 0, "showName": "אתר"}]}}
        asked.append(url)
        return {}

    scraper.get_json = fake_get_json  # type: ignore[method-assign]

    async def run() -> list[Any]:
        return [e async for e in scraper.scrape()]

    # showId 0 ("אתר", no date) answered 404 on its detail pages: every run ended partial (Nov 2026).
    assert asyncio.run(run()) == [] and asked == [] and not scraper.failures


def test_barby_drops_the_customer_service_row() -> None:
    import asyncio

    from partylinks.config import HttpSettings, Settings
    from partylinks.scrapers import barby

    cfg = barby.BarbySettings.model_validate(Settings().sources["barby"])
    scraper = barby.BarbyScraper(cfg, HttpSettings(), TZ)
    rows = [
        {"showId": "3298", "showDate": "31/12/2029", "showTime": "21:00", "showName": "מייל שירות הלקוחות"},
        {"showId": "5593", "showDate": "02/02/2027", "showTime": "21:00", "showName": "דודו טסה - מופע 360"},
    ]

    async def fake_get_json(url: str, **_: object) -> Any:
        return {"returnShow": {"show": rows}} if url.endswith(cfg.list_path) else {}

    scraper.get_json = fake_get_json  # type: ignore[method-assign]

    async def run() -> list[Any]:
        return [e async for e in scraper.events()]

    # The shows list carries the site's contact row ("מייל שירות הלקוחות", dated 2029): not a show (Nov 2026).
    assert [e.source_event_id for e in asyncio.run(run())] == ["5593"]


def test_grayclub_cards_and_event_page() -> None:
    from partylinks.config import Settings
    from partylinks.scrapers import grayclub

    cfg = grayclub.GrayclubSettings.model_validate(Settings().sources["grayclub"])
    cards = grayclub.parse_cards((FIXTURES / "grayclub_cards.html").read_text(encoding="utf-8"), cfg.selectors)
    assert len(cards) == 3 and all("/event/" in c["url"] for c in cards)

    page = (FIXTURES / "grayclub_event.html").read_text(encoding="utf-8")
    event = grayclub.parse_event(page, cards[0], cfg, TZ)
    assert event.title and event.description
    assert event.start_at is not None and (event.start_at.hour, event.start_at.minute) == (21, 0)
    assert event.min_price == Decimal(98) and event.tickets[0].kind is TicketKind.PAID
    assert event.address and event.extra["purchase_url"] and event.images


def test_hulyo_feed_filters_areas_and_merges_promoted() -> None:
    from partylinks.config import Settings
    from partylinks.scrapers import hulyo

    cfg = hulyo.HulyoSettings.model_validate(Settings().sources["hulyo"])
    feed = load("hulyo_shows")
    assert len(hulyo.list_deals(feed, [])) == 3
    assert cfg.areas == []  # every area
    deals = hulyo.list_deals(feed, ["תל אביב והמרכז"])
    assert len(deals) == 1 and deals[0]["areaName"] == "תל אביב והמרכז"

    event = hulyo.parse_event(deals[0], cfg, TZ)
    assert event.title and event.venue_name and event.address
    assert event.start_at is not None and event.start_at.utcoffset() is not None
    assert event.min_price is not None and event.tickets[0].kind is TicketKind.PAID
    assert f"id={deals[0]['id']}" in str(event.url)


def test_mevalim_rows_deal_price_and_sold_out() -> None:
    from partylinks.scrapers import mevalim

    rows = mevalim.parse_rows((FIXTURES / "mevalim_rows.html").read_text(encoding="utf-8"))
    region = "https://www.mevalim.co.il/central/"
    on_sale, sold = (mevalim.parse_row(r, region, TZ) for r in rows)

    assert on_sale.source_event_id == "131652" and on_sale.title == "חידון חברים"
    assert (on_sale.venue_name, on_sale.city) == ("ספוט הוסטל", "תל אביב")
    assert on_sale.start_at is not None and (on_sale.start_at.day, on_sale.start_at.hour) == (20, 21)
    assert on_sale.min_price == Decimal(54) and on_sale.extra["original_price"] == 66
    assert str(on_sale.url) == "https://tickets.mevalim.co.il/event/dV8dtbEB15BVjYo"  # tracking query dropped
    assert not on_sale.is_sold_out

    assert sold.is_sold_out and str(sold.url) == region and sold.min_price is None


def test_mevalim_artwork_pages_soonest_first() -> None:
    rows = mevalim.parse_rows((FIXTURES / "mevalim_rows.html").read_text(encoding="utf-8"))
    events = [mevalim.parse_row(r, "https://www.mevalim.co.il/central/", TZ) for r in rows]
    events[0].start_at, events[1].start_at = events[1].start_at, None
    assert mevalim.soonest_first(events[::-1]) == events  # dated before undated


def test_mevalim_artwork_from_event_page() -> None:
    from partylinks.scrapers import mevalim

    # Shape of a tickets.mevalim.co.il event page (Next.js): optimizer <img> + og:image.
    page = (
        '<html><head><meta property="og:image" content="https://tickets-api.mevalim.co.il/up/social.jpg">'
        '</head><body><img alt="" src="/_next/image?url=https%3A%2F%2Ftickets-api.mevalim.co.il%2Fup%2Fmain.jpeg'
        '&amp;w=1920&amp;q=75"></body></html>'
    )
    assert mevalim.parse_artwork(page) == [
        "https://tickets-api.mevalim.co.il/up/main.jpeg",
        "https://tickets-api.mevalim.co.il/up/social.jpg",
    ]
    assert mevalim.parse_artwork("<html><body>no artwork</body></html>") == []


def test_mevalim_reuses_stored_artwork_without_a_request() -> None:
    import asyncio

    from partylinks.config import Settings
    from partylinks.models import ScrapedEvent
    from partylinks.scrapers import build_scraper

    scraper = build_scraper("mevalim", Settings())
    scraper.known_images = {"1": ["https://img.example/stored.jpg"]}

    async def no_network(*args: object, **kwargs: object) -> str:
        raise AssertionError("an event with stored artwork must not be fetched")

    scraper.get_text = no_network  # type: ignore[method-assign]
    event = ScrapedEvent(source="mevalim", source_event_id="1", url="https://tickets.example/event/1", title="Show")
    result = asyncio.run(scraper._with_artwork(event))  # type: ignore[attr-defined]
    assert result.images == ["https://img.example/stored.jpg"]


def test_mevalim_skips_artwork_for_events_that_will_be_dropped() -> None:
    import asyncio

    from partylinks.config import Settings
    from partylinks.models import ScrapedEvent
    from partylinks.scrapers import build_scraper

    scraper = build_scraper("mevalim", Settings())
    scraper.wanted = lambda event: event.city == "תל אביב"

    async def no_network(*args: object, **kwargs: object) -> str:
        raise AssertionError("an event outside the target city must not be fetched")

    scraper.get_text = no_network  # type: ignore[method-assign]
    haifa = ScrapedEvent(source="mevalim", source_event_id="9", url="https://tickets.example/event/9", title="X", city="חיפה")
    assert asyncio.run(scraper._with_artwork(haifa)).images == []  # type: ignore[attr-defined]


def test_eventer_artist_catalog_keeps_both_spellings_and_links() -> None:
    slide = load("eventer_artists")["slides"][0]
    profiles = eventer.parse_artist(slide, load("eventer_artist"), "https://www.eventer.co.il/artists/{link_name}")
    assert [p.name for p in profiles] == ["בוריס ברצ'ה", "Boris Brejcha"]
    boris = profiles[1]
    assert boris.profile_url == "https://www.eventer.co.il/artists/boris_brejcha"
    assert boris.image_url and boris.image_url.startswith("https://images.eventer.co.il/")
    assert "https://www.instagram.com/borisbrejcha" in boris.links
    # Catalog only (artist already known): photo and page, no links.
    assert eventer.parse_artist(slide, {}, "https://e/{link_name}")[1].links == []


def test_mevalim_artist_pages_drop_placeholder_photos() -> None:
    pages = load("mevalim_artist_pages")
    photos = {695988: "https://www.mevalim.co.il/wp-content/uploads/a.jpg"}  # 115240 (placeholder) not resolved
    profiles = [p for page in pages if (p := mevalim.parse_artist_page(page, "singer", photos))]
    assert [p.name for p in profiles] == ["עופר ניסים", "שרים החלונות הגבוהים", "האחים זו-ארץ"]
    assert profiles[0].image_url is None and profiles[1].image_url == photos[695988]
    assert profiles[0].kind == "singer" and (profiles[0].profile_url or "").startswith("https://www.mevalim.co.il/shows/")
    assert mevalim.parse_artist_page({"title": {"rendered": "הופעות חיות בחיפה"}}, "singer", {}) is None


def test_barby_show_name_gives_headliner_and_guests() -> None:
    cases = {
        "איתי לוי - בבארבי": ["איתי לוי"],
        "ויתרתי VS כוח וידאו": ["ויתרתי", "כוח וידאו"],
        "אקו x מיצי: THE NEW ACT!": ["אקו", "מיצי"],
        "רונה קינן - במופע להקה חדש! אורחים :שלומי שבן , ערן צור.": ["רונה קינן", "שלומי שבן", "ערן צור"],
        "זהבה בן-חוגגת יום הולדת עם אורחים מיוחדים": ["זהבה בן"],
        "מסיבת העשורים הגדולה - ריקודים": [],
        "מופע המחווה ל-Avenged Sevenfold": [],
    }
    for name, expected in cases.items():
        assert barby.show_artists(name, "") == expected, name
    assert barby.show_artists("אריאל זילבר בבארבי- 50 שנה", " חיים רומנו ושמוליק בודגוב") == [
        "אריאל זילבר", "חיים רומנו", "שמוליק בודגוב",
    ]


def test_hulyo_deal_title_gives_the_star_only() -> None:
    assert hulyo.deal_artists("נחום דידי במופע סטנד  אפ") == ["נחום דידי"]
    assert hulyo.deal_artists("איש הגשם- בכיכובם של דביר בנדק ודן שפירא") == ["דביר בנדק", "דן שפירא"]
    assert hulyo.deal_artists('שירים מהסרטים" מירי חן מארחת את משה להב ') == ["מירי חן", "משה להב"]
    assert hulyo.deal_artists("Dancing Queen - מופע מחווה ללהקת ABBA") == []
    assert hulyo.deal_artists("גרושים") == []  # a play


def test_grayclub_artist_page_profile() -> None:
    page = (FIXTURES / "grayclub_artist.html").read_text(encoding="utf-8")
    profile = grayclub.parse_artist_page(page, "https://grayclub.co.il/shows-artist/x/", grayclub.GrayArtistSelectors())
    assert profile and profile.name == "שלומית אהרון"
    assert profile.image_url and profile.image_url.endswith(".jpg")
    assert any("instagram.com" in link for link in profile.links)


def test_zygo_region_is_no_city() -> None:
    from partylinks.scrapers.zygo import _city_from_address

    assert _city_from_address("Unnamed Road, Center District, Israel") is None
    assert _city_from_address("HaSharon, Israel") is None
    assert _city_from_address("Ha-Barzel St 1, Tel Aviv-Yafo, Israel") == "Tel Aviv-Yafo"


def test_eventer_profile_that_opens_one_event_lists_that_event() -> None:
    import asyncio

    import httpx

    from partylinks.config import HttpSettings

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/user/forumclub/getData":
            return httpx.Response(200, json="/rc82f")  # the profile redirects to one event
        return httpx.Response(200, json={"events": [{"linkName": "x1"}]})

    settings = eventer.EventerSettings(
        cron="0 * * * *", base_url="https://e", event_details_path="/{link_name}.js", list_path="/c/{category}", ticket_types_path="/t/{event_id}",
        discover=False, categories=[], users=["forumclub", "tomix"],
    )
    scraper = eventer.EventerScraper(settings, HttpSettings(request_delay_seconds=0, backoff_seconds=0), "UTC")
    scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    names, _ = asyncio.run(scraper._list_link_names())  # (listed names, the sitemap's deeper ones)
    assert names == ["rc82f", "x1"] and scraper.failures == []


def test_ogo_follows_a_next_redirect_in_the_body() -> None:
    import asyncio

    import httpx

    from partylinks.config import HttpSettings
    from partylinks.parsing import ParseError
    from partylinks.scrapers import ogo

    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == "/he/event/old":  # 308 without Location, the new path in the body
            return httpx.Response(308, text='x"NEXT_REDIRECT;replace;/he/event/new;308;"')
        return httpx.Response(200, text="<html></html>")

    settings = ogo.OgoSettings(cron="0 * * * *", site_url="https://o", sitemap_path="/s.xml")
    scraper = ogo.OgoScraper(settings, HttpSettings(request_delay_seconds=0, backoff_seconds=0), "UTC")
    scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        asyncio.run(scraper._fetch_event("https://o/he/event/old"))
    except ParseError:
        pass  # the empty page has no event; what matters is that the new URL was fetched
    assert seen == ["/he/event/old", "/he/event/new"]


def test_a_doubled_location_header_is_followed_once() -> None:
    """OGO's uncached 308s send Location twice; httpx would follow "a, a" to a 404."""
    import asyncio

    import httpx

    from partylinks.scrapers.base import _one_location

    response = httpx.Response(308, headers=[("location", "/he/x"), ("location", "/he/x")])
    asyncio.run(_one_location(response))
    assert response.headers.get_list("location") == ["/he/x"]


def test_selector_probes_unlisted_private_ids() -> None:
    """Private events are not in /event/list: ids between and just after the listed ones are fetched too."""
    import asyncio

    import httpx

    from partylinks.config import Settings
    from partylinks.scrapers import build_scraper

    base = load("selector_event")
    from datetime import UTC, datetime, timedelta

    day = (datetime.now(UTC) + timedelta(days=5)).strftime("%Y-%m-%d")
    old = (datetime.now(UTC) - timedelta(days=3)).strftime("%Y-%m-%d")
    later = (datetime.now(UTC) + timedelta(days=300)).strftime("%Y-%m-%d")
    future = {"startDate": f"{day}T13:00:00.000Z", "endDate": f"{day}T16:00:00.000Z"}
    events = {
        10: base | future | {"id": 10, "eventLink": "listed"},
        12: base | future | {"id": 12, "eventLink": "private", "isPrivate": True},
        13: base | {"id": 13, "eventLink": "past", "startDate": "2001-01-01T10:00:00.000Z", "endDate": None},
        14: base | future | {"id": 14, "eventLink": "deleted", "status": "deleted"},
        # Started days ago, "ends" next year: a placeholder end, past (the listing keeps such events).
        15: base | {"id": 15, "eventLink": "stale", "startDate": f"{old}T20:00:00.000Z", "endDate": f"{later}T20:00:00.000Z"},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/event/list":
            return httpx.Response(200, json={"list": [{"id": 10, "type": []}, {"id": 15, "type": []}], "totalCount": 2})
        found = events.get(int(request.url.params["id"]))
        return httpx.Response(200, json=found) if found else httpx.Response(404, json={"message": "Not Found"})

    scraper = build_scraper("selector", Settings())
    scraper.settings.probe_ahead = 5
    scraper.http.request_delay_seconds = 0

    async def go() -> list:  # type: ignore[type-arg]
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.scrape()]

    assert sorted(e.source_event_id for e in asyncio.run(go())) == ["10", "12"]
    assert not scraper.failures


def test_goout_reads_go_out_links_of_other_sources() -> None:
    assert goout.event_ref("https://www.go-out.co/event/1792399854329?ref=beatradar") == "1792399854329"
    assert goout.event_ref("https://go-out.co/event/abc") == "abc"
    assert goout.event_ref("https://www.go-out.co/artist/x/y") is None
    assert goout.event_ref("https://selector.org.il/e/x") is None
    assert goout.event_ref("https://evil-go-out.co/event/1") is None


def test_barby_shows_soonest_first() -> None:
    shows = [
        {"showId": "1", "showDate": "05/01/2027", "showTime": "21:00"},
        {"showId": "2", "showDate": ""},
        {"showId": "3", "showDate": "20/11/2026", "showTime": "22:00"},
        {"showId": "4", "showDate": "20/11/2026", "showTime": "20:00"},
    ]
    assert [s["showId"] for s in barby.soonest_first(shows)] == ["4", "3", "1", "2"]


def test_selector_listing_soonest_first() -> None:
    rows = [
        {"id": 1, "startDate": "2027-02-01T20:00:00Z"},
        {"id": 2},
        {"id": 3, "startDate": "2026-11-20T21:00:00+02:00"},
        {"id": 4, "startDate": "2026-12-01T20:00:00Z"},
    ]
    assert [r["id"] for r in selector.soonest_first(rows)] == [3, 4, 1, 2]


def test_tickchak_events_soonest_first() -> None:
    items = load("tickchak_section")["events"]
    events = [tickchak.parse_event(item, "https://live.tickchak.co.il") for item in items]
    events[0].start_at, events[1].start_at = None, datetime(2027, 1, 1, tzinfo=UTC)
    events[2].start_at = datetime(2026, 11, 20, tzinfo=UTC)
    assert tickchak.soonest_first(events) == [events[2], events[1], events[0]]


def test_goout_listing_soonest_first() -> None:
    rows = [
        {"Url": "far", "StartingDate": "2027-01-10T20:00:00.000Z"},
        {"Url": "none"},
        {"Url": "today", "StartingDate": "2026-11-18T21:00:00.000Z"},
    ]
    assert [r["Url"] for r in goout.soonest_first(rows)] == ["today", "far", "none"]


def test_zygo_listing_soonest_first() -> None:
    rows = [
        {"id": "far", "startDate": "2027-01-10T20:00:00.000Z"},
        {"id": "none"},
        {"id": "near", "startDate": "2026-11-19T21:00:00.000Z"},
    ]
    assert [r["id"] for r in zygo.soonest_first(rows)] == ["near", "far", "none"]
