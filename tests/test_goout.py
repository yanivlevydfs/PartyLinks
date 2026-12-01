"""GO-OUT: a removed event's page is gone, not a parse failure; every row type of the feeds is read."""

from __future__ import annotations

import json
from pathlib import Path

from partylinks.config import get_settings
from partylinks.scrapers.goout import is_removed, listed_type


def _page(props: dict[str, object]) -> dict[str, object]:
    return {"props": {"pageProps": props}}


def test_a_removed_event_page_is_gone() -> None:
    # The page of 1793615364112 (Nov 2026): 200, notFound, an event holding only an empty ticket.
    removed = _page({"event": {"Tickets": [{}]}, "code": 0, "notFound": True, "originalUrl": "1793615364112"})
    assert is_removed(removed)


def test_a_live_event_page_is_not_gone() -> None:
    assert not is_removed(_page({"event": {"_id": "abc", "Title": "x"}, "notFound": False}))
    assert not is_removed(_page({"event": {"_id": "abc"}, "notFound": True}))  # it has an event after all


def test_every_row_type_of_the_weekend_feed_is_read() -> None:
    # /endOne/getWeekendEvents, one row per type (2.12.2026): sport, "other" (a cocktail workshop) and an
    # untyped row (a theatre night in Athens) were dropped while only nightlife types were read.
    rows = json.loads((Path(__file__).parent / "fixtures" / "goout_weekend.json").read_text(encoding="utf-8"))["events"]
    types = (get_settings().sources["goout"] or {})["event_types"]
    assert all(listed_type(row, types) for row in rows)
    assert not listed_type({"EventType": "סוג שלא קיים"}, types)
