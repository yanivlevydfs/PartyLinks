"""partiq: the public feed, a party's preview, abroad, tests / demos, prices."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.models import TierStatus
from partylinks.parsing import ParseError
from partylinks.scrapers.partiq import (
    PartiqSettings,
    abroad_city,
    address_country,
    is_junk,
    israel_city,
    linked_slugs,
    parse_party,
    parse_public,
    stale_title_date,
    zone_country,
)

TZ = "Asia/Jerusalem"
S = PartiqSettings(cron="37 10,22 * * *")


def _ticket(name: str, price: Any, currency: str = "NIS", **extra: Any) -> dict[str, Any]:
    return {"name": name, "price": price, "currency": currency, "sales_window_open": True, "sale_ended": False} | extra


PARTY: dict[str, Any] = {
    "slug_id": "zigzag3",
    "name": "AUDIOPHIL ZIG ZAG 3 | ASAF SAMUEL X KATZELE",
    "event_datetime": "2026-12-18T21:00:00.000Z",
    "event_end_datetime": "2026-12-19T04:00:00.000Z",
    "timezone": "Asia/Jerusalem",
    "category": "Nightlife/Club",
    "venue_name": "האודיופיל",
    "venue_address": "HaTnufa St 7, Tel Aviv-Yafo, Israel\n",
    "brand_name": "The Audiophil",
    "is_private": False,
    "is_location_secret": False,
    "description": "<p>ערב <b>טכנו</b></p>",
    "media": [
        {
            "media_type": "image",
            "url": "https://storage.googleapis.com/b/second.jpg",
            "is_cover": False,
            "order_index": 1,
        },
        {
            "media_type": "image",
            "url": "https://storage.googleapis.com/b/cover.jpg",
            "is_cover": True,
            "order_index": 0,
        },
    ],
    "lineup": [
        {"dj_name": "Asaf Samuel", "dj_image_url": "https://storage.googleapis.com/b/asaf.jpg"},
        {"dj_name": "Katzele", "dj_image_url": None},
    ],
    "ticket_rounds": [
        {"name": "כרטיסים מוקדמים", "tickets": [_ticket("כרטיס מראש עד 1:00", 60), _ticket("גברת", 0)]},
        {"name": "סבב ב", "is_sold_out": True, "tickets": [_ticket("כרטיס", 80)]},
    ],
}


def test_party_in_israel() -> None:
    event = parse_party(PARTY, S, TZ)
    assert event is not None
    assert event.title == "AUDIOPHIL ZIG ZAG 3 | ASAF SAMUEL X KATZELE"
    # The app stores the local start as UTC: 21:00Z is 23:00 in Israel.
    assert event.start_at is not None
    assert event.start_at.isoformat() == "2026-12-18T23:00:00+02:00"
    assert event.end_at is not None and event.end_at.isoformat() == "2026-12-19T06:00:00+02:00"
    assert (event.country, event.time_zone) == (None, None)
    assert event.city == "תל אביב"
    assert event.venue_name == "האודיופיל"
    assert str(event.url) == "https://app.partiq.co/party/zigzag3"
    assert event.organizer == "The Audiophil"
    assert event.source_genres == ["nightlife/club"]
    assert event.images[0] == "https://storage.googleapis.com/b/cover.jpg"
    assert event.artists == ["Asaf Samuel", "Katzele"]
    assert [p.name for p in event.artist_profiles] == ["Asaf Samuel"]
    # The ₪0 "גברת" tier is no price (not free); the sold-out round is kept as sold out.
    assert [(t.price, t.status) for t in event.tickets] == [
        (Decimal(60), TierStatus.ON_SALE),
        (Decimal(80), TierStatus.SOLD_OUT),
    ]
    assert (event.min_price, event.max_price, event.currency) == (Decimal(60), Decimal(80), "ILS")
    assert not event.is_sold_out
    settings = Settings()
    assert "nightclubs" in Enricher(settings.enrichment, settings.timezone)._detect_genres(event)


def test_free_only_when_named() -> None:
    party = PARTY | {"ticket_rounds": [{"name": "r", "tickets": [_ticket("כניסה חופשית", 0)]}]}
    event = parse_party(party, S, TZ)
    assert event is not None
    assert [t.is_free for t in event.tickets] == [True]
    assert event.min_price is None


def test_abroad_by_time_zone() -> None:
    party = PARTY | {
        "slug_id": "xrBn2R",
        "name": "HaflaGoa 29/12",
        "event_datetime": "2026-12-29T14:00:00.000Z",
        "event_end_datetime": None,
        "timezone": "Asia/Bangkok",
        "venue_name": "The Hidden Jungle",
        "venue_address": "QXGP+M7 Ko Pha-ngan, Ko Pha-ngan District",
        "ticket_rounds": [{"name": "First Round", "tickets": [_ticket("First Round", 1000, "THB")]}],
    }
    event = parse_party(party, S, TZ)
    assert event is not None
    assert (event.country, event.time_zone, event.city) == ("TH", "Asia/Bangkok", "Ko Pha-ngan")
    assert event.start_at is not None
    assert event.start_at.isoformat() == "2026-12-29T21:00:00+07:00"
    assert event.currency == "THB" and event.min_price == Decimal(1000)


def test_abroad_with_an_israeli_zone() -> None:
    """An Israeli producer's weekend in Tbilisi keeps the app's Israeli zone: the address names the country."""
    party = PARTY | {
        "event_datetime": "2027-01-21T12:00:00.000Z",
        "event_end_datetime": None,
        "venue_name": "Tbilisi",
        "venue_address": "Georgia\n\n",
    }
    event = parse_party(party, S, TZ)
    assert event is not None
    assert (event.country, event.time_zone, event.city) == ("GE", "Asia/Tbilisi", "Tbilisi")
    assert event.start_at == datetime(2027, 1, 21, 12, tzinfo=ZoneInfo("UTC"))


def test_secret_place_private_and_stale_copies() -> None:
    secret = parse_party(PARTY | {"venue_name": "SECRET & CRAZY LOCATION", "venue_address": "TBA"}, S, TZ)
    assert secret is not None and (secret.venue_name, secret.address) == (None, None)
    assert parse_party(PARTY | {"is_private": True}, S, TZ) is None
    # A past party copied with a new date: the title's 5.3.26 is not the party's 5.3.2027.
    copy = PARTY | {"name": "מסיבתה פורים 5.3.26 - נשף הקלטות", "event_datetime": "2027-03-05T19:00:00.000Z"}
    assert parse_party(copy, S, TZ) is None
    with pytest.raises(ParseError):
        parse_party(PARTY | {"event_datetime": None}, S, TZ)


def test_stale_title_date() -> None:
    start = datetime(2026, 12, 24, 22, tzinfo=ZoneInfo(TZ))
    assert not stale_title_date("COLLECTIVE EARLY NEW YEARS 24.12.26", start)
    assert not stale_title_date("HaflaGoa 29/12", start)  # no year: nothing to compare
    assert stale_title_date("נוסטלגיה 12.9.2026", datetime(2027, 9, 12, 18, tzinfo=ZoneInfo(TZ)))


def test_junk_and_feed() -> None:
    words = S.model_copy(update={"skip_title_words": ["test", "demo", "דמו"]}).skip_title_words
    assert is_junk({"name": "wallets test"}, words, set())
    assert is_junk({"name": "בוגרים - דמו"}, words, set())
    assert is_junk({"name": "SoulPlay 2027", "brand_name": "US Demo"}, words, {"us demo"})
    assert not is_junk({"name": "Testosterone Night"}, words, set())  # a word, not a part of one
    assert parse_public({"parties": [{"slug_id": "a"}, {"name": "no slug"}]}) == [{"slug_id": "a"}]
    with pytest.raises(ParseError):
        parse_public({"items": []})


def test_linked_slugs() -> None:
    urls = [
        "https://app.partiq.co/party/collective2026",
        "https://app.partiq.co/party/collective2026?ref=x",
        "https://iwant.co.il/event.php?id=61",
        "bare-slug",
    ]
    assert linked_slugs(urls) == ["collective2026", "bare-slug"]


def test_places() -> None:
    assert zone_country("Europe/Belgrade") == "RS"
    assert zone_country("Asia/Jerusalem") == "IL"
    assert address_country("Georgia", "Tbilisi") == "GE"
    assert address_country("יוליאן מק - קיבוץ רמת השופט", "רמת השופט") is None
    assert address_country("Berkeley, CA", "Venue") is None  # a state, not Canada
    assert abroad_city("Zorza Klemansoa 37", "Hangar, Luka Beograd", "RS", "Europe/Belgrade") == "Belgrade"
    assert (
        abroad_city("14117 Bottle Rock Rd, Kelseyville, California", "Mandala", "US", "America/Los_Angeles")
        == "Kelseyville"
    )
    assert abroad_city("France", "Val Thorens", "FR", "Europe/Paris") == "Val Thorens"
    assert israel_city("יוליאן מק - קיבוץ רמת השופט", "רמת השופט") == "רמת השופט"
    assert israel_city("גן לאומי גן השלושה (סחנה), ניר דוד", "גן השלושה") == "ניר דוד"
    assert israel_city("קמא כפר נופש, עמק המעיינות", "קמא - כפר נופש") is None  # no village "נופש"
    assert israel_city("חוף חוקוק, הכנרת", "HUKOK BEACH") == "חוקוק"
