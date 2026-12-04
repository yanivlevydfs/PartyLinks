"""HOT Cinema: a day's TheaterEvents feed + home-page posters to one event per (movie, branch, day)."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

from partylinks.models import ScrapedEvent
from partylinks.parsing import zone
from partylinks.scrapers.hotcinema import HotCinemaBranch, HotCinemaSettings, parse_day, parse_movies, soonest_first

TZ = "Asia/Jerusalem"
FIXTURES = Path(__file__).parent / "fixtures/hotcinema"
DAY = json.loads((FIXTURES / "theater_events_2026-10-22.json").read_text("utf-8"))
SITE = "https://www.hotcinema.co.il"
SETTINGS = HotCinemaSettings(
    cron="0 6 * * *", site_url=SITE, events_path="/tickets/TheaterEvents",
    branches={16: HotCinemaBranch(name="כפר סבא", address="עתיר ידע 4, מתחם אושילנד", city="כפר סבא",
                                  latitude=32.1654048, longitude=34.9300218)},
)  # fmt: skip


def events() -> dict[str, ScrapedEvent]:
    movies = parse_movies((FIXTURES / "home.html").read_text("utf-8"), SITE)
    return {e.source_event_id: e for e in parse_day(date(2026, 10, 22), DAY, movies, SETTINGS, TZ)}


def test_screenings_grouped_per_movie_branch_day() -> None:
    by_id = events()
    # Toy Story at 3 branches, Clayface at 2 (its 00:00 show stays on the day it was listed), one stand-up.
    assert set(by_id) == {
        "3462:14:2026-10-22", "3462:9:2026-10-22", "3462:17:2026-10-22",
        "3721:16:2026-10-22", "3721:2:2026-10-22", "3849:16:2026-10-22",
    }  # fmt: skip
    clay = by_id["3721:16:2026-10-22"]
    assert clay.title == "קלייפייס" and clay.start_at is not None
    assert clay.start_at.isoformat() == "2026-10-22T17:00:00+03:00"
    assert clay.extra["showtimes"] == [
        "2026-10-22T17:00:00+03:00",
        "2026-10-22T19:25:00+03:00",
        "2026-10-22T21:50:00+03:00",
    ]
    assert clay.description is not None and clay.description.endswith("הקרנות: 17:00, 19:25, 21:50")
    late = by_id["3721:2:2026-10-22"].start_at
    assert late is not None and late.isoformat() == "2026-10-23T00:00:00+03:00"


def test_venue_poster_and_genre() -> None:
    by_id = events()
    clay = by_id["3721:16:2026-10-22"]
    assert (clay.venue_name, clay.city, clay.address) == ("הוט סינמה כפר סבא", "כפר סבא", "עתיר ידע 4, מתחם אושילנד")
    assert clay.latitude == 32.1654048 and clay.source_genres == ["קולנוע"]
    assert clay.image_url == f"{SITE}/images/Clayface-A(1).jpg"
    assert str(clay.url) == f"{SITE}/movie/3721/clayface"
    # Unknown branch: chain name only; a movie with no home-page box links to /movie/<id>.
    assert by_id["3462:9:2026-10-22"].venue_name == "הוט סינמה"
    standup = by_id["3849:16:2026-10-22"]
    assert str(standup.url) == f"{SITE}/movie/3849" and standup.image_url is None
    assert standup.description == "הקרנות: 21:00"


def test_scrape_prices_from_the_shop(monkeypatch) -> None:
    """Each branch's shop site is read once from the order redirect, then one price request per event."""
    import asyncio
    from datetime import datetime
    from decimal import Decimal
    from zoneinfo import ZoneInfo

    import httpx

    from partylinks.config import HttpSettings
    from partylinks.scrapers import hotcinema

    shop = json.loads((FIXTURES.parent / "biggerpicture/event_min_vip_1197-159071.json").read_text("utf-8"))
    scraper = hotcinema.HotCinemaScraper(SETTINGS.model_copy(update={"days_ahead": 1}), HttpSettings(), TZ)
    calls: list[str] = []

    async def get_json(url: str, **kwargs: object) -> object:
        calls.append(url)
        return DAY if url.endswith("/TheaterEvents") else shop

    async def get_text(url: str, **kwargs: object) -> str:
        return (FIXTURES / "home.html").read_text("utf-8")

    async def request(method: str, url: str, **kwargs: object) -> httpx.Response:
        calls.append(url)
        theater = httpx.URL(url).params["theaterId"]
        return httpx.Response(200, request=httpx.Request("GET", f"https://tickets.hotcinema.co.il/site/11{theater}"))

    async def post_json(url: str, *, json: dict[str, object], **kwargs: object) -> object:
        calls.append(f"login {json['siteId']}")
        return {"token": "t"}

    scraper.get_json, scraper.get_text = get_json, get_text  # type: ignore[method-assign]
    scraper.request, scraper.post_json = request, post_json  # type: ignore[method-assign]
    morning = datetime(2026, 10, 22, 8, tzinfo=ZoneInfo(TZ))
    monkeypatch.setattr(hotcinema, "datetime", type("D", (datetime,), {"now": staticmethod(lambda tz=None: morning)}))

    async def collect() -> list[ScrapedEvent]:
        async with scraper:
            return [e async for e in scraper.scrape()]

    by_id = {e.source_event_id: e for e in asyncio.run(collect())}
    assert len(by_id) == 6 and not scraper.failures
    assert all(e.min_price == 84 and e.tickets[0].total_price == Decimal("88.9") for e in by_id.values())
    assert len([c for c in calls if "/order?" in c]) == 5  # one per branch
    logins = sorted(c for c in calls if c.startswith("login"))
    assert logins == ["login 1114", "login 1116", "login 1117", "login 112", "login 119"]
    assert f"{SETTINGS.tickets_api}/cus/event/code/1116-156853/min" in calls


