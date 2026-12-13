"""A.S. Bina municipal CMS: the JSON feed, every listing layout and event pages to ScrapedEvent."""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from partylinks.models import TierStatus
from partylinks.parsing import zone
from partylinks.scrapers.munievents import (
    Card,
    MuniSite,
    _city,
    _split_place,
    build_event,
    by_start,
    parse_categories,
    parse_feed,
    parse_listing,
)

TZ = "Asia/Jerusalem"
TODAY = date(2026, 10, 20)
FIXTURES = Path(__file__).parent / "fixtures/munievents"
ROSH = MuniSite(url="https://www.rosh-haayin.muni.il", city="ראש העין")
KFAR = MuniSite(url="https://www.kfar-saba.muni.il", city="כפר סבא")


def _read(name: str) -> str:
    return (FIXTURES / name).read_text("utf-8")


def _cards() -> dict[str, Card]:
    return {c.event_id: c for c in parse_listing(_read("rosh_haayin_events.html"), ROSH.url, TZ, TODAY)}


def test_listing_keeps_own_cards_only() -> None:
    cards = _cards()
    assert list(cards) == ["1827", "1844", "1875", "1830", "1876"]  # the two Smarticket cards are left out


def test_sold_out_paid_event() -> None:
    e = build_event(_cards()["1830"], _read("rosh_haayin_1830.html"), ROSH, TZ)
    assert e is not None and e.source_event_id == "rosh-haayin:1830" and e.title == "סדנת תכשיטנות"
    assert e.start_at is not None and e.start_at.isoformat() == "2026-11-01T19:30:00+02:00" and e.end_at is None
    assert (e.venue_name, e.address, e.city) == ("מרכז פיס תורני", "רח' המתמיד 23 פינת יהודה הלוי", "ראש העין")
    assert e.min_price == Decimal(40) and e.is_sold_out and e.tickets[0].status is TierStatus.SOLD_OUT
    assert e.source_genres == ["נשים", "סדנה"] and e.description and e.description.startswith("בואי להתפנק")
    assert e.image_url == "https://www.rosh-haayin.muni.il/uploads/n/1791380822.2495.jpg"  # full size, not c-480


def test_on_sale_with_remaining_and_end_time() -> None:
    e = build_event(_cards()["1875"], _read("rosh_haayin_1875.html"), ROSH, TZ)
    assert e is not None and e.end_at is not None and e.end_at.isoformat() == "2026-10-25T20:30:00+02:00"
    assert e.tickets[0].price == Decimal(10) and e.tickets[0].remaining == 5 and not e.is_sold_out


def test_no_tickets_row_season_and_undated() -> None:
    cards = _cards()
    e = build_event(cards["1876"], None, ROSH, TZ)
    assert e is not None and e.tickets == [] and e.venue_name == 'מתנ"ס גבעת הסלעים' and e.address is None
    assert "c-480" in (e.image_url or "")  # no page: the card's thumbnail
    season = build_event(cards["1844"], None, ROSH, TZ)
    assert season is not None and season.start_at is not None
    assert season.start_at.isoformat() == "2026-09-02T18:00:00+03:00"  # its first session
    assert build_event(cards["1827"], None, ROSH, TZ) is None  # "ללא תאריך"


def test_kfar_saba_same_engine() -> None:
    card = parse_listing(_read("kfar_saba_events.html"), KFAR.url, TZ, TODAY)[0]
    e = build_event(card, _read("kfar_saba_detail.html"), KFAR, TZ)
    assert e is not None and e.source_event_id == "kfar-saba:6923" and e.city == "כפר סבא"
    assert (e.venue_name, e.address) == ("ארט קיימא", 'רחוב אז"ר 45')
    assert [t.name for t in e.tickets] == ["כניסה חופשית"]  # "להרשמה ללא עלות" in its text
    assert e.start_at is not None and e.start_at.isoformat() == "2026-10-23T09:30:00+03:00"
    assert e.description and "פוטותרפיה" in e.description


def _feed(name: str, site: MuniSite, categories: dict[str, str] | None = None, today: date = TODAY) -> dict[str, Card]:
    return {c.event_id: c for c in parse_feed(json.loads(_read(name)), site.url, categories or {}, TZ, today)}


