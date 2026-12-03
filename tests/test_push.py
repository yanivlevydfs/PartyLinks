"""Web push (partylinks.push): the push-service allowlist, the encryption a browser decrypts, the VAPID header, the
notification text, /api/me/push, and the job after the alert matcher against a fake push service."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import http_ece
import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select

from partylinks.accounts.models import UserRow
from partylinks.alerts import matcher
from partylinks.alerts.models import AlertHitRow
from partylinks.api import create_app
from partylinks.config import Settings
from partylinks.db import Database, utcnow
from partylinks.push import jobs
from partylinks.push.config import PushSettings
from partylinks.push.models import PushSubscriptionRow
from partylinks.push.send import (
    Target,
    allowed_endpoint,
    b64decode,
    b64encode,
    encrypt,
    generate_keys,
    send,
    vapid_header,
)
from tests.test_accounts import OURS, FakeGoogle, _settings, sign_in
from tests.test_storage_api import event, seed

SOON = datetime.now(UTC) + timedelta(days=2)
PUBLIC, PRIVATE = generate_keys()
CFG = PushSettings(vapid_public_key=PUBLIC, vapid_private_key=SecretStr(PRIVATE))
FCM = "https://fcm.googleapis.com/fcm/send/abc123"


class Browser:
    """A browser's push keys: it decrypts what the server encrypted for it."""

    def __init__(self, endpoint: str = FCM) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.auth = b"0123456789abcdef"
        public = self.key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        self.target = Target(endpoint, b64encode(public), b64encode(self.auth))

    def read(self, body: bytes) -> dict[str, Any]:
        return json.loads(http_ece.decrypt(body, private_key=self.key, auth_secret=self.auth, version="aes128gcm"))


class PushService:
    """A fake push service: records each POST; answers ``status`` (per endpoint, default 201)."""

    def __init__(self, status: dict[str, int] | None = None) -> None:
        self.calls: list[httpx.Request] = []
        self.status = status or {}

    def client(self) -> httpx.Client:
        def handle(request: httpx.Request) -> httpx.Response:
            self.calls.append(request)
            return httpx.Response(self.status.get(str(request.url), 201))

        return httpx.Client(transport=httpx.MockTransport(handle))


def test_only_https_push_services_are_endpoints() -> None:
    ok = [FCM, "https://updates.push.services.mozilla.com/wpush/v2/x", "https://web.push.apple.com/QG",
          "https://wns2-db5p.notify.windows.com/w/?token=x"]  # fmt: skip
    bad = ["http://fcm.googleapis.com/x", "https://evil.example/fcm.googleapis.com", "https://fcm.googleapis.com.evil.io/x",
           "https://169.254.169.254/latest", "https://fcm.googleapis.com:8443/x", "https://u@fcm.googleapis.com/x",
           "https://localhost/x", "javascript:alert(1)"]  # fmt: skip
    assert all(allowed_endpoint(CFG, u) for u in ok)
    assert not any(allowed_endpoint(CFG, u) for u in bad)


def test_the_browser_decrypts_the_message() -> None:
    browser = Browser()
    assert browser.read(encrypt(json.dumps({"title": "טכנו"}).encode(), browser.target)) == {"title": "טכנו"}


def test_the_vapid_header_is_signed_by_our_key_for_the_push_service() -> None:
    header = vapid_header(CFG, FCM)
    assert header.startswith("vapid t=") and f"k={PUBLIC}" in header
    token = header.split("t=", 1)[1].split(",", 1)[0]
    head, claims, signature = token.split(".")
    assert json.loads(b64decode(claims))["aud"] == "https://fcm.googleapis.com"
    raw = b64decode(signature)
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), b64decode(PUBLIC))
    public.verify(der, f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))  # raises when the signature is wrong


def test_send_outcomes() -> None:
    browser = Browser()
    gone_one = Browser("https://fcm.googleapis.com/fcm/send/gone")
    broken = Browser("https://fcm.googleapis.com/fcm/send/broken")
    service = PushService({gone_one.target.endpoint: 410, broken.target.endpoint: 500})
    with service.client() as client:
        assert send(CFG, browser.target, {"title": "x"}, client) == "sent"
        assert send(CFG, gone_one.target, {"title": "x"}, client) == "gone"
        assert send(CFG, broken.target, {"title": "x"}, client) == "failed"
        assert send(CFG, Browser("https://evil.example/x").target, {"title": "x"}, client) == "gone"
    assert len(service.calls) == 3  # never posted to the address off the push services
    first = service.calls[0]
    assert first.headers["content-encoding"] == "aes128gcm" and first.headers["ttl"] == str(CFG.ttl_seconds)
    assert browser.read(first.content) == {"title": "x"}


