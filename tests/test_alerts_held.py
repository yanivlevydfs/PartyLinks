"""Matches over a user's daily cap wait for room instead of being dropped (partylinks.alerts.held), and the bell
says how many wait. A user at the cap on 1.12.2026 never heard of 5 matching events."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text, update

from partylinks.alerts import matcher
from partylinks.alerts.models import AlertHeldRow
from partylinks.api import create_app
from partylinks.db import EventRow
from tests.test_accounts import OURS, FakeGoogle, _settings, sign_in
from tests.test_storage_api import event, seed

SOON = datetime.now(UTC) + timedelta(days=2)


@pytest.fixture(autouse=True)
def _no_settle(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(matcher, "SETTLE", timedelta(0))


def _held(db) -> int:
    with db.session() as s:
        return s.scalar(select(func.count(AlertHeldRow.event_id.distinct()))) or 0


def _age_hits(db, by: timedelta) -> None:
    """The day passes: the bell's matches are older, so the 24-hour cap has room again."""
    with db.session() as s:  # plain SQL: the UTCDateTime type binds datetimes, not an interval expression
        s.execute(
            text("UPDATE alert_hits SET matched_at = matched_at - make_interval(secs => :s)"), {"s": by.total_seconds()}
        )


def test_matches_over_the_daily_cap_wait_and_come_soonest_first_when_room_opens(
    tmp_path: Path, fake: FakeGoogle
) -> None:
    settings = _settings(tmp_path, max_hits_per_pass=10, max_hits_per_day=2)
    db = seed(settings, [])
    app = create_app(settings, start_scheduler=False)
    matcher.run(settings, db)  # the cursor
    with TestClient(app) as c:
        sign_in(c, fake)
        c.post("/api/me/alerts", json={"criteria": {"q": "techno"}}, headers=OURS)
        seed(settings, [event(k, SOON + timedelta(hours=i), title=f"Techno night {k}") for i, k in enumerate("abcde")])
        assert matcher.run(settings, db) == 2  # a, b: the day's cap
        assert _held(db) == 3  # c, d, e wait (dropped before)
        bell = c.get("/api/me/bell").json()
        assert {i["event"]["id"] for i in bell["items"]} == {"test:a", "test:b"}
        assert bell["held"]["count"] == 3 and bell["held"]["per_day"] == 2
        assert bell["held"]["until"] is not None  # the day is full: room opens when the first match is 24 h old

        assert matcher.run(settings, db) == 0  # no room yet: they keep waiting, nothing lost
        assert _held(db) == 3

        _age_hits(db, timedelta(days=1, minutes=1))
        assert matcher.run(settings, db) == 2  # c, d: the soonest of the waiting
        bell = c.get("/api/me/bell").json()
        assert {"test:c", "test:d"} <= {i["event"]["id"] for i in bell["items"]}
        assert bell["held"]["count"] == 1

        _age_hits(db, timedelta(days=1, minutes=1))
        assert matcher.run(settings, db) == 1  # e
        assert _held(db) == 0
        assert "held" not in c.get("/api/me/bell").json()  # nothing waits: no note


def test_a_waiting_match_competes_with_new_ones_by_date(tmp_path: Path, fake: FakeGoogle) -> None:
    settings = _settings(tmp_path, max_hits_per_pass=10, max_hits_per_day=1)
    db = seed(settings, [])
    app = create_app(settings, start_scheduler=False)
    matcher.run(settings, db)
    with TestClient(app) as c:
        sign_in(c, fake)
        c.post("/api/me/alerts", json={"criteria": {"q": "techno"}}, headers=OURS)
        seed(
            settings,
            [event(k, SOON + timedelta(days=d), title=f"Techno night {k}") for k, d in (("a", 0), ("late", 5))],
        )
        assert matcher.run(settings, db) == 1  # a; "late" waits
        _age_hits(db, timedelta(days=1, minutes=1))
        seed(settings, [event("early", SOON + timedelta(days=1), title="Techno night early")])
        assert matcher.run(settings, db) == 1
        ids = {i["event"]["id"] for i in c.get("/api/me/bell").json()["items"]}
        assert "test:early" in ids and "test:late" not in ids  # the sooner event first, the later one still waits
        assert _held(db) == 1


def test_a_waiting_match_of_an_event_that_ended_is_dropped(tmp_path: Path, fake: FakeGoogle) -> None:
    settings = _settings(tmp_path, max_hits_per_pass=10, max_hits_per_day=1)
    db = seed(settings, [])
    app = create_app(settings, start_scheduler=False)
    matcher.run(settings, db)
    with TestClient(app) as c:
        sign_in(c, fake)
        c.post("/api/me/alerts", json={"criteria": {"q": "techno"}}, headers=OURS)
        seed(settings, [event(k, SOON + timedelta(hours=i), title=f"Techno night {k}") for i, k in enumerate("ab")])
        assert matcher.run(settings, db) == 1
        assert _held(db) == 1
        with db.session() as s:  # b is unlisted (cancelled) before room opens
            s.execute(update(EventRow).where(EventRow.id == "test:b").values(is_listed=False))
        _age_hits(db, timedelta(days=1, minutes=1))
        assert matcher.run(settings, db) == 0
        assert _held(db) == 0


def test_switched_off_holding_drops_as_before_and_the_bell_says_nothing(tmp_path: Path, fake: FakeGoogle) -> None:
    settings = _settings(tmp_path, max_hits_per_pass=10, max_hits_per_day=1, hold_over_cap=False)
    db = seed(settings, [])
    app = create_app(settings, start_scheduler=False)
    matcher.run(settings, db)
    with TestClient(app) as c:
        sign_in(c, fake)
        c.post("/api/me/alerts", json={"criteria": {"q": "techno"}}, headers=OURS)
        seed(settings, [event(k, SOON + timedelta(hours=i), title=f"Techno night {k}") for i, k in enumerate("abc")])
        assert matcher.run(settings, db) == 1
        assert _held(db) == 0
        assert "held" not in c.get("/api/me/bell").json()


def test_waiting_matches_per_user_are_capped_soonest_kept(tmp_path: Path, fake: FakeGoogle) -> None:
    settings = _settings(tmp_path, max_hits_per_pass=10, max_hits_per_day=1, max_held_per_user=2)
    db = seed(settings, [])
    app = create_app(settings, start_scheduler=False)
    matcher.run(settings, db)
    with TestClient(app) as c:
        sign_in(c, fake)
        c.post("/api/me/alerts", json={"criteria": {"q": "techno"}}, headers=OURS)
        seed(settings, [event(k, SOON + timedelta(hours=i), title=f"Techno night {k}") for i, k in enumerate("abcde")])
        assert matcher.run(settings, db) == 1  # a
        with db.session() as s:
            waiting = set(s.scalars(select(AlertHeldRow.event_id)))
        assert waiting == {"test:b", "test:c"}  # the 2 soonest of b..e