def test_a_refused_order_page_tries_the_branch_s_next_screening(monkeypatch) -> None:
    """4.12.2026: one screening's order page at branch 8 answered 403 and its 1,100 shows lost their prices with
    it. The next screening of the branch finds the shop."""
    import asyncio
    from datetime import datetime
    from zoneinfo import ZoneInfo

    import httpx

    from partylinks.config import HttpSettings
    from partylinks.scrapers import hotcinema

    shop = json.loads((FIXTURES.parent / "biggerpicture/event_min_vip_1197-159071.json").read_text("utf-8"))
    scraper = hotcinema.HotCinemaScraper(SETTINGS.model_copy(update={"days_ahead": 1}), HttpSettings(), TZ)
    asked: dict[str, list[str]] = {}

    async def get_json(url: str, **kwargs: object) -> object:
        return DAY if url.endswith("/TheaterEvents") else shop

    async def get_text(url: str, **kwargs: object) -> str:
        return (FIXTURES / "home.html").read_text("utf-8")

    async def request(method: str, url: str, **kwargs: object) -> httpx.Response:
        params = httpx.URL(url).params
        theater, tried = params["theaterId"], asked.setdefault(params["theaterId"], [])
        tried.append(params["eventId"])
        if len(tried) == 1:  # every branch's first screening refuses
            response = httpx.Response(403, request=httpx.Request("GET", url))
            raise httpx.HTTPStatusError("403 Forbidden", request=response.request, response=response)
        return httpx.Response(200, request=httpx.Request("GET", f"https://tickets.hotcinema.co.il/site/11{theater}"))

    async def post_json(url: str, *, json: dict[str, object], **kwargs: object) -> object:
        return {"token": "t"}

    scraper.get_json, scraper.get_text = get_json, get_text  # type: ignore[method-assign]
    scraper.request, scraper.post_json = request, post_json  # type: ignore[method-assign]
    morning = datetime(2026, 10, 22, 8, tzinfo=ZoneInfo(TZ))
    monkeypatch.setattr(hotcinema, "datetime", type("D", (datetime,), {"now": staticmethod(lambda tz=None: morning)}))

    async def collect() -> list[ScrapedEvent]:
        async with scraper:
            return [e async for e in scraper.scrape()]

    events = asyncio.run(collect())
    priced = [e for e in events if e.min_price == 84]
    one_screening = {b for b, tried in asked.items() if len(tried) == 1}  # nothing else to ask there
    assert priced and all(len(set(tried)) == len(tried) for tried in asked.values())  # each screening once
    assert len(priced) == len([e for e in events if str(e.extra["branch_id"]) not in one_screening])


def test_days_are_priced_soonest_first() -> None:
    def show(i: str, day: int | None) -> ScrapedEvent:
        start = datetime(2026, 11, day, 20, tzinfo=zone(TZ)) if day else None
        return ScrapedEvent.model_validate({"source": "hotcinema", "source_event_id": i, "url": SITE, "title": i, "start_at": start})

    ordered = soonest_first([show("undated", None), show("far", 20), show("near", 18), show("mid", 19)])
    assert [e.source_event_id for e in ordered] == ["near", "mid", "far", "undated"]
