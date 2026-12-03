"""Push notifications other than alert matches (partylinks.notifications): reminders before a saved event, its
price drops, friends' answers to a plan, each kind's switch, against a fake push service."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from partylinks.accounts.models import UserRow
from partylinks.config import Settings
from partylinks.db import Database, EventRow
from partylinks.notifications import jobs
from partylinks.notifications.common import money
from partylinks.notifications.reminders import title
from partylinks.plans.models import PlanRow, PlanVoteRow
from partylinks.saved.models import SavedEventRow
from tests.test_accounts import OURS, FakeGoogle, sign_in
from tests.test_push import Browser, PushService, _app, _subscription
from tests.test_storage_api import event, seed


def _user(app: Any, fake: FakeGoogle, browser: Browser) -> str:
    with TestClient(app) as c:
        sign_in(c, fake)
        assert c.post("/api/me/push", json=_subscription(browser), headers=OURS).status_code == 201
    return _user_id_of(app)


def _user_id_of(app: Any) -> str:
    with app.state.db.session(write=False) as s:
        return s.scalars(select(UserRow.id)).one()


def _event(settings: Settings, db: Database, key: str, start: datetime, **extra: Any) -> str:
    seed(settings, [event(key, start, **extra)])
    with db.session(write=False) as s:
        return s.scalars(select(EventRow.id).where(EventRow.source_event_id == key)).one()


def _save(db: Database, user_id: str, event_id: str, at: datetime) -> None:
    with db.session() as s:
        s.add(SavedEventRow(user_id=user_id, event_id=event_id, saved_at=at))


def _move(db: Database, event_id: str, **values: Any) -> None:
    with db.session() as s:
        s.execute(update(EventRow).where(EventRow.id == event_id).values(**values))


def _pass(settings: Settings, db: Database, browser: Browser) -> list[dict[str, Any]]:
    """One pass of the job: what the browser got."""
    service = PushService()
    jobs.run(settings, db, service.client())
    return [browser.read(r.content) for r in service.calls]


def test_reminders_come_a_day_and_two_hours_before_once_each(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db, settings = _app(tmp_path)
    phone = Browser()
    user = _user(app, fake, phone)
    now = datetime.now(UTC)
    party = _event(settings, db, "r1", now + timedelta(hours=20), title="Techno Reminder")
    _save(db, user, party, now - timedelta(days=2))
    got = _pass(settings, db, phone)
    assert [n["title"] for n in got] == ["⏰ מחר: Techno Reminder"] and "/event/" in got[0]["url"]
    assert _pass(settings, db, phone) == []  # never twice
    _move(db, party, start_at=now + timedelta(hours=1, minutes=50))
    assert [n["title"] for n in _pass(settings, db, phone)] == ["⏰ בעוד 2 שעות: Techno Reminder"]
    assert _pass(settings, db, phone) == []


def test_an_event_saved_late_gets_only_the_reminders_still_ahead(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db, settings = _app(tmp_path)
    phone = Browser()
    user = _user(app, fake, phone)
    now = datetime.now(UTC)
    party = _event(settings, db, "r2", now + timedelta(hours=5), title="Late Save")
    _save(db, user, party, now - timedelta(hours=4))  # saved 9 h before its start: no "tomorrow"
    assert _pass(settings, db, phone) == []
    _move(db, party, start_at=now + timedelta(hours=1, minutes=50))
    assert [n["title"] for n in _pass(settings, db, phone)] == ["⏰ בעוד 2 שעות: Late Save"]
    soon = _event(settings, db, "r3", now + timedelta(minutes=50), title="Just Saved")
    _save(db, user, soon, now)  # saved under 2 h before: the user just chose it
    assert _pass(settings, db, phone) == []


def test_reminder_titles() -> None:
    assert title(timedelta(hours=23, minutes=58), "X", "he") == "⏰ מחר: X"
    assert title(timedelta(minutes=55), "X", "en") == "⏰ In an hour: X"
    assert title(timedelta(hours=3, minutes=10), "X", "he") == "⏰ בעוד 3 שעות: X"


def test_a_price_drop_of_a_saved_event_comes_small_steps_add_up(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db, settings = _app(tmp_path)
    phone = Browser()
    user = _user(app, fake, phone)
    party = _event(settings, db, "p1", datetime.now(UTC) + timedelta(days=5), title="Cheaper Party")
    _move(db, party, group_min_price=Decimal(80))
    _save(db, user, party, datetime.now(UTC))
    assert _pass(settings, db, phone) == []  # first seen: its price noted
    _move(db, party, group_min_price=Decimal(70))
    got = _pass(settings, db, phone)
    assert [n["title"] for n in got] == ["💸 המחיר ירד: Cheaper Party"] and got[0]["body"].startswith("80 ₪ ← 70 ₪ · ")
    _move(db, party, group_min_price=Decimal(68))  # under 5% from 70: no news yet
    assert _pass(settings, db, phone) == []
    _move(db, party, group_min_price=Decimal(66))  # 5.7% from 70: news
    assert [n["body"].split(" · ")[0] for n in _pass(settings, db, phone)] == ["70 ₪ ← 66 ₪"]
    _move(db, party, group_min_price=Decimal(90))  # a rise: noted, the next drop counts from it
    assert _pass(settings, db, phone) == []
    _move(db, party, group_min_price=Decimal(80))
    assert [n["body"].split(" · ")[0] for n in _pass(settings, db, phone)] == ["90 ₪ ← 80 ₪"]
    _move(db, party, group_min_price=Decimal(40), is_sold_out=True)  # sold out: no price news
    assert _pass(settings, db, phone) == []


def test_friends_answers_to_my_plan_not_my_own(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db, settings = _app(tmp_path)
    phone = Browser()
    user = _user(app, fake, phone)
    now = datetime.now(UTC)
    party = _event(settings, db, "a1", now + timedelta(days=3), title="Group Party")
    with db.session() as s:
        s.add(PlanRow(id="plan1", event_id=party, owner_id=user, name="חברים"))
        s.add(PlanRow(id="other", event_id=party, owner_id=None))  # nobody's: nobody to tell
        s.flush()
        s.add_all([
            PlanVoteRow(plan_id="plan1", voter="me", name="Dana", answer="yes", user_id=user, at=now),
            PlanVoteRow(plan_id="plan1", voter="v1", name="Noa", answer="yes", at=now),
            PlanVoteRow(plan_id="plan1", voter="v2", name="Avi", answer="maybe", at=now),
            PlanVoteRow(plan_id="plan1", voter="old", name="Old", answer="no", at=now - timedelta(days=2)),
            PlanVoteRow(plan_id="other", voter="v3", name="Gil", answer="yes", at=now),
        ])  # fmt: skip
    got = _pass(settings, db, phone)
    assert [n["title"] for n in got] == ["👥 2 תשובות חדשות: חברים"]
    assert got[0]["body"] == "Noa ✓ · Avi 🤔" and got[0]["url"].endswith("/plan/plan1")
    assert _pass(settings, db, phone) == []
    with db.session() as s:
        s.add(
            PlanVoteRow(
                plan_id="plan1", voter="v4", name="Tal", answer="no", at=datetime.now(UTC) + timedelta(seconds=1)
            )
        )
    got = _pass(settings, db, phone)
    assert [(n["title"], n["body"]) for n in got] == [("👥 תשובה חדשה: חברים", "Tal ✗")]


def test_each_kind_has_its_switch(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db, settings = _app(tmp_path)
    phone = Browser()
    user = _user(app, fake, phone)
    with TestClient(app) as c:
        sign_in(c, fake)
        assert c.get("/api/me/notifications").json() == {
            "reminders": True,
            "prices": True,
            "answers": True,
            "maybes": True,
        }
        off = c.patch("/api/me/notifications", json={"reminders": False}, headers=OURS)
        assert off.json() == {"reminders": False, "prices": True, "answers": True, "maybes": True}
        assert c.patch("/api/me/notifications", json={"prices": False}).status_code == 403  # not from our pages
    now = datetime.now(UTC)
    party = _event(settings, db, "s1", now + timedelta(hours=20), title="Switched Off")
    _save(db, user, party, now - timedelta(days=1))
    assert _pass(settings, db, phone) == []  # reminders off
    with TestClient(app) as c:
        sign_in(c, fake)
        c.patch("/api/me/notifications", json={"reminders": True}, headers=OURS)
    _move(db, party, start_at=now + timedelta(hours=1, minutes=40))
    assert [n["title"] for n in _pass(settings, db, phone)] == ["⏰ בעוד 2 שעות: Switched Off"]


def test_nothing_without_push_or_in_a_day_of_mourning(
    tmp_path: Path, fake: FakeGoogle, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, db, settings = _app(tmp_path)
    phone = Browser()
    user = _user(app, fake, phone)
    now = datetime.now(UTC)
    _save(db, user, _event(settings, db, "q1", now + timedelta(hours=20), title="Quiet"), now - timedelta(days=1))
    monkeypatch.setattr(jobs, "quiet", lambda cfg, now: True)
    assert _pass(settings, db, phone) == []
    monkeypatch.setattr(jobs, "quiet", lambda cfg, now: False)
    settings.notifications.enabled = False
    assert _pass(settings, db, phone) == []
    settings.notifications.enabled = True
    assert len(_pass(settings, db, phone)) == 1  # after it: still due


def test_money_in_words() -> None:
    assert money(Decimal(80), "ILS") == "80 ₪" and money(Decimal("79.90"), "USD") == "79.90 $"


def test_the_job_is_scheduled_only_with_accounts_and_notifications_on() -> None:
    added: list[str] = []

    class Scheduler:
        def add_job(self, *args: Any, **kwargs: Any) -> None:
            added.append(kwargs["id"])

    settings = Settings()
    settings.accounts.enabled = True
    jobs.schedule(Scheduler(), settings, None)  # type: ignore[arg-type]
    settings.notifications.enabled = False
    jobs.schedule(Scheduler(), settings, None)  # type: ignore[arg-type]
    assert added == [jobs.JOB_ID]


def test_a_ride_or_the_same_answer_again_is_no_news_and_an_event_over_none(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db, settings = _app(tmp_path)
    phone = Browser()
    user = _user(app, fake, phone)
    party = _event(settings, db, "a2", datetime.now(UTC) + timedelta(days=3), title="Ride Party")
    with db.session() as s:
        s.add(PlanRow(id="plan2", event_id=party, owner_id=user, name="נסיעה"))
    friend = {"voter": "voter-cccc-3333", "name": "Noa", "answer": "yes"}
    with TestClient(app) as c:  # a friend, not signed in
        assert c.post("/plans/plan2/votes", json=friend).status_code == 200
        assert [n["body"] for n in _pass(settings, db, phone)] == ["Noa ✓"]
        c.post("/plans/plan2/votes", json=friend | {"ride": "need"})  # only a ride: no news
        c.post("/plans/plan2/votes", json=friend)  # the same answer again
        assert _pass(settings, db, phone) == []
        c.post("/plans/plan2/votes", json=friend | {"answer": "maybe"})
        assert [n["body"] for n in _pass(settings, db, phone)] == ["Noa 🤔"]
        _move(db, party, start_at=datetime.now(UTC) - timedelta(days=2), end_at=datetime.now(UTC) - timedelta(days=1))
        c.post("/plans/plan2/votes", json=friend | {"answer": "no"})
        assert _pass(settings, db, phone) == []  # the event is over


def test_a_maybe_gets_one_nudge_a_day_before(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db, settings = _app(tmp_path)
    phone = Browser()
    user = _user(app, fake, phone)
    now = datetime.now(UTC)
    party = _event(settings, db, "m1", now + timedelta(hours=20), title="Maybe Party")
    later = _event(settings, db, "m2", now + timedelta(days=3), title="Later Party")
    with db.session() as s:
        s.add_all([PlanRow(id="planm", event_id=party), PlanRow(id="plant", event_id=later)])
        s.flush()
        s.add_all([
            PlanVoteRow(plan_id="planm", voter="me1", name="Dana", answer="maybe", user_id=user, answered_at=now - timedelta(days=2)),
            PlanVoteRow(plan_id="plant", voter="me2", name="Dana", answer="maybe", user_id=user, answered_at=now - timedelta(days=2)),
        ])  # fmt: skip
    got = _pass(settings, db, phone)
    assert [n["title"] for n in got] == ["🤔 Maybe Party מחר. באים?"] and got[0]["url"].endswith("/plan/planm")
    assert _pass(settings, db, phone) == []  # once
    with TestClient(app) as c:  # turned off: the later one never comes
        sign_in(c, fake)
        c.patch("/api/me/notifications", json={"maybes": False}, headers=OURS)
    _move(db, later, start_at=now + timedelta(hours=10))
    assert _pass(settings, db, phone) == []
