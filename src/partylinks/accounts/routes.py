"""The signed-in user's own account: read, edit, sign out, delete."""

from __future__ import annotations

import hashlib
import io
import time
from datetime import datetime
from typing import Literal
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import FileResponse
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, field_validator

from partylinks.accounts import sessions
from partylinks.accounts.guard import SameOrigin, limited
from partylinks.accounts.models import Gender, UserRow
from partylinks.accounts.service import delete_user
from partylinks.accounts.sessions import UserDep
from partylinks.config import project_path
from partylinks.db import utcnow

router = APIRouter(prefix="/api", tags=["accounts"], include_in_schema=False)
NO_STORE = {"Cache-Control": "private, no-store"}
WRITE = [SameOrigin, limited("me", "me")]


class MeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    email: str
    picture: str | None
    locale: str
    role: str
    digest_opt_in: bool
    gender: Gender | None
    created_at: datetime

    @field_validator("picture")
    @classmethod
    def _our_copy(cls, value: str | None) -> str | None:
        """Our copy of the account's Google / Facebook picture (/api/me/avatar), never the provider's URL: the browser
        never loads an external picture (the rule of 28.11.2026). ``v`` changes with the picture."""
        return f"/api/me/avatar?v={hashlib.sha1(value.encode()).hexdigest()[:10]}" if value else None


class MePatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100)
    locale: Literal["he", "en"] | None = None
    digest_opt_in: bool | None = None
    gender: Gender | None = None


@router.get("/me", response_model=MeOut)
def me(user: UserDep, response: Response) -> MeOut:
    response.headers.update(NO_STORE)
    return MeOut.model_validate(user)


@router.patch("/me", response_model=MeOut, dependencies=WRITE)
def edit_me(body: MePatch, user: UserDep, request: Request, response: Response) -> MeOut:
    with request.app.state.db.session() as session:
        row = session.get(UserRow, user.id)
        assert row is not None  # current_user just read it
        if body.name is not None and body.name.strip():
            row.name = body.name.strip()
        if body.locale is not None:
            row.locale = body.locale
        if body.gender is not None:
            row.gender = body.gender
        if body.digest_opt_in is not None and body.digest_opt_in != row.digest_opt_in:
            row.digest_opt_in = body.digest_opt_in
            row.digest_opt_in_at = utcnow() if body.digest_opt_in else None  # proof of consent (§30A)
            row.digest_opt_out_at = None if body.digest_opt_in else utcnow()
        out = MeOut.model_validate(row)
    response.headers.update(NO_STORE)
    return out


@router.post("/auth/logout", status_code=204, dependencies=WRITE)
def logout(request: Request) -> Response:
    response = Response(status_code=204)
    with request.app.state.db.session() as session:
        sessions.end(session, request, response)
    return response


@router.delete("/me", status_code=204, dependencies=WRITE)
def delete_me(user: UserDep, request: Request) -> Response:
    response = Response(status_code=204)
    with request.app.state.db.session() as session:
        sessions.end(session, request, response)
        delete_user(session, user.id)
    return response


# The account picture: the provider's (Google's / Facebook's) photo, kept here as a small WebP and served from our
# address, so the browser never loads it from the provider (the rule of 28.11.2026; 1.12.2026 showed only an initial).
AVATAR_DIR = "data/avatars"
AVATAR_PX = 96
AVATAR_KEEP_SECONDS = 7 * 86400  # a changed photo shows within a week (or at once: a new URL, a new ``v``)
AVATAR_HOSTS = ("googleusercontent.com", "fbcdn.net", "fbsbx.com", "facebook.com")


@router.get("/me/avatar")
def my_avatar(user: UserDep) -> FileResponse:
    """The signed-in user's own picture (only theirs)."""
    url = user.picture or ""
    host = (urlsplit(url).hostname or "").lower()
    if not url.startswith("https://") or not host.endswith(AVATAR_HOSTS):  # only the providers' picture hosts
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no picture")
    path = project_path(AVATAR_DIR) / f"{user.id}-{hashlib.sha1(url.encode()).hexdigest()[:10]}.webp"
    if not path.is_file() or time.time() - path.stat().st_mtime > AVATAR_KEEP_SECONDS:
        try:
            data = httpx.get(url, timeout=5, follow_redirects=True).raise_for_status().content
            with Image.open(io.BytesIO(data)) as im:
                picture = im.convert("RGB")
                picture.thumbnail((AVATAR_PX, AVATAR_PX))
                path.parent.mkdir(parents=True, exist_ok=True)
                for old in path.parent.glob(f"{user.id}-*.webp"):  # an earlier photo of this account
                    old.unlink(missing_ok=True)
                picture.save(path, "WEBP", quality=85)
        except (httpx.HTTPError, OSError, ValueError) as exc:
            if not path.is_file():  # no copy yet: the page shows the initial
                raise HTTPException(status.HTTP_404_NOT_FOUND, "no picture") from exc
    return FileResponse(path, media_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})
