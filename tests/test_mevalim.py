"""Mevalim: the site's search index (20.12.2026 theme), and box office pages read for their event id."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from partylinks.parsing import ParseError
from partylinks.scrapers import mevalim

TZ = "Asia/Jerusalem"
INDEX = json.loads((Path(__file__).parent / "fixtures" / "mevalim_index.json").read_text(encoding="utf-8"))
LABELS = {"theater": "תיאטרון", "kids-shows": "הצגות ילדים", "lectures": "הרצאות", "movies": "סרטים"}


def _row(url_end: str) -> dict:
    return next(r for r in INDEX["events"] if str(r.get("l", "")).endswith(url_end))


def test_an_index_row_is_the_stored_event_with_the_index_data() -> None:
    row = _row("po_booi5Wv72uO7")
    e = mevalim.parse_index_event(row, "134001", LABELS, TZ)
    assert e.source_event_id == "134001" and str(e.url) == "https://tickets.mevalim.co.il/event/po_booi5Wv72uO7"
    assert e.title == "משחקים בחצר האחורית - תיאטרון בית ליסין"
    assert e.start_at is not None and e.start_at.isoformat() == "2026-12-20T20:00:00+02:00"  # Israel's wall clock
    assert (e.venue_name, e.city, e.event_types) == ("תיאטרון בית ליסין", "תל אביב", ["תיאטרון"])
    assert e.min_price == Decimal(75) and len(e.tickets) == 1 and not e.tickets[0].is_free


def test_index_categories_take_the_old_labels_then_the_index_names() -> None:
    names = {c["s"]: c["t"] for c in INDEX["cats"]}
    e = mevalim.parse_index_event(_row("DXJvEMumEyZjFTg"), "1", names | LABELS, TZ)
    assert e.event_types == ["הרצאות", "סרטים"]
    e = mevalim.parse_index_event(_row("Uq_HWvWuAtSH66_"), "2", names | LABELS, TZ)
    assert e.event_types == []  # an uncategorised pub show
    assert names["concerts"] == "קונצרטים"  # a slug with no old label takes the index's name


def test_a_zero_price_is_no_price_never_free() -> None:
    row = dict(_row("po_booi5Wv72uO7"), p=0)
    e = mevalim.parse_index_event(row, "3", LABELS, TZ)
    assert e.min_price is None and e.tickets == []


def test_only_shows_on_mevalims_box_office_have_a_page() -> None:
    linked = [mevalim.box_office_url(r) for r in INDEX["events"]]
    assert linked[0] == "https://tickets.mevalim.co.il/event/1O6trTaACxi1Pni"  # tracking query dropped
    assert linked[-2:] == [None, None]  # sold elsewhere (Habima, Eynan Azrieli)


def test_past_rows_are_dropped() -> None:
    e = mevalim.parse_index_event(_row("po_booi5Wv72uO7"), "4", LABELS, TZ)
    assert mevalim.is_past(e.model_copy(update={"start_at": datetime.now(UTC) - timedelta(days=2)}))
    assert not mevalim.is_past(e.model_copy(update={"start_at": datetime.now(UTC) + timedelta(days=2)}))


def _box_office_page(status: str, public: bool) -> str:
    """A tickets.mevalim.co.il page: its RSC rows, as the page pushes them (13.12.2026)."""
    event = (
        '{"id":134579,"uuid":"KshMSisVTV-58vC","title":"חופשה + הופעה - גליקריה","status":"' + status + '",'
        '"startTime":1797456600,"mainImage":"https://tickets-api.mevalim.co.il/wp-content/uploads/2026/12/a.jpeg",'
        '"location":"$23","category":"$24","tickets":"$27","canCheckout":"$41"}'
    )
    rows = "\n".join([
        '23:{"id":14808,"name":"UpTown Music Club, תל אביב","address":"קרית עתידים, תל אביב-יפו, ישראל"}',
        '25:{"id":3,"name":"הופעות"}',
        '24:["$25"]',
        '28:{"title":"מחיר לזוג (חדר זוגי)","price":990,"salePrice":null,"isFree":false,"forPrivateAreaOnly":false}',
        '29:{"title":"מבלים קלאב","price":990,"salePrice":800,"isFree":false,"forPrivateAreaOnly":true}',
        '27:["$28","$29"]',
        '41:{"public":' + ("true" if public else "false") + ',"b2b":true}',
        "22:" + event,
    ])  # fmt: skip
    return f"<script>self.__next_f.push([1,{json.dumps(rows + chr(10))}])</script>"


def test_a_linked_box_office_page_on_sale_is_an_event() -> None:
    """Pages other sources link to that no table lists: the page's state, Israel's wall clock written as UTC."""
    url = "https://tickets.mevalim.co.il/event/KshMSisVTV-58vC"
    e = mevalim.parse_box_office_page(_box_office_page("active", True), url, "Asia/Jerusalem")
    assert e is not None and e.source_event_id == "134579" and str(e.url) == url
    assert e.start_at is not None and e.start_at.isoformat() == "2026-12-16T21:30:00+02:00"
    assert (e.venue_name, e.city, e.event_types) == ("UpTown Music Club", "תל אביב", ["הופעות"])
    assert e.min_price == Decimal(990) and len(e.tickets) == 1  # the members-only price is not the public's
    assert e.images == ["https://tickets-api.mevalim.co.il/wp-content/uploads/2026/12/a.jpeg"]
    # On hold (55 of 89 linked pages, 13.12.2026), cancelled or not sold to the public: no event.
    assert mevalim.parse_box_office_page(_box_office_page("hold", False), url, "Asia/Jerusalem") is None
    assert mevalim.parse_box_office_page(_box_office_page("cancelled", False), url, "Asia/Jerusalem") is None
    assert mevalim.parse_box_office_page(_box_office_page("active", False), url, "Asia/Jerusalem") is None


def test_a_show_taken_off_the_box_office_is_skipped_but_a_bot_check_is_a_failure() -> None:
    url = "https://tickets.mevalim.co.il/event/1F3-_yEaJhVFPQn"
    gone = "<html><head><title>No data found - מבלים כרטיסים</title></head><body></body></html>"
    assert mevalim.parse_box_office_page(gone, url, "Asia/Jerusalem") is None
    bot_check = "<html><head><title>רק רגע, בבקשה…</title></head><body></body></html>"
    with pytest.raises(ParseError):
        mevalim.parse_box_office_page(bot_check, url, "Asia/Jerusalem")
