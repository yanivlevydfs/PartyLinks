"""A plan's creator cleans and decides (partylinks.plans.routes): removes an answer or an added event, sets "we're
going to X" with a meeting time and place; one day's events only; the page's limit; a friend's note."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from partylinks.api import create_app
from partylinks.db import delete_events
from tests.test_accounts import OURS, FakeGoogle, _settings, sign_in
from tests.test_plans import DAY, FRIEND, ME
from tests.test_storage_api import event, seed


def _app(tmp_path: Path) -> tuple[Any, Any]:
    settings = _settings(tmp_path)
    events = [event(k, DAY + timedelta(hours=i)) for i, k in enumerate("abc")]
    db = seed(settings, [*events, event("other", DAY + timedelta(days=1))])
    return create_app(settings, start_scheduler=False), db


def _plan(owner: TestClient, fake: FakeGoogle) -> str:
    sign_in(owner, fake)
    return str(owner.post("/plans", json={"event_id": "test:a", "name": "חברים"}, headers=OURS).json()["id"])


def test_the_creator_removes_an_answer_and_an_added_event(tmp_path: Path, fake: FakeGoogle) -> None:
    app, _ = _app(tmp_path)
    with TestClient(app) as owner, TestClient(app) as friend:
        pid = _plan(owner, fake)
        friend.post(f"/plans/{pid}/votes", json={"voter": FRIEND, "name": "Noa", "answer": "yes"})
        spam = friend.post(f"/plans/{pid}/votes", json={"voter": ME, "name": "ביבי", "answer": "yes"}).json()
        ids = {v["name"]: v["id"] for v in spam["votes"]}
        assert friend.delete(f"/plans/{pid}/votes/{ids['ביבי']}", headers=OURS).status_code == 401  # not signed in
        sign_in(friend, fake, email="friend@example.com", sub="g-2")
        assert friend.delete(f"/plans/{pid}/votes/{ids['ביבי']}", headers=OURS).status_code == 403  # not the creator
        left = owner.delete(f"/plans/{pid}/votes/{ids['ביבי']}", headers=OURS).json()
        assert [v["name"] for v in left["votes"]] == ["Noa"]

        owner.post(f"/plans/{pid}/events", json={"event_id": "test:b"})
        assert friend.delete(f"/plans/{pid}/events/test:b", headers=OURS).status_code == 403
        assert owner.delete(f"/plans/{pid}/events/test:a", headers=OURS).status_code == 422  # the plan's own stays
        assert [o["id"] for o in owner.delete(f"/plans/{pid}/events/test:b", headers=OURS).json()["options"]] == [
            "test:a"
        ]


def test_we_are_going_with_a_meeting_time_and_place(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db = _app(tmp_path)
    with TestClient(app) as owner, TestClient(app) as friend:
        pid = _plan(owner, fake)
        owner.post(f"/plans/{pid}/events", json={"event_id": "test:b"})
        assert owner.get(f"/plans/{pid}").json()["decision"] is None
        go = {"event_id": "test:b", "meet_time": "21:30", "meet_place": " ליד  הכניסה "}
        assert friend.put(f"/plans/{pid}/decision", json=go, headers=OURS).status_code == 401
        assert owner.put(f"/plans/{pid}/decision", json=go | {"event_id": "test:c"}, headers=OURS).status_code == 422
        assert owner.put(f"/plans/{pid}/decision", json=go | {"meet_time": "25:00"}, headers=OURS).status_code == 422
        decided = owner.put(f"/plans/{pid}/decision", json=go, headers=OURS).json()["decision"]
        assert decided == {"event_id": "test:b", "meet_time": "21:30", "meet_place": "ליד הכניסה"}
        assert friend.get(f"/plans/{pid}").json()["decision"] == decided  # everyone sees it
        assert owner.delete(f"/plans/{pid}/decision", headers=OURS).json()["decision"] is None
        owner.put(f"/plans/{pid}/decision", json=go, headers=OURS)
        with db.session() as session:  # the chosen event is over: the decision goes, the plan stays
            delete_events(session, ["test:b"])
        assert owner.get(f"/plans/{pid}").json()["decision"] is None


def test_one_days_events_and_the_limit_in_the_plan(tmp_path: Path, fake: FakeGoogle) -> None:
    app, _ = _app(tmp_path)
    app.state.settings.plans.max_options = 2
    with TestClient(app) as c:
        pid = c.post("/plans", json={"event_id": "test:a"}).json()["id"]
        assert c.post(f"/plans/{pid}/events", json={"event_id": "test:other"}).status_code == 422  # another day
        plan = c.post(f"/plans/{pid}/events", json={"event_id": "test:b"}).json()
        assert plan["max_options"] == 2
        assert c.post(f"/plans/{pid}/events", json={"event_id": "test:c"}).status_code == 409


def test_a_short_note_beside_the_answer(tmp_path: Path, fake: FakeGoogle) -> None:
    app, _ = _app(tmp_path)
    with TestClient(app) as c:
        pid = c.post("/plans", json={"event_id": "test:a"}).json()["id"]
        vote = {"voter": FRIEND, "name": "Noa", "answer": "yes"}
        mine = lambda plan: next(v for v in plan["votes"] if v["mine"])
        assert mine(c.post(f"/plans/{pid}/votes", json=vote | {"note": " אחרי\n23:00 "}).json())["note"] == "אחרי 23:00"
        assert (
            mine(c.post(f"/plans/{pid}/votes", json=vote | {"answer": "maybe"}).json())["note"] == "אחרי 23:00"
        )  # kept
        assert mine(c.post(f"/plans/{pid}/votes", json=vote | {"note": ""}).json())["note"] is None  # cleared
        assert c.post(f"/plans/{pid}/votes", json=vote | {"note": "x" * 61}).status_code == 422
