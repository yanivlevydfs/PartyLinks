"""HEAD on a public page or file: the status and headers of its GET, without the body.

FastAPI's GET routes do not take HEAD, so one fell through to the static site mounted last, which answered its
"no such file" page: HEAD /sitemap.xml was 410 Gone while GET was 200, and HEAD / was the bare app shell
(15.12.2026). Outermost, so every layer (the limits of partylinks.security, gzip, the page cache, the routes) sees
the GET it would serve: a HEAD builds the same page, so it counts toward the same limits.
"""

from __future__ import annotations

import re
from typing import Any

from partylinks.security import APP_API_PATHS, DATA_PATHS, WEATHER_PATHS, WEBHOOK_PATHS

# Left as HEAD (no route takes it). A GET here does more than answer: /go/ counts a click, /auth/ starts or completes a
# sign-in, /events/<id> counts a view and /events?q= a search, /api/me moves the session's expiry, /weather asks the
# forecast service. The rest is JSON for our own pages and the admin. A new GET that writes belongs here.
AS_IS = (
    "/go/", "/auth/", "/api/", "/admin/api", "/sources", "/runs", "/maintenance", "/changes",
    *DATA_PATHS, *APP_API_PATHS, *WEATHER_PATHS, *WEBHOOK_PATHS,
)  # fmt: skip
MAIL_CROP = re.compile(r"/(?:images|artwork)/[^/]+/mail-")  # its GET makes the file (partylinks.mail.images)


class HeadAsGet:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["method"] != "HEAD":
            return await self.app(scope, receive, send)
        if scope["path"].startswith(AS_IS) or MAIL_CROP.match(scope["path"]):
            return await self.app(scope, receive, send)

        async def send_without_body(message: dict[str, Any]) -> None:
            await send({**message, "body": b""} if message["type"] == "http.response.body" else message)

        return await self.app({**scope, "method": "GET"}, receive, send_without_body)
