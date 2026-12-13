"""OGO: sitemap filtering and JSON-LD event parsing on trimmed real pages (no network)."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, tzinfo
from decimal import Decimal
from pathlib import Path

import pytest

from partylinks.config import HttpSettings, Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers import ogo
from partylinks.scrapers.ogo import OgoScraper, OgoSettings, parse_event, upcoming_event_urls

FIXTURES = Path(__file__).parent / "fixtures" / "ogo"
BASE = "https://www.ogo.co.il/he/event/il"
URL = f"{BASE}/tel-aviv/2026/11/16/yonat-barak-on-ur-number-7-world-champion-comedy-xnGgs5FWzgbbqgweE227fm"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_parse_event() -> None:
    event = parse_event(_read("event.html"), URL, "Asia/Jerusalem")

    assert event is not None
    assert event.source == "ogo"
    assert event.source_event_id == "xnGgs5FWzgbbqgweE227fm"
    assert event.title.startswith("יונתן ברק בסיבוב הופעות מספר 7")
    assert event.description and event.description.startswith("יונתן ברק")
    assert event.start_at is not None and event.start_at.isoformat() == "2026-11-16T19:30:00+00:00"
    assert event.end_at is None  # 23:59:59.999 local: the site's "until the end of the day"
    assert event.venue_name == "גריי תל אביב"
    assert event.city == "tel aviv"  # from the URL: the JSON-LD's locality is Russian
    assert event.source_genres == ["stand up"]
    assert event.extra["purchase_url"].startswith("https://tickets.grayclub.co.il")
    assert event.extra["language"] == "he"
    # The generated share card is dropped; the cover is the artwork.
    assert event.image_url and "img.makore.app" in event.image_url
    assert not any("opengraph-image" in i for i in event.images)
    assert [(t.price, t.sale_start) for t in event.tickets] == [(Decimal(135), None)]
    assert (event.min_price, event.max_price) == (Decimal(135), Decimal(135))


def test_end_a_day_after_start_is_no_end() -> None:
    # OGO's filler end (start + 24 h) kept a 23:00 party on the site through the next night (Backstage Records, Nov 2026).
    page = _read("event.html").replace('"endDate":"2026-11-16T21:59:59.999Z"', '"endDate":"2026-11-17T19:30:00.000Z"')
    event = parse_event(page, URL, "Asia/Jerusalem")
    assert event is not None and event.end_at is None

    real = _read("event.html").replace('"endDate":"2026-11-16T21:59:59.999Z"', '"endDate":"2026-11-16T21:30:00.000Z"')
    event = parse_event(real, URL, "Asia/Jerusalem")
    assert event is not None and event.end_at is not None and event.end_at.isoformat() == "2026-11-16T21:30:00+00:00"


def test_date_only_event_and_abroad() -> None:
    url = f"{BASE}/haifa/2026/11/13/eli-yatzp-new-show-f5hknqanjcCgQRBMAvBs8Z"
    event = parse_event(_read("event_date_only.html"), url, "Asia/Jerusalem")

    assert event is not None
    assert event.start_at is not None and event.start_at.isoformat() == "2026-11-13T00:00:00+02:00"
    assert event.end_at is None
    assert event.city == "haifa"
    assert event.artists == ["אלי יצפאן"] and event.artist_profiles == []
    assert event.tickets == [] and event.min_price is None  # offer without a price
    assert event.extra["tags"] == ["concert", "stand up"]
    assert event.extra["purchase_url"].startswith("https://www.haifa.muni.il/event/")

    abroad = f"{BASE}/any-city/2027/04/15/maccabi-tel-viv-kosner-baskoni-vitoria-gasteiz-crA2Vcg2SWNxoyqENKijis"
    assert parse_event(_read("event_abroad.html"), abroad, "Asia/Jerusalem") is None


def test_upcoming_event_urls() -> None:
    sitemaps = [_read("sitemap_0.xml"), _read("sitemap_2.xml")]
    # Past, beyond the window and non-event pages are left out; duplicates once; soonest first; locale swapped.
    assert upcoming_event_urls(sitemaps, "he", date(2026, 11, 1), date(2026, 12, 1)) == [
        f"{BASE}/haifa/2026/11/13/eli-yatzp-new-show-f5hknqanjcCgQRBMAvBs8Z",
        URL,
    ]


def test_recurring_pages_dated_back_come_right_after_today() -> None:
    # A weekly class stays in the sitemap under its first date (Tel Aviv municipality's yoga, 2026/08/05).
    site = "https://www.ogo.co.il/ru/event/il/tel-aviv"
    paths = ["2026/11/19/tomorrow-a1", "2026/08/05/yoga-b2", "2026/11/18/today-c3", "2026/06/01/too-old-d4"]
    xml = "".join(f"<url><loc>{site}/{p}</loc></url>" for p in paths)
    urls = upcoming_event_urls([xml], "he", date(2026, 11, 18), date(2026, 12, 1), date(2026, 7, 21))
    assert [u.rsplit("/", 4)[-1] for u in urls] == ["today-c3", "yoga-b2", "tomorrow-a1"]
    assert upcoming_event_urls([xml], "he", date(2026, 11, 18), date(2026, 12, 1))[0].endswith("today-c3")


class _Oct23(datetime):
    @classmethod
    def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
        return datetime(2026, 10, 23, 12, tzinfo=tz)


def test_scrape_reads_every_sitemap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ogo, "datetime", _Oct23)
    # The fixture's event (2026-11-16) is current on the faked 23 Oct, whatever the real clock says.
    monkeypatch.setattr(ogo, "is_current", lambda start, *_: start is not None and start.date() >= date(2026, 10, 23))
    settings = OgoSettings(
        cron="0 * * * *", site_url="https://www.ogo.co.il", sitemap_path="/sitemap.xml", days_ahead=365
    )
    scraper = OgoScraper(settings, HttpSettings(), "Asia/Jerusalem")
    pages = {
        "https://www.ogo.co.il/sitemap.xml": _read("sitemap_index.xml"),
        "https://www.ogo.co.il/sitemap/0.xml": _read("sitemap_0.xml"),
        "https://www.ogo.co.il/sitemap/2.xml": _read("sitemap_2.xml"),
        URL: _read("event.html"),
    }

    async def fake_get_text(url: str, **_: object) -> str:
        return pages[url]

    scraper.get_text = fake_get_text  # type: ignore[method-assign]

    async def run() -> list[str]:
        return [e.source_event_id async for e in scraper.scrape()]

    # The two other listed pages have no fixture: recorded as failures, the rest still comes through.
    assert asyncio.run(run()) == ["xnGgs5FWzgbbqgweE227fm"]
    assert len(scraper.failures) == 2


def test_the_pages_price_range_not_only_the_json_ld_offer() -> None:
    """ירדן ודידי in Tel Aviv (/scYcakwgaaiG7PPhmUm1Fz, 4.12.2026): the page shows "עלות 45-65 ₪", the JSON-LD
    one offer of 65. The cheapest is a tier too, so the range outlives enrichment (it reads prices from tiers)."""
    url = f"{BASE}/tel-aviv/2026/12/11/jordan-didi-ages-4-8-scYcakwgaaiG7PPhmUm1Fz"
    event = parse_event(_read("price_range.html"), url, "Asia/Jerusalem")
    assert event is not None and event.title.startswith("ירדן ודידי")
    assert ogo.price_range(_read("price_range.html")) == [Decimal(45), Decimal(65)]
    assert [t.price for t in event.tickets] == [Decimal(45), Decimal(65)]
    assert (event.min_price, event.max_price) == (Decimal(45), Decimal(65)) and not event.is_sold_out
    settings = Settings()
    enriched = Enricher(settings.enrichment, settings.timezone).enrich(event)
    assert enriched is not None and (enriched.min_price, enriched.max_price) == (Decimal(45), Decimal(65))
    # One price ("135 ₪") or none: the JSON-LD's offer alone.
    assert ogo.price_range(_read("event.html")) == []
    plain = parse_event(_read("event.html"), URL, "Asia/Jerusalem")
    assert plain is not None and [t.price for t in plain.tickets] == [Decimal(135)]


def test_a_venue_line_opening_with_another_town_moves_the_event_there() -> None:
    # Quiz Please files its Ashdod / Rishon LeZion / Netanya / Bat Yam games under /tel-aviv/ (12.12.2026).
    page = _read("event.html")
    old = "(גריי תל אביב) Shlomo Ibn Gabirol St 30, Tel Aviv-Yafo"
    for street, city in [
        ("ASHDOD Corsar Bar, QJWH+7Q Ашдод, Израиль, Israel", "ashdod"),
        ("RISHON LEZION, Restobar STATUS, ХаМакабим 10, Ришон ЛеЦион, Israel", "rishon lezion"),
        ("BAT YAM, TIKI MOANA, Бен Гурион 59, Бат Ям, Israel", "bat yam"),
        ("BARBY, Tel Aviv", "tel aviv"),  # a club's name in capitals is no town
        ("Desire Bar, Carlebach St 25", "tel aviv"),
    ]:
        event = parse_event(page.replace(old, street), URL, "Asia/Jerusalem")
        assert event is not None and event.city == city, street


def test_a_game_in_quotes_is_named_by_its_teams() -> None:
    # OGO's 'משחק כדורגל "עירוני טבריה - עירוני קרית שמונה"' (19.12.2026) is the IFA's and the clubs' "A - B".
    old = '"name":"יונתן ברק בסיבוב הופעות מספר 7 - \\"אלוף העולם בקומדיה\\""'
    page = _read("event.html")
    assert old in page

    def title(name: str, keywords: str = "спорт") -> str:
        changed = page.replace(old, f'"name":"{name}"', 1).replace('"keywords":"стендап"', f'"keywords":"{keywords}"')
        event = parse_event(changed, URL, "Asia/Jerusalem")
        assert event is not None
        return event.title

    assert title('משחק כדורגל \\"עירוני טבריה - עירוני קרית שמונה\\"') == "עירוני טבריה - עירוני קרית שמונה"
    assert title('משחק כדורסל \\"בני הרצליה - הפועל חולון\\"') == "בני הרצליה - הפועל חולון"
    assert title('משחק \\"מכבי הרצליה - עירוני מודיעין\\"') == "מכבי הרצליה - עירוני מודיעין"
    # Not a game: no sport tag, no two teams, a show's name.
    assert title('משחק כדורגל \\"עירוני טבריה - עירוני קרית שמונה\\"', "стендап").startswith("משחק כדורגל")
    assert title('משחק \\"המאפיה\\"') == 'משחק "המאפיה"'
    assert title("משחקי הרעב: זריחה על האסיף - סרט") == "משחקי הרעב: זריחה על האסיף - סרט"
    # ogo_abroad's games (an Israeli team away) keep OGO's title.
    abroad = page.replace(old, '"name":"משחק \\"הפועל תל אביב - מכבי רפיד תל אביב\\""', 1)
    abroad = abroad.replace('"keywords":"стендап"', '"keywords":"спорт"')
    event = parse_event(abroad, URL, "Asia/Jerusalem", domestic=False)
    assert event is not None and event.title.startswith("משחק ")
    # Nor its Israeli teams' games in Sofia, under "/any-city/" on ogo.co.il.
    event = parse_event(abroad, URL.replace("/tel-aviv/", "/any-city/"), "Asia/Jerusalem")
    assert event is not None and event.title.startswith("משחק ")
