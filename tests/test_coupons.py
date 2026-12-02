"""Community coupons: the key (store, listing, code), add / vote / remove, hiding by votes, the cards' tag, clean-up."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from partylinks.api import create_app
from partylinks.coupons.config import CouponsSettings
from partylinks.coupons.filters import has_coupon
from partylinks.coupons.models import CouponRow, CouponVoteRow
from partylinks.coupons.rules import CouponError, clean_code, clean_note, code_key, is_hidden
from partylinks.db import Database, EventRow, delete_events
from tests.test_accounts import ADMIN, OURS, FakeGoogle, _settings, sign_in
from tests.test_storage_api import event, seed

CFG = CouponsSettings()


def _app(tmp_path: Path) -> tuple[FastAPI, Database]:
    """test:a and other:a are one event on two stores (group g1, test:a primary); test:b is alone."""
    settings = _settings(tmp_path)
    # Lists read right after a coupon's write: no 30 s floor, no stale copy served while it rebuilds (prod keeps both).
    settings.api.cache_min_fresh_seconds = settings.api.json_max_stale_seconds = 0
    soon = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [event("a", soon), event("a", soon, source="other"), event("b", soon + timedelta(hours=1))])
    with db.session() as s:
        s.execute(update(EventRow).where(EventRow.id.in_(["test:a", "other:a"])).values(group_id="g1", group_size=2))
        s.execute(update(EventRow).where(EventRow.id == "other:a").values(is_primary=False))
    return create_app(settings, start_scheduler=False), db


def _add(c: TestClient, code: str, store: str = "test", event_id: str = "test:a", note: str | None = None) -> Any:
    return c.post("/api/coupons", json={"store": store, "event_id": event_id, "code": code, "note": note}, headers=OURS)


def test_rules() -> None:
    assert clean_code("  SUMMER-10 ", CFG) == "SUMMER-10"
    assert clean_code("חבר20", CFG) == "חבר20"  # Hebrew codes exist
    assert clean_code("ＶＩＰ２０", CFG) == "VIP20"  # full-width folded
    assert clean_code("VIP#2026!", CFG) == "VIP#2026!"  # special characters (the owner's rule)
    assert clean_code("SAVE@20", CFG) == "SAVE@20"
    assert clean_code("x" * 16, CFG) == "x" * 16
    assert code_key("Summer10") == code_key("SUMMER10") == "summer10"
    for bad, why in [
        ("a", "code_length"),
        ("x" * 17, "code_length"),  # up to 16
        ("TWO WORDS", "code_invalid"),
        ("ZERO\u200bWIDTH", "code_invalid"),
        ("0521234567", "code_invalid"),  # a phone number
        ("www.site.com", "code_invalid"),
    ]:
        with pytest.raises(CouponError) as e:
            clean_code(bad, CFG)
        assert e.value.code == why, bad
    assert clean_note("  10%   הנחה  ", CFG) == "10% הנחה"
    assert clean_note("", CFG) is None
    for bad in ["call 052-123-4567", "see https://x.co", "dm @scalper", "y" * 81]:
        with pytest.raises(CouponError):
            clean_note(bad, CFG)
    assert not is_hidden(0, 2, CFG)  # under hide_min_fails
    assert is_hidden(1, 3, CFG) and not is_hidden(2, 3, CFG)  # 3 fails beat 1 work, not 2


def test_add_list_vote_remove(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db = _app(tmp_path)
    with TestClient(app) as dana, TestClient(app) as ori, TestClient(app) as anon:
        sign_in(dana, fake)
        assert dana.post("/api/coupons", json={"store": "test", "event_id": "test:a", "code": "X10"}).status_code == 403
        added = _add(dana, "Spotx10", note="10% הנחה")
        assert added.status_code == 201 and added.json()["code"] == "Spotx10"
        assert _add(dana, "SPOTX10").json()["detail"] == "duplicate"  # same store, listing, code: any case
        assert _add(dana, "SPOTX10", store="other", event_id="other:a").status_code == 201  # another store: its own
        assert _add(dana, "SPOTX10", store="other", event_id="test:a").json()["detail"] == "event_gone"  # wrong store
        assert _add(dana, "no way").json()["detail"] == "code_invalid"

        # The event page of either listing shows both stores' coupons; a signed-out visitor sees them too.
        page = anon.get("/api/coupons/test:a")
        assert page.headers["cache-control"] == "private, no-store"
        body = page.json()
        assert {s["store"] for s in body["stores"]} == {"test", "other"}
        assert sorted((i["store"], i["code"]) for i in body["items"]) == [("other", "SPOTX10"), ("test", "Spotx10")]
        assert not any(i["mine"] for i in body["items"])
        assert {i["code"] for i in dana.get("/api/coupons/other:a").json()["items"] if i["mine"]} == {
            "Spotx10",
            "SPOTX10",
        }
        assert anon.get("/api/coupons/nope").status_code == 410  # an unknown event is gone, as everywhere

        # The cards carry the count over the group.
        cards = {e["id"]: e for e in anon.get("/events").json()["items"]}
        assert cards["test:a"]["coupons"] == 2 and cards["test:b"]["coupons"] == 0

        # Votes: not on one's own, once per user, recounted.
        vote = {"store": "test", "event_id": "test:a", "code": "spotx10"}
        assert (
            dana.post("/api/coupons/vote", json={**vote, "worked": True}, headers=OURS).json()["detail"] == "own_coupon"
        )
        sign_in(ori, fake, email="ori@example.com", sub="g-2")
        got = ori.post("/api/coupons/vote", json={**vote, "worked": True}, headers=OURS).json()
        assert (got["works"], got["fails"], got["my_vote"]) == (1, 0, True)
        got = ori.post("/api/coupons/vote", json={**vote, "worked": False}, headers=OURS).json()
        assert (got["works"], got["fails"]) == (0, 1)  # changed, not added
        got = ori.post("/api/coupons/vote", json={**vote, "worked": None}, headers=OURS).json()
        assert (got["works"], got["fails"]) == (0, 0)

        # The profile's list, and removal: only one's own.
        mine = dana.get("/api/me/coupons").json()["items"]
        assert len(mine) == 2 and mine[0]["title"].startswith("Techno night")
        assert (
            ori.delete(
                "/api/me/coupons", params={"store": "test", "event_id": "test:a", "code": "SPOTX10"}, headers=OURS
            ).status_code
            == 410
        )  # not hers
        ori.post("/api/coupons/vote", json={**vote, "worked": True}, headers=OURS)
        assert (
            dana.delete(
                "/api/me/coupons", params={"store": "test", "event_id": "test:a", "code": "SPOTX10"}, headers=OURS
            ).status_code
            == 204
        )
        assert [i["store"] for i in anon.get("/api/coupons/test:a").json()["items"]] == ["other"]
        with db.session() as s:
            assert s.scalar(select(func.count()).select_from(CouponVoteRow)) == 0  # its votes went with it


def test_failing_coupon_hides_but_its_owner_still_sees_it(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db = _app(tmp_path)
    with TestClient(app) as dana, TestClient(app) as anon:
        sign_in(dana, fake)
        _add(dana, "DEAD20", event_id="test:b")
        with db.session() as s:
            s.execute(update(CouponRow).values(fails=3, works=1))
        assert anon.get("/api/coupons/test:b").json()["items"] == []
        own = dana.get("/api/coupons/test:b").json()["items"]
        assert own[0]["hidden"] and own[0]["mine"]
        assert {e["id"]: e["coupons"] for e in anon.get("/events").json()["items"]}["test:b"] == 0


def test_admin_removes_any_and_limits(tmp_path: Path, fake: FakeGoogle) -> None:
    app, _ = _app(tmp_path)
    app.state.settings.coupons.max_per_listing = 2
    with TestClient(app) as dana, TestClient(app) as boss:
        sign_in(dana, fake)
        _add(dana, "ONE11")
        _add(dana, "TWO22")
        assert _add(dana, "THREE33").json()["detail"] == "limit_listing"
        sign_in(boss, fake, email=ADMIN, sub="g-admin")
        assert boss.get("/api/coupons/test:a").json()["admin"] is True
        assert (
            boss.delete(
                "/admin/api/coupons", params={"store": "test", "event_id": "test:a", "code": "one11"}, headers=OURS
            ).status_code
            == 204
        )
        assert [i["code"] for i in dana.get("/api/me/coupons").json()["items"]] == ["TWO22"]
        app.state.settings.coupons.enabled = False
        assert dana.get("/api/coupons/test:a").status_code == 410  # off: no such page


def test_coupons_go_with_their_event_and_their_user(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db = _app(tmp_path)
    with TestClient(app) as dana:
        sign_in(dana, fake)
        _add(dana, "BYE10")
        _add(dana, "BYE20", event_id="test:b")
        with db.session() as s:
            delete_events(s, ["test:a"])  # retention
            assert s.scalars(select(CouponRow.event_id)).all() == ["test:b"]
        dana.delete("/api/me", headers=OURS)  # deleting the account deletes the user's coupons
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(CouponRow)) == 0


def test_edit_own_only_and_admin_edits_and_lists_any(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db = _app(tmp_path)
    with TestClient(app) as dana, TestClient(app) as ori, TestClient(app) as boss:
        sign_in(dana, fake)
        _add(dana, "OLD10", note="10%")
        _add(dana, "KEEP20")
        sign_in(ori, fake, email="ori@example.com", sub="g-2")
        ori.post(
            "/api/coupons/vote",
            json={"store": "test", "event_id": "test:a", "code": "OLD10", "worked": True},
            headers=OURS,
        )
        # Not hers: 404 (410 to the outside, as every 404).
        assert (
            ori.patch(
                "/api/me/coupons",
                params={"store": "test", "event_id": "test:a", "code": "OLD10"},
                json={"note": "x"},
                headers=OURS,
            ).status_code
            == 410
        )
        # A changed note keeps the votes; a new code is a new coupon to the crowd.
        got = dana.patch(
            "/api/me/coupons",
            params={"store": "test", "event_id": "test:a", "code": "old10"},
            json={"note": "20% הנחה"},
            headers=OURS,
        ).json()
        assert (got["code"], got["note"], got["works"]) == ("OLD10", "20% הנחה", 1)
        assert (
            dana.patch(
                "/api/me/coupons",
                params={"store": "test", "event_id": "test:a", "code": "OLD10"},
                json={"code": "keep20"},
                headers=OURS,
            ).json()["detail"]
            == "duplicate"
        )
        assert (
            dana.patch(
                "/api/me/coupons",
                params={"store": "test", "event_id": "test:a", "code": "OLD10"},
                json={"code": "a b"},
                headers=OURS,
            ).json()["detail"]
            == "code_invalid"
        )
        got = dana.patch(
            "/api/me/coupons",
            params={"store": "test", "event_id": "test:a", "code": "OLD10"},
            json={"code": "NEW30", "note": ""},
            headers=OURS,
        ).json()
        assert (got["code"], got["note"], got["works"]) == ("NEW30", None, 0)
        with db.session() as s:
            assert s.scalar(select(func.count()).select_from(CouponVoteRow)) == 0
        # The admin: everyone's coupons, searchable; edits and removes any.
        sign_in(boss, fake, email=ADMIN, sub="g-admin")
        listed = boss.get("/admin/api/coupons").json()
        assert listed["total"] == 2 and {i["user_email"] for i in listed["items"]} == {"dana@example.com"}
        assert [i["code"] for i in boss.get("/admin/api/coupons", params={"q": "new"}).json()["items"]] == ["NEW30"]
        assert boss.get("/admin/api/coupons", params={"show": "hidden"}).json()["total"] == 0
        got = boss.patch(
            "/admin/api/coupons",
            params={"store": "test", "event_id": "test:a", "code": "NEW30"},
            json={"note": "fixed"},
            headers=OURS,
        ).json()
        assert got["note"] == "fixed"
        assert (
            boss.delete(
                "/admin/api/coupons", params={"store": "test", "event_id": "test:a", "code": "KEEP20"}, headers=OURS
            ).status_code
            == 204
        )
        assert boss.get("/admin/api/coupons").json()["total"] == 1


def test_special_characters_round_trip(tmp_path: Path, fake: FakeGoogle) -> None:
    """A code with "/", "#", "%" and "?" is added, edited and removed (its key rides in the query string)."""
    app, _ = _app(tmp_path)
    with TestClient(app) as dana:
        sign_in(dana, fake)
        assert _add(dana, "A/B#1%?&").status_code == 201
        key = {"store": "test", "event_id": "test:a", "code": "a/b#1%?&"}
        assert dana.patch("/api/me/coupons", params=key, json={"note": "ok"}, headers=OURS).json()["note"] == "ok"
        assert dana.delete("/api/me/coupons", params=key, headers=OURS).status_code == 204
        assert dana.get("/api/me/coupons").json()["items"] == []


def test_has_coupon_filter(tmp_path: Path, fake: FakeGoogle) -> None:
    """?coupon=true: events with a shown coupon at any store of their group; false: the rest; hidden ones don't count."""
    app, db = _app(tmp_path)
    with TestClient(app) as dana, TestClient(app) as anon:
        sign_in(dana, fake)
        ids = lambda v: sorted(e["id"] for e in anon.get("/events", params={"coupon": v}).json()["items"])
        assert ids("true") == []
        _add(dana, "OTHER10", store="other", event_id="other:a")  # on the group's other store: the primary shows
        assert ids("true") == ["test:a"] and ids("false") == ["test:b"]
        with db.session() as s:
            s.execute(update(CouponRow).values(fails=3))  # the crowd hid it
        assert ids("true") == [] and ids("false") == ["test:a", "test:b"]
        _add(dana, "SOLO20", event_id="test:b")
        assert ids("true") == ["test:b"]
        # Off: no event has one. Checked on the clause (a setting changed in memory is no write for the lists' cache;
        # the admin's change is: config_overrides).
        off = CouponsSettings(enabled=False)
        with db.session() as s:
            assert s.scalars(select(EventRow.id).where(has_coupon(off, True))).all() == []
            assert len(s.scalars(select(EventRow.id).where(has_coupon(off, False))).all()) == 3


