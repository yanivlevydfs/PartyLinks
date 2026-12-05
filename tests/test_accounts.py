"""Optional Google accounts: sign-in (Google mocked), sessions, /api/me, admin through Google, admin users."""

from __future__ import annotations

import logging
from datetime import timedelta
from pathlib import Path
from typing import Any

from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import delete, func, select

from partylinks.accounts import google
from partylinks.accounts.config import AccountsSettings
from partylinks.accounts.models import SessionRow, UserRow
from partylinks.accounts.redact import Redact, scrub
from partylinks.api import create_app
from partylinks.config import Settings
from partylinks.db import Database, utcnow
from tests.test_storage_api import settings_for

OURS = {"X-Requested-With": "spotx"}
ADMIN = "boss@spotx.test"


def _settings(tmp_path: Path, **extra: Any) -> Settings:
    settings = settings_for(tmp_path)
    settings.security.rate_limit_per_minute = settings.security.data_rate_limit_per_minute = 100_000
    settings.security.page_rate_limit_per_minute = settings.security.page_rate_limit_per_day = 100_000  # partylinks.page_guard
    settings.site.base_url = "http://testserver"
    settings.accounts = AccountsSettings.model_validate({
        "enabled": True, "google_client_id": "id", "google_client_secret": "secret",
        "session_secret": "s" * 40, "admin_emails": [ADMIN], **extra,
    })  # fmt: skip
    settings.admin.token = None
    return settings


class FakeGoogle:
    """Google's side of the redirect: who signs in next."""

    def __init__(self) -> None:
        self.info: dict[str, Any] = {}

    async def authorize_redirect(self, request: Any, redirect_uri: str) -> RedirectResponse:
        return RedirectResponse("https://accounts.google.com/o/oauth2/auth?fake=1", 302)

    async def authorize_access_token(self, request: Any) -> dict[str, Any]:
        return {"userinfo": self.info}


def sign_in(
    c: TestClient, fake: FakeGoogle, email: str = "Dana@Example.com", sub: str = "g-1", nxt: str = "/events"
) -> Any:
    fake.info = {
        "sub": sub,
        "email": email,
        "email_verified": True,
        "name": "Dana",
        "picture": "https://lh3.googleusercontent.com/a",
    }
    c.get("/auth/google/login", params={"next": nxt, "terms": "true"}, follow_redirects=False)
    return c.get("/auth/google/callback", follow_redirects=False)


def _app(tmp_path: Path, **extra: Any) -> tuple[Any, Database]:
    settings = _settings(tmp_path, **extra)
    app = create_app(settings, start_scheduler=False)
    return app, Database(settings.database.url)


def test_sign_in_creates_the_user_once(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db = _app(tmp_path)
    with TestClient(app) as c:
        first = sign_in(c, fake)
        assert first.status_code == 303 and first.headers["location"] == "/events?welcome=1"
        assert "spotx_session" in first.cookies
        me = c.get("/api/me")
        assert me.status_code == 200 and me.headers["cache-control"] == "private, no-store"
        assert (
            me.json()["email"] == "dana@example.com" and me.json()["role"] == "user" and not me.json()["digest_opt_in"]
        )
        again = sign_in(c, fake)
        assert again.headers["location"] == "/events"
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(UserRow)) == 1
        assert s.scalar(select(func.count()).select_from(SessionRow)) == 2
        assert all(len(t) == 64 for t in s.scalars(select(SessionRow.token_hash)))  # only hashes kept


