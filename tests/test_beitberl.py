import asyncio
import json
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from partylinks.config import HttpSettings, Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.beitberl import (
    BeitBerlScraper,
    BeitBerlSettings,
    Card,
    Place,
    build_events,
    current,
    fill_from_card,
    parse_listing,
    parse_page,
    resolve_place,
    sitemap_urls,
)

FIXTURES = Path(__file__).parent / "fixtures" / "beitberl"
TZ = "Asia/Jerusalem"
SITE = "https://www.beitberl.ac.il"
PROD = Settings().sources["beitberl"]  # the production block


def settings() -> BeitBerlSettings:
    s = BeitBerlSettings.model_validate(PROD)
    s.places = {
        **s.places,
        "בניין סים": Place(venue_name="בניין סים - בית ברל", address="בית ברל", latitude=32.2, longitude=34.93),
    }
    return s


def html(name: str) -> str:
    return (FIXTURES / f"{name}.html").read_text(encoding="utf-8")


def page(name: str):
    parsed = parse_page(html(name), SITE, settings())
    assert parsed is not None
    return parsed


def test_parse_page_reads_day_hours_place_text_and_artwork():
    sigd = page("sigd-3")
    assert sigd.post_id == "75904"
    assert sigd.title == "יום הסיגד"
    assert [d.isoformat() for d in sigd.days] == ["2026-11-08"]
    assert sigd.until is None
    assert sigd.start is not None and sigd.end is not None
    assert (sigd.start.isoformat(), sigd.end.isoformat()) == ("12:00:00", "14:00:00")
    assert sigd.place == "חרוב 801/2"
    assert sigd.text and "סולידריות חברתית" in sigd.text
    # NitroPack's CDN copy is read as the site's own upload (the CDN's revision path changes)
    assert sigd.image == f"{SITE}/wp-content/uploads/2026/10/sigd-26-1845x1080.jpg"
    assert sigd.links == ["https://sites.google.com/view/sigdbeitberl/%D7%91%D7%99%D7%AA"]


def test_build_events_places_a_hall_and_maps_the_title():
    book = page("iyun-book")
    [event] = build_events(book, f"{SITE}/event/iyun-book/", settings(), TZ)
    assert event.source_event_id == book.post_id
    assert event.start_at == datetime(2026, 11, 18, 12, 0, tzinfo=ZoneInfo(TZ))
    assert event.end_at == datetime(2026, 11, 18, 16, 30, tzinfo=ZoneInfo(TZ))
    assert event.time_known
    assert (event.venue_name, event.city, event.latitude) == ("בניין סים - בית ברל", "כפר סבא", 32.2)
    assert event.extra["room"] == "בניין סים (בניין 500), חדר 109"
    assert event.source_genres[:2] == ["יום עיון", "עיון"]
    assert event.images and event.image_url == event.images[0]
    assert "purchase_url" not in event.extra  # the site's own PDF is no ticket link
    assert event.min_price is None and not event.tickets  # the site has no prices: never a 0 as free


def test_a_campus_room_takes_the_campus_and_a_link_elsewhere_is_kept():
    sigd = page("sigd-3")
    [event] = build_events(sigd, f"{SITE}/event/sigd-3/", settings(), TZ)
    assert (event.venue_name, event.latitude, event.longitude) == ("המכללה האקדמית בית ברל", 32.2025336, 34.9267033)
    assert event.city == "כפר סבא"
    assert event.extra["purchase_url"].startswith("https://sites.google.com/")


def test_a_social_link_is_no_purchase_link():
    sigd = page("sigd-3")
    sigd.links = ["https://www.facebook.com/beitberl", "https://www.instagram.com/beitberl/"]
    [event] = build_events(sigd, f"{SITE}/event/sigd-3/", settings(), TZ)
    assert "purchase_url" not in event.extra


def test_an_exhibition_range_is_one_run_at_hamidrasha_gallery():
    exhibit = page("art-edu")
    assert exhibit.days == [date(2024, 6, 26)] and exhibit.until == date(2024, 7, 13)
    assert exhibit.organizer == "הפקולטה לאמנויות - המדרשה"
    assert exhibit.text and exhibit.text.startswith("משתתפים")  # not the mobile copy of the organizer block
    [event] = build_events(exhibit, f"{SITE}/event/art-edu/", settings(), TZ)
    assert event.start_at == datetime(2024, 6, 26, 0, 0, tzinfo=ZoneInfo(TZ))
    assert event.end_at == datetime(2024, 7, 13, 23, 59, tzinfo=ZoneInfo(TZ))
    assert not event.time_known
    assert (event.venue_name, event.address, event.city) == ("גלריית המדרשה", "הירקון 19, תל אביב-יפו", "תל אביב-יפו")
    assert (event.latitude, event.longitude) == (32.0703814, 34.7643152)
    assert event.organizer == "הפקולטה לאמנויות - המדרשה"
    assert "תערוכה" in event.source_genres