def test_feed_keeps_upcoming_own_events_once() -> None:
    cards = _feed("kfar_saba_feed.json", KFAR, today=date(2026, 10, 22))
    assert set(cards) == {"6389", "6914", "6902", "2"}  # past, cancelled and Smarticket rows left out
    weekly = cards["6389"]  # a row per date: kept at its next one
    assert weekly.start is not None and weekly.start.isoformat() == "2026-10-22T08:00:00+03:00" and weekly.end is None
    assert weekly.tags == ["ספורט"] and weekly.place == "ברחבי העיר" and weekly.url.endswith("/events/6389/")
    season = cards["2"]  # began in September, runs to June: still listed, at its first session
    assert season.start is not None and season.start.isoformat() == "2026-09-02T18:00:00+03:00"
    assert season.end is not None and season.end.isoformat() == "2027-06-30T21:00:00+03:00"
    assert season.tags == ['מתנ"ס'] and season.place == 'מרכז "הדר"'  # double-escaped feed text


def test_feed_link_without_www_or_events_path_is_the_sites_own() -> None:
    """Be'er Tuvia's feed (29.11.2026) links its one event to beer-tuvia.org.il/899/ (no "www.", no /events/):
    the site's own page, named by the row's id; a row on another host is still left out."""
    row = {"id": 402, "title": "הרצאה - &quot;גאולה מרצון&quot;", "start": "2026-11-30T20:00:00+02:00",
           "end": "2026-11-30T23:59:59+02:00", "url": "https://beer-tuvia.org.il/899/", "cancelled": "",
           "locationName": "מועדון, מושב עזר", "category": 0, "categoryName": ""}  # fmt: skip
    rows = [
        row,
        {**row, "id": 403, "url": "https://BEER-TUVIA.org.il/events/403/"},
        {**row, "id": 404, "url": "https://tarbut.smarticket.co.il/event/9"},  # a box office: not the site's
        {**row, "id": 405, "url": "https://beer-tuvia.org.il/"},  # the home page names no event
    ]
    cards = parse_feed(rows, "https://www.beer-tuvia.org.il", {}, TZ, date(2026, 11, 29))
    assert [(c.event_id, c.url) for c in cards] == [
        ("402", "https://beer-tuvia.org.il/899/"),
        ("403", "https://BEER-TUVIA.org.il/events/403/"),
    ]
    assert cards[0].title == 'הרצאה - "גאולה מרצון"'
    listed = parse_listing('<a href="https://beer-tuvia.org.il/899/">גאולה</a>', "https://www.beer-tuvia.org.il", TZ)
    assert listed == []  # a listing's menu links are no events: only /events/<id>/ there


def test_feed_event_with_page() -> None:
    card = _feed("kfar_saba_feed.json", KFAR, today=date(2026, 10, 22))["6914"]
    e = build_event(card, _read("kfar_saba_detail.html"), KFAR, TZ)
    assert e is not None and e.source_event_id == "kfar-saba:6914" and e.city == "כפר סבא"
    assert (e.venue_name, e.address) == ("הבית לגיל הרך", "רחוב דוד המלך 7")
    assert e.source_genres == ["ילדים והגיל הרך"] and e.description and e.organizer == "עיריית כפר סבא"


def test_old_feed_names_categories_from_the_listing() -> None:
    soreq = MuniSite(url="https://www.ma-soreq.org.il", city="מועצה אזורית נחל שורק", regional=True)
    cards = _feed("ma_soreq_feed.json", soreq, parse_categories(_read("ma_soreq_events.html")))
    assert list(cards) == ["1074", "1076"]  # the Tickchak row is left out
    assert cards["1076"].tags == ["אירועי הספרייה"] and cards["1076"].place is None


def test_old_feed_utc_stamps_are_local_times() -> None:
    arava = MuniSite(url="https://www.arava.co.il", city="מועצה אזורית הערבה התיכונה", regional=True)
    cards = _feed("arava_feed.json", arava)
    assert list(cards) == ["2470", "2345"]  # 2016's festival is long over
    assert cards["2470"].start is not None and cards["2470"].start.isoformat() == "2026-10-27T20:30:00+02:00"
    festival = cards["2345"]  # malformed end "2026-11-14T2026-11-14+00:00": its day still counts
    assert festival.last_day == date(2026, 11, 14) and festival.end is None
    e = build_event(festival, None, arava, TZ)
    assert e is not None and e.source_genres == ["קהילה"]  # filed under no category: the site's default
    assert e.city == "מועצה אזורית הערבה התיכונה" and e.organizer == "מועצה אזורית הערבה התיכונה"