def test_guest_adds_without_signing_in_and_only_the_admin_manages_it(tmp_path: Path, fake: FakeGoogle) -> None:
    """The owner, 2.12.2026: no sign-in needed to add a coupon. A guest's coupon has no owner: the guest can't
    edit or remove it, the admin manages it like any other; a guest has a daily cap per address (a keyed hash)."""
    app, db = _app(tmp_path)
    app.state.settings.coupons.max_per_guest_day = 2
    with TestClient(app) as guest, TestClient(app) as boss:
        assert (
            guest.post("/api/coupons", json={"store": "test", "event_id": "test:a", "code": "G1"}).status_code == 403
        )  # our pages only
        added = _add(guest, "GUEST10", note="10%")
        assert added.status_code == 201 and added.json()["mine"] is False
        assert _add(guest, "guest10").json()["detail"] == "duplicate"
        assert [i["code"] for i in guest.get("/api/coupons/test:a").json()["items"]] == ["GUEST10"]
        assert _add(guest, "GUEST20", event_id="test:b").status_code == 201
        assert _add(guest, "GUEST30").json()["detail"] == "limit_day"  # 2 a day from one address
        key = {"store": "test", "event_id": "test:a", "code": "GUEST10"}
        assert guest.delete("/api/me/coupons", params=key, headers=OURS).status_code == 401  # a guest can't remove it
        assert guest.patch("/api/me/coupons", params=key, json={"note": "x"}, headers=OURS).status_code == 401
        assert (
            guest.post("/api/coupons/vote", json={**key, "worked": True}, headers=OURS).status_code == 401
        )  # votes: signed in
        with db.session() as s:
            row = s.get(CouponRow, ("test", "test:a", "guest10"))
            assert row is not None and row.user_id is None and row.guest_key and len(row.guest_key) == 32
            assert "testclient" not in row.guest_key  # the address itself is never kept
        sign_in(boss, fake, email=ADMIN, sub="g-admin")
        listed = {i["code"]: i for i in boss.get("/admin/api/coupons").json()["items"]}
        assert listed["GUEST10"]["user_name"] is None and listed["GUEST10"]["user_email"] is None
        assert (
            boss.patch("/admin/api/coupons", params=key, json={"note": "fixed"}, headers=OURS).json()["note"] == "fixed"
        )
        assert boss.delete("/admin/api/coupons", params=key, headers=OURS).status_code == 204
        app.state.settings.coupons.allow_guests = False
        assert _add(guest, "NOPE10", event_id="test:b").status_code == 401