def test_refused_sign_ins(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db = _app(tmp_path)
    with TestClient(app) as c:
        fake.info = {"sub": "g-2", "email": "x@example.com", "email_verified": False}
        c.get("/auth/google/login", params={"next": "/"}, follow_redirects=False)
        assert c.get("/auth/google/callback", follow_redirects=False).headers["location"] == "/?signin=unverified"
        sign_in(c, fake, email="same@example.com", sub="g-3")
        c.cookies.clear()
        taken = sign_in(c, fake, email="same@example.com", sub="g-4", nxt="/")
        assert taken.headers["location"] == "/?signin=taken"
        with db.session() as s:
            s.scalars(select(UserRow).where(UserRow.google_sub == "g-3")).one().blocked_at = utcnow()
        assert sign_in(c, fake, email="same@example.com", sub="g-3", nxt="/").headers["location"] == "/?signin=blocked"


def test_a_new_account_needs_the_terms(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db = _app(tmp_path)
    with TestClient(app) as c:
        fake.info = {"sub": "g-9", "email": "new@example.com", "email_verified": True, "name": "New"}
        c.get("/auth/google/login", params={"next": "/"}, follow_redirects=False)  # the box not ticked
        assert c.get("/auth/google/callback", follow_redirects=False).headers["location"] == "/?signin=terms"
        with db.session() as s:
            assert s.scalar(select(UserRow).where(UserRow.google_sub == "g-9")) is None
        sign_in(c, fake, email="new@example.com", sub="g-9", nxt="/")
        with db.session() as s:
            assert s.scalars(select(UserRow).where(UserRow.google_sub == "g-9")).one().terms_accepted_at is not None


def test_safe_next() -> None:
    assert google.safe_next("//evil.com") == "/"
    assert google.safe_next("https://evil.com") == "/"
    assert google.safe_next("/\\evil.com") == "/"
    assert google.safe_next(None) == "/"
    assert google.safe_next("/events?a=1") == "/events?a=1"


def test_me_edit_sign_out_and_delete(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db = _app(tmp_path)
    with TestClient(app) as c:
        assert c.get("/api/me").status_code == 401
        sign_in(c, fake)
        assert c.patch("/api/me", json={"digest_opt_in": True}).status_code == 403  # not from our pages
        assert (
            c.patch("/api/me", json={"digest_opt_in": True}, headers=OURS | {"Origin": "https://evil.com"}).status_code
            == 403
        )
        edited = c.patch(
            "/api/me", json={"digest_opt_in": True, "locale": "en", "name": " Dana L "}, headers=OURS
        ).json()
        assert edited["digest_opt_in"] and edited["locale"] == "en" and edited["name"] == "Dana L"
        with db.session() as s:
            assert s.scalar(select(UserRow.digest_opt_in_at)) is not None  # proof of consent
        assert c.post("/api/auth/logout", headers=OURS).status_code == 204
        assert c.get("/api/me").status_code == 401
        sign_in(c, fake)
        assert c.delete("/api/me", headers=OURS).status_code == 204
        assert c.get("/api/me").status_code == 401
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(UserRow)) == 0
        assert s.scalar(select(func.count()).select_from(SessionRow)) == 0


def test_expired_and_blocked_sessions(tmp_path: Path, fake: FakeGoogle) -> None:
    app, db = _app(tmp_path)
    with TestClient(app) as c:
        sign_in(c, fake)
        with db.session() as s:
            session_row = s.scalar(select(SessionRow))
            assert session_row is not None
            session_row.expires_at = utcnow() - timedelta(seconds=1)
        assert c.get("/api/me").status_code == 401
        sign_in(c, fake)
        with db.session() as s:
            user = s.scalar(select(UserRow))
            assert user is not None
            user.blocked_at = utcnow()
        assert c.get("/api/me").status_code == 401  # a block signs the user out at once


def test_admin_through_google(tmp_path: Path, fake: FakeGoogle) -> None:
    settings = _settings(tmp_path)
    settings.admin.token = SecretStr("tok")
    with TestClient(create_app(settings, start_scheduler=False)) as c:
        assert c.get("/admin/api/users").status_code == 401
        sign_in(c, fake)  # a plain user
        assert c.get("/admin/api/users").status_code == 401
        c.cookies.clear()
        sign_in(c, fake, email=ADMIN.upper(), sub="g-admin")
        assert c.get("/api/me").json()["role"] == "admin"
        users = c.get("/admin/api/users").json()
        assert users["total"] == 2 and {u["email"] for u in users["items"]} == {"dana@example.com", ADMIN}
        c.cookies.clear()
        assert c.get("/admin/api/users", headers={"Authorization": "Bearer tok"}).status_code == 200  # break-glass


def test_admin_users_actions(tmp_path: Path, fake: FakeGoogle) -> None:
    app, _db = _app(tmp_path)
    with TestClient(app) as user, TestClient(app) as admin:
        sign_in(user, fake)
        dana = user.get("/api/me").json()["id"]
        sign_in(admin, fake, email=ADMIN, sub="g-admin")
        assert admin.get("/admin/api/users", params={"q": "DANA@"}).json()["total"] == 1
        # "%" / "_" are letters, not wildcards (security audit 5.12.2026): no address holds them.
        assert [admin.get("/admin/api/users", params={"q": q}).json()["total"] for q in ("%", "_", "d%a")] == [0, 0, 0]
        detail = admin.get(f"/admin/api/users/{dana}").json()
        assert detail["sessions"] == 1 and not detail["blocked"]
        stats = admin.get("/admin/api/users/stats").json()
        assert (
            stats["total"] == 2
            and stats["new_7"] == 2
            and stats["admins"] == 1
            and sum(d["n"] for d in stats["per_day"]) == 2
        )
        admin.post(f"/admin/api/users/{dana}/block", headers=OURS)
        assert user.get("/api/me").status_code == 401
        assert sign_in(user, fake, nxt="/").headers["location"] == "/?signin=blocked"
        admin.post(f"/admin/api/users/{dana}/unblock", headers=OURS)
        sign_in(user, fake)
        admin.post(f"/admin/api/users/{dana}/role", json={"role": "admin"}, headers=OURS)
        assert user.get("/api/me").json()["role"] == "admin"
        admin.post(f"/admin/api/users/{dana}/revoke", headers=OURS)
        assert user.get("/api/me").status_code == 401
        assert admin.delete(f"/admin/api/users/{dana}", headers=OURS).json() == {"ok": True}
        assert admin.get(f"/admin/api/users/{dana}").status_code == 410


def test_sign_in_is_rate_limited(tmp_path: Path, fake: FakeGoogle) -> None:
    app, _ = _app(tmp_path)
    with TestClient(app) as c:
        codes = [c.get("/auth/google/login", follow_redirects=False).status_code for _ in range(11)]
        assert codes[:10] == [302] * 10 and codes[10] == 429


def test_accounts_off_without_secrets(tmp_path: Path) -> None:
    app, _ = _app(tmp_path, google_client_secret=None)
    with TestClient(app) as c:
        assert c.get("/auth/google/login", follow_redirects=False).status_code != 302
        assert c.get("/api/me").status_code == 401


def test_logs_never_carry_emails_or_tokens() -> None:
    assert scrub("GET /auth/google/callback?state=abc&code=4/0Ab hi dana@example.com") == (
        "GET /auth/google/callback?state=*** hi ***@***".replace("state=***", "state=***&code=***")
    )
    record = logging.LogRecord(
        "x", logging.INFO, "", 0, "%s - %s", ("1.2.3.4", "/api/email/unsubscribe?t=SECRET"), None
    )
    Redact().filter(record)
    assert record.getMessage() == "1.2.3.4 - /api/email/unsubscribe?t=***"


def test_signed_out_visitors_are_not_struck(tmp_path: Path) -> None:
    """A signed-out page load asks /api/me (401): that is no wrong admin token, so no strike."""
    settings = _settings(tmp_path)
    settings.security.ban_after_strikes = 1
    with TestClient(create_app(settings, start_scheduler=False), client=("198.51.100.30", 1)) as c:
        for _ in range(3):
            assert c.get("/api/me").status_code == 401
        assert c.get("/health").status_code == 200  # not banned


def test_changed_google_email_already_taken(tmp_path: Path, fake: FakeGoogle) -> None:
    app, _ = _app(tmp_path)
    with TestClient(app) as c:
        sign_in(c, fake, email="a@example.com", sub="g-a")
        c.cookies.clear()
        sign_in(c, fake, email="b@example.com", sub="g-b")
        c.cookies.clear()
        # g-a's Google address is now b@example.com, which g-b has: refused, not a 500.
        assert sign_in(c, fake, email="b@example.com", sub="g-a", nxt="/").headers["location"] == "/?signin=taken"


def test_admin_changes_with_the_cookie_need_our_pages(tmp_path: Path, fake: FakeGoogle) -> None:
    app, _ = _app(tmp_path)
    with TestClient(app) as admin:
        sign_in(admin, fake, email=ADMIN, sub="g-admin")
        uid = admin.get("/api/me").json()["id"]
        assert admin.get("/admin/api/users").status_code == 200  # reading needs no header
        assert admin.post(f"/admin/api/users/{uid}/revoke").status_code == 403  # a cross-site form could do this
        assert admin.post(f"/admin/api/users/{uid}/revoke", headers=OURS).status_code == 200



def test_authlib_has_httpx2() -> None:
    """Authlib needs httpx2: without it, it falls back to httpx with a deprecation warning on every start
    (an error line in Railway's log), and a later Authlib drops that fallback, which would break sign-in."""
    import importlib.util

    assert importlib.util.find_spec("httpx2") is not None


class FakeFacebook:
    """Facebook's side of the redirect and the Graph API's /me: who signs in next."""

    def __init__(self) -> None:
        self.me: dict[str, Any] = {}

    async def authorize_redirect(self, request: Any, redirect_uri: str) -> RedirectResponse:
        return RedirectResponse("https://www.facebook.com/dialog/oauth?fake=1", 302)

    async def authorize_access_token(self, request: Any) -> dict[str, Any]:
        return {"access_token": "t"}

    async def get(self, url: str, **kwargs: Any) -> Any:
        me = self.me

        class Reply:
            def json(self) -> dict[str, Any]:
                return me

        return Reply()


FB = {"facebook_app_id": "fb-app", "facebook_app_secret": "fb-secret"}


def fb_sign_in(c: TestClient, fb: FakeFacebook, me: dict[str, Any], nxt: str = "/") -> Any:
    fb.me = me
    c.get("/auth/facebook/login", params={"next": nxt, "terms": "true"}, follow_redirects=False)
    return c.get("/auth/facebook/callback", follow_redirects=False)


def _signed(data: dict[str, Any], secret: str = "fb-secret") -> str:
    import base64
    import hashlib
    import hmac
    import json

    payload = base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()
    sig = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(sig).rstrip(b"=").decode() + "." + payload


def test_facebook_sign_in_links_by_email_and_deletes(tmp_path: Path, fake: FakeGoogle, monkeypatch: Any) -> None:
    from partylinks.accounts import facebook

    fb = FakeFacebook()
    monkeypatch.setattr(facebook, "client", lambda request: fb)
    app, db = _app(tmp_path, **FB)
    with TestClient(app) as c:
        assert c.get("/site").json()["providers"] == ["google", "facebook"]
        # No email (a phone-number account): refused, nothing stored.
        assert fb_sign_in(c, fb, {"id": "f-0", "name": "P"}).headers["location"] == "/?signin=noemail"
        sign_in(c, fake, email="dana@example.com", sub="g-1")
        c.cookies.clear()
        # The same verified address on Facebook: the Google user, now with Facebook too.
        me = {"id": "f-1", "name": "Dana F", "email": "Dana@example.com",
              "picture": {"data": {"url": "https://fb.test/p.jpg", "is_silhouette": False}}}  # fmt: skip
        assert fb_sign_in(c, fb, me, nxt="/events").headers["location"] == "/events"
        picture = c.get("/api/me").json()["picture"]
        assert picture.startswith("/api/me/avatar?v=")  # our copy, never the provider's URL in the browser
        c.cookies.clear()
        # Another Facebook account with that address: never merged.
        assert fb_sign_in(c, fb, me | {"id": "f-2"}).headers["location"] == "/?signin=taken"
        # A new Facebook-only user.
        assert fb_sign_in(c, fb, {"id": "f-3", "name": "Noa", "email": "noa@example.com"}).headers["location"] == "/?welcome=1"
        with db.session() as s:
            assert s.scalar(select(func.count()).select_from(UserRow)) == 2
            dana = s.scalar(select(UserRow).where(UserRow.email == "dana@example.com"))
            assert dana is not None
            assert (dana.google_sub, dana.facebook_id) == ("g-1", "f-1")
            assert s.scalar(select(UserRow.google_sub).where(UserRow.facebook_id == "f-3")) is None
        # Meta's data deletion callback: forged refused, signed deletes that user.
        assert c.post("/auth/facebook/deletion", data={"signed_request": _signed({"user_id": "f-3", "algorithm": "HMAC-SHA256"}, "x")}).status_code == 400
        ok = c.post("/auth/facebook/deletion", data={"signed_request": _signed({"user_id": "f-3", "algorithm": "HMAC-SHA256"})})
        assert ok.status_code == 200 and ok.json()["url"].endswith(f"/privacy?deletion={ok.json()['confirmation_code']}")
        # Dana also signs in with Google: only her Facebook link goes, the account stays.
        assert c.post("/auth/facebook/deletion", data={"signed_request": _signed({"user_id": "f-1", "algorithm": "HMAC-SHA256"})}).status_code == 200
        with db.session() as s:
            assert s.scalar(select(func.count()).select_from(UserRow).where(UserRow.facebook_id == "f-3")) == 0
            dana = s.scalar(select(UserRow).where(UserRow.email == "dana@example.com"))
            assert dana is not None
            assert (dana.google_sub, dana.facebook_id) == ("g-1", None)


def test_parse_signed_request() -> None:
    from partylinks.accounts.facebook import parse_signed_request

    good = _signed({"user_id": "1", "algorithm": "HMAC-SHA256"})
    assert parse_signed_request(good, "fb-secret") == {"user_id": "1", "algorithm": "HMAC-SHA256"}
    assert parse_signed_request(good, "other") is None
    assert parse_signed_request(_signed({"user_id": "1", "algorithm": "none"}), "fb-secret") is None
    for junk in ("", "abc", "a.b", "!!.!!"):
        assert parse_signed_request(junk, "fb-secret") is None
    # A blank secret signs nothing: one signed with "" is refused (security audit 5.12.2026).
    import base64
    import hashlib
    import hmac
    import json

    payload = base64.urlsafe_b64encode(json.dumps({"user_id": "1", "algorithm": "HMAC-SHA256"}).encode()).decode().rstrip("=")
    sig = base64.urlsafe_b64encode(hmac.new(b"", payload.encode(), hashlib.sha256).digest()).decode().rstrip("=")
    assert parse_signed_request(f"{sig}.{payload}", "") is None and parse_signed_request(f"{sig}.{payload}", "  ") is None


def test_facebook_routes_only_when_configured(tmp_path: Path) -> None:
    app, _ = _app(tmp_path)
    with TestClient(app) as c:
        assert c.get("/site").json()["providers"] == ["google"]
        assert c.get("/auth/facebook/login", follow_redirects=False).status_code >= 400  # no such route


def test_facebook_never_makes_or_joins_an_admin_by_email(tmp_path: Path, fake: FakeGoogle, monkeypatch: Any) -> None:
    """Facebook's address is not explicitly verified (Google's email_verified is): an address in admin_emails made a
    first Facebook sign-in admin, and a Facebook account with an admin's address joined that admin (1.12.2026)."""
    from partylinks.accounts import facebook

    fb = FakeFacebook()
    monkeypatch.setattr(facebook, "client", lambda request: fb)
    app, db = _app(tmp_path, **FB)
    with TestClient(app) as c:
        fb_sign_in(c, fb, {"id": "f-9", "name": "Not Boss", "email": ADMIN})
        assert c.get("/api/me").json()["role"] != "admin"  # an admin address on Facebook: no admin
        c.cookies.clear()
    with db.session() as s:
        s.execute(delete(UserRow))
    with TestClient(app) as c:
        sign_in(c, fake, email=ADMIN, sub="g-boss")  # the real admin, by Google
        assert c.get("/api/me").json()["role"] == "admin"
        c.cookies.clear()
        refused = fb_sign_in(c, fb, {"id": "f-10", "name": "Boss?", "email": ADMIN})
        assert c.get("/api/me").status_code == 401 and "signin=" in refused.headers["location"]  # not joined


def test_a_row_made_through_facebook_loses_facebook_when_it_becomes_admin(
    tmp_path: Path, fake: FakeGoogle, monkeypatch: Any
) -> None:
    """Security audit 5.12.2026: a Facebook account with the admin's address made the row first; the admin's Google
    sign-in then joined it and made it admin, while that Facebook account (and its session) still signed in to it."""
    from partylinks.accounts import facebook

    fb = FakeFacebook()
    monkeypatch.setattr(facebook, "client", lambda request: fb)
    app, db = _app(tmp_path, **FB)
    with TestClient(app) as attacker, TestClient(app) as boss:
        fb_sign_in(attacker, fb, {"id": "f-11", "name": "Not Boss", "email": ADMIN})
        assert attacker.get("/api/me").json()["role"] != "admin"
        sign_in(boss, fake, email=ADMIN, sub="g-boss")  # the real admin, by Google: the same row
        assert boss.get("/api/me").json()["role"] == "admin"
        assert attacker.get("/api/me").status_code == 401  # the Facebook session ended
        attacker.cookies.clear()
        refused = fb_sign_in(attacker, fb, {"id": "f-11", "name": "Not Boss", "email": ADMIN})
        assert attacker.get("/api/me").status_code == 401 and "signin=" in refused.headers["location"]
        assert boss.get("/api/me").json()["role"] == "admin"  # the admin's own session stays
    with db.session() as s:
        assert s.scalar(select(UserRow.facebook_id).where(UserRow.email == ADMIN)) is None


def test_the_account_picture_is_served_from_our_address(tmp_path: Path, fake: FakeGoogle, monkeypatch: Any) -> None:
    """The header showed only an initial after 967917b (the provider's URL was no longer sent); the picture comes back
    as our own copy, the browser never asking Google for it (1.12.2026)."""
    import io

    import httpx
    from PIL import Image

    from partylinks.accounts import routes

    png = io.BytesIO()
    Image.new("RGB", (300, 300), (200, 30, 90)).save(png, "PNG")
    asked: list[str] = []

    def fake_get(url: str, **kwargs: Any) -> httpx.Response:
        asked.append(url)
        return httpx.Response(200, content=png.getvalue(), request=httpx.Request("GET", url))

    monkeypatch.setattr(routes.httpx, "get", fake_get)
    monkeypatch.setattr(routes, "AVATAR_DIR", str(tmp_path / "avatars"))
    app, _ = _app(tmp_path)
    with TestClient(app) as c:
        sign_in(c, fake)
        path = c.get("/api/me").json()["picture"]
        first = c.get(path)
        assert first.status_code == 200 and first.headers["content-type"] == "image/webp"
        assert c.get(path).status_code == 200 and len(asked) == 1  # kept: one download
        with Image.open(io.BytesIO(first.content)) as im:
            assert max(im.size) <= routes.AVATAR_PX
        c.cookies.clear()
        assert c.get(path).status_code == 401  # only the signed-in user's own