def test_listing_layouts_without_feed() -> None:
    day = date(2026, 9, 25)
    herzliya = parse_listing(_read("herzliya_events.html"), "https://www.herzliya.muni.il", TZ, day)
    assert [c.event_id for c in herzliya] == ["13814", "13884"]  # the matnasim card links to another site
    assert herzliya[0].start is not None and herzliya[0].start.isoformat() == "2026-10-23T09:00:00+03:00"
    assert herzliya[1].place == "מוזיאון בית ראשונים, הנדיב 8, הרצליה" and herzliya[1].tags == ["מוזיאון בית ראשונים"]
    shmuel = parse_listing(_read("givat_shmuel_events.html"), "https://www.givat-shmuel.muni.il", TZ, day)
    assert [(c.title, c.start.isoformat() if c.start else None, c.place, c.tags) for c in shmuel][1] == (
        'שעת סיפור: "סיפורי חתולים"',
        "2026-10-12T16:30:00+03:00",
        "בספריה",
        ["אירועי העיריה"],
    )  # "12 אוקטובר": no year given
    late = parse_listing(_read("givat_shmuel_events.html"), "https://www.givat-shmuel.muni.il", TZ, date(2026, 10, 14))
    assert [c.event_id for c in late] == ["859"]  # over by then
    eshkol = parse_listing(_read("eshkol_events.html"), "https://www.eshkol.info", TZ, day)
    assert [(c.event_id, c.place) for c in eshkol] == [("1652", "פריגן"), ("1653", None), ("1650", "יער חרבות ברזל")]
    tikva = parse_listing(_read("ganey_tikva_events.html"), "https://www.ganeytikva.org.il", TZ, day)
    assert tikva[1].start is not None and tikva[1].start.isoformat() == "2026-10-24T18:30:00+03:00"


def test_show_cube_grid_date_hour_poster_and_badge() -> None:
    # Ma'ale Adumim (Nov 2026): the ".date" badge has no year ("29/11"), the hour has seconds ("18:00:00"),
    # the poster is the .pic background under the site's uploads path (404 there); the Smarticket card is skipped.
    url = "https://www.maale-adummim.muni.il"
    cards = parse_listing(_read("maale_adummim_events.html"), url, TZ, date(2026, 11, 29))
    assert [(c.event_id, c.start.isoformat() if c.start else None) for c in cards] == [
        ("127", "2026-11-29T18:00:00+02:00"),
        ("125", "2026-12-06T12:00:00+02:00"),
    ]
    assert cards[0].place == "Make.space- מצפה הכוכבים" and cards[0].tags == ["אירועי עירייה"]
    assert cards[0].image == "https://mama.smarticket.co.il/uploads/upld695a684e2741e301561171.png"
    assert parse_listing(_read("maale_adummim_events.html"), url, TZ, date(2026, 12, 1))[0].event_id == "125"


def test_page_fills_date_hour_and_place() -> None:
    eshkol = MuniSite(url="https://www.eshkol.info", city="מועצה אזורית אשכול", regional=True)
    card = parse_listing(_read("eshkol_events.html"), eshkol.url, TZ, date(2026, 9, 25))[0]
    e = build_event(card, _read("eshkol_detail.html"), eshkol, TZ)
    assert e is not None and e.start_at is not None and e.start_at.isoformat() == "2026-10-01T00:00:00+03:00"
    assert e.end_at is None  # the page gives no hour, so its "01:00" end means nothing
    assert e.description and "מירוץ" in e.description  # plain paragraphs, no rich-content block
    eilot = MuniSite(url="https://www.eilot.org.il", city="מועצה אזורית חבל אילות", regional=True)
    unlisted = Card(
        url="https://www.eilot.org.il/events/2766/", event_id="2766", title="אלון עדר", start=None, end=None
    )
    e = build_event(unlisted, _read("eilot_detail.html"), eilot, TZ)
    assert e is not None and e.start_at is not None and e.start_at.isoformat() == "2026-10-22T17:30:00+03:00"
    assert (e.venue_name, e.address) == ("בית האומנויות", "נאות סמדר")  # add-to-calendar location
    assert e.city == "מועצה אזורית חבל אילות"  # a kibbutz too small to be a known locality
    assert e.description and e.description.startswith("קשה לדמיין")


def test_phone_after_a_bar_is_no_place() -> None:
    assert _split_place("מרכז מטאור, אלתרמן 33 | 050-9166345") == ("מרכז מטאור", "אלתרמן 33")
    assert _split_place("היכל התרבות | 09-9591234 | אולם ב'") == ("היכל התרבות | אולם ב'", None)
    assert _split_place('מתנ"ס נווה עמל | מרכז יד התשעה') == ('מתנ"ס נווה עמל | מרכז יד התשעה', None)
    assert _split_place("הבית הקהילתי|הרצוג 14|0522742205") == ("הבית הקהילתי", "הרצוג 14")
    assert _split_place("מרכז נינא, דוד אלרואי 1 (מול בר כוכבא 90) | 09-9707900") == (
        "מרכז נינא",
        "דוד אלרואי 1 (מול בר כוכבא 90)",
    )
    assert _split_place("| 050-9166345") == (None, None)