def test_the_student_unions_party_is_not_imported():
    party = page("aguda-ptiha")
    assert party.organizer == "אגודת הסטודנטיות והסטודנטים"
    assert party.text and "DJ" in party.text and "הגוף המארגן" not in party.text
    assert build_events(party, f"{SITE}/event/aguda-ptiha/", settings(), TZ) == []


def test_a_past_day_is_not_current():
    sigd = page("sigd-3")
    assert current(build_events(sigd, f"{SITE}/event/sigd-3/", settings(), TZ), TZ) == []


def test_place_lines():
    s = settings()
    assert resolve_place(None, s) is s.campus
    assert resolve_place("חדר 12", s) is s.campus
    assert resolve_place("רחבת סים 500, המכללה האקדמית בית ברל", s) is s.campus
    assert resolve_place("גלריית המדרשה, הירקון 19 תל אביב", s) is s.places["גלריית המדרשה"]
    assert resolve_place("מוזיאון תל אביב לאמנות", s) is None  # elsewhere: the line is the venue, geocoded


def test_online_and_private_events_are_not_imported():
    s = settings()
    sigd = page("sigd-3")
    for title, place in (("יום פתוח לתואר ראשון", None), ("טקס חלוקת מלגות", None), ("הרצאה", "בזום")):
        sigd.title, sigd.place = title, place
        assert build_events(sigd, f"{SITE}/event/sigd-3/", s, TZ) == []


def test_listing_cards():
    body = json.loads((FIXTURES / "listing.json").read_text(encoding="utf-8"))
    cards, total = parse_listing(body, SITE)
    assert total == 152
    assert [c.url.rsplit("/", 2)[-2] for c in cards] == ["hope", "excellence-2", "demo", "art-edu"]
    hope = cards[0]
    assert hope.title == "תקווה בזמנים קשים | התיקון החברתי בשלוש הדתות"
    assert (hope.first, hope.last, hope.start, hope.end) == (date(2024, 6, 3), date(2024, 6, 3), time(16), time(18, 45))
    assert hope.image == f"{SITE}/wp-content/uploads/2024/05/3-datot-550x322.jpg"
    art = cards[3]
    assert (art.first, art.last, art.start) == (date(2024, 6, 26), date(2024, 7, 13), None)


def test_an_empty_listing_and_a_changed_card():
    body = json.loads((FIXTURES / "listing-empty.json").read_text(encoding="utf-8"))
    assert parse_listing(body, SITE) == ([], 0)
    # a card without its date badge is skipped; a total sent as text still counts
    changed = {"success": True, "total": "2", "html": '<li class="ajaxEl"><a href="/event/x/"><h3>x</h3></a></li>'}
    assert parse_listing(changed, SITE) == ([], 2)


def test_sitemap_keeps_recent_pages_the_listing_does_not_show():
    xml = (
        f"<url><loc>{SITE}/event/old/</loc><lastmod>2026-01-02T10:00:00+00:00</lastmod></url>"
        f"<url><loc>{SITE}/event/listed/</loc><lastmod>2026-11-20T10:00:00+00:00</lastmod></url>"
        f"<url><loc>{SITE}/event/new/</loc><lastmod>2026-11-25T10:00:00+00:00</lastmod></url>"
        f"<url><loc>{SITE}/event/newer/</loc><lastmod>2026-11-30T10:00:00+00:00</lastmod></url>"
    )
    urls = sitemap_urls(xml, {f"{SITE}/event/listed/"}, date(2026, 10, 1))
    assert urls == [f"{SITE}/event/newer/", f"{SITE}/event/new/"]


def test_sitemap_lastmod_after_the_hreflang_links():
    """2.12.2026: the site puts <xhtml:link hreflang> lines between <loc> and <lastmod>; every page read as
    undated and the run found 0 events."""
    xml = "".join(
        f'<url>\n\t\t<loc>{SITE}/event/{slug}/</loc>\n\t\t<xhtml:link rel="alternate" hreflang="he" href="{SITE}/event/{slug}/" />'
        f'\n\t\t<xhtml:link rel="alternate" hreflang="x-default" href="{SITE}/event/{slug}/" />\n\t\t<lastmod>{day}</lastmod>\n\t</url>'
        for slug, day in (("hope", "2024-06-25T05:26:17+00:00"), ("sigd-3", "2026-11-01T06:59:08+00:00"))
    )
    assert sitemap_urls(xml, set(), date(2026, 9, 1)) == [f"{SITE}/event/sigd-3/"]


def test_a_page_without_hours_takes_the_cards():
    sigd = page("sigd-3")
    sigd.days, sigd.start, sigd.end, sigd.image = [], None, None, None
    card = Card(
        url="u", title="t", first=date(2027, 1, 5), last=date(2027, 1, 7), start=time(10), end=time(12), image="i"
    )
    fill_from_card(sigd, card)
    assert (sigd.days, sigd.until, sigd.start, sigd.end, sigd.image) == (
        [date(2027, 1, 5)],
        date(2027, 1, 7),
        time(10),
        time(12),
        "i",
    )


