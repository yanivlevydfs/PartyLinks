"""Home rows only we can make (partylinks.smartrails): free if you go now, price dropped, revealed today,
last tickets, open now and tonight's weather; and a card's price before a drop."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from partylinks.accounts.models import UserRow
from partylinks.api import create_app
from partylinks.config import Settings
from partylinks.db import DealChangeRow
from partylinks.models import TicketTier
from partylinks.popularity.models import EventViewRow
from partylinks.saved.models import SavedEventRow
from partylinks.smartrails.rails import rail_filters
from tests.test_storage_api import event, seed, settings_for


def _free_until(until: datetime) -> list[TicketTier]:
    return [TicketTier(name="Free", price=Decimal(0), sale_end=until), TicketTier(name="Entry", price=Decimal(80))]


def test_rows_and_the_price_before_a_drop(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    now = datetime.now(UTC).replace(microsecond=0)
    soon = now + timedelta(hours=2)
    db = seed(settings, [
        event("free", now + timedelta(hours=1), title="Free before midnight", tickets=_free_until(soon)),
        event("cheaper", now + timedelta(days=3), title="Cheaper now"),
        event("going", now - timedelta(hours=1), title="On right now", end_at=now + timedelta(hours=3)),
        event("later", now + timedelta(days=5), title="Free entry later", tickets=_free_until(now + timedelta(days=5, hours=1))),
    ])  # fmt: skip
    with db.session() as session:  # the scan saw "Cheaper now" drop from 120 to its 80
        session.add(DealChangeRow(event_id="test:cheaper", source="test", kind="price_down", old="120", new="80", at=now))
        # "Later" opened by five visitors this week; saved by two people.
        session.add_all(EventViewRow(event_id="test:later", day=now.date(), visitor=f"v{i}", last_at=now) for i in range(5))
        session.add_all(UserRow(id=f"u{i}", email=f"u{i}@x.test", name="U") for i in range(2))
        session.flush()
        session.add_all(SavedEventRow(user_id=f"u{i}", event_id="test:later") for i in range(2))
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        answer = client.get("/events/rails").json()
        rails = {k: {e["title"] for e in v} for k, v in answer["rails"].items()}
        keys = list(rails)
        # Right after the `after` row; a coming holiday's own row leads the smart rows (api.py, Hanukkah in December).
        lead = keys.index("tonight") + 1 + (keys[keys.index("tonight") + 1] == "holiday")
        assert keys.index("now") == lead
        # Only "trending" keeps its place (home_rails.fixed); the web shuffles every other row on each visit.
        assert keys[0] == "trending" and answer["fixed"] == ["trending"] and answer["lead"] == 1
        compact = client.get("/events/rails?compact=true").json()
        assert (compact["fixed"], compact["lead"]) == (["trending"], 1)
        assert rails["free_now"] == {"Free before midnight"}  # not one whose free entry ends in five days
        assert rails["price_down"] == {"Cheaper now"}
        assert rails["now"] == {"On right now"}
        assert rails["popular"] == rails["most_saved"] == {"Free entry later"}
        assert rails["starting_soon"] == {"Free before midnight"}  # within soon_hours, not one already on
        assert {"Free before midnight", "Cheaper now", "On right now"} <= rails["new_today"]
        items = {e["title"]: e for e in client.get("/events").json()["items"]}
        assert items["Cheaper now"]["was_price"] == 120 and items["On right now"]["was_price"] is None


def test_weather_row_follows_tonights_forecast() -> None:
    cfg = Settings()
    tz = ZoneInfo(cfg.timezone)
    now = datetime(2026, 11, 6, 15, 0, tzinfo=tz)
    slot = now.replace(hour=cfg.smart_rails.weather_hour).astimezone(UTC).isoformat()

    def rows(temp: float, rain: float) -> set[str]:
        return set(rail_filters(cfg, now, lambda **kw: [], [[slot, "x", temp, rain, 1]]))

    assert "rainy" in rows(15, 3.0) and "outside" not in rows(15, 3.0)
    assert "outside" in rows(24, 0.0)
    assert not {"rainy", "outside"} & rows(10, 0.0)  # dry but cold: neither
    assert not {"rainy", "outside"} & set(rail_filters(cfg, now, lambda **kw: [], []))  # no forecast cached


def test_places_stay_out_of_the_rows_about_events(tmp_path: Path) -> None:
    """At 02:30 "starting soon" held coffee carts opening at 05:30 (29.11.2026): a place does not start."""
    settings = settings_for(tmp_path)
    now = datetime.now(UTC).replace(microsecond=0)
    cart = {"extra": {"happy_hour": True}, "source_genres": ["coffee carts"], "tickets": []}
    seed(settings, [
        event("party", now + timedelta(hours=1), title="Party soon"),
        event("cart", now + timedelta(hours=1), title="Coffee cart", end_at=now + timedelta(hours=10), **cart),
    ])  # fmt: skip
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        rails = {k: {e["title"] for e in v} for k, v in client.get("/events/rails").json()["rails"].items()}
    assert rails["starting_soon"] == {"Party soon"}
    assert "Coffee cart" not in rails.get("new_today", set())
