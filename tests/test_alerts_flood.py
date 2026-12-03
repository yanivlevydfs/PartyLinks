"""The bell never floods: re-listed shows aren't news again, and one pass gives a user a bounded number."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from partylinks.alerts import matcher
from partylinks.alerts.models import AlertRow
from partylinks.api import create_app
from partylinks.db import EventRow
from tests.test_accounts import OURS, FakeGoogle, _settings, sign_in
from tests.test_storage_api import event, seed

SOON = datetime.now(UTC) + timedelta(days=2)


@pytest.fixture(autouse=True)
def _no_settle(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(matcher, "SETTLE", timedelta(0))


def test_a_show_relisted_under_a_new_id_is_not_news_again(tmp_path: Path, fake: FakeGoogle) -> None:
    settings = _settings(tmp_path)
    db = seed(settings, [])
    app = create_app(settings, start_scheduler=False)
    matcher.run(settings, db)  # the cursor
    with TestClient(app) as c:
        sign_in(c, fake)
        c.post("/api/me/alerts", json={"criteria": {"q": "techno"}}, headers=OURS)
        seed(settings, [event("x", SOON, title="Techno night x")])
        assert matcher.run(settings, db) == 1
        assert c.delete("/api/me/bell", headers=OURS).status_code == 204  # the user clears it
        # The source now lists the same show under a new id; the old row goes unlisted.
        with db.session() as s:
            s.execute(update(EventRow).where(EventRow.id == "test:x").values(is_listed=False))
        seed(settings, [event("x2", SOON, title="Techno night x")])
        assert matcher.run(settings, db) == 0
        assert c.get("/api/me/bell").json()["unseen"] == 0
        # A really new show still comes.
        seed(settings, [event("z", SOON + timedelta(hours=3), title="Techno night z")])
        assert matcher.run(settings, db) == 1


def test_more_dates_of_a_known_show_are_not_news_and_a_new_show_is_one_hit(tmp_path: Path, fake: FakeGoogle) -> None:
    settings = _settings(tmp_path)
    db = seed(settings, [])
    app = create_app(settings, start_scheduler=False)
    matcher.run(settings, db)
    with TestClient(app) as c:
        sign_in(c, fake)
        c.post("/api/me/alerts", json={"criteria": {"q": "techno"}}, headers=OURS)
        # A new show at three dates: one notification, the soonest date.
        seed(settings, [event(f"t{d}", SOON + timedelta(days=d), title="Techno tour") for d in (2, 0, 1)])
        assert matcher.run(settings, db) == 1
        assert [i["event"]["id"] for i in c.get("/api/me/bell").json()["items"]] == ["test:t0"]
        # The next day the source adds one more date of it: not news.
        seed(settings, [event("t9", SOON + timedelta(days=9), title="Techno tour")])
        assert matcher.run(settings, db) == 0


def test_one_pass_gives_a_user_at_most_the_cap_soonest_first(tmp_path: Path, fake: FakeGoogle) -> None:
    settings = _settings(tmp_path, max_hits_per_pass=2)
    db = seed(settings, [])
    app = create_app(settings, start_scheduler=False)
    matcher.run(settings, db)
    with TestClient(app) as c:
        sign_in(c, fake)
        c.post("/api/me/alerts", json={"criteria": {"q": "techno"}}, headers=OURS)
        seed(
            settings,
            [event(k, SOON + timedelta(hours=5 - i), title=f"Techno night {k}") for i, k in enumerate("abcde")],
        )
        assert matcher.run(settings, db) == 2
        bell = c.get("/api/me/bell").json()
        assert bell["unseen"] == 2 and {i["event"]["id"] for i in bell["items"]} == {"test:e", "test:d"}  # the soonest


def test_a_day_gives_a_user_at_most_the_daily_cap(tmp_path: Path, fake: FakeGoogle) -> None:
    """A source back after days of failures lists its backlog at once: the bell still grows by a few a day."""
    settings = _settings(tmp_path, max_hits_per_pass=3, max_hits_per_day=4)
    db = seed(settings, [])
    app = create_app(settings, start_scheduler=False)
    matcher.run(settings, db)
    with TestClient(app) as c:
        sign_in(c, fake)
        c.post("/api/me/alerts", json={"criteria": {"q": "techno"}}, headers=OURS)
        seed(settings, [event(k, SOON, title=f"Techno night {k}") for k in "abc"])
        assert matcher.run(settings, db) == 3
        seed(settings, [event(k, SOON, title=f"Techno night {k}") for k in "defg"])
        assert matcher.run(settings, db) == 1  # 3 + 1 = the day's 4
        seed(settings, [event("h", SOON, title="Techno night h")])
        assert matcher.run(settings, db) == 0
        assert c.get("/api/me/bell").json()["unseen"] == 4


def test_alerts_saved_by_the_old_one_click_button_are_switched_off_once(tmp_path: Path, fake: FakeGoogle) -> None:
    settings = _settings(tmp_path)
    db = seed(settings, [])
    app = create_app(settings, start_scheduler=False)
    matcher.run(settings, db)
    with TestClient(app) as c:
        sign_in(c, fake)
        old = c.post("/api/me/alerts", json={"criteria": {"q": "techno"}}, headers=OURS).json()["id"]
        kept = c.post("/api/me/alerts", json={"criteria": {"q": "house"}}, headers=OURS).json()["id"]
        seed(settings, [event("x", SOON, title="Techno night x")])
        assert matcher.run(settings, db) == 1
        then = matcher.UNASKED_BEFORE - timedelta(days=1)
        with db.session() as s:
            s.execute(update(AlertRow).values(created_at=then, updated_at=then))
            s.execute(update(AlertRow).where(AlertRow.id == kept).values(updated_at=matcher.RETIRED_AT))  # edited since
        assert matcher.retire_unasked(db) == 1
        assert c.get("/api/me/bell").json()["unseen"] == 0
        active = {a["id"]: a["active"] for a in c.get("/api/me/alerts").json()["items"]}
        assert active == {old: False, kept: True}
        assert c.patch(f"/api/me/alerts/{old}", json={"active": True}, headers=OURS).status_code == 200
        with db.session() as s:  # ...after the retirement
            s.execute(
                update(AlertRow).where(AlertRow.id == old).values(updated_at=matcher.RETIRED_AT + timedelta(minutes=1))
            )
        assert matcher.retire_unasked(db) == 0  # switched back on by the user: stays on


def test_the_retirement_cutoff_is_utc_whatever_the_server_zone(tmp_path: Path, fake: FakeGoogle) -> None:
    """Made 2 hours before the cutoff (UTC) and toggled before the retirement: switched off. The naive cutoff
    was read as Israel time and missed an alert made at 07:48 UTC."""
    settings = _settings(tmp_path)
    db = seed(settings, [])
    app = create_app(settings, start_scheduler=False)
    with TestClient(app) as c:
        sign_in(c, fake)
        made = c.post("/api/me/alerts", json={"criteria": {"q": "salsa"}}, headers=OURS).json()["id"]
        with db.session() as s:
            s.execute(update(AlertRow).values(
                created_at=matcher.UNASKED_BEFORE - timedelta(hours=2), updated_at=matcher.RETIRED_AT - timedelta(hours=14)
            ))  # fmt: skip
        assert matcher.retire_unasked(db) == 1
        assert [a["active"] for a in c.get("/api/me/alerts").json()["items"]] == [False]
        assert made


def test_ended_matches_still_count_toward_the_days_cap(tmp_path: Path, fake: FakeGoogle) -> None:
    """The matcher deleted the matches of ended events before counting the last 24 hours, so a party matched at 20:00
    and over at 03:00 freed its slot: a user got more than max_hits_per_day (1.12.2026)."""
    settings = _settings(tmp_path)
    settings.accounts.max_hits_per_day = 2
    db = seed(settings, [])
    app = create_app(settings, start_scheduler=False)
    matcher.run(settings, db)
    with TestClient(app) as c:
        sign_in(c, fake)
        c.post("/api/me/alerts", json={"criteria": {"q": "techno"}}, headers=OURS)
        seed(settings, [event(f"a{i}", SOON + timedelta(hours=i), title=f"Techno night a{i}") for i in range(2)])
        assert matcher.run(settings, db) == 2  # the day's 2
        with db.session() as s:  # both parties are over now
            s.execute(update(EventRow).where(EventRow.id.in_(["test:a0", "test:a1"])).values(
                start_at=datetime.now(UTC) - timedelta(hours=9), end_at=datetime.now(UTC) - timedelta(hours=3)))  # fmt: skip
        seed(settings, [event("b", SOON + timedelta(hours=5), title="Techno night b")])
        assert matcher.run(settings, db) == 0  # still the same 24 hours: it waits (held), not a third today


def test_no_cap_by_default_every_match_comes_and_waiting_ones_are_released(tmp_path: Path, fake: FakeGoogle) -> None:
    """3.12.2026, the owner: no cap on the bell (users turn an alert or push off themselves). 40 new matches in one
    pass all come; matches held under an earlier cap come at the next pass once the cap is gone."""
    settings = _settings(tmp_path)
    assert (settings.accounts.max_hits_per_pass, settings.accounts.max_hits_per_day) == (0, 0)
    db = seed(settings, [])
    app = create_app(settings, start_scheduler=False)
    matcher.run(settings, db)
    with TestClient(app) as c:
        sign_in(c, fake)
        c.post("/api/me/alerts", json={"criteria": {"q": "techno"}}, headers=OURS)
        seed(settings, [event(f"n{i}", SOON + timedelta(hours=i), title=f"Techno night {i}") for i in range(40)])
        assert matcher.run(settings, db) == 40
        # Under a cap of 2 a day, five more wait...
        settings.accounts.max_hits_per_day = 2
        seed(settings, [event(f"w{i}", SOON + timedelta(hours=i), title=f"Techno wave {i}") for i in range(5)])
        assert matcher.run(settings, db) == 0
        assert c.get("/api/me/bell").json()["held"]["count"] == 5
        # ...and the cap gone, they all come at the next pass, with nothing new.
        settings.accounts.max_hits_per_day = 0
        assert matcher.run(settings, db) == 5
        assert "held" not in c.get("/api/me/bell").json() or c.get("/api/me/bell").json()["held"]["count"] == 0
