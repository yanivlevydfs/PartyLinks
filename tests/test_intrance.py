"""IN TRANCE: the site's events feed, its event pages' JSON-LD and its artist pages."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

import pytest

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.parsing import ParseError
from partylinks.scrapers.intrance import (
    InTranceSettings,
    page_event,
    parse_artist,
    parse_event,
    parse_feed,
    parse_price,
    row_from_jsonld,
    sitemap_artist_urls,
    sitemap_event_slugs,
    slug_is_past,
)

TZ = "Asia/Jerusalem"
S = InTranceSettings(cron="41 11,23 * * *")
UPCOMING = {
    "slug": "in-trance-gagarin-2027-01-28",
    "name": "IN TRANCE – BEYOND THE BEAT | THE RETURN",
    "date": "2027-01-28",
    "doors": "23:00",
    "venue": "Gagarin",
    "address": "קיבוץ גלויות 13",
    "city": "תל אביב",
    "producer": "IN TRANCE",
    "artists": [],
    "genres": [],
    "subtitle": "חוזרים לגגרין עם אמנים בינלאומיים",
    "poster": "/img/events/in-trance-2027-01-28-lineup.webp",
    "ticket_url": "https://iwant.co.il/INTRANCE",
    "min_age": 30,
    "posters": ["/img/events/in-trance-2027-01-28-lineup.webp", "/img/events/in-trance-2027-01-28-krismi-ribeca.webp"],
}
OZEN = {
    "slug": "feel-the-muzic-2026-10-08",
    "name": "Feel The Muzic",
    "subtitle": "Classic Trance Retro Night · Double DJ",
    "date": "2026-10-08",
    "doors": "23:00",
    "venue": "OZEN",
    "address": "King George 48",
    "city": "תל אביב",
    "artists": ["Artur Gordon", "Idan Gutman"],
    "genres": ["classic-trance", "trance"],
    "ticket_url": "https://iwant.co.il/doubledj",
    "price": "79 ₪",
    "poster": "/img/feel-the-muzic-ozen.webp",
    "end_time": "05:00",
}
PAGE_NODE = {
    "@context": "https://schema.org",
    "@type": "MusicEvent",
    "name": "IN TRANCE – BEYOND THE BEAT | THE RETURN",
    "startDate": "2027-01-28T23:00",
    "location": {
        "@type": "Place",
        "name": "Gagarin",
        "address": {"@type": "PostalAddress", "streetAddress": "קיבוץ גלויות 13", "addressLocality": "תל אביב"},
    },
    "performer": [
        {"@type": "MusicGroup", "name": "Alex M.O.R.P.H.", "sameAs": "https://intrance.co.il/artists/alex-morph/"},
        {"@type": "MusicGroup", "name": "MRPHLNDR"},
    ],
    "image": "https://intrance.co.il/img/events/in-trance-2027-01-28-lineup.webp",
    "offers": {"@type": "Offer", "url": "https://iwant.co.il/INTRANCE", "availability": "https://schema.org/InStock"},
}


def _page(*nodes: dict) -> str:
    return "".join(f'<script type="application/ld+json">{json.dumps(n, ensure_ascii=False)}</script>' for n in nodes)


def test_upcoming_event() -> None:
    event = parse_event(UPCOMING, S, TZ)
    assert event is not None
    assert event.title == "IN TRANCE – BEYOND THE BEAT | THE RETURN"
    assert event.start_at is not None
    assert event.start_at.isoformat() == "2027-01-28T23:00:00+02:00"
    assert event.time_known and event.end_at is None
    assert (event.venue_name, event.address, event.city) == ("Gagarin", "קיבוץ גלויות 13, תל אביב", "תל אביב")
    assert str(event.url) == "https://intrance.co.il/events/in-trance-gagarin-2027-01-28/"
    assert event.source_event_id == "in-trance-gagarin-2027-01-28"
    assert event.extra["purchase_url"] == "https://iwant.co.il/INTRANCE"
    assert event.min_age == 30
    assert event.images == [
        "https://intrance.co.il/img/events/in-trance-2027-01-28-lineup.webp",
        "https://intrance.co.il/img/events/in-trance-2027-01-28-krismi-ribeca.webp",
    ]
    # No genre in the feed: a trance portal's night is trance.
    assert event.source_genres == ["trance"]
    assert event.min_price is None and event.tickets == []
    settings = Settings()
    assert "trance" in set(Enricher(settings.enrichment, settings.timezone)._detect_genres(event))


def test_genres_price_and_end_past_midnight() -> None:
    event = parse_event(OZEN, S, TZ)
    assert event is not None
    assert event.source_genres == ["classic trance", "trance"]
    assert event.min_price == Decimal(79)
    assert [(t.price, t.is_free) for t in event.tickets] == [(Decimal(79), False)]
    assert event.end_at is not None and event.end_at.isoformat() == "2026-10-09T05:00:00+03:00"
    assert event.artists == ["Artur Gordon", "Idan Gutman"]


def test_zero_is_no_price_free_only_when_said() -> None:
    assert parse_price("0 ₪") == (None, False)
    assert parse_price("0") == (None, False)
    assert parse_price("כניסה חופשית") == (None, True)
    assert parse_price("") == (None, False)
    assert parse_price("120 ₪") == (Decimal(120), False)


def test_free_only_when_the_site_says_so() -> None:
    zero = parse_event(OZEN | {"price": "0"}, S, TZ)
    assert zero is not None and zero.min_price is None and zero.tickets == []
    free = parse_event(OZEN | {"price": "כניסה חופשית"}, S, TZ)
    assert free is not None and [t.is_free for t in free.tickets] == [True]


def test_no_time_cancelled_and_broken_rows() -> None:
    event = parse_event(OZEN | {"doors": "", "end_time": ""}, S, TZ)
    assert event is not None and not event.time_known and event.end_at is None
    assert parse_event(OZEN | {"status": "cancelled"}, S, TZ) is None
    with pytest.raises(ParseError):
        parse_event(OZEN | {"date": ""}, S, TZ)


def test_feed_shape() -> None:
    assert parse_feed({"v": 1, "events": [OZEN, "junk"]}) == [OZEN]
    assert parse_feed({"events": []}) == []
    with pytest.raises(ParseError):
        parse_feed({"v": 2, "items": []})  # a changed schema fails loudly
    with pytest.raises(ParseError):
        parse_feed([])


def test_sitemap_slugs_and_past_slugs() -> None:
    xml = (
        "<urlset><url><loc>https://intrance.co.il/events/</loc></url>"
        "<url><loc>https://intrance.co.il/events/ram-2022/</loc></url>"
        "<url><loc>https://intrance.co.il/en/events/ram-2022/</loc></url>"
        "<url><loc>https://intrance.co.il/events/in-trance-gagarin-2027-01-28/</loc></url></urlset>"
    )
    assert sitemap_event_slugs(xml) == ["ram-2022", "in-trance-gagarin-2027-01-28"]
    today = date(2026, 12, 2)
    assert slug_is_past("ram-2022", today)
    assert slug_is_past("feel-the-muzic-2026-10-08", today)
    assert not slug_is_past("in-trance-gagarin-2027-01-28", today)
    assert not slug_is_past("new-night", today)
    assert not slug_is_past("summer-2026", today)  # this year: read the page


def test_page_lineup_and_row_from_page() -> None:
    node = page_event(_page({"@type": "BreadcrumbList"}, PAGE_NODE))
    assert node is not None and node["name"] == PAGE_NODE["name"]
    row = row_from_jsonld(node, "in-trance-gagarin-2027-01-28")
    event = parse_event(row, S, TZ)
    assert event is not None
    assert event.artists == ["Alex M.O.R.P.H.", "MRPHLNDR"]
    assert event.start_at is not None
    assert event.start_at.isoformat() == "2027-01-28T23:00:00+02:00"
    assert event.extra["purchase_url"] == "https://iwant.co.il/INTRANCE"
    assert page_event("<html></html>") is None


def test_artist_profile() -> None:
    url = "https://intrance.co.il/artists/krismi/"
    page = _page(
        {
            "@context": "https://schema.org",
            "@graph": [
                {
                    "@type": "MusicGroup",
                    "name": "Krismi",
                    "genre": "Uplifting, Trance",
                    "image": "/img/krismi.jpg",
                    "url": url,
                },
                {
                    "@type": "MusicEvent",
                    "name": "past night",
                    "performer": [{"@type": "PerformingGroup", "name": "Daxson"}],
                },
            ],
        }
    )
    profile = parse_artist(page, url, S)
    assert profile is not None
    assert (profile.name, profile.genre, profile.image_url) == (
        "Krismi",
        "Uplifting, Trance",
        "https://intrance.co.il/img/krismi.jpg",
    )
    alex = parse_artist(
        _page(
            {
                "@type": "MusicGroup",
                "name": "Alex M.O.R.P.H.",
                "genre": ["טראנס"],
                "sameAs": [
                    "https://www.discogs.com/artist/243180",
                    "https://open.spotify.com/artist/478tAnskSff0wa0XxnpwmW",
                    "https://example.com/x",
                ],
            }
        ),
        "https://intrance.co.il/artists/alex-morph/",
        S,
    )
    assert alex is not None
    assert alex.spotify_url == "https://open.spotify.com/artist/478tAnskSff0wa0XxnpwmW"
    assert alex.links == ["https://www.discogs.com/artist/243180"]
    assert parse_artist("<html></html>", url, S) is None


def test_sitemap_artist_urls() -> None:
    xml = (
        "<urlset><url><loc>https://intrance.co.il/artists/</loc></url>"
        "<url><loc>https://intrance.co.il/artists/krismi/</loc></url>"
        "<url><loc>https://intrance.co.il/en/artists/krismi/</loc></url>"
        "<url><loc>https://intrance.co.il/artists/alex-morph/</loc></url>"
        "<url><loc>https://intrance.co.il/artists/krismi/</loc></url></urlset>"
    )
    assert sitemap_artist_urls(xml, "https://intrance.co.il") == [
        "https://intrance.co.il/artists/krismi/",
        "https://intrance.co.il/artists/alex-morph/",
    ]


def test_poster_is_no_artist_photo() -> None:
    page = _page(
        {
            "@type": "MusicGroup",
            "name": "Ferry Corsten",
            "image": "https://intrance.co.il/img/events/ferry-corsten-2023.webp",
        }
    )
    profile = parse_artist(page, "https://intrance.co.il/artists/ferry-corsten/", S)
    assert profile is not None and profile.image_url is None
