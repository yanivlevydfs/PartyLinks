"""Duplicate listings collapse into one primary event; different events never merge."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from partylinks.api import create_app
from partylinks.config import Settings
from partylinks.db import Database, EventRow, upsert_events
from partylinks.dedup import Deduplicator, title_key
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent, TicketTier

START = datetime.now(UTC).replace(hour=19, minute=30, second=0, microsecond=0) + timedelta(days=3)
MOON = (32.1002, 34.7745)


def listing(source: str, eid: str, title: str, start: datetime = START, where: tuple[float, float] | None = MOON, **extra: Any) -> ScrapedEvent:
    fields: dict[str, Any] = {
        "source": source, "source_event_id": eid, "url": f"https://{source}.example/{eid}", "title": title,
        "start_at": start, "address": "Tel Aviv-Yafo, Israel", "latitude": where[0] if where else None,
        "longitude": where[1] if where else None, "tickets": [TicketTier(name="Entry", price=Decimal(80))],
    }  # fmt: skip
    return ScrapedEvent(**(fields | extra))


def grouped(tmp_path: Path, events: list[ScrapedEvent]) -> tuple[Settings, dict[str, tuple[str | None, bool]]]:
    settings = Settings(scheduler={"enabled": False})
    db = Database(settings.database.url)
    db.create_schema()
    enricher = Enricher(settings.enrichment, settings.timezone)
    with db.session() as session:
        upsert_events(session, [e for e in map(enricher.enrich, events) if e])
    with db.session() as session:
        Deduplicator(settings.dedup).regroup(session)
    with db.session() as session:
        return settings, {r.id: (r.group_id, r.is_primary) for r in session.query(EventRow)}


def test_promoter_copies_and_cross_platform_listings_merge(tmp_path: Path) -> None:
    _, groups = grouped(tmp_path, [
        listing("goout", "a", "THURSDAY MOON | MAINSTREAM | 22.10"),
        listing("goout", "b", "22.10 THURSDAY MOON | MAINSTREAM |"),
        listing("eventer", "c", "THURSDAY MOON | MAINSTREAM | 22.10 🌙", start=START + timedelta(minutes=30)),
        listing("tickchak", "d", "THURSDAY MOON", where=None, extra={"purchase_url": "https://goout.example/a"}),
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 1
    assert [eid for eid, (_, primary) in groups.items() if primary] == ["goout:a"]  # source priority, not tickchak


def test_different_events_stay_separate(tmp_path: Path) -> None:
    _, groups = grouped(tmp_path, [
        listing("goout", "a", "THURSDAY MOON | MAINSTREAM"),
        listing("goout", "b", "THURSDAY 22.10 | PANDA TLV"),  # same place and time, different party
        listing("goout", "c", "THURSDAY MOON | MAINSTREAM", start=START + timedelta(hours=3)),  # later show
        listing("goout", "d", "THURSDAY MOON | MAINSTREAM", where=(32.05, 34.76)),  # another venue
        listing("goout", "e", "THURSDAY MOON | MAINSTREAM", start=START + timedelta(days=7)),  # next week
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 5 and all(primary for _, primary in groups.values())


def test_link_to_one_query_routed_page_merges_only_that_page(tmp_path: Path) -> None:
    page = "https://www.tel-aviv.gov.il/Pages/MainItemPage.aspx?WebID=w&ListID=l&ItemID={}"
    _, groups = grouped(tmp_path, [
        listing("telaviv", "1", "קורס ביומימקרי", url=page.format(1)),
        listing("telaviv", "2", "סדנת מנגה", url=page.format(2)),
        listing("ogo", "x", "Manga workshop", extra={"purchase_url": page.format(2) + "&utm_source=ogo"}),
    ])  # fmt: skip
    assert groups["telaviv:2"][0] == groups["ogo:x"][0] != groups["telaviv:1"][0]


def test_hourly_sessions_never_chain_into_one_event(tmp_path: Path) -> None:
    _, groups = grouped(tmp_path, [
        listing("smarticket", str(n), "סדנת חוסן באמצעות בעלי חיים", start=START + timedelta(hours=n)) for n in range(3)
    ] + [listing("goout", "a", "סדנת חוסן באמצעות בעלי חיים", start=START + timedelta(minutes=30))])  # fmt: skip
    assert len({g for g, _ in groups.values()}) >= 3
    assert len({groups[f"smarticket:{n}"][0] for n in range(3)}) == 3


def test_link_to_a_page_many_listings_share_merges_nothing(tmp_path: Path) -> None:
    central = "https://www.mevalim.co.il/central/"
    _, groups = grouped(tmp_path, [
        listing("mevalim", "1", "הברווז", url=central),
        listing("mevalim", "2", "קומדיה אחרת", url=central, start=START + timedelta(hours=2)),
        listing("ogo", "x", "Something else", extra={"purchase_url": central}),
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 3


def test_one_hall_by_name_merges_whatever_the_pins_say(tmp_path: Path) -> None:
    _, groups = grouped(tmp_path, [
        listing("tickchak", "a", "אורי חזקיה", venue_name="תרבותא מונגש"),
        listing("eventer", "b", "אורי חזקיה", venue_name="תרבותא מונגש", where=(32.25, 34.95)),  # pin ~20 km off
        listing("pres", "c", "אורי חזקיה", venue_name="תרבותא מונגש", where=(32.25, 34.95), start=START + timedelta(hours=2)),
    ])  # fmt: skip
    assert groups["tickchak:a"][0] == groups["eventer:b"][0] != groups["pres:c"][0]  # the later hour is another show


def test_same_title_and_hour_in_another_city_stays_apart(tmp_path: Path) -> None:
    _, groups = grouped(tmp_path, [
        listing("telaviv", "1", "שעת סיפור", where=None, city="תל אביב", address=None),
        listing("haifamuni", "2", "שעת סיפור", where=None, city="חיפה", address=None),
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 2


def test_kids_show_and_lecture_of_a_similar_name_stay_apart(tmp_path: Path) -> None:
    _, groups = grouped(tmp_path, [
        listing("smarticket", "1", "מהפכה הביטלס עשו", source_genres=["kids"]),  # 0.89 alike
        listing("arenas", "2", "מהפכה הביטלס עשו לנו", source_genres=["lectures"]),
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 2


def test_no_place_at_all_never_merges_across_sites(tmp_path: Path) -> None:
    _, groups = grouped(tmp_path, [
        listing("telaviv", "1", "יוגה", where=None, address=None),
        listing("haifamuni", "2", "יוגה", where=None, address=None),
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 2


def test_matches_never_chain_past_the_start_gap(tmp_path: Path) -> None:
    _, groups = grouped(tmp_path, [
        listing("eventer", "a", "THURSDAY MOON MAINSTREAM"),
        listing("tickchak", "b", "THURSDAY MOON MAINSTREAM", start=START + timedelta(minutes=50)),
        listing("barby", "c", "THURSDAY MOON MAINSTREAM", start=START + timedelta(minutes=100)),
    ])  # fmt: skip
    assert groups["eventer:a"][0] != groups["barby:c"][0]


def test_same_city_alone_does_not_merge_a_generic_title(tmp_path: Path) -> None:
    _, groups = grouped(tmp_path, [
        listing("telaviv", "1", "שעת סיפור", where=None, city="תל אביב", address=None),
        listing("ogo", "2", "שעת סיפור", city="תל אביב", where=(32.08, 34.78), address=None),
        listing("ogo", "3", "סדנת מנגה קומיקס יפני", city="תל אביב", where=(32.08, 34.78), address=None),
        listing("telaviv", "4", "סדנת מנגה - קומיקס יפני", where=None, city="תל אביב", address=None),
    ])  # fmt: skip
    assert groups["telaviv:1"][0] != groups["ogo:2"][0]  # generic: could be any library
    assert groups["telaviv:4"][0] == groups["ogo:3"][0]


def test_promoter_pages_hours_apart_never_chain(tmp_path: Path) -> None:
    _, groups = grouped(tmp_path, [
        listing("goout", str(h), "STAND UP X", start=START + timedelta(hours=h)) for h in range(3)
    ])  # fmt: skip
    assert groups["goout:0"][0] != groups["goout:2"][0]


def test_promoter_pages_of_one_party_keep_their_entry_times_together(tmp_path: Path) -> None:
    _, groups = grouped(tmp_path, [
        listing("goout", str(m), "PETTRA x HELLO VERA FRIDAY OPEN AIR", start=START + timedelta(minutes=m),
                source_genres=["techno"]) for m in (0, 30, 60, 90)
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 1


def test_sold_out_copy_still_prices_the_event_when_no_other_copy_has_a_price(tmp_path: Path) -> None:
    settings, _ = grouped(tmp_path, [
        listing("smarticket", "a", "סדנת חוסן באמצעות בעלי חיים", is_sold_out=True, min_price=Decimal(40),
                tickets=[TicketTier(name="Entry", price=Decimal(40), is_sold_out=True)]),
        listing("ogo", "b", "סדנת חוסן באמצעות בעלי חיים", tickets=[]),
    ])  # fmt: skip
    with Database(settings.database.url).session() as session:
        rows = {r.id: r for r in session.query(EventRow)}
    assert rows["ogo:b"].group_id == rows["smarticket:a"].group_id
    assert rows["ogo:b"].group_min_price == 40 and rows["ogo:b"].group_entry_type == "paid"


def test_one_party_on_many_sites_with_other_entry_times_is_one_event(tmp_path: Path) -> None:
    moonchild, port = (32.1001, 34.7745), (32.0962, 34.7732)  # ~440 m: the club and the port's pin
    title = "PETTRA x HELLO VERA • FRIDAY OPEN AIR"
    _, groups = grouped(tmp_path, [
        listing("beatradar", "a", title, where=moonchild, source_genres=["techno"]),
        listing("zygo", "b", title, start=START + timedelta(minutes=30), where=port, source_genres=["techno"]),
        listing("popit", "c", title, start=START + timedelta(minutes=60), where=port, source_genres=["techno"]),
        listing("happytlv", "d", title, start=START + timedelta(minutes=90), where=moonchild, source_genres=["techno"]),
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 1


def test_closest_session_wins(tmp_path: Path) -> None:
    title = "ARTIST LIVE CONCERT TOUR"
    _, groups = grouped(tmp_path, [
        listing("barby", "1", title, source_genres=["rock_indie"]),
        listing("barby", "2", title, start=START + timedelta(minutes=80), source_genres=["rock_indie"]),
        listing("tickchak", "x", title, start=START + timedelta(minutes=75), source_genres=["rock_indie"]),
    ])  # fmt: skip
    assert groups["tickchak:x"][0] == groups["barby:2"][0] != groups["barby:1"][0]


def test_one_sites_pages_under_other_titles_at_one_hour_stay_apart(tmp_path: Path) -> None:
    _, groups = grouped(tmp_path, [
        listing("smarticket", "1", 'גילאי שנה עד שלוש - ר"געים משחקים'),
        listing("smarticket", "2", 'לידה עד גיל שנה - ר"געים משחקים'),
        listing("secrettelaviv", "3", "Idan Raichel and the Israel Philharmonic"),
        listing("secrettelaviv", "4", "Idan Raichel and the Israel Philharmonic"),  # the site's own copy
    ])  # fmt: skip
    assert groups["smarticket:1"][0] != groups["smarticket:2"][0]
    assert groups["secrettelaviv:3"][0] == groups["secrettelaviv:4"][0]


def test_numbered_variants_stay_apart(tmp_path: Path) -> None:
    _, groups = grouped(tmp_path, [
        listing("telaviv", "1", "חוג ציור לגילאי 4-6"),
        listing("ogo", "2", "חוג ציור לגילאי 7-9"),
        listing("ogo", "3", "חוג ציור לגילאי 4-6 | 22.10"),
    ])  # fmt: skip
    assert groups["telaviv:1"][0] != groups["ogo:2"][0]
    assert groups["telaviv:1"][0] == groups["ogo:3"][0]


def test_one_sites_listings_linking_one_page_do_not_merge_through_it(tmp_path: Path) -> None:
    venue = "https://venue.example/tickets"
    _, groups = grouped(tmp_path, [
        listing("venue", "z", "Jazz in the park", url=venue),
        listing("ogo", "x", "Jazz in the park", extra={"purchase_url": venue}),
        listing("ogo", "y", "Kids theatre", extra={"purchase_url": venue}),
    ])  # fmt: skip
    assert groups["ogo:x"][0] != groups["ogo:y"][0]


def test_sold_out_copy_never_fronts_or_prices_the_event(tmp_path: Path) -> None:
    settings, _ = grouped(tmp_path, [
        listing("goout", "a", "THURSDAY MOON", is_sold_out=True, min_price=Decimal(80),
                tickets=[TicketTier(name="Entry", price=Decimal(80), is_sold_out=True)]),
        listing("eventer", "b", "THURSDAY MOON", tickets=[TicketTier(name="Entry", price=Decimal(120))]),
    ])  # fmt: skip
    with Database(settings.database.url).session() as session:
        rows = {r.id: r for r in session.query(EventRow)}
    assert rows["eventer:b"].is_primary and not rows["goout:a"].is_primary
    assert rows["goout:a"].group_min_price == 120


def test_a_copy_whose_sale_is_over_never_fronts_the_event(tmp_path: Path) -> None:
    # GO-OUT's FRIDAY GOAT 04.12 (30.11.2026): six promoter pages; three are reused older ones whose tiers were on
    # sale until 7.11 / 14.11. One of those fronted the event and the page showed every tier "סגור".
    past = datetime.now(UTC) - timedelta(days=16)
    stale = [TicketTier(name="הרשמה חינם בהגעה עד 23:30", price=Decimal(0), sale_end=past),
             TicketTier(name="כניסה ללא הגבלת שעה", price=Decimal(60), sale_end=past),
             TicketTier(name="כניסה + דרינק", price=Decimal(100), sale_end=past)]  # fmt: skip
    settings, _ = grouped(tmp_path, [
        listing("goout", "a", "FRIDAY GOAT", tickets=stale),
        listing("goout", "b", "FRIDAY GOAT", tickets=[TicketTier(name="Entry", price=Decimal(60))]),
    ])  # fmt: skip
    with Database(settings.database.url).session() as session:
        rows = {r.id: r for r in session.query(EventRow)}
    assert rows["goout:a"].group_id == rows["goout:b"].group_id
    assert rows["goout:b"].is_primary and not rows["goout:a"].is_primary  # though "a" has more tiers


def test_guides_typo_price_never_prices_the_event(tmp_path: Path) -> None:
    # Makore listed Monica Sex at Reading 3 for "13 ₪" (no tiers); Muzi sells it from 120.
    settings, _ = grouped(tmp_path, [
        listing("muzi", "a", "מוניקה סקס", tickets=[TicketTier(name="כרטיס", price=Decimal(120)),
                                                   TicketTier(name="כרטיס", price=Decimal(145))]),
        listing("makore", "b", "מוניקה סקס", min_price=Decimal(13), tickets=[]),
        listing("makore", "c", "Free jam", min_price=Decimal(0), tickets=[]),
        listing("muzi", "d", "Free jam", tickets=[TicketTier(name="Entry", price=Decimal(50))]),
    ])  # fmt: skip
    with Database(settings.database.url).session() as session:
        rows = {r.id: r for r in session.query(EventRow)}
    assert rows["makore:b"].group_id == rows["muzi:a"].group_id
    assert rows["makore:b"].group_min_price == 120 and rows["makore:b"].best_listing_id == "muzi:a"
    assert rows["muzi:d"].group_min_price == 0  # free stays free


def test_api_returns_one_event_with_alternatives(tmp_path: Path) -> None:
    settings, _ = grouped(tmp_path, [
        listing("goout", "a", "WHITE THURSDAY - MAOR BUZAGLO", tickets=[TicketTier(name="Entry", price=Decimal(90))]),
        listing("selector", "b", "WHITE THURSDAY - MAOR BUZAGLO", tickets=[TicketTier(name="Entry", price=Decimal(70))]),
    ])  # fmt: skip
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        page = client.get("/events").json()
        assert page["total"] == 1 and page["items"][0]["listings"] == 2
        detail = client.get(f"/events/{page['items'][0]['id']}").json()
        assert [(a["source"], a["min_price"]) for a in detail["alternatives"]] == [("selector", 70.0)]
        assert detail["alternatives"][0]["resale"] is False
        assert client.get("/events", params={"include_duplicates": True}).json()["total"] == 2


def test_resale_alternative_is_flagged(tmp_path: Path) -> None:
    # The event page shows second-hand marketplaces (viagogo, SwapTix) apart from the box offices.
    settings, _ = grouped(tmp_path, [
        listing("goout", "a", "WHITE THURSDAY - MAOR BUZAGLO"),
        listing("viagogo", "b", "WHITE THURSDAY - MAOR BUZAGLO", extra={"resale": True}),
        listing("viagogo", "c", "WHITE THURSDAY - MAOR BUZAGLO", extra={"resale": True, "has_listings": False}),
    ])  # fmt: skip
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        primary = next(e for e in client.get("/events", params={"include_duplicates": True}).json()["items"] if e["source"] == "goout")
        detail = client.get(f"/events/{primary['id']}").json()
        assert sorted((a["resale"], a["is_sold_out"]) for a in detail["alternatives"]) == [(True, False), (True, True)]  # no seller: sold out


def test_unlisted_copy_never_hides_the_listed_one(tmp_path: Path) -> None:
    # goout outranks selector as primary; once goout stops listing it, selector's copy must still show.
    settings, _ = grouped(tmp_path, [listing("goout", "a", "WHITE THURSDAY"), listing("selector", "b", "WHITE THURSDAY")])
    db = Database(settings.database.url)
    with db.session() as session:
        session.query(EventRow).filter(EventRow.id == "goout:a").update({"is_listed": False})
    with db.session() as session:
        Deduplicator(settings.dedup).regroup(session)
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        page = client.get("/events").json()
        assert page["total"] == 1 and page["items"][0]["source"] == "selector"


def test_free_or_cheaper_listing_on_another_source_is_never_hidden(tmp_path: Path) -> None:
    settings, groups = grouped(tmp_path, [
        listing("goout", "a", "WHITE THURSDAY - MAOR BUZAGLO", tickets=[TicketTier(name="Entry", price=Decimal(90))]),
        listing("selector", "b", "WHITE THURSDAY - MAOR BUZAGLO", tickets=[
            TicketTier(name="רשומים חינם עד 23:30", price=Decimal(0)), TicketTier(name="Entry", price=Decimal(70)),
        ]),
    ])  # fmt: skip
    assert groups["goout:a"][1] is True  # go-out stays the primary listing (source priority)...
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        free = client.get("/events", params={"free_entry": True}).json()  # ...but the free deal is found
        assert free["total"] == 1
        event = free["items"][0]
        assert (event["id"], event["group_has_free_entry"], event["group_entry_type"]) == (
            "goout:a", True, "free_and_paid",
        )  # fmt: skip
        assert (event["group_min_price"], event["best_deal"]["source"]) == (0.0, "selector")
        assert client.get("/events", params={"max_price": 50}).json()["total"] == 1
        detail = client.get("/events/goout:a").json()
        assert [t["kind"] for t in detail["alternatives"][0]["tickets"]] == ["free", "paid"]


def test_area_level_pin_merges_only_on_same_title_and_time(tmp_path: Path) -> None:
    port = (32.0962, 34.7732)  # an aggregator's "Tel Aviv Port" pin, ~460 m from the club
    _, groups = grouped(tmp_path, [
        listing("goout", "a", "FRIDAY MAINSTREAM | 06.11"),
        listing("popit", "b", "FRIDAY MAINSTREAM | 06.11", where=port),
        listing("popit", "c", "SATURDAY TECHNO NIGHT", where=port),  # other party, same coarse pin
        listing("popit", "d", "FRIDAY MAINSTREAM | 06.11", start=START + timedelta(hours=2), where=port),
    ])  # fmt: skip
    assert groups["goout:a"][0] == groups["popit:b"][0]
    assert groups["popit:c"][0] != groups["goout:a"][0]
    assert groups["popit:d"][0] != groups["goout:a"][0]  # same title, different time


def test_happy_hours_of_neighbouring_bars_stay_apart(tmp_path: Path) -> None:
    bar = {"extra": {"happy_hour": True}, "source_genres": ["happy hour"]}
    _, groups = grouped(tmp_path, [
        listing("happytlv", "hh-a", "האפי האוור באהובה", where=(32.0800, 34.7740), venue_name="אהובה", **bar),
        listing("happytlv", "hh-b", "האפי האוור באורבנו", where=(32.0801, 34.7741), venue_name="אורבנו", **bar),
    ])  # fmt: skip
    assert groups["happytlv:hh-a"][0] != groups["happytlv:hh-b"][0]


def test_second_venue_and_group_pass_rewrites_nothing(tmp_path: Path) -> None:
    from partylinks.venues import resolve_venues, venue_updates

    settings, _ = grouped(tmp_path, [
        listing("a", "1", "Techno Night", venue_name="Moon Child"),
        listing("b", "2", "TECHNO NIGHT", venue_name="Moonchild TLV"),
        listing("c", "3", "Jazz", venue_name="Moon Child", where=None),
    ])  # fmt: skip
    db = Database(settings.database.url)
    with db.session() as session:
        resolve_venues(session)
        Deduplicator(settings.dedup).regroup(session)
    with db.session(write=False) as session:  # nothing left to change: no rows held under the write lock
        assert venue_updates(session) == []
        assert Deduplicator(settings.dedup).plan(session)[1] == []


def test_the_plan_reads_the_events_in_pages(tmp_path: Path) -> None:
    """Read whole, the busy worker took its ~220k rows past the statement timeout (2026-11-22): server-side pages."""
    from sqlalchemy import event as sa_event

    settings, groups = grouped(tmp_path, [listing("a", "1", "Techno Night"), listing("b", "2", "TECHNO NIGHT")])
    assert groups["a:1"][0] == groups["b:2"][0]
    db = Database(settings.database.url)
    options: list[Any] = []
    sa_event.listen(db.engine, "before_cursor_execute",
                    lambda conn, cur, sql, params, ctx, many: "text_link" in sql and options.append(ctx.execution_options))  # fmt: skip
    with db.session(write=False) as session:
        assert Deduplicator(settings.dedup).plan(session)[1] == []  # same groups from the paged read
    assert options and all(o.get("yield_per") and o.get("stream_results") for o in options)


ZOA = (32.074601, 34.7845)


def test_box_office_filler_and_extra_words_merge_at_one_hour_and_place(tmp_path: Path) -> None:
    later = START + timedelta(days=1)
    _, groups = grouped(tmp_path, [
        listing("tickchak", "1", "דרור קרן", where=ZOA, source_genres=["stand_up"]),
        listing("zoatlv", "2", "דרור קרן", where=ZOA),
        listing("mevalim", "3", "דרור קרן במופע סטנדאפ", where=ZOA, source_genres=["stand_up"]),
        listing("kupatbravo", "4", "שומרי הדרקונים - חנוכה 2026", start=later, source_genres=["kids"]),
        listing("smarticket", "5", "שומרי הדרקונים - מחזמר הרפתקאות - חנוכה 2026", start=later, source_genres=["kids"]),
        listing("kupatbravo", "6", "סינדרלה – מבית הבלט הישראלי", start=later + timedelta(hours=3)),
        listing("smarticket", "7", "סינדרלה - מבית הבלט הישראלי חנוכה 2026", start=later + timedelta(hours=3)),
    ])  # fmt: skip
    assert groups["tickchak:1"][0] == groups["zoatlv:2"][0] == groups["mevalim:3"][0]
    assert groups["kupatbravo:4"][0] == groups["smarticket:5"][0]
    assert groups["kupatbravo:6"][0] == groups["smarticket:7"][0] != groups["kupatbravo:4"][0]


def test_extra_words_never_merge_other_shows_hours_or_places(tmp_path: Path) -> None:
    _, groups = grouped(tmp_path, [
        listing("tickchak", "1", "דרור קרן", where=ZOA),
        listing("mevalim", "2", "שחר חסון", where=ZOA),  # another hall, same hour
        listing("goout", "3", "Techno night", where=ZOA),
        listing("eventer", "4", "Techno brunch", where=ZOA),  # one shared word is no name
        listing("smarticket", "5", "שומרי הדרקונים", start=START + timedelta(minutes=45)),
        listing("kupatbravo", "6", "שומרי הדרקונים - מחזמר הרפתקאות", start=START + timedelta(minutes=45), where=(32.0962, 34.7732)),
        listing("leaan", "7", "דרור קרן ואורחים", where=ZOA, start=START + timedelta(minutes=40)),
    ])  # fmt: skip
    assert len({groups[f"{s}:{n}"][0] for s, n in [("tickchak", 1), ("mevalim", 2), ("goout", 3), ("eventer", 4)]}) == 4
    assert groups["smarticket:5"][0] != groups["kupatbravo:6"][0]  # 460 m apart: subset needs one spot
    assert groups["leaan:7"][0] != groups["tickchak:1"][0]  # 40 min apart: subset needs one hour


def test_date_only_listing_joins_its_show_by_name_and_place(tmp_path: Path) -> None:
    midnight = START.replace(hour=0, minute=0)
    _, groups = grouped(tmp_path, [
        listing("tickchak", "1", "דרור קרן", where=ZOA),
        listing("mevalim", "2", "דרור קרן במופע", where=ZOA, start=midnight, time_known=False),
        listing("goout", "3", "שחר חסון", where=ZOA, start=midnight, time_known=False),
    ])  # fmt: skip
    assert groups["tickchak:1"][0] == groups["mevalim:2"][0] != groups["goout:3"][0]


def test_a_listing_takes_what_it_lacks_from_the_other_stores_of_its_event(tmp_path: Path) -> None:
    from partylinks import group_fill

    settings, groups = grouped(tmp_path, [
        listing("goout", "a", "THURSDAY MOON | MAINSTREAM", artists=["DOR HADAD"], min_age=21),
        listing("tickchak", "d", "THURSDAY MOON", where=None, extra={"purchase_url": "https://goout.example/a"}),
    ])  # fmt: skip
    assert groups["goout:a"][0] == groups["tickchak:d"][0]
    db = Database(settings.database.url)
    with db.session() as session:
        fills = group_fill.plan(session)
    assert [f["id"] for f in fills] == ["tickchak:d"]
    filled = fills[0]
    assert (filled["latitude"], filled["longitude"]) == MOON
    assert filled["lineup"] == ["DOR HADAD"] and filled["min_age"] == 21


def test_stored_lineups_are_cleaned_by_the_current_name_rule(tmp_path: Path) -> None:
    from partylinks import group_fill

    settings, _ = grouped(tmp_path, [listing("shotgun", "a", "NUIT NOIRE")])
    db = Database(settings.database.url)
    with db.session() as session:
        session.get_one(EventRow, "shotgun:a").lineup = ["01] DJ IAGO", "00h00 — 06h30", "______ BLACK", "DJ IAGO", "ANSTY"]
    enricher = Enricher(settings.enrichment, settings.timezone)
    with db.session() as session:
        fills = group_fill.plan(session, enricher.clean_name)
    assert [f["lineup"] for f in fills] == [["DJ IAGO", "ANSTY"]]


def test_a_plain_word_of_the_title_leaves_stored_lineups(tmp_path: Path) -> None:
    """"Winter" of "WINTER EDITION", taken before the common-word rule: dropped, so no stale listing fills it back."""
    from partylinks import group_fill

    settings, _ = grouped(tmp_path, [listing("selector", "a", "TECHNO NATURE WINTER EDITION")])
    db = Database(settings.database.url)
    with db.session() as session:
        session.get_one(EventRow, "selector:a").lineup = ["Winter", "MANNA", "Solomun"]
    enricher = Enricher(settings.enrichment, settings.timezone)
    assert not enricher.title_word("Solomun", "SOLOMUN ALL NIGHT")  # a rare word is a name
    with db.session() as session:
        fills = group_fill.plan(session, enricher.clean_name, title_word=enricher.title_word)
    assert [f["lineup"] for f in fills] == [["MANNA", "Solomun"]]


def test_one_sites_hour_just_after_midnight_joins_the_others_and_the_agreed_hour_fronts(tmp_path: Path) -> None:
    tz = ZoneInfo("Asia/Jerusalem")
    day = datetime.now(tz).date() + timedelta(days=5)
    night, typo = datetime.combine(day, time(23, 50), tz), datetime.combine(day, time(0, 50), tz)
    genres = {"source_genres": ["psytrance"]}
    _, groups = grouped(tmp_path, [
        listing("goout", "typo", "מסיבת טבע - OKAVANGO DELTA", start=typo, where=None, **genres),
        listing("zygo", "a", "OKAVANGO DELTA", start=night, where=None, **genres),
        listing("selector", "b", "OKAVANGO DELTA", start=night, where=None, **genres),
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 1
    assert not groups["goout:typo"][1]  # goout outranks them, but only its hour is the odd one out


def test_guides_agreeing_on_an_hour_never_outvote_the_seller(tmp_path: Path) -> None:
    # JustLoveIt's Minus One NYE party, 21.12.2026: Airdrop, Bonire and HappyTLV at 22:00, GO-OUT and the producer at
    # 22:30; the guides' hour (and Airdrop's page, with another party's venue) fronted the event.
    tz = ZoneInfo("Asia/Jerusalem")
    day = datetime.now(tz).date() + timedelta(days=5)
    guess, doors = datetime.combine(day, time(22, 0), tz), datetime.combine(day, time(22, 30), tz)
    genres = {"source_genres": ["mainstream"]}
    _, groups = grouped(tmp_path, [
        listing("airdrop", "a", "NEW YEAR GRAND EVENT", start=guess, **genres),
        listing("bonire", "b", "NEW YEAR GRAND EVENT", start=guess, **genres),
        listing("happytlv", "c", "NEW YEAR GRAND EVENT", start=guess, **genres),
        listing("goout", "d", "NEW YEAR GRAND EVENT", start=doors, **genres),
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 1
    assert groups["goout:d"][1] and not groups["airdrop:a"][1]


def test_the_producers_own_site_fronts_its_party_over_its_go_out_page(tmp_path: Path) -> None:
    # JustLoveIt, 22.12.2026: GO-OUT names the building ("אוזן בר"), the producer's site the club (Minus One).
    tz = ZoneInfo("Asia/Jerusalem")
    doors = datetime.combine(datetime.now(tz).date() + timedelta(days=5), time(22, 30), tz)
    genres = {"source_genres": ["mainstream"]}
    page = "https://www.go-out.co/event/1795013598608"
    _, groups = grouped(tmp_path, [
        listing("goout", "d", "NEW YEAR GRAND EVENT", start=doors, url=page, venue_name="אוזן בר", **genres),
        listing("airdrop", "a", "NEW YEAR GRAND EVENT", start=doors, **genres),
        listing("justloveit", "j", "MILLENNIUM NIGHT — NEW YEAR’S EVE OF JUSTLOVEIT | מינוס וואן", start=doors,
                venue_name="מינוס וואן", extra={"purchase_url": "https://go-out.co/event/1795013598608"}, **genres),
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 1
    assert groups["justloveit:j"][1]


def test_a_partys_copy_at_the_next_morning_groups_with_its_night_and_the_nights_hour_fronts(tmp_path: Path) -> None:
    # PETTRA • FRIDAY TEL AVIV, 30.11.2026: GO-OUT and the others at 23:00 on Friday at Moonchild; a Zygo producer's
    # private page at 06:00:11 on Saturday (its own startDate 2026-12-19T04:00:11Z), copied by OGO and Popit at 06:00.
    tz = ZoneInfo("Asia/Jerusalem")
    day = datetime.now(tz).date() + timedelta(days=5)
    night, morning = datetime.combine(day, time(23, 0), tz), datetime.combine(day + timedelta(days=1), time(6, 0), tz)
    trance = {"source_genres": ["trance"]}
    port = (32.0986368, 34.7742689)  # OGO's pin: "נמל תל-אביב", 200 m from Moonchild
    settings, groups = grouped(tmp_path, [
        listing("goout", "a", "PETTRA • FRIDAY TEL AVIV • 18.12", start=night, **trance),
        listing("eventer", "b", "PETTRA • FRIDAY TEL AVIV • 18.12", start=night, **trance),
        listing("zygo", "c", "PETTRA • FRIDAY TEL AVIV • 18.12", start=morning + timedelta(seconds=11), **trance),
        listing("popit", "d", "PETTRA • FRIDAY TEL AVIV • 18.12", start=morning, **trance),
        listing("ogo", "e", "PETTRA • FRIDAY TEL AVIV", start=morning, where=port, **trance),
        # Muzi's own page of it says 06:00 on Friday itself (muzi:114274).
        listing("muzi", "f", "PETTRA FRIDAY TEL AVIV", start=night - timedelta(hours=17), where=port, **trance),
        # A morning party of another name, and the same name a week on, stay apart.
        listing("vibez", "g", "HATUNA MATUNA", start=morning, **trance),
        listing("zygo", "h", "PETTRA • FRIDAY TEL AVIV • 25.12", start=morning + timedelta(days=7), **trance),
    ])  # fmt: skip
    assert len({groups[k][0] for k in ("goout:a", "eventer:b", "zygo:c", "popit:d", "ogo:e", "muzi:f")}) == 1
    assert groups["goout:a"][1] and len({g for g, _ in groups.values()}) == 3
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        card = client.get("/events/ogo:e").json()  # the owner's card opens the night's listing, at 23:00
        assert card["id"] == "goout:a" and card["local_date"] == day.isoformat()
        assert [e["id"] for e in client.get("/events", params={"q": "PETTRA"}).json()["items"]] == ["goout:a", "zygo:h"]


def test_a_midnight_guess_stays_apart_from_a_longer_name_abroad(tmp_path: Path) -> None:
    tz = ZoneInfo("Asia/Jerusalem")
    day = datetime.now(tz).date() + timedelta(days=5)
    genres = {"source_genres": ["techno"]}
    _, groups = grouped(tmp_path, [
        listing("posh", "a", "Pub Crawl in Malta Paceville", start=datetime.combine(day, time(0, 30), tz), where=None, country="MT", **genres),
        listing("zygo", "b", "Pub Crawl", start=datetime.combine(day, time(23, 30), tz), where=None, **genres),
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 2


def test_a_page_with_one_sites_wrong_hour_shows_the_agreed_listing(tmp_path: Path) -> None:
    tz = ZoneInfo("Asia/Jerusalem")
    day = datetime.now(tz).date() + timedelta(days=5)
    night, typo = datetime.combine(day, time(23, 50), tz), datetime.combine(day, time(0, 50), tz)
    genres = {"source_genres": ["psytrance"]}
    settings, _ = grouped(tmp_path, [
        listing("goout", "typo", "מסיבת טבע - OKAVANGO DELTA", start=typo, where=None, **genres),
        listing("zygo", "a", "OKAVANGO DELTA", start=night, where=None, **genres),
        listing("selector", "b", "OKAVANGO DELTA", start=night, where=None, **genres),
    ])  # fmt: skip
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        assert client.get("/events/goout:typo").json()["start_at"][11:16] == "21:50"  # 23:50 in Israel, stored in UTC
        assert "00:50" not in client.get("/events/goout:typo").json()["start_at"]


def test_guides_linking_one_box_office_page_under_other_names_merge(tmp_path: Path) -> None:
    _, groups = grouped(tmp_path, [
        listing("smarticket", "shablul:4833", "ספיישל קלפטון", url="https://shablul.smarticket.co.il/event/4833"),
        listing("secrettelavivapp", "a", "ספיישל קלפטון",
                extra={"purchase_url": "https://shablul.smarticket.co.il/%D7%A1?id=4833"}),
        listing("secrettelaviv", "b", "Eric Clapton Special",
                extra={"purchase_url": "https://shablul.smarticket.co.il/%D7%A1?id=4833"}),
        listing("makore", "c", "ספיישל קלפטון", extra={"purchase_url": "https://makore.kartisim.co.il/announce/buy/214002"}),
        listing("ogo", "d", "מחווה לאריק קלפטון", extra={"purchase_url": "https://ru.kupatbravo.co.il/announce/buy/214002"}),
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 1


_SEANCE = "https://anshlagcoil.kassa.co.il/announce/buy/{}"


def _bravo(eid: str, title: str, start: datetime = START, **fields: Any) -> ScrapedEvent:
    """Kupat Bravo's own listing of a seance: its show page, the seance's buy page as its alias."""
    return listing("kupatbravo", eid, title, start=start, url="https://kupatbravo.co.il/announce/show-a",
                   extra={"page_aliases": [f"https://kupatbravo.co.il/announce/buy/{eid}"]}, **fields)  # fmt: skip


_UTC_AS_LOCAL = START.astimezone(ZoneInfo("Asia/Jerusalem")).utcoffset() or timedelta(hours=2)


def test_a_guides_copy_linking_one_sellers_seance_takes_its_hour(tmp_path: Path) -> None:
    # Bonire's "הצ'לו הרומנטי" at 18:00 (the UTC hour written as Israel's) linking seance 211327, sold at 20:00
    # (14.1.2027): one concert.
    _, groups = grouped(tmp_path, [
        _bravo("211327", "הצ'לו הרומנטי - רסיטל חגיגי"),
        listing("bonire", "cello", "הצ’לו הרומנטי", start=START - _UTC_AS_LOCAL,
                extra={"purchase_url": _SEANCE.format(211327)}),
    ])  # fmt: skip
    assert groups["bonire:cello"][0] == groups["kupatbravo:211327"][0] == "kupatbravo:211327"
    assert groups["kupatbravo:211327"][1] and not groups["bonire:cello"][1]  # the seller's hour fronts it


def test_a_guides_copy_linking_another_sessions_seance_stays_apart(tmp_path: Path) -> None:
    # OGO's 17:00 copy of a play linking the 20:00 seance (Cameri, 7.1.2027): another session, not a UTC hour.
    _, groups = grouped(tmp_path, [
        _bravo("211327", "הבן של מושיקו הגדול"),
        listing("ogo", "a", "הבן של מושיקו הגדול", start=START - _UTC_AS_LOCAL - timedelta(hours=1),
                extra={"purchase_url": _SEANCE.format(211327)}),
    ])  # fmt: skip
    assert groups["ogo:a"][0] != groups["kupatbravo:211327"][0]


def test_a_seance_link_a_guides_other_listings_share_merges_nothing(tmp_path: Path) -> None:
    # A /show/ page links one seance from every date: the link proves nothing.
    _, groups = grouped(tmp_path, [
        _bravo("211327", "הצ'לו הרומנטי - רסיטל חגיגי"),
        listing("bonire", "a", "הצ’לו הרומנטי", start=START - _UTC_AS_LOCAL,
                extra={"purchase_url": _SEANCE.format(211327)}),
        listing("bonire", "b", "הצ’לו הרומנטי", start=START + timedelta(days=7),
                extra={"purchase_url": _SEANCE.format(211327)}),
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 3


def test_a_guides_seance_link_on_another_day_or_in_another_town_merges_nothing(tmp_path: Path) -> None:
    _, groups = grouped(tmp_path, [
        _bravo("211327", "הצ'לו הרומנטי - רסיטל חגיגי"),
        listing("bonire", "a", "הצ’לו הרומנטי", start=START + timedelta(days=1),
                extra={"purchase_url": _SEANCE.format(211327)}),
        _bravo("211400", "Neon Novy God Show", city="פתח תקווה", where=(32.0871, 34.8875), address=None),
        listing("bonire", "b", "Neon Novy God Show", start=START - _UTC_AS_LOCAL, city="אשדוד",
                where=(31.7925, 34.6497), address=None, extra={"purchase_url": _SEANCE.format(211400)}),
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 4


def test_venue_box_office_hour_beats_a_guides_typo(tmp_path: Path) -> None:
    hall = {"venue_name": "שבלול"}
    _, groups = grouped(tmp_path, [
        listing("smarticket", "shablul:4833", "ספיישל קלפטון", **hall),
        listing("kupatbravo", "214002", "ספיישל קלפטון", **hall),
        listing("mevalim", "132279", "ספיישל קלפטון", start=START - timedelta(hours=6, minutes=30), **hall),
        # Two sessions at the box office: a guide's other hour may be either, so it stays apart.
        listing("smarticket", "shablul:8", "ערב סטנדאפ גדול", start=START - timedelta(hours=6), **hall),
        listing("smarticket", "shablul:9", "ערב סטנדאפ גדול", **hall),
        listing("mevalim", "9", "ערב סטנדאפ גדול", start=START - timedelta(hours=3), **hall),
    ])  # fmt: skip
    assert groups["mevalim:132279"][0] == groups["smarticket:shablul:4833"][0] == groups["kupatbravo:214002"][0]
    assert groups["mevalim:9"][0] not in (groups["smarticket:shablul:8"][0], groups["smarticket:shablul:9"][0])


def test_a_listing_without_a_price_offers_its_twins_in_event_data(tmp_path: Path) -> None:
    """Google's event data: the same party on two sites, one with no price, gets the other's price."""
    from partylinks.seo import event_jsonld

    settings, _ = grouped(tmp_path, [
        listing("goout", "a", "THURSDAY MOON | MAINSTREAM", tickets=[]),
        listing("eventer", "b", "THURSDAY MOON | MAINSTREAM", tickets=[TicketTier(name="Entry", price=Decimal(88))]),
    ])  # fmt: skip
    db = Database(settings.database.url)
    with db.session() as session:
        bare = session.get(EventRow, "goout:a")
        assert bare is not None and bare.min_price is None and bare.best_listing_id == "eventer:b"
        assert event_jsonld(bare, settings)["offers"][0]["price"] == 88


METEOR, ANAT = (32.1748383, 34.8328078), (32.1640, 34.8440)


def test_a_citys_own_page_gives_every_listing_of_its_event_its_place(tmp_path: Path) -> None:
    """Herzliya's Smarticket lists a talk at the unit's hall (מרכז הקיימות / Meteor); the city's own page
    says "קפה אנט, בן גוריון 32". The city's place wins; a listing with a place of its own never takes
    another venue's pin (it stopped the geocoder, Nov 2026)."""
    from partylinks import group_fill

    talk = "מדע על הבר: התחדשות עירונית כהזדמנות"
    settings, groups = grouped(tmp_path, [
        listing("smarticket", "3836", talk, where=METEOR, venue_name="מרכז מטאור", address=None, city="הרצליה"),
        listing("munievents", "14246", talk, where=None, venue_name="קפה אנט", address="בן גוריון 32", city="הרצליה"),
    ])  # fmt: skip
    assert groups["smarticket:3836"][0] == groups["munievents:14246"][0]
    db = Database(settings.database.url)
    places = frozenset(settings.dedup.place_sources)
    with db.session() as session:  # not geocoded yet: it keeps its own place and waits for the geocoder
        fills = {f["id"]: f for f in group_fill.plan(session, None, places)}
    assert "munievents:14246" not in fills or fills["munievents:14246"]["latitude"] is None
    with db.session() as session:
        session.get_one(EventRow, "munievents:14246").latitude, session.get_one(EventRow, "munievents:14246").longitude = ANAT
    with db.session() as session:
        fills = {f["id"]: f for f in group_fill.plan(session, None, places)}
    box_office = fills["smarticket:3836"]
    assert (box_office["venue_name"], box_office["address"]) == ("קפה אנט", "בן גוריון 32")
    assert (box_office["latitude"], box_office["longitude"]) == ANAT
    with db.session() as session:  # off: the box office keeps what it states
        assert "smarticket:3836" not in {f["id"] for f in group_fill.plan(session)}