def test_one_event_or_several_in_a_notification() -> None:
    settings = Settings()
    settings.site.base_url = "https://spotx.fun"
    card = {"id": "s:1", "slug": "techno-night", "title": "Techno Night", "venue_name": "Barby", "city": "תל אביב-יפו",
            "start_at": "2026-12-10T20:00:00Z", "time_known": True, "time_zone": None, "cover_url": "/images/7"}  # fmt: skip
    one = jobs.message([card], ["טכנו"], settings, "he")
    assert one["title"] == "Techno Night" and one["url"] == "https://spotx.fun/event/techno-night"
    assert one["body"] == "חמישי 10/12 22:00 · Barby · תל אביב-יפו"  # Israel time, not UTC
    assert one["image"] == "https://spotx.fun/images/7"  # our own copy of the picture
    cards = [card | {"id": f"s:{i}", "title": f"Party {i}"} for i in range(5)]
    many = jobs.message(cards, ["טכנו"], settings, "he")
    assert many["title"] == "5 אירועים חדשים להתראות שלך" and many["url"] == "https://spotx.fun/alerts"
    assert many["body"] == "Party 0 · Party 1 · Party 2 · ועוד 2"


def _app(tmp_path: Path) -> tuple[Any, Database, Settings]:
    settings = _settings(tmp_path)
    settings.push = CFG
    db = seed(settings, [])
    return create_app(settings, start_scheduler=False), db, settings