def test_every_event_gets_a_site_genre():
    config = Settings()
    enricher = Enricher(config.enrichment, config.timezone)
    for name in ("sigd-3", "iyun-book", "art-edu"):
        [event] = build_events(page(name), f"{SITE}/event/{name}/", settings(), TZ)
        enriched = enricher.enrich(event)
        assert enriched is not None and enriched.genres, name
        assert enriched.min_price is None  # no price on the site: never shown as free
    [exhibit] = build_events(page("art-edu"), f"{SITE}/event/art-edu/", settings(), TZ)
    enriched = enricher.enrich(exhibit)
    assert enriched is not None and "exhibitions" in enriched.genres


def _shift(text: str, old: date, new: date) -> str:
    for fmt in ("%d/%m/%Y", "%d.%m.%Y"):
        text = text.replace(old.strftime(fmt), new.strftime(fmt))
    return text


def test_scrape_reads_the_listing_then_each_page_and_recent_sitemap_pages():
    soon = datetime.now(ZoneInfo(TZ)).date() + timedelta(days=10)
    body = json.loads((FIXTURES / "listing.json").read_text(encoding="utf-8"))
    body["html"] = _shift(body["html"], date(2024, 6, 3), soon)
    body["total"] = 4
    exhibit = _shift(_shift(html("art-edu"), date(2024, 6, 26), soon), date(2024, 7, 13), soon + timedelta(days=20))
    book = _shift(html("iyun-book"), date(2026, 11, 18), soon)
    recent = (soon - timedelta(days=20)).isoformat()
    xml = f"<url><loc>{SITE}/event/art-edu/</loc><lastmod>{recent}T09:00:00+00:00</lastmod></url>"
    pages = {f"{SITE}/event/hope/": book, f"{SITE}/event/art-edu/": exhibit, f"{SITE}/event-sitemap.xml": xml}
    posts: list[dict[str, Any]] = []

    async def post_json(_url: str, **kwargs: Any) -> Any:
        posts.append(kwargs["data"])
        return body

    async def get_text(url: str, **_: Any) -> str:
        return pages[url]

    s = settings()
    s.ajax_listing = True
    s.places = {k: v for k, v in s.places.items() if k != "בניין סים"}
    scraper = BeitBerlScraper(s, HttpSettings(), TZ)
    scraper.post_json = post_json  # type: ignore[method-assign]
    scraper.get_text = get_text  # type: ignore[method-assign]

    async def run() -> list[Any]:
        return [e async for e in scraper.events()]

    events = asyncio.run(run())
    assert posts[0]["action"] == "get_posts_ajax" and posts[0]["step"] == "0"
    assert (posts[0]["form[0][name]"], posts[0]["form[0][value]"]) == ("events_time", "future")
    by_url = {str(e.url): e for e in events}
    assert set(by_url) == {f"{SITE}/event/hope/", f"{SITE}/event/art-edu/"}  # the past cards are not read
    assert by_url[f"{SITE}/event/hope/"].start_at.date() == soon
    assert by_url[f"{SITE}/event/hope/"].venue_name == "המכללה האקדמית בית ברל"  # "בניין" is a campus word
    assert by_url[f"{SITE}/event/art-edu/"].end_at.date() == soon + timedelta(days=20)  # type: ignore[union-attr]
    assert not scraper.failures


def test_without_the_ajax_listing_the_sitemap_is_the_listing():
    soon = datetime.now(ZoneInfo(TZ)).date() + timedelta(days=10)
    book = _shift(html("iyun-book"), date(2026, 11, 18), soon)
    recent = (soon - timedelta(days=30)).isoformat()
    old = (soon - timedelta(days=200)).isoformat()
    xml = (
        f"<url><loc>{SITE}/event/iyun-book/</loc><lastmod>{recent}T09:00:00+00:00</lastmod></url>"
        f"<url><loc>{SITE}/event/sigd-3/</loc><lastmod>{old}T09:00:00+00:00</lastmod></url>"
    )
    pages = {f"{SITE}/event/iyun-book/": book, f"{SITE}/event-sitemap.xml": xml}
    read: list[str] = []

    async def post_json(*_: Any, **__: Any) -> Any:
        raise AssertionError("no admin-ajax POST while ajax_listing is off")

    async def get_text(url: str, **_: Any) -> str:
        read.append(url)
        return pages[url]

    s = settings()
    assert not s.ajax_listing  # the production block
    scraper = BeitBerlScraper(s, HttpSettings(), TZ)
    scraper.post_json = post_json  # type: ignore[method-assign]
    scraper.get_text = get_text  # type: ignore[method-assign]

    async def run() -> list[Any]:
        return [e async for e in scraper.events()]

    [event] = asyncio.run(run())
    assert event.start_at.date() == soon and event.venue_name == "בניין סים - בית ברל"
    assert read == [f"{SITE}/event-sitemap.xml", f"{SITE}/event/iyun-book/"]  # the old page is never requested