def test_regional_council_city_is_the_named_locality() -> None:
    arava = MuniSite(url="https://www.arava.co.il", city="מועצה אזורית הערבה התיכונה", regional=True)
    card = Card(
        url="https://www.arava.co.il/events/9/",
        event_id="9",
        title="t",
        start=None,
        end=None,
        place="מרכז קהילה - עין יהב",
    )
    card.start = _feed("arava_feed.json", arava)["2470"].start
    e = build_event(card, None, arava, TZ)
    assert e is not None and (e.venue_name, e.address, e.city) == ("מרכז קהילה", "עין יהב", "עין יהב")


def test_a_town_in_the_councils_own_name_is_no_locality() -> None:
    """Hevel Modiin's culture hall (Airport City, modiin-region.muni.il, 13.12.2026) is not in Modiin."""
    hevel = MuniSite(url="https://www.modiin-region.muni.il", city="מועצה אזורית חבל מודיעין", regional=True)
    assert _city(hevel, "היכל התרבות חבל מודיעין") == "מועצה אזורית חבל מודיעין"
    assert _city(hevel, "מרכז צעירים רח' מודיעים 10 שוהם") == "שהם"  # another locality it names still counts
    assert _city(MuniSite(url="https://www.modiin.muni.il", city="מודיעין"), "היכל התרבות חבל מודיעין") == "מודיעין"


def test_prices_and_free_entry_from_the_text() -> None:
    """No tickets row: the price ("מחיר לתושב גבעתיים 15 ש\"ח") or free entry ("ללא עלות") the text states."""
    start = datetime(2026, 11, 4, 9, 30, tzinfo=zone(TZ))
    givatayim = MuniSite(url="https://www.givatayim.muni.il", city="גבעתיים")
    card = Card(url=givatayim.url + "/events/10800/", event_id="10800", title="בייבי צ'יל", start=start, end=None)
    e = build_event(card, _read("givatayim_detail.html"), givatayim, TZ)
    assert e is not None and (e.min_price, e.max_price) == (Decimal(15), Decimal(25))
    assert [t.price for t in e.tickets] == [Decimal(15), Decimal(25)] and not e.tickets[0].is_free

    card = Card(url=KFAR.url + "/events/6908/", event_id="6908", title="סדרת מפגשי פרישה", start=start, end=None)
    e = build_event(card, _read("kfar_saba_free_detail.html"), KFAR, TZ)
    assert e is not None and e.min_price == e.max_price == Decimal(0)
    assert len(e.tickets) == 1 and e.tickets[0].is_free and e.tickets[0].name == "כניסה חופשית"


def test_poster_in_page_text_beats_site_logo() -> None:
    """Herzliya: no .event-item-pic, the poster sits in the text, og:image is the site logo."""
    page = (
        '<meta property="og:image" content="content/images/og_image.png?v=1" />'
        '<div class="page-content-body"><main><p><img alt="" src="/uploads/n/1793275553.1442.png" /></p>'
        "<p>סדנת אוצרות רחוב לכל המשפחה, בואו ליצור יחד</p></main></div>"
    )
    card = Card(url="https://www.herzliya.muni.il/events/14169/", event_id="14169", title="אוצרות רחוב",
                start=datetime(2026, 11, 11, 17, 0, tzinfo=zone(TZ)), end=None)
    e = build_event(card, page, MuniSite(url="https://www.herzliya.muni.il", city="הרצליה"), TZ)
    assert e is not None and e.image_url == "https://www.herzliya.muni.il/uploads/n/1793275553.1442.png"
    logo_only = build_event(card, '<meta property="og:image" content="content/images/og_image.png" />',
                            MuniSite(url="https://www.herzliya.muni.il", city="הרצליה"), TZ)
    assert logo_only is not None and logo_only.image_url is None


def test_site_logo_never_kept_or_borrowed() -> None:
    """A logo stored before the fix is dropped, whether known for the event or found by its title."""
    from partylinks.service import fill_artwork

    card = Card(url="https://www.rehovot.muni.il/events/1937/", event_id="1937", title="פלייבק הורים",
                start=datetime(2026, 11, 12, 20, 0, tzinfo=zone(TZ)), end=None,
                image="https://www.rehovot.muni.il/content/images/w-480-no-pic.png?v=2")
    e = build_event(card, None, MuniSite(url="https://www.rehovot.muni.il", city="רחובות"), TZ)
    assert e is not None and e.image_url is None and not e.images
    logo = "https://www.rehovot.muni.il/content/images/fb.png"
    fill_artwork(e, {e.source_event_id: [logo]}, {"x": logo})
    assert not e.images