@pytest.fixture(autouse=True)
def _no_settle(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(matcher, "SETTLE", timedelta(0))


def _subscription(browser: Browser) -> dict[str, Any]:
    return {"endpoint": browser.target.endpoint, "keys": {"p256dh": browser.target.p256dh, "auth": browser.target.auth}}


def test_the_push_api(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db, _ = _app(tmp_path)
    phone, laptop = Browser(FCM + "-phone"), Browser(FCM + "-laptop")
    with TestClient(app) as c:
        assert c.post("/api/me/push", json=_subscription(phone), headers=OURS).status_code == 401
        sign_in(c, fake)
        state = c.get("/api/me/push").json()
        assert state == {"enabled": True, "public_key": PUBLIC, "devices": 0}
        assert c.post("/api/me/push", json=_subscription(phone)).status_code == 403  # only from our pages
        evil = _subscription(Browser("https://evil.example/hook"))
        assert c.post("/api/me/push", json=evil, headers=OURS).status_code == 422
        assert c.post("/api/me/push", json=_subscription(phone), headers=OURS).json() == {"devices": 1}
        assert c.post("/api/me/push", json=_subscription(phone), headers=OURS).json() == {"devices": 1}  # once
        assert c.post("/api/me/push", json=_subscription(laptop), headers=OURS).json() == {"devices": 2}
        alert = c.post("/api/me/alerts", json={"criteria": {"q": "techno"}}, headers=OURS).json()
        assert alert["push"] is True  # on by default: turning push on in a browser covers every alert
        assert c.patch(f"/api/me/alerts/{alert['id']}", json={"push": False}, headers=OURS).json()["push"] is False
        assert c.get("/api/me/alerts").json()["push"] is True
        assert (
            c.request("DELETE", "/api/me/push", json={"endpoint": phone.target.endpoint}, headers=OURS).status_code
            == 204
        )
        assert c.get("/api/me/push").json()["devices"] == 1
        assert c.delete("/api/me/push/all", headers=OURS).status_code == 204
        assert c.get("/api/me/push").json()["devices"] == 0
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(PushSubscriptionRow)) == 0


def test_push_is_off_without_keys(tmp_path: Path, fake: FakeGoogle) -> None:
    app, _, settings = _app(tmp_path)
    settings.push = PushSettings()
    with TestClient(app) as c:
        sign_in(c, fake)
        assert c.get("/api/me/push").json() == {"enabled": False, "public_key": "", "devices": 0}
        assert c.post("/api/me/push", json=_subscription(Browser()), headers=OURS).status_code == 503


def _user_with_alert(app: Any, fake: FakeGoogle, browsers: list[Browser], query: str = "techno") -> int:
    with TestClient(app) as c:
        sign_in(c, fake)
        for b in browsers:
            c.post("/api/me/push", json=_subscription(b), headers=OURS)
        return c.post("/api/me/alerts", json={"criteria": {"q": query}}, headers=OURS).json()["id"]


def test_new_matches_go_once_to_every_browser(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db, settings = _app(tmp_path)
    matcher.run(settings, db)  # the first pass only sets the cursor
    phone, laptop = Browser(FCM + "-phone"), Browser(FCM + "-laptop")
    _user_with_alert(app, fake, [phone, laptop])
    seed(settings, [event("t1", SOON, title="Techno One"), event("j1", SOON, title="Jazz One")])
    assert matcher.run(settings, db) == 1
    service = PushService()
    assert jobs.run(settings, db, service.client()) == 2  # one notification, both browsers
    assert {str(r.url) for r in service.calls} == {phone.target.endpoint, laptop.target.endpoint}
    to_phone = next(r for r in service.calls if str(r.url) == phone.target.endpoint)
    note = phone.read(to_phone.content)
    assert note["title"] == "Techno One" and "/event/" in note["url"] and note["alerts"] == ["techno"]
    assert jobs.run(settings, db, PushService().client()) == 0  # never twice
    with db.session() as s:
        assert s.scalar(select(func.count()).where(AlertHitRow.push_sent_at.is_(None))) == 0


def test_no_daily_cap_many_events_in_one_notification(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db, settings = _app(tmp_path)
    matcher.run(settings, db)
    phone = Browser()
    _user_with_alert(app, fake, [phone])
    seed(settings, [event(f"t{i}", SOON + timedelta(hours=i), title=f"Techno {i}") for i in range(20)])
    matcher.run(settings, db)
    service = PushService()
    assert jobs.run(settings, db, service.client()) == 1
    note = phone.read(service.calls[0].content)
    assert note["title"].startswith(str(_hits(db))) and note["url"].endswith("/alerts")


def _hits(db: Database) -> int:
    with db.session(write=False) as s:
        return s.scalar(select(func.count()).select_from(AlertHitRow)) or 0


def test_alert_push_off_blocked_users_and_gone_browsers(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db, settings = _app(tmp_path)
    matcher.run(settings, db)
    gone = Browser(FCM + "-gone")
    alert_id = _user_with_alert(app, fake, [gone])
    seed(settings, [event("t1", SOON, title="Techno One")])
    matcher.run(settings, db)
    service = PushService({gone.target.endpoint: 410})
    assert jobs.run(settings, db, service.client()) == 0 and len(service.calls) == 1
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(PushSubscriptionRow)) == 0  # revoked in the browser: deleted
    # Push off for the alert: nothing goes even with a browser.
    with TestClient(app) as c:
        sign_in(c, fake)
        c.post("/api/me/push", json=_subscription(Browser()), headers=OURS)
        c.patch(f"/api/me/alerts/{alert_id}", json={"push": False}, headers=OURS)
    seed(settings, [event("t2", SOON, title="Techno Two")])
    matcher.run(settings, db)
    assert jobs.run(settings, db, PushService().client()) == 0
    # A blocked user gets nothing.
    with TestClient(app) as c:
        sign_in(c, fake)
        c.patch(f"/api/me/alerts/{alert_id}", json={"push": True}, headers=OURS)
    with db.session() as s:
        s.scalars(select(UserRow)).one().blocked_at = utcnow()
    seed(settings, [event("t3", SOON, title="Techno Three")])
    matcher.run(settings, db)
    assert jobs.run(settings, db, PushService().client()) == 0


def test_a_day_of_mourning_holds_them_until_it_ends(
    tmp_path: Path, fake: FakeGoogle, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, db, settings = _app(tmp_path)
    matcher.run(settings, db)
    _user_with_alert(app, fake, [Browser()])
    seed(settings, [event("t1", SOON, title="Techno One")])
    matcher.run(settings, db)
    monkeypatch.setattr(jobs, "quiet", lambda cfg, now: True)
    service = PushService()
    assert jobs.run(settings, db, service.client()) == 0 and service.calls == []
    monkeypatch.setattr(jobs, "quiet", lambda cfg, now: False)
    assert jobs.run(settings, db, PushService().client()) == 1  # after it: still sent


def test_base64url_helpers_round_trip() -> None:
    raw = bytes(range(40))
    assert b64decode(b64encode(raw)) == raw and "=" not in b64encode(raw)
    assert len(PUBLIC) == 87 and len(PRIVATE) == 43
    assert base64.urlsafe_b64decode(PUBLIC + "=")[0] == 4  # an uncompressed point