def test_a_kids_play_tagged_kids_on_one_site_and_theatre_on_another_is_one_event(tmp_path: Path) -> None:
    """Haifa, Nov 2026: the city's page (kids) joined Smarticket and OGO, Makore (theatre) stayed out."""
    hall = {"venue_name": "בית יד לבנים", "city": "חיפה"}
    _, groups = grouped(tmp_path, [
        listing("haifamuni", "1", "הצגת ילדים: הענק וגנו – תיאטרון גושן", source_genres=["kids"], **hall),
        listing("smarticket", "2", "הענק וגנו | תיאטרון גושן", source_genres=["kids"], **hall),
        listing("makore", "3", "הענק וגנו | תיאטרון גושן", source_genres=["theatre"], **hall),
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 1


def test_a_guides_two_pages_of_one_show_at_one_hour_are_one_event(tmp_path: Path) -> None:
    """Makore lists the Cameri's "מדיאה" once per seller, one name longer; both join the box offices' copies."""
    hall = {"venue_name": "תיאטרון הקאמרי", "city": "תל אביב", "source_genres": ["theatre"]}
    _, groups = grouped(tmp_path, [
        listing("makore", "a", "מדיאה - תיאטרון הקאמרי", **hall),
        listing("makore", "b", "מדיאה - עם עמוס תמם וכנרת לימוני - תיאטרון הקאמרי", **hall),
        listing("kupatbravo", "c", "מדיאה - תיאטרון הקאמרי", **hall),
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 1


def test_two_smarticket_tenants_are_two_box_offices_not_one_sites_sessions(tmp_path: Path) -> None:
    """Rehovot's and Lotus's Smarticket list one big band concert under their own names: one event."""
    hall = {"venue_name": "היכל התרבות רחובות", "city": "רחובות", "source_genres": ["jazz"]}
    _, groups = grouped(tmp_path, [
        listing("smarticket", "rehovot:5302", "תזמורת הג'אז רחובות - ביג בנד בהיכל", **hall),
        listing("smarticket", "lotus:1488", "ביג בנד - תזמורת הג'אז רחובות", **hall),
        listing("ogo", "x", "תזמורת הג'אז רחובות - ביג בנד בהיכל", **hall),
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 1


def test_one_name_one_city_one_minute_is_one_event_whatever_the_pins_but_not_films(tmp_path: Path) -> None:
    far = (32.0866, 34.7818)  # OGO's pin for Bronfman, 2+ km off
    _, groups = grouped(tmp_path, [
        listing("eventer", "a", "עידן רייכל והפילהרמונית הישראלית", where=ZOA, venue_name="היכל התרבות צ'רלס ברונפמן", city="תל אביב", source_genres=["israeli"]),
        listing("ogo", "b", "עידן רייכל והפילהרמונית הישראלית", where=far, venue_name="Jerusalem Blvd 19", city="תל אביב", source_genres=["israeli"]),
        listing("makore", "c", "עידן רייכל והפילהרמונית הישראלית", where=None, venue_name="היכל התרבות", city="תל אביב", source_genres=["israeli"]),
        listing("lev", "f1", "זכרונות של חילזון Memoir of a Snail", where=None, venue_name="לב דיזנגוף", city="תל אביב", source_genres=["cinema"]),
        listing("cinematheque_tlv", "f2", "זכרונות של חילזון Memoir of a Snail", where=None, venue_name="סינמטק", city="תל אביב", source_genres=["cinema"]),
    ])  # fmt: skip
    assert groups["eventer:a"][0] == groups["ogo:b"][0] == groups["makore:c"][0]
    assert groups["lev:f1"][0] != groups["cinematheque_tlv:f2"][0]


def test_two_sites_naming_one_talk_their_own_way_at_one_minute_and_place_are_one_event(tmp_path: Path) -> None:
    """Herzliya, Nov 2026: OGO's "הרצאה של בני פירסט" stood apart from the city's "מדע על הבר" copy of it."""
    talk = {"city": "הרצליה", "source_genres": ["lectures"]}
    story = {"city": "ירושלים", "source_genres": ["kids"]}
    _, groups = grouped(tmp_path, [
        listing("munievents", "herzliya:14246", "מדע על הבר: התחדשות עירונית כהזדמנות", where=None,
                venue_name="קפה אנט", address="בן גוריון 32", **talk),
        listing("ogo", "a", "הרצאה של בני פירסט: «התחדשות עירונית כהזדמנות»", venue_name="מרכז הקיימות",
                address="(Annette Wine & Barista) Ben Gurion Blvd 32, Herzliya", **talk),
        listing("ogo", "b", "הרצאה של בני פירסט: «התחדשות עירונית כהזדמנות»", start=START + timedelta(hours=2), **talk),
        # one city's story hour at two libraries: two events
        listing("jerusalemmuni", "s1", "שעת סיפור בספריית בית הכרם", where=None, venue_name="ספריית בית הכרם", **story),
        listing("ogo", "s2", "שעת סיפור בספריית הגבעה הצרפתית", where=None, venue_name="ספריית הגבעה הצרפתית", **story),
    ])  # fmt: skip
    assert groups["munievents:herzliya:14246"][0] == groups["ogo:a"][0] != groups["ogo:b"][0]
    assert groups["jerusalemmuni:s1"][0] != groups["ogo:s2"][0]


def test_one_sites_two_pages_of_one_talk_under_two_names_stay_in_its_group(tmp_path: Path) -> None:
    """OGO lists the Herzliya talk twice ("מדע על הבר" and "הרצאה של בני פירסט"); both join the city's copy."""
    cafe = {"venue_name": "קפה אנט", "city": "הרצליה", "source_genres": ["lectures"]}
    _, groups = grouped(tmp_path, [
        listing("munievents", "herzliya:14246", "מדע על הבר: התחדשות עירונית כהזדמנות", **cafe),
        listing("ogo", "a", "הרצאה של בני פירסט: «התחדשות עירונית כהזדמנות»", **cafe),
        listing("ogo", "b", "מדע על הבר: התחדשות עירונית כהזדמנות", **cafe),
        listing("smarticket", "herzliya:3836", "מדע על הבר: התחדשות עירונית כהזדמנות", **cafe),
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 1


def test_a_listing_whose_text_links_the_other_listings_page_is_one_event(tmp_path: Path) -> None:
    """Herzliya's community centres list "מדע על הבר" at 19:30; their text links the city's page of the 20:00 talk."""
    city = "https://www.herzliya.muni.il/events/14246/"
    _, groups = grouped(tmp_path, [
        listing("munievents", "herzliya:14246", "מדע על הבר: התחדשות עירונית כהזדמנות", url=city, venue_name="קפה אנט"),
        listing("munievents", "herzliya-matnasim:8803", "מדע על הבר", start=START - timedelta(minutes=30),
                description=f"ערב מדע על הבר\nמרצה: ד״ר בני פירסט\n{city}", venue_name="קפה אנט"),
        listing("munievents", "herzliya-matnasim:8804", "ערב שירה", description="פרטים: https://www.herzliya.muni.il/events/"),
    ])  # fmt: skip
    assert groups["munievents:herzliya:14246"][0] == groups["munievents:herzliya-matnasim:8803"][0]
    assert groups["munievents:herzliya-matnasim:8804"][0] != groups["munievents:herzliya:14246"][0]


def test_an_evenings_doors_and_its_talk_on_one_site_join_the_citys_page(tmp_path: Path) -> None:
    """Herzliya: the community centres and OGO list "מדע על הבר" at 19:30 (their text links the city's page);
    the city, Smarticket and OGO's two other pages have the talk at 20:00. One event; hourly workshops stay apart."""
    city = "https://www.herzliya.muni.il/events/14246/"
    cafe = {"venue_name": "קפה אנט", "city": "הרצליה", "source_genres": ["lectures"]}
    doors = START - timedelta(minutes=30)
    _, groups = grouped(tmp_path, [
        listing("munievents", "herzliya:14246", "מדע על הבר: התחדשות עירונית כהזדמנות", url=city, **cafe),
        listing("smarticket", "herzliya:3836", "מדע על הבר: התחדשות עירונית כהזדמנות", **cafe),
        listing("ogo", "a", "הרצאה של בני פירסט: «התחדשות עירונית כהזדמנות»", **cafe),
        listing("ogo", "b", "מדע על הבר: התחדשות עירונית כהזדמנות", **cafe),
        listing("ogo", "c", "מדע על הבר", start=doors, description="ערב מדע על הבר", **cafe),
        listing("munievents", "herzliya-matnasim:8803", "מדע על הבר", start=doors, description=f"פרטים: {city}", **cafe),
        listing("smarticket", "studio:1", "סדנת חוסן באמצעות בעלי חיים", start=START + timedelta(hours=3)),
        listing("smarticket", "studio:2", "סדנת חוסן באמצעות בעלי חיים", start=START + timedelta(hours=3, minutes=30)),
    ])  # fmt: skip
    herzliya = {g for k, (g, _) in groups.items() if "studio" not in k}
    assert len(herzliya) == 1
    assert groups["smarticket:studio:1"][0] != groups["smarticket:studio:2"][0]


def test_a_link_to_a_box_office_show_by_its_name_joins_that_show_at_that_minute(tmp_path: Path) -> None:
    """City Museum, Nov 2026: OGO linked the museum's Smarticket shows by name, pinned 1.6 km off."""
    city_museum, art_museum, cafe = (32.0735, 34.7711), (32.0776, 34.7866), (32.0736, 34.7712)
    shop = "https://tlv-citymuseum.smarticket.co.il"
    tour = shop + "/%D7%A1%D7%99%D7%95%D7%A8_%D7%A2%D7%99%D7%A8_%D7%A2%D7%9C_%D7%A4%D7%A0%D7%99_%D7%9E%D7%99%D7%9D_%D7%A1%D7%95%D7%A2%D7%A8%D7%99%D7%9D"
    opening = shop + "/פתיחת_התערוכה_השנתית_-_עיר_על_מים_סוערים"
    _, groups = grouped(tmp_path, [
        listing("smarticket", "tlv-citymuseum:7888", "סיור עיר על פני מים סוערים", where=city_museum,
                venue_name="מוזיאון העיר תל אביב-יפו", city="תל אביב", url=f"{shop}/event/7888"),
        listing("ogo", "a", "סיור עיר על פני מים סוערים", where=art_museum, venue_name="מוזיאון תל אביב לאומנות",
                city="תל אביב", extra={"purchase_url": tour}),
        listing("ogo", "b", "מוזיאון העיר: עיר על פני מים סוערים", where=cafe, venue_name="Amita Pastry House",
                city="תל אביב", extra={"purchase_url": tour + "?"}),
        # One name at two hours: the link joins the session at its own minute only.
        listing("smarticket", "tlv-citymuseum:7848", "פתיחת התערוכה השנתית - עיר על מים סוערים", where=city_museum,
                start=START + timedelta(hours=1), venue_name="מוזיאון העיר תל אביב-יפו", city="תל אביב", url=f"{shop}/event/7848"),
        listing("smarticket", "tlv-citymuseum:7849", "פתיחת התערוכה השנתית - עיר על מים סוערים", where=city_museum,
                start=START + timedelta(hours=2), venue_name="מוזיאון העיר תל אביב-יפו", city="תל אביב", url=f"{shop}/event/7849"),
        listing("ogo", "c", "פתיחת התערוכה השנתית - עיר על מים סוערים", where=art_museum, start=START + timedelta(hours=2),
                venue_name="מוזיאון תל אביב לאומנות", city="תל אביב", extra={"purchase_url": opening}),
    ])  # fmt: skip
    assert groups["smarticket:tlv-citymuseum:7888"][0] == groups["ogo:a"][0] == groups["ogo:b"][0]
    assert groups["ogo:c"][0] == groups["smarticket:tlv-citymuseum:7849"][0] != groups["smarticket:tlv-citymuseum:7848"][0]


def test_a_guides_two_pages_linking_one_box_office_show_by_id_and_by_name_are_one_show(tmp_path: Path) -> None:
    """Tamuz, Be'er Sheva (1.2.2027, checked 13.12.2026): OGO lists the lecture twice, "הרצאת הקתדרה: ..." at a Herzl
    street pin linking Smarticket's "/<name>?id=95986" and "הרצאה של שחר שקלש: «...»" at the hall linking "/<name>",
    224 m apart: two titles of one site at one minute were its sessions, so the seller's card and Bonire's stayed two."""
    tamuz, herzl = (31.2402043, 34.7884438), (31.238625, 34.786983)
    shop = "https://kivunimb7.smarticket.co.il"
    name = "הרצאת_הקתדרה___מסך_עשן__-_מאחורי_הקלעים_של_תעשיית_התקשורת"
    title = 'הרצאת הקתדרה: "מסך עשן" - מאחורי הקלעים של תעשיית התקשורת'
    talk = {"city": "באר שבע", "source_genres": ["lectures"]}
    _, groups = grouped(tmp_path, [
        listing("smarticket", "kivunimb7:95986", title, where=tamuz, venue_name="תמוז באר שבע", url=f"{shop}/event/95986", **talk),
        listing("ogo", "b", "הרצאה של שחר שקלש: «„מסך עשן„ - מאחורי הקלעים של תעשיית התקשורת»", where=tamuz,
                venue_name="תמוז", extra={"purchase_url": f"{shop}/{name}"}, **talk),
        listing("ogo", "a", title, where=herzl, venue_name="הרצל, שכונה דרום, באר-שבע",
                extra={"purchase_url": f"{shop}/{name}?id=95986"}, **talk),
        listing("bonire", "c", 'הרצאת הקתדרה: "מסך עשן" — מאחורי הקלעים של תעשיית התקשורת', where=herzl,
                venue_name="תמוז", extra={"purchase_url": f"{shop}/event/95986"}, **talk),
        # Its two pages of two shows at one minute stay two.
        listing("smarticket", "kivunimb7:95990", "הרצאת הקתדרה: מוצרט בין שני קצוות", where=tamuz, venue_name="תמוז באר שבע",
                url=f"{shop}/event/95990", **talk),
        listing("ogo", "d", "הרצאה של מישהו: «מוצרט בין שני קצוות»", where=herzl, venue_name="הרצל, שכונה דרום, באר-שבע",
                extra={"purchase_url": f"{shop}/x?id=95990"}, **talk),
    ])  # fmt: skip
    one = {groups[k][0] for k in ("smarticket:kivunimb7:95986", "ogo:a", "ogo:b", "bonire:c")}
    assert len(one) == 1
    assert groups["ogo:d"][0] not in one and groups["smarticket:kivunimb7:95990"][0] not in one


def test_a_name_with_its_latin_spelling_is_the_name_alone(tmp_path: Path) -> None:
    """Menora, Nov 2026: Eventer's "נסרין NASRIN" stood apart from Ticketmaster's "נסרין" at the same minute."""
    menora = {"venue_name": "היכל מנורה מבטחים", "city": "תל אביב"}
    _, groups = grouped(tmp_path, [
        listing("eventer", "a", "נסרין NASRIN", where=(32.0612909, 34.7913803), source_genres=["culture"], **menora),
        listing("ticketmaster", "b", "נסרין", where=(32.061455, 34.791993), source_genres=["live_show", "rock_indie"], **menora),
    ])  # fmt: skip
    assert groups["eventer:a"][0] == groups["ticketmaster:b"][0]
    # A translation is another title, not a spelling: its words stay.
    assert title_key("זכרונות של חילזון Memoir of a Snail", set()) == "a memoir of snail זכרונות חילזון של"
    assert title_key("עומר אדם Omer Adam", set()) == title_key("עומר אדם", set())


def test_candidate_pairs_are_every_pair_the_place_does_not_part() -> None:
    """The regroup compares a day's pairs except two cities' listings that _contradict parts anyway (not both
    pinned within max_distance_meters): every other pair once, so the groups are the ones all pairs gave."""
    import random
    from itertools import combinations

    from partylinks.dedup import _candidate_pairs, _distance_m, _Listing

    rng = random.Random(7)
    cities = ["תל אביב", "רמת גן", "Berlin", "", None]
    listings = []
    for i in range(400):
        # Pins in a few km of one corner (Tel Aviv / Ramat Gan's border), some none: close pairs of two cities too.
        pinned = rng.random() < 0.8
        lat, lng = (32.08 + rng.uniform(0, 0.03), 34.80 + rng.uniform(0, 0.03)) if pinned else (None, None)
        listings.append(_Listing(
            id=str(i), source="s", title_key="t", start=None, lat=lat, lng=lng, venue_slug=None, city=rng.choice(cities),
            kinds=frozenset(), numbers=frozenset(), url_key="", links_to=None, tiers=0, first_seen=datetime(2026, 1, 1),
            min_price=None, max_price=None, entry_type="unknown", has_free_entry=False,
        ))  # fmt: skip
    got = list(_candidate_pairs(listings, 300))
    assert len(got) == len(set(got)) and all(i < j for i, j in got)

    def parted(a: _Listing, b: _Listing) -> bool:  # _contradict's place rule
        if not (a.city and b.city and a.city != b.city):
            return False
        distance = _distance_m(a, b)
        return distance is None or distance > 300

    wanted = {(i, j) for i, j in combinations(range(len(listings)), 2) if not parted(listings[i], listings[j])}
    assert wanted <= set(got)  # none missing; the grid's neighbours a bit further off are parted by _contradict
    assert all(parted(listings[i], listings[j]) for i, j in set(got) - wanted)
    assert any(listings[i].city != listings[j].city and listings[i].city and listings[j].city for i, j in got)


def test_url_key_pres_booking_link_is_its_order_page() -> None:
    from partylinks.dedup import url_key

    booking = "https://tickets.kupat.co.il/booking/features/3122?display=list&prsntId=56872&utm_source=spotx"
    assert url_key(booking) == url_key("https://tickets.kupat.co.il/order/56872") == "tickets.kupat.co.il/order/56872"


def test_url_key_a_smarticket_white_labels_show_by_name_and_id_is_its_event_page() -> None:
    """OGO links FRIENDS' Smarticket box office by name and id; the `friendshist` listing is its "/event/<id>"."""
    from partylinks.dedup import url_key

    ogo = "https://tickets.friends-hist.co.il/%D7%92%D7%91%D7%A8%D7%AA_%D7%A8%D7%91%D7%99%D7%A2?id=21250"
    assert url_key(ogo) == url_key("https://tickets.friends-hist.co.il/event/21250") == "tickets.friends-hist.co.il/event/21250"
    # Another host keeps its id query: only Smarticket's hosts name one show page both ways.
    assert url_key("https://tickets.example.co.il/show?id=21250") == "tickets.example.co.il/show?id=21250"


def test_url_key_an_eventbuzz_short_link_is_its_event_page() -> None:
    """Bonire and OGO link Hasimta's seances as "eventbuzz.co.il/7f7k8"; Eventbuzz's page is "/lp/event/7f7k8"."""
    from partylinks.dedup import url_key

    assert url_key("https://eventbuzz.co.il/7f7k8") == url_key("https://eventbuzz.co.il/lp/event/7f7k8/")
    assert url_key("https://eventbuzz.co.il/lp/event/7f7k8") == "eventbuzz.co.il/lp/event/7f7k8"
    assert url_key("https://eventbuzz.co.il/events/") == "eventbuzz.co.il/lp/event/events"  # no event has that slug
    assert url_key("https://eventbuzz.co.il/a/b") == "eventbuzz.co.il/a/b"


def test_a_guides_link_to_a_white_label_seance_joins_the_venues_listing(tmp_path: Path) -> None:
    """OGO's "מחפש עוזרת בית — קומדיה" links FRIENDS' seance of "דרושה עוזרת - קומדיה מטורפת" by name and id
    (Kfar Yona, 17.12.2026): another title, one seance."""
    _, groups = grouped(tmp_path, [
        listing("friendshist", "20000", "דרושה עוזרת - קומדיה מטורפת", city="כפר יונה",
                url="https://tickets.friends-hist.co.il/event/20000"),
        listing("ogo", "a", "מחפש עוזרת בית — קומדיה", city="כפר יונה",
                extra={"purchase_url": "https://tickets.friends-hist.co.il/%D7%93%D7%A8%D7%95%D7%A9%D7%94?id=20000"}),
        listing("ogo", "b", "מחפש עוזרת בית — קומדיה", city="כפר יונה", start=START + timedelta(days=1),
                extra={"purchase_url": "https://tickets.friends-hist.co.il/%D7%93%D7%A8%D7%95%D7%A9%D7%94?id=20001"}),
    ])  # fmt: skip
    assert groups["ogo:a"][0] == groups["friendshist:20000"][0]
    assert groups["ogo:b"][0] != groups["friendshist:20000"][0]


def test_a_guides_free_is_not_the_price_while_a_seller_sells_it(tmp_path: Path) -> None:
    """OGO listed a Mitchell College lecture as free; the city's box office sells it at ₪125 (29.11.2026)."""
    free = [TicketTier(name="Ticket", price=Decimal(0), is_free=True)]
    settings, groups = grouped(tmp_path, [
        listing("smarticket", "a", "MITCHELL COLLEGE: PRETTY WOMAN", tickets=[TicketTier(name="Entry", price=Decimal(125))]),
        listing("ogo", "b", "MITCHELL COLLEGE: PRETTY WOMAN", tickets=free),
        listing("ogo", "c", "OPEN AIR CONCERT IN THE PARK", start=START + timedelta(days=1), tickets=free),
    ])  # fmt: skip
    assert groups["smarticket:a"][0] == groups["ogo:b"][0]
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        lecture = client.get("/events/smarticket:a").json()
        assert (lecture["group_min_price"], lecture["group_has_free_entry"], lecture["group_entry_type"]) == (
            125.0, False, "paid",
        )  # fmt: skip
        assert client.get("/events/ogo:c").json()["group_has_free_entry"] is True  # no seller: the guide's word stands


def test_a_seller_fronts_the_event_over_a_guide_seen_first_with_more_tiers(tmp_path: Path) -> None:
    """OGO's rewritten title fronted Makefet's own show at Gula (18.12.2026): the box office's listing fronts it."""
    two = [TicketTier(name="A", price=Decimal(60)), TicketTier(name="B", price=Decimal(80))]
    _, groups = grouped(tmp_path, [
        listing("ogo", "b", "כששלושה מוחות נפגשים", tickets=two),
        listing("smarticket", "a", "כששלושה מוחות נפגשים במועדון הגולה", tickets=[TicketTier(name="Entry", price=Decimal(60))]),
    ])  # fmt: skip
    assert groups["ogo:b"][0] == groups["smarticket:a"][0] == "smarticket:a"
    assert groups["smarticket:a"][1] and not groups["ogo:b"][1]


def test_the_coing_page_one_registers_on_fronts_over_the_citys_listing_seen_first(tmp_path: Path) -> None:
    """Tel Aviv's page of "עד חצות בטמפלר" (no link, seen first) fronted the Templer's Coing page (20.12.2026)."""
    _, groups = grouped(tmp_path, [
        listing("telaviv", "a", "עד חצות בטמפלר", tickets=[]),
        listing("coing", "b", "עד חצות בטמפלר", tickets=[], extra={"purchase_url": "https://coing.example/b"}),
    ])  # fmt: skip
    assert groups["telaviv:a"][0] == groups["coing:b"][0] == "coing:b"
    assert groups["coing:b"][1] and not groups["telaviv:a"][1]


def test_one_sites_copies_of_one_event_linking_one_seller_page_join_it(tmp_path: Path) -> None:
    """OGO's three "RISING DUST • TEL AVIV" pages at 22:30, each sending to Eventer's "events/yxs4f", which Eventer
    lists as "yxs4f" (29.11.2026): copies of one event, not a venue page, and one seller page."""
    from partylinks.dedup import url_key

    assert url_key("https://www.eventer.co.il/events/yxs4f") == url_key("https://www.eventer.co.il/yxs4f")
    seller = "https://www.eventer.co.il/events/yxs4f"
    _, groups = grouped(tmp_path, [
        listing("eventer", "yxs4f", "RISING DUST • TEL AVIV • 04.12", url="https://www.eventer.co.il/yxs4f"),
        *(listing("ogo", f"c{i}", "RISING DUST • TEL AVIV", where=None, url=f"https://www.ogo.co.il/e/{i}",
                  extra={"purchase_url": seller}) for i in range(3)),
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 1


def test_a_guides_two_doors_times_of_one_party_are_not_sessions(tmp_path: Path) -> None:
    """Bonire copies "Darwish | Tel Aviv | 03.12" from two GO-OUT pages, 22:00 and 22:30 (29.11.2026): one party."""
    t = "Darwish | Tel Aviv | 03.12"
    _, groups = grouped(tmp_path, [
        listing("goout", "a", t, source_genres=["trance"]),
        listing("bonire", "a", t, source_genres=["trance"]),
        listing("goout", "b", t, start=START + timedelta(minutes=30), source_genres=["trance"]),
        listing("bonire", "b", t, start=START + timedelta(minutes=30), source_genres=["trance"]),
    ])  # fmt: skip
    assert len({g for g, _ in groups.values()}) == 1
    # A show's sessions an hour apart stay apart (High LIGHT JLM at 18:30 and 19:30).
    _, shows = grouped(tmp_path / "s", [
        listing("itraveljerusalem", "1", "High LIGHT JLM המופע בשמי ירושלים", source_genres=["הופעה"]),
        listing("itraveljerusalem", "2", "High LIGHT JLM המופע בשמי ירושלים", start=START + timedelta(hours=1),
                source_genres=["הופעה"]),
    ])  # fmt: skip
    assert shows["itraveljerusalem:1"][0] != shows["itraveljerusalem:2"][0]


def test_a_one_word_name_joins_a_long_title_only_at_its_minute_and_place(tmp_path: Path) -> None:
    """Plus Party's "DARWISH – THURSDAY MOON במונצ׳יילד נמל תל אביב – 3.12" and GO-OUT's "DARWISH" (29.11.2026)."""
    long = "DARWISH – THURSDAY MOON במונצ׳יילד נמל תל אביב – 3.12"
    other_day = START + timedelta(days=1)
    _, groups = grouped(tmp_path, [
        listing("goout", "d", "DARWISH", source_genres=["trance"]),
        listing("plusparty", "d", long, source_genres=["trance"]),
        # Another minute: not one event by a one-word name.
        listing("goout", "x", "SKAZI", start=other_day, source_genres=["trance"]),
        listing("plusparty", "x", "SKAZI – FRIDAY NIGHT במונצ׳יילד נמל תל אביב", start=other_day + timedelta(minutes=30),
                source_genres=["trance"]),
        # A kind's word is never a name: "Techno" at the club is not "Techno night with Amelie Lens".
        listing("goout", "t", "Techno", start=other_day + timedelta(days=1), source_genres=["techno"]),
        listing("plusparty", "t", "Techno night with Amelie Lens", start=other_day + timedelta(days=1),
                source_genres=["techno"]),
    ])  # fmt: skip
    assert groups["goout:d"][0] == groups["plusparty:d"][0]
    assert groups["goout:x"][0] != groups["plusparty:x"][0]
    assert groups["goout:t"][0] != groups["plusparty:t"][0]


def test_link_to_a_box_offices_other_address_of_the_event_merges(tmp_path: Path) -> None:
    """OGO links Tzkrti's "/en/event/<slug>", Tzkrti's row is "/en/checkout/<id>" (كريسماس ماركت حيفا 10.12: pins
    2 km apart, two hall names, 29.11.2026); the slug page is in the row's page aliases. Its 11.12 stays apart."""
    slug = "https://tzkrti.com/en/event/{}-krysmas-markt-hyfa"
    _, groups = grouped(tmp_path, [
        listing("ogo", "x", "كريسماس ماركت حيفا", venue_name="Carmel events Haifa", where=(32.8035, 34.9851),
                extra={"purchase_url": slug.format("1012")}),
        listing("tzkrti", "5017", "10.12 كريسماس ماركت حيفا", url="https://tzkrti.com/en/checkout/5017",
                venue_name="قاعة الكرمل حيفا", where=(32.8206, 34.9734),
                extra={"purchase_url": "https://tzkrti.com/en/checkout/5017", "page_aliases": [slug.format("1012")]}),
        listing("tzkrti", "5066", "11.12 كريسماس ماركت حيفا", url="https://tzkrti.com/en/checkout/5066",
                venue_name="قاعة الكرمل حيفا", where=(32.8206, 34.9734), start=START + timedelta(days=1),
                extra={"purchase_url": "https://tzkrti.com/en/checkout/5066", "page_aliases": [slug.format("1112")]}),
    ])  # fmt: skip
    assert groups["ogo:x"][0] == groups["tzkrti:5017"][0] != groups["tzkrti:5066"][0]


READING = (32.1054141, 34.8084224)  # Reading 3, Reading St 3, Tel Aviv (both rows' pin, prod 29.11.2026)
CLUB = {"extra": {"happy_hour": True}, "source_genres": ["nightclubs"], "tickets": [], "address": "Reading St 3"}


def _midnight(at: datetime) -> datetime:
    return datetime.combine(at.astimezone(ZoneInfo("Asia/Jerusalem")).date(), time(), ZoneInfo("Asia/Jerusalem"))


def test_a_clubs_daily_card_joins_the_nights_party_at_the_club(tmp_path: Path) -> None:
    """/e/b7kzsb2n (GO-OUT's "פסק זמן" at "רידינג") and /e/239zzgw4 (HappyTLV's all-day "Reading 3" club card, one
    pin): on the party's night the card is that party, not one more event; it never fronts it. Another night it
    stays the club's card; "Boiler Six" on Reading's pin is another club; the Expo's party 50 m off names no club."""
    party = START.replace(hour=19, minute=0)  # 21:00 in Israel
    _, groups = grouped(tmp_path, [
        listing("goout", "tm", "פסק זמן 📀 פסטיבל חנוכה!| TIME MACHINE", start=party, where=READING, venue_name="רידינג",
                address="Reading St 3, Tel Aviv-Yafo, Israel", source_genres=["mainstream", "techno"]),
        listing("happytlv", "time-machine", "פסק זמן פסטיבל חנוכה! · TIME MACHINE", start=party, where=READING,
                venue_name="רידינג", source_genres=["mainstream"]),
        listing("eventer", "pj", "מסיבת הפיג׳מות הגדולה בישראל", start=party, where=(32.1050, 34.8080),
                venue_name="אקספו תל אביב, ביתן 1", source_genres=["mainstream"]),
        listing("happytlv", "pl-r3", "Reading 3", start=_midnight(party), where=READING, venue_name="Reading 3", **CLUB),
        listing("happytlv", "pl-b6", "Boiler Six", start=_midnight(party), where=READING, venue_name="Boiler Six", **CLUB),
        listing("happytlv", "pl-r3-next", "Reading 3", start=_midnight(party + timedelta(days=1)), where=READING,
                venue_name="Reading 3", **CLUB),
    ])  # fmt: skip
    night = groups["goout:tm"][0]
    assert groups["happytlv:pl-r3"] == (night, False) and groups["happytlv:time-machine"][0] == night
    assert groups["goout:tm"] == (night, True)
    assert groups["eventer:pj"][0] != night
    assert groups["happytlv:pl-b6"] == ("happytlv:pl-b6", True)
    assert groups["happytlv:pl-r3-next"] == ("happytlv:pl-r3-next", True)


def test_a_clubs_card_joins_one_party_and_never_chains_two(tmp_path: Path) -> None:
    """Moonchild's card on a night of two parties there (DARWISH on many sites, shablulim on one, 3.12.2026): it
    joins the party most sites list, and the two parties stay two."""
    moon = {"venue_name": "Moonchild - מון צ'ילד", "source_genres": ["techno"]}
    _, groups = grouped(tmp_path, [
        listing("goout", "d", "DARWISH | TEL AVIV | 03.12", **moon),
        listing("zygo", "d", "DARWISH | TEL AVIV | 03.12", **moon),
        listing("bonire", "s", "shablulim — Follow the Spiral", start=START + timedelta(minutes=30), **moon),
        listing("happytlv", "pl-moon", "Moonchild", start=_midnight(START), venue_name="Moonchild", **CLUB),
    ])  # fmt: skip
    assert groups["goout:d"][0] == groups["zygo:d"][0] == groups["happytlv:pl-moon"][0] != groups["bonire:s"][0]
    assert not groups["happytlv:pl-moon"][1]


def test_a_one_word_name_at_one_hall_joins_across_entry_times(tmp_path: Path) -> None:
    """bonire's "Darco" at 21:00 and Eventer's "DARCO • OFF GRID • WED 02.12" at 22:00, both at Kuli Alma, stayed two
    cards (2.12.2026): one site gives the doors, the other the set. Another hall, or hours apart, stays apart."""
    kuli = {"venue_name": "Kuli Alma", "source_genres": ["electronic"]}
    _, groups = grouped(tmp_path, [
        listing("bonire", "d", "Darco", **kuli),
        listing("eventer", "d", "DARCO • OFF GRID • WED 02.12", start=START + timedelta(hours=1), **kuli),
        listing("goout", "late", "Darco", start=START + timedelta(hours=4), **kuli),
        listing("zygo", "other", "DARCO • OFF GRID", where=(32.08, 34.78), start=START + timedelta(minutes=30),
                venue_name="Gagarin", source_genres=["electronic"]),
    ])  # fmt: skip
    assert groups["bonire:d"][0] == groups["eventer:d"][0]
    assert groups["goout:late"][0] != groups["bonire:d"][0]
    assert groups["zygo:other"][0] != groups["bonire:d"][0]


def test_a_venues_own_kindless_listing_joins_by_hall_and_number(tmp_path: Path) -> None:
    """Gagarin's "INSOMNIA #26" (genre nightclubs only: no kind) and Selector's "INSOMNIA #26 WE FIGHT FIRE WITH FIRE
    / GAGARIN TLV" at the same minute stayed two cards, Gagarin's without a picture (1.12.2026)."""
    gagarin = (32.0535, 34.7644)
    _, groups = grouped(tmp_path, [
        listing("gagarin", "26", "INSOMNIA #26", venue_name="גגרין", where=gagarin, source_genres=["nightclubs"]),
        listing("selector", "26", "INSOMNIA #26 WE FIGHT FIRE WITH FIRE / GAGARIN TLV", venue_name="גגרין",
                where=(32.0534, 34.7669), source_genres=["techno"]),
        # Another number at that hall and minute: another night.
        listing("gagarin", "27", "INSOMNIA #27", venue_name="גגרין", where=gagarin, start=START + timedelta(days=7),
                source_genres=["nightclubs"]),
        listing("selector", "28", "INSOMNIA #28 SOMETHING ELSE / GAGARIN TLV", venue_name="גגרין", where=gagarin,
                start=START + timedelta(days=7), source_genres=["techno"]),
    ])  # fmt: skip
    assert groups["gagarin:26"][0] == groups["selector:26"][0]
    assert groups["gagarin:27"][0] != groups["selector:28"][0]


# Weighted titles and the poster (dedup.weighted_titles, dedup.poster_match; off by default, docs/dedup.md). These run
# Deduplicator.group on rows like the ones ``read`` gives, without a database.

EVAL = Path(__file__).parent / "fixtures" / "dedup_eval"
DAY = date(2026, 12, 18)
NIGHT = datetime(2026, 12, 18, 19, 30, tzinfo=UTC)  # 21:30 in Israel


def _row(
    rid: str,
    title: str,
    start: datetime = NIGHT,
    where: tuple[float, float] | None = MOON,
    *,
    venue: str | None = None,
    city: str | None = "תל אביב",
    genres: list[str] | None = None,
    country: str | None = None,
    purchase_url: str | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=rid, source=rid.split(":")[0], title=title, local_date=DAY, start_at=start,
        latitude=where[0] if where else None, longitude=where[1] if where else None, venue_slug=venue, city=city,
        url=f"https://{rid.split(':')[0]}.example/{rid}", extra={"purchase_url": purchase_url} if purchase_url else {},
        genres=genres or [], first_seen_at=NIGHT - timedelta(days=9), min_price=None, max_price=None,
        entry_type="unknown", has_free_entry=False, free_entry_until=None, is_listed=True, is_sold_out=False,
        time_known=True, country=country, address=None, text_link=None,
    )  # fmt: skip


def _background(common: list[str], places: int = 200) -> list[SimpleNamespace]:
    """The rest of the day: shows at other places, so a word's weight is how rare it is. Each word of ``common``
    is in a tenth of them ("סדנת", "closing reception"), as on a real day."""
    rows = []
    for n in range(places):
        words = [w for i, w in enumerate(common) if (n + i) % 10 == 0]
        where = (31.0 + n / 1000, 35.0)  # far from MOON, a place each
        rows.append(
            _row(f"bg:{n}", f"מופע{n} רקע{n} {' '.join(words)}", where=where, venue=f"place-{n}", city=f"עיר{n}")
        )
    return rows


def _groups(rows: list[SimpleNamespace], posters: dict[str, str] | None = None, **switches: Any) -> dict[str, str]:
    dedup = Deduplicator(Settings(scheduler={"enabled": False}).dedup.model_copy(update=switches))
    _, updates = dedup.group(rows, {}, posters=posters)
    return {u["id"]: u["group_id"] for u in updates}


def test_weighted_titles_join_a_show_named_with_its_hall_only_when_switched_on() -> None:
    """Makore's "אדום - תיאטרון תמונע" and Bonire's "אדום" at 19:30 (5.12.2026): whole-title likeness 0.36, and
    "תמונע" is not filler. The hall's own name weighs little in its titles; "אדום" is rare that day. Another show
    at the hall that evening stays apart."""
    rows = [
        _row("makore:a", "אדום - תיאטרון תמונע", venue="תיאטרון-תמונע", genres=["theatre"]),
        _row("bonire:b", "אדום", where=(32.1004, 34.7746), venue="תיאטרון-תמונע", genres=["theatre"]),
        _row("bonire:c", "Frau Marlene - תיאטרון תמונע", start=NIGHT + timedelta(minutes=10), venue="תיאטרון-תמונע",
             genres=["theatre"]),
        *_background(["תיאטרון"]),
    ]  # fmt: skip
    off = _groups(rows)
    assert off["makore:a"] != off["bonire:b"]
    on = _groups(rows, weighted_titles=True)
    assert on["makore:a"] == on["bonire:b"] != on["bonire:c"]


def test_weighted_titles_join_one_name_spelled_two_ways_at_one_minute_and_hall() -> None:
    rows = [
        _row("ogo:a", "נופר סוויסה במופע סטנד-אפ", venue="בית-ציוני-אמריקה", genres=["stand_up"]),
        _row("cultureuniverse:b", "נופר סויסה במופע סטנד אפ | ערב צחוק", where=(32.1003, 34.7746),
             venue="בית-ציוני-אמריקה", genres=["stand_up"]),
        *_background(["במופע", "ערב"]),
    ]  # fmt: skip
    on = _groups(rows, weighted_titles=True)
    assert on["ogo:a"] == on["cultureuniverse:b"]


@pytest.mark.parametrize(("first", "second", "common"), [
    # One studio's two courses at one hour (Funzing and OGO, 5.12.2026), and its workshops.
    ("קורס רקיחת בשמים למתחילים - בואו ללמוד את אמנות הבישום", "קורס רקיחת בשמים למתקדמים - הסמכת Professional Perfumer",
     ["קורס", "בואו", "ללמוד"]),
    ("סדנת נגרות: סדנה ליצירת מדפי עץ הנתלים על חבל", "סדנת נגרות זוגית: יצירת שולחן קק״ל להורה וילד", ["סדנת", "סדנה", "ליצירת"]),
    ("The Closing Reception of Mini Mosaics", "The Closing Reception of DC Art Now", ["closing", "reception", "of"]),
    ("Beat The Clock Saturdays", "Beat The Clock: Happy Hour Edition", ["happy", "hour"]),
])  # fmt: skip
def test_weighted_titles_keep_one_places_other_events_apart_whatever_the_poster(
    first: str, second: str, common: list[str]
) -> None:
    """A naive "same first words, same minute, same spot" rule merged ~40% of a sample of such pairs (4.12.2026). Two
    sites, so no session rule parts them: only the words do. One studio's stock picture on both proves nothing."""
    rows = [
        _row("funzing:1", first, venue="the-scent-studio", genres=["workshops"]),
        _row("ogo:2", second, venue="the-scent-studio", genres=["workshops"]),
        *_background(common),
    ]
    stock = "c3e6f9f0071b2a4d"
    on = _groups(rows, posters={"funzing:1": stock, "ogo:2": stock}, weighted_titles=True, poster_match=True)
    assert on["funzing:1"] != on["ogo:2"]


def test_weighted_titles_never_join_one_sites_two_pages() -> None:
    """Eventbrite's course modules at one address and minute (6.12.2026): a rare shared name ("techrabota") and
    most of the words, but one site lists each event once, so its two pages are two events. A spot-check of the
    weighted rule on whole days merged them before it was kept to two sites."""
    where = (52.0, 4.3)
    rows = [
        _row("eventbrite:1", "AI Education office Tech+Jobs Module: BI STRATEGY BY TECHRABOTA", where=where,
             venue="1-delflandlaan", city="Amsterdam", genres=["workshops"]),
        _row("eventbrite:2", "AI Education office Tech+Jobs Module: Data Visualization BY TECHRABOTA", where=where,
             venue="1-delflandlaan", city="Amsterdam", genres=["workshops"]),
        *_background(["education", "module"]),
    ]  # fmt: skip
    on = _groups(rows, {"eventbrite:1": "e990126ee47b8967", "eventbrite:2": "e990126ee47b8967"},
                 weighted_titles=True, poster_match=True)  # fmt: skip
    assert on["eventbrite:1"] != on["eventbrite:2"]


def test_the_poster_joins_one_flyer_in_one_city_at_one_hour_whatever_the_pins() -> None:
    """Bonire pinned Tmuna's "אדום" 4.7 km off under another hall name (5.12.2026): no spot rule holds, but the
    flyer, the city, the minute and the name do. A site's one picture on two of its listings under other names
    (a museum's stock photo) proves nothing."""
    flyer, close = "e990126ee47b8967", "e990126ee47b8963"  # two bits apart: one flyer resized by another site
    stock = "aa" * 8
    rows = [
        _row("makore:a", "אדום - תיאטרון תמונע", venue="תיאטרון-תמונע", genres=["theatre"]),
        _row("bonire:b", "אדום", where=(32.0580, 34.7700), venue="שונצינו-8", genres=["theatre"]),
        _row("smarticket:c", "סיור בתערוכה", where=(32.2, 34.9), venue="מוזיאון", city="רעננה", genres=["tours"]),
        _row("smarticket:d", "סיור בתערוכת הקבע", where=(32.2, 34.9), venue="מוזיאון", city="רעננה", genres=["tours"]),
        _row("bonire:e", "סיור בתערוכת הקבע במוזיאון", where=(32.21, 34.9), venue="מוזיאון-העיר", city="רעננה",
             genres=["tours"]),
        *_background(["תיאטרון", "סיור"]),
    ]  # fmt: skip
    posters = {"makore:a": flyer, "bonire:b": close, "smarticket:c": stock, "smarticket:d": stock, "bonire:e": stock}
    weighted = _groups(rows, posters, weighted_titles=True)
    assert weighted["makore:a"] != weighted["bonire:b"]  # the poster rule is off
    on = _groups(rows, posters, weighted_titles=True, poster_match=True)
    assert on["makore:a"] == on["bonire:b"]
    assert on["bonire:e"] != on["smarticket:d"]


def test_labelled_pairs_weighted_titles_add_true_merges_and_no_false_one() -> None:
    """tests/fixtures/dedup_eval: 301 pairs of listings at one spot within 90 minutes, 5-11.12, 18.12.2026 and
    8.1.2027, labelled by hand (docs/dedup.md, "Measuring"), with each day's word weights. Each pair is grouped
    alone: the new rules may only add true merges."""
    days = json.loads((EVAL / "day_words.json").read_text(encoding="utf-8"))
    pairs = [json.loads(line) for line in (EVAL / "pairs.jsonl").read_text(encoding="utf-8").splitlines()]

    def joined(switches: dict[str, Any]) -> set[int]:
        dedup = Deduplicator(Settings(scheduler={"enabled": False}).dedup.model_copy(update=switches))
        out = set()
        for pair in pairs:
            words = days[pair["a"]["local_date"]]
            dedup._day_weights = lambda _listings, w=words: _set_weights(dedup, w)  # type: ignore[method-assign]
            rows = [_fixture_row(pair["a"]), _fixture_row(pair["b"])]
            posters = {x["id"]: x["poster_hash"] for x in (pair["a"], pair["b"]) if x["poster_hash"]}
            _, updates = dedup.group(rows, {}, posters=posters)
            if len({u["group_id"] for u in updates}) == 1:
                out.add(pair["n"])
        return out

    same = {p["n"] for p in pairs if p["same_event"]}
    now, weighted = joined({}), joined({"weighted_titles": True})
    assert weighted >= now and len((weighted - now) & same) >= 30
    assert not (weighted - now) - same  # no false merge added
    both = joined({"weighted_titles": True, "poster_match": True})
    assert both >= weighted and not (both - now) - same
    assert len((joined({"poster_match": True}) - now) & same) >= 5 and not (joined({"poster_match": True}) - now) - same


def _set_weights(dedup: Deduplicator, words: dict[str, Any]) -> None:
    dedup._idf = dict(words["idf"])
    dedup._venue_df = {(venue, w): n for venue, counts in words["venue_hours"].items() for w, n in counts.items()}
    dedup._generic_posters = frozenset()


def _fixture_row(item: dict[str, Any]) -> SimpleNamespace:
    start = datetime.fromisoformat(item["start_at"]) if item["start_at"] else None
    return SimpleNamespace(
        id=item["id"], source=item["source"], title=item["title"], local_date=date.fromisoformat(item["local_date"]),
        start_at=start, latitude=item["latitude"], longitude=item["longitude"], venue_slug=item["venue_slug"],
        city=item["city"], url=item["url"], extra={"purchase_url": item["purchase_url"]} if item["purchase_url"] else {},
        genres=item["genres"], first_seen_at=NIGHT, min_price=None, max_price=None, entry_type="unknown",
        has_free_entry=False, free_entry_until=None, is_listed=True, is_sold_out=False, time_known=item["time_known"],
        country=item["country"], address=None, text_link=None,
    )  # fmt: skip


def test_a_club_nights_doors_and_party_hours_wrong_halls_and_two_scripts_are_one_event() -> None:
    """OMIKI: CROSSOVER at Reading 3 on 28.1.2027 (production, 4.12.2026): 25 listings in 6 groups. Muzi and the
    sites copying it gave the doors (20:30), GO-OUT and most others the party (22:30, some 23:00): 2-2.5 hours, over
    party_max_start_gap_minutes. Zygo put one page at Moonchild under its own shorter name (Hypd and Bonire copied
    it; Bonire's two copies at one minute under two names were "sessions"), one at the city's pin. OGO pinned
    "רדינג3" 2.7 km off; Live Israel and Yotzim wrote the name in Hebrew. Sources, hours, halls and pins as in
    production; titles and genres partly assumed (the sellers' trance, the guides' none). Another party at Reading
    that night, OMIKI in Haifa and a concert's two shows at Reading stay apart."""
    port, ogo_pin, centre = (32.1050861, 34.7790248), (32.105, 34.808), (32.0853, 34.7818)
    party, late, doors = (NIGHT.replace(hour=h, minute=m) for h, m in ((20, 30), (21, 0), (18, 30)))
    title, zygos, trance = "OMIKI: CROSSOVER • READING 3 TLV // 28.1", "OMIKI • CROSSOVER", ["trance"]
    reading, moon = {"where": port, "venue": "רידינג-3"}, {"where": MOON, "venue": "moonchild-מון-צ-ילד"}
    rows = [
        # GO-OUT's group: the party hour.
        _row("goout:6b075ff89d68cc30f2c768d3", title, party, genres=trance, **reading),
        _row("eventer:omiki", title, party, genres=trance, **reading),
        _row("popit:omiki", title, late, genres=trance, **reading),
        _row("ogo:party", title, party, **reading),
        _row("bonire:party", title, party, **reading),
        _row("zygo:late", title, late, genres=trance, **reading),
        _row("airdrop:omiki", title, party, **reading),
        _row("happytlv:omiki", title, party, **reading),
        # Muzi's group: the doors.
        _row("muzi:116081", "OMIKI - CROSSOVER | READING 3", doors, where=port, venue="רידינג"),
        _row("zygo:6b08919852ea2bfcb4b641b2", title, doors, where=port, venue="רידינג", genres=trance),
        _row("bonire:e43cccaa", title, doors, where=port, venue="רידינג"),
        # Zygo's page at Moonchild and its copies; its page at the city's pin.
        _row("zygo:6b0775b674ec67c7928612f7", zygos, party, genres=trance, **moon),
        _row("hypd:413880", zygos, party, **moon),
        _row("bonire:5342ab99", zygos, party, purchase_url="https://zygo.example/zygo:6b0c79ab", **moon),
        _row("zygo:6b0c79ab", zygos, party, where=centre, genres=trance),
        # Alone: Hebrew names, OGO's misspelt hall 2.7 km off.
        _row("liveisrael:4538", "קרוסאובר | CROSSOVER - אומיקי ברידינג 3 תל אביב", doors, where=None, venue="רידינג"),
        _row("ogo:8rAu3ApqUVaHvBzvV4bJaH", title, doors, where=ogo_pin, venue="רדינג3"),
        _row("yotzim:omiki-crossover-reading-3-tlv-28-1", "אומיקי ברידינג 3 · CROSSOVER", party, where=None,
             venue="רידינג"),
        # Not OMIKI at Reading: another party there that night, OMIKI in Haifa, a concert's two shows at Reading.
        _row("eventer:other", "SOLSTICE • READING 3 TLV // 28.1", party, genres=trance, **reading),
        _row("eventer:haifa", "OMIKI • CROSSOVER • HAIFA", party, where=(32.8, 34.99), city="חיפה", genres=trance),
        _row("barby:early", "שלמה ארצי", doors, genres=["rock_indie"], **reading),
        _row("ogo:early", "שלמה ארצי", doors, **reading),
        _row("barby:late", "שלמה ארצי", party, genres=["rock_indie"], **reading),
        _row("ogo:late", "שלמה ארצי", party, **reading),
    ]  # fmt: skip
    omiki = [r.id for r in rows[:18]]
    before = _groups(rows, party_doors_max_start_gap_minutes=0, dance_genres=[])
    split: dict[str, list[str]] = {}
    for rid in omiki:
        split.setdefault(before[rid], []).append(rid.split(":")[0])
    assert sorted(split.values()) == sorted([  # production's six groups
        ["goout", "eventer", "popit", "ogo", "bonire", "zygo", "airdrop", "happytlv"], ["muzi", "zygo", "bonire"],
        ["zygo", "hypd", "bonire", "zygo"], ["liveisrael"], ["ogo"], ["yotzim"],
    ])  # fmt: skip
    groups = _groups(rows)
    assert {groups[i] for i in omiki} == {"goout:6b075ff89d68cc30f2c768d3"}  # GO-OUT at the hour most sites give
    assert len({groups[i] for i in ("eventer:other", "eventer:haifa", "barby:early", omiki[0])}) == 4
    assert groups["barby:early"] == groups["ogo:early"] != groups["barby:late"] == groups["ogo:late"]
    assert groups["barby:late"] != groups[omiki[0]]


def test_a_club_nights_name_off_by_a_letter_beside_an_exact_long_word_is_one_night() -> None:
    """Production's whole day (4.12.2026): after 6465cf79, OMIKI at Reading 3 stayed two groups. Zygo and the sites
    copying it (OGO, Popit, Bonire) wrote "MIKI: CROSSOVER" at the party hour, and "miki" (4 letters) was not
    "omiki" beside Muzi's doors-hour "OMIKI: CROSSOVER". One letter in a 4+ letter name is forgiven beside an
    exact 5+ letter word; a short name alone off by a letter ("OMIKI LIVE" / "MIKI LIVE") is another night."""
    party, doors = NIGHT.replace(hour=20, minute=30), NIGHT.replace(hour=18, minute=30)
    hall = {"where": (32.1036, 34.7943), "venue": "רידינג", "genres": ["trance"]}
    rows = [
        _row("goout:party", "OMIKI: CROSSOVER • READING 3 TLV // 28.1", party, **hall),
        _row("zygo:miki", "MIKI: CROSSOVER • READING 3 TLV // 28.1", party, **hall),
        _row("popit:miki", "MIKI: CROSSOVER • READING 3 TLV // 28.1", party, **hall),
        _row("muzi:doors", "OMIKI: CROSSOVER", doors, **hall),
        # Another hall: a short name alone off by a letter.
        _row("eventer:live", "OMIKI LIVE", party, where=MOON, venue="moonchild", genres=["trance"]),
        _row("muzi:live", "MIKI LIVE", doors, where=MOON, venue="moonchild", genres=["trance"]),
    ]
    groups = _groups(rows)
    assert len({groups[i] for i in ("goout:party", "zygo:miki", "popit:miki", "muzi:doors")}) == 1
    assert groups["eventer:live"] != groups["muzi:live"]


def test_a_hebrew_title_keeping_its_english_one_joins_the_english_listing() -> None:
    """Secret Tel Aviv's app "מצעד הגאווה בתל אביב 2027" (extra.title_en "Tel Aviv Pride 2027") and secrettelaviv.com's
    "Tel Aviv Pride 2027", one promenade, one minute (production, 5.12.2026: two cards). Another English show there at
    that minute stays apart, and so does the Hebrew listing without its English title."""
    promenade = {"where": (32.0809, 34.7678), "venue": "tel-aviv-promenade"}
    app = _row("secrettelavivapp:6b10", "מצעד הגאווה בתל אביב 2027", **promenade)
    app.extra = {"title_en": "Tel Aviv Pride 2027"}
    bare = _row("other:6b10", "מצעד הגאווה בתל אביב 2027", **promenade)
    rows = [
        app,
        _row("secrettelaviv:tel-aviv-pride-2027", "Tel Aviv Pride 2027", **promenade),
        _row("thirdsite:beach", "Sunset Beach Yoga", **promenade),
    ]
    groups = _groups(rows)
    assert groups["secrettelavivapp:6b10"] == groups["secrettelaviv:tel-aviv-pride-2027"] != groups["thirdsite:beach"]
    alone = _groups([bare, rows[1]])
    assert alone["other:6b10"] != alone["secrettelaviv:tel-aviv-pride-2027"]


def test_listings_joined_by_hand_are_one_event_whatever_their_titles_and_kinds() -> None:
    """The City Museum's "איך טעים" (17.12.2026): three cards, each site translating the name its own way."""
    from partylinks.config import get_settings

    settings = get_settings().dedup.model_copy(update={"joined": [["smarticket:m:1", "ogo:a", "secrettelaviv:b", "gone:x"]]})

    def row(id_: str, title: str, start: datetime, genres: list[str]) -> SimpleNamespace:
        return SimpleNamespace(
            id=id_, source=id_.split(":")[0], title=title, start_at=start, local_date=start.date(), latitude=32.0734915,
            longitude=34.7710702, venue_slug="museum", city="תל אביב", url=f"https://{id_}.example/", genres=genres, extra={},
            first_seen_at=START, min_price=None, max_price=None, entry_type="unknown", has_free_entry=False,
            free_entry_until=None, is_sold_out=False, time_known=True, country=None, address=None, text_link=None,
            is_listed=True,
        )  # fmt: skip

    at = datetime(2026, 12, 17, 18, 0, tzinfo=UTC)
    _, rows = Deduplicator(settings).group([
        row("smarticket:m:1", "איך טעים - מה עובר על סצנת הקולינריה בעיר?", at, ["culture"]),
        row("ogo:a", "כל כך טעים", at, ["tours"]),
        row("secrettelaviv:b", "How delicious?", at - timedelta(hours=1), ["meetups"]),
        row("telaviv:c", "סיור קלאסי", at, ["tours"]),
    ], {})  # fmt: skip
    groups = {r["id"]: r["group_id"] for r in rows}
    assert groups["smarticket:m:1"] == groups["ogo:a"] == groups["secrettelaviv:b"] != groups["telaviv:c"]
    assert groups["secrettelaviv:b"] != "secrettelaviv:b"  # the hour most sites give fronts the card