def test_unreachable_site_skipped_and_broken_event_pages_read_from_the_listing() -> None:
    import asyncio
    from datetime import timedelta

    import httpx

    from partylinks.config import Settings
    from partylinks.scrapers import build_scraper
    from partylinks.scrapers.munievents import BROKEN_PAGES

    scraper = build_scraper("munievents", Settings())
    dead, broken = "www.dead.muni.il", "www.broken.muni.il"
    scraper.settings.sites = [  # type: ignore[attr-defined]
        MuniSite(url=f"https://{dead}", city="אריאל"),
        MuniSite(url=f"https://{broken}", city="מעלה אדומים"),
    ]
    scraper.http.max_retries, scraper.http.backoff_seconds, scraper.http.request_delay_seconds = 0, 0, 0
    day = (datetime.now(zone(TZ)) + timedelta(days=3)).strftime("%Y-%m-%dT20:00:00")
    rows = [{"id": i, "title": f"מופע {i}", "start": day, "url": f"/events/{i}/"} for i in range(1, 9)]
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(f"{request.url.host}{request.url.path}")
        if request.url.host == dead:
            raise httpx.ConnectTimeout("no answer", request=request)
        if request.url.path == "/events/json/":
            return httpx.Response(200, json=rows)
        if request.url.path == "/events/":
            return httpx.Response(200, text="<html></html>", headers={"content-type": "text/html"})
        return httpx.Response(500)

    async def go() -> list:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.scrape()]

    events = asyncio.run(go())
    assert [a for a in asked if a.startswith(dead)] == [f"{dead}/events/json/"]  # no listing request after it
    assert len(events) == 8  # every event kept, from the feed alone
    pages = [a for a in asked if a.startswith(broken) and a.count("/") == 3]
    assert BROKEN_PAGES <= len(pages) < 8  # the site's event pages stopped being read after a few 500s


def test_event_pages_soonest_first_undated_last() -> None:
    tz = zone(TZ)
    cards = [
        Card(url="u/far", event_id="far", title="far", start=datetime(2027, 2, 1, tzinfo=tz), end=None),
        Card(url="u/none", event_id="none", title="none", start=None, end=None, undated=True),
        Card(url="u/near", event_id="near", title="near", start=datetime(2026, 10, 21, 20, tzinfo=tz), end=None),
    ]
    assert [c.event_id for c in sorted(cards, key=by_start)] == ["near", "far", "none"]


def test_month_view_listing_reads_the_next_months() -> None:
    import asyncio
    from datetime import timedelta

    import httpx

    from partylinks.config import Settings
    from partylinks.scrapers import build_scraper
    from partylinks.scrapers.munievents import EMPTY_MONTHS, next_month

    scraper = build_scraper("munievents", Settings())
    host = "www.month.muni.il"
    scraper.settings.sites = [MuniSite(url=f"https://{host}", city="גבעת שמואל", feed=False)]  # type: ignore[attr-defined]
    scraper.http.max_retries, scraper.http.backoff_seconds, scraper.http.request_delay_seconds = 0, 0, 0
    soon = datetime.now(zone(TZ)).date() + timedelta(days=2)
    events_by_month = {0: [1], 1: [], 2: [3]}  # this month, an empty one, then one more ("Tamra: Dec 1, Jan 0, Feb 1")
    asked: list[int] = []

    def page(n: int) -> str:
        cards = "".join(
            f'<div class="item"><a href="./events/{i}/"><h3>מופע {i}</h3>'
            f'<div class="date">{(soon + timedelta(days=31 * n)).strftime("%d.%m.%Y")}</div></a></div>'
            for i in events_by_month.get(n, [])
        )
        return f'<html><body>{cards}<a href="./events/?category=0&y=2030&m={n + 1}">חודש הבא</a></body></html>'

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/events/":
            n = int(request.url.params.get("m", "0"))
            asked.append(n)
            return httpx.Response(200, text=page(n), headers={"content-type": "text/html"})
        return httpx.Response(404)

    async def go() -> list:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.scrape()]

    events = asyncio.run(go())
    assert sorted(e.source_event_id for e in events) == ["month:1", "month:3"]
    assert asked == [0, 1, 2, 3, 4, 5][: 3 + EMPTY_MONTHS]  # stops after EMPTY_MONTHS months adding nothing
    assert next_month(page(0), f"https://{host}") == f"https://{host}/events/?category=0&y=2030&m=1"
    assert next_month("<html><a href='./events/?m=2'>חודש קודם</a></html>", f"https://{host}") is None
