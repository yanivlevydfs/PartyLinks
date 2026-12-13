"""PRES platform: two hosts (Kupat on the older POST backend, Beit Lessin) on trimmed real
API payloads, run through the scraper with a fake transport (no network)."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from partylinks.config import HttpSettings
from partylinks.models import TierStatus
from partylinks.scrapers import pres

FIXTURES = Path(__file__).parent / "fixtures" / "pres"
TZ = "Asia/Jerusalem"
KUPAT = "https://tickets.kupat.co.il"
LESSIN = "https://lessin.presglobal.store"


def _fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _scrape(monkeypatch, cls: Any = pres.PresScraper) -> tuple[dict[str, Any], list[tuple[str, str]]]:
    settings = pres.PresSettings(
        cron="12 */3 * * *",
        presentations_path="/api/presentations/",
        features_path="/api/features/",
        ticket_groups_path="/api/presentations/{id}/ticketGroups",
        event_page_path="/order/{id}",
        skip_titles=["בדיקה"],
        hosts=[
            pres.PresHost(
                key="kupat",
                url=KUPAT,
                event_page_path="/booking/features/{feature_id}?display=list&prsntId={id}",
                use_venue_location=False,
                ticket_groups_method="POST",
                image_path="/api/features/{feature_id}/media/contentDesktopImage?raw=1",
            ),
            pres.PresHost(
                key="lessin",
                url=LESSIN,
                venue="תיאטרון בית ליסין",
                city="תל אביב",
                address="שדרות שאול המלך 34, תל אביב",
                source_genres=["סיורים"],  # a host's own genre, added to every show of it
            ),
        ],
    )
    scraper = cls(settings, HttpSettings(), TZ)
    responses = {
        ("GET", f"{KUPAT}/api/presentations/"): "kupat_presentations.json",
        ("GET", f"{KUPAT}/api/features/"): "kupat_features.json",
        (
            "POST",
            f"{KUPAT}/api/presentations/55025/ticketGroups",
        ): "kupat_ticket_groups_55025.json",
        (
            "POST",
            f"{KUPAT}/api/presentations/55632/ticketGroups",
        ): "kupat_ticket_groups_55632.json",
        ("GET", f"{LESSIN}/api/presentations/"): "lessin_presentations.json",
        ("GET", f"{LESSIN}/api/features/"): "lessin_features.json",
        (
            "GET",
            f"{LESSIN}/api/presentations/45126/ticketGroups",
        ): "lessin_ticket_groups_45126.json",
    }
    calls: list[tuple[str, str]] = []

    def fake(method: str):
        async def call(url: str, **_: object) -> Any:
            calls.append((method, url))
            return _fixture(responses[(method, url)])

        return call

    scraper.get_json = fake("GET")  # type: ignore[method-assign]
    scraper.post_json = fake("POST")  # type: ignore[method-assign]
    monkeypatch.setattr(pres, "_now", lambda tz: datetime(2026, 10, 20, 12, 0, tzinfo=ZoneInfo(tz)))

    async def collect() -> list[Any]:
        async with scraper:
            return [e async for e in scraper.scrape()]

    events = {e.source_event_id: e for e in asyncio.run(collect())}
    assert not scraper.failures
    return events, calls


def test_scrape_hosts(monkeypatch) -> None:
    events, calls = _scrape(monkeypatch)
    # The 2021 Lessin VOD row and Kupat's "בדיקה" test show are dropped.
    assert set(events) == {"kupat:55025", "kupat:55632", "lessin:45126", "lessin:45140"}
    # Prices are read once per show: both Lessin tour dates share one request, from the sooner one.
    assert sum(1 for _, url in calls if "ticketGroups" in url) == 3

    boaz = events["kupat:55025"]
    assert boaz.title == "בעז שרעבי והאופרה הקאמרית הישראלית"
    assert boaz.start_at == datetime(2026, 10, 20, 21, 0, tzinfo=ZoneInfo(TZ))
    # Kupat's own booking link (its /order/{id} page fails); other hosts keep /order/{id}.
    assert str(boaz.url) == f"{KUPAT}/booking/features/{boaz.extra['feature_id']}?display=list&prsntId=55025"
    assert str(events["lessin:45126"].url) == f"{LESSIN}/order/45126"
    assert (boaz.venue_name, boaz.city, boaz.address) == (
        'היכל התרבות ת"א',
        "תל אביב",
        None,
    )
    assert (boaz.latitude, boaz.longitude) == (32.0729117, 34.7803692)
    assert boaz.source_genres == ["מיינסטרים", "מוסיקה מזרחית"]
    assert boaz.image_url == f"{KUPAT}/api/features/2366/media/contentDesktopImage?raw=1"
    assert boaz.description and not boaz.is_sold_out
    assert boaz.tickets and all(t.status is TierStatus.ON_SALE for t in boaz.tickets)
    assert boaz.tickets[0].service_fee == Decimal(5)
    assert boaz.min_price is not None and boaz.min_price < boaz.max_price

    itay = events["kupat:55632"]
    assert itay.is_sold_out and all(t.status is TierStatus.SOLD_OUT for t in itay.tickets)
    assert itay.latitude is None  # Waze place link without coordinates

    tour, tour_sold = events["lessin:45126"], events["lessin:45140"]
    assert tour.title == "סיור מאחורי הקלעים"
    assert tour.start_at == datetime(2026, 10, 23, 10, 0, tzinfo=ZoneInfo(TZ))
    assert (tour.venue_name, tour.city, tour.address) == (
        "תיאטרון בית ליסין",
        "תל אביב",
        "שדרות שאול המלך 34, תל אביב",
    )
    assert tour.extra["hall"] == "פואיה בית ליסין"
    assert tour.source_genres[-1] == "סיורים" and "סיורים" not in boaz.source_genres
    assert tour.image_url and tour.image_url.startswith("https://cdn.presglobal.pro/lessin/feature/")
    assert [(t.name, t.price) for t in tour.tickets] == [("אולם", Decimal(50))]
    assert tour_sold.is_sold_out and tour_sold.tickets[0].price == Decimal(50)


def test_israel_only_hosts_are_their_own_source(monkeypatch) -> None:
    events, _ = _scrape(monkeypatch, pres.PresIsraelScraper)
    assert {e.source for e in events.values()} == {"pres_il"}


def test_og_image_is_encoded_and_skips_wordpress_placeholder() -> None:
    from partylinks.parsing import og_image

    page = '<meta property="og:image" content="https://cdn.example/uploads/פוסטר.jpg">'
    assert og_image(page) == "https://cdn.example/uploads/%D7%A4%D7%95%D7%A1%D7%98%D7%A8.jpg"
    assert og_image('<meta property="og:image" content="https://x.example/wp-admin/admin-ajax.png">') is None
    assert og_image("<html></html>") is None


def test_poster_fallback_reads_the_hero_image() -> None:
    import re

    pattern = re.compile('<img class="" src="([^"]+)"')
    page = '<img src="/logo.svg"><img class="" src="https://cdn.example/uploads/הלו-בטי.jpg?a=1&amp;b=2" loading="lazy">'
    assert pres._poster(pattern, page) == "https://cdn.example/uploads/%D7%94%D7%9C%D7%95-%D7%91%D7%98%D7%99.jpg?a=1&b=2"
    assert pres._poster(pattern, "<html></html>") is None
    assert pres._poster(None, page) is None


def test_shows_of_all_hosts_are_priced_soonest_first() -> None:
    kupat, lessin = pres.PresHost(key="kupat", url=KUPAT), pres.PresHost(key="lessin", url=LESSIN)

    def show(host: pres.PresHost, fid: str, when: str) -> pres.Show:
        return host, None, [{"id": 1, "featureId": fid, "dateTime": when}]

    work = [
        show(kupat, "far", "2027-01-10T20:00:00"),
        show(kupat, "mid", "2026-12-01T20:00:00+02:00"),
        show(lessin, "near", "2026-11-20T21:00:00"),
    ]
    ordered = pres.shows_soonest_first(work, TZ)
    assert [s[2][0]["featureId"] for s in ordered] == ["near", "mid", "far"]


GABRIEL = pres.PresHost(
    key="gabriel",
    url="https://gabriel.presglobal.store",
    city="מועצה אזורית עמק הירדן",
    film_categories=["דרמה", "ישראלי", "לכל המשפחה", "סרטי דוקו"],
    film_keep=["לכל המשפחה"],
)


def _gabriel_row(pid: int, name: str, categories: str) -> dict[str, Any]:
    # Trimmed rows of gabriel.presglobal.store/api/presentations (13.12.2026).
    return {"id": pid, "featureId": pid, "featureName": name, "dateTime": "2027-01-04 20:00",
            "featureCategoryName": categories, "venueName": "אולם 1", "locationName": "בית גבריאל",
            "venueLocation": None, "venueCity": None, "soldout": 0}  # fmt: skip


def test_film_categories_become_one_film_label() -> None:
    s = pres.PresSettings(cron="1 1 * * *", hosts=[GABRIEL], presentations_path="", features_path="",
                          ticket_groups_path="", event_page_path="/order/{id}")  # fmt: skip
    film = pres.parse_event(_gabriel_row(11899, "אני רוקי", "דרמה"), None, [], GABRIEL, s, TZ)
    family = pres.parse_event(
        _gabriel_row(1, "חתול תעלול עברית", "לכל המשפחה, פספורטו פסטיבל מצוייר,חנוכה 2026"), None, [], GABRIEL, s, TZ
    )
    show = pres.parse_event(_gabriel_row(2, "לנקות את הראש", "תאטרון"), None, [], GABRIEL, s, TZ)
    assert film.source_genres == ["סרט"]
    assert family.source_genres == ["סרט", "לכל המשפחה", "פספורטו פסטיבל מצוייר", "חנוכה 2026"]
    assert show.source_genres == ["תאטרון"]
    assert (film.venue_name, film.city) == ("בית גבריאל", "מועצה אזורית עמק הירדן")
    assert str(film.url) == "https://gabriel.presglobal.store/order/11899"


def test_a_bare_zero_is_no_price_free_only_when_named() -> None:
    def groups(ticket_name: str) -> dict[str, Any]:
        return {"ticketGroups": {"1": {"id": 1, "name": "רגיל",
                                       "tickets": [{"name": ticket_name, "price": 0, "basePrice": 0, "serviceCharge": 0}]}}}  # fmt: skip

    [free] = pres.parse_ticket_groups(groups("הכניסה חופשית אנא הרשמו"))  # Beit Gabriel's salsa night
    assert (free.name, free.price, free.is_free) == ("הכניסה חופשית אנא הרשמו", None, True)
    [bare] = pres.parse_ticket_groups(groups(" רגיל"))
    assert (bare.price, bare.is_free) == (None, False)
