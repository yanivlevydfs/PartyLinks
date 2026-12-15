"""Request filtering in front of the site and API: security headers, host check, scanner and
bad-bot blocking, per-IP rate limits and temporary bans.

Pure ASGI middleware. Settings are read from ``app.state.settings`` on every request, so admin
config changes apply without a restart. The client address is whatever uvicorn resolved: behind a
trusted proxy (``security.trusted_proxies``) that is the real visitor, not the proxy.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import re
import time
from collections import defaultdict, deque
from typing import Any
from urllib.parse import urlsplit

from partylinks import page_guard
from partylinks.admin import LOOPBACK
from partylinks.config import SecuritySettings
from partylinks.scrape_guard import ScrapeGuard

log = logging.getLogger(__name__)

# Paths only vulnerability scanners ask for: this site has no PHP, WordPress, dotfiles or Java.
PROBE = re.compile(
    r"\.(php\d?|asp|aspx|jsp|cgi|env|git|svn|htaccess|htpasswd|ini|bak|old|sql|swp|ds_store)(/|\?|$)"
    r"|/(wp-|wordpress|phpmyadmin|pma|cgi-bin|xmlrpc|actuator|server-status|boaform|vendor/phpunit"
    r"|\.well-known/security\.txt\.php|owa/|autodiscover|hnap1|solr|jenkins|manager/html|console/)"
    r"|\.\./|%2e%2e|/etc/passwd",
    re.IGNORECASE,
)
# Attack tools (not crawlers): refused and counted as a strike.
SCANNER_AGENTS = re.compile(
    r"sqlmap|nikto|nmap|masscan|zgrab|nuclei|wpscan|dirbuster|gobuster|feroxbuster|ffuf|acunetix|"
    r"netsparker|nessus|openvas|jaeles|whatweb|httpx-toolkit|censysinspect|l9explore|fuzz",
    re.IGNORECASE,
)
DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")
# The listings as JSON: what a scraper wants, limited per IP beyond the general rate limit.
# The places hub, the cities index, holidays, this week's top and similar artists are listings too (the pages of the same
# names stay open: crawlers read those).
DATA_PATHS = ("/events", "/categories", "/posts", "/ticket-sites", "/locate",
              "/places/categories", "/holidays/list", "/top/list", "/artists/similar", "/artists/tags", "/facets", "/cities-index",
              "/landing-info")
# The app's own JSON (group plans, a user's account): only our pages call it, so script clients are
# refused there too. Not /plan/<id>: WhatsApp's link preview reads that page.
# "/api/community": the /submit form's API (posting events, pictures): script clients refused before sign-in is read.
APP_API_PATHS = ("/plans", "/api/me", "/api/promote-requests", "/api/community")  # promote: the /promote form
# Card artwork and the site's own files: one home page draws well over a hundred, so they don't
# count toward the general rate limit (a few reloads banned a visitor).
STATIC_PATHS = ("/images/", "/artwork/", "/assets/", "/icons/", "/favicon", "/artist-photos/")
# Chat apps' webhooks (partylinks.bot): every user's message comes from the app's few servers, so a
# per-IP limit would ban the app; the route checks its own secret on every request.
WEBHOOK_PATHS = ("/bot/telegram",)
# Event forecasts (/weather, /weather/many): their own per-IP limit, not the site-wide one.
WEATHER_PATHS = ("/weather",)

CSP = "; ".join([  # noqa: FLY002 - one directive per line
    "default-src 'self'",
    # Google Analytics, after consent (consent.tsx); Cloudflare injects its cookieless Web Analytics beacon.
    # Telegram's Mini App script, loaded only inside the bot's Web App (web/src/bot/telegramApp.ts).
    # Cloudflare Turnstile, the /submit form's CAPTCHA (web/src/community/SubmitPage.tsx): its script and its frame.
    "script-src 'self' https://www.googletagmanager.com https://static.cloudflareinsights.com https://telegram.org https://challenges.cloudflare.com",
    # Leaflet positions tiles with inline styles. Fonts are self-hosted (no Google Fonts: privacy).
    "style-src 'self' 'unsafe-inline'",
    # The accessibility widget fetches its language packs and dyslexia font from jsDelivr (URLs hardcoded).
    "font-src 'self' https://cdn.jsdelivr.net/npm/sienna-accessibility/",
    "img-src 'self' data: blob: https:",  # map tiles and event artwork hosted by the sources
    "worker-src 'self' blob:",  # the map's vector-tile workers
    ("connect-src 'self' https://tiles.openfreemap.org https://cdn.jsdelivr.net/npm/sienna-accessibility/ https://*.google-analytics.com "
    "https://*.analytics.google.com https://*.googletagmanager.com https://cloudflareinsights.com"),
    # The lineup player (artist_links/ArtistPlayer.tsx), loaded only when a visitor clicks an artist.
    "frame-src https://w.soundcloud.com https://open.spotify.com https://www.youtube-nocookie.com https://challenges.cloudflare.com",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])  # fmt: skip
# The bot's Web App only (?src=tg-app, never /admin): Telegram Web runs it in an iframe (its phone and desktop
# apps use a webview: not framed). Any page framable by Telegram Web would let any bot frame it there with the
# visitor's cookies, so only the app's entry page is. Browsers that read frame-ancestors ignore X-Frame-Options.
CSP_TG_APP = CSP.replace("frame-ancestors 'none'", "frame-ancestors https://web.telegram.org")
HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), payment=(), usb=(), geolocation=(self)"),
    (b"cross-origin-opener-policy", b"same-origin"),
]
# Public listings may be reused briefly by browsers and a CDN in front (Cloudflare), so a burst of
# visitors hits the database once per window. Vite asset names carry a content hash: cache forever.
PUBLIC_API = ("/events", "/categories", "/changes", "/site", "/posts", "/ticket-sites")
MAX_TRACKED = 50_000  # client addresses kept in each in-memory table before idle ones are dropped


# Cloudflare's edge (https://www.cloudflare.com/ips/). Behind its proxy, Railway's X-Real-IP is one
# of these; only then is CF-Connecting-IP the visitor (anyone can send that header straight to Railway).
# ponytail: fixed list, re-check cloudflare.com/ips if Cloudflare announces new ranges.
CLOUDFLARE = [ipaddress.ip_network(n) for n in (
    "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22", "141.101.64.0/18",
    "108.162.192.0/18", "190.93.240.0/20", "188.114.96.0/20", "197.234.240.0/22", "198.41.128.0/17",
    "162.158.0.0/15", "104.16.0.0/13", "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22",
    "2400:cb00::/32", "2606:4700::/32", "2803:f800::/32", "2405:b500::/32", "2405:8100::/32",
    "2a06:98c0::/29", "2c0f:f248::/32",
)]  # fmt: skip


def _from_cloudflare(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in net for net in CLOUDFLARE)


def _visitor_ip(value: str) -> str:
    """A header's address, or "" when it is no address or one of ours: a header never makes a request
    local (loopback skips bans and limits) nor names a visitor "localhost" (security audit 5.12.2026)."""
    try:
        addr = ipaddress.ip_address(value)
    except ValueError:
        return ""
    return "" if addr.is_loopback or addr.is_unspecified else value


def _forwarded_client(scope: dict[str, Any], cfg: SecuritySettings) -> None:
    """With ``trusted_proxies: ["*"]`` uvicorn takes the FIRST X-Forwarded-For entry, which the
    visitor writes. The LAST one is the address our own proxy saw: use it, for every layer below."""
    if cfg.trusted_proxies != ["*"]:
        return  # an explicit list: uvicorn already picks the first untrusted address from the right
    # Railway's edge puts the visitor in X-Real-IP (overwriting any sent); its own hop (152.233.x)
    # is last in X-Forwarded-For, so without this every visitor shares a few addresses and bans.
    headers = dict(scope["headers"])
    real = _visitor_ip(headers.get(b"x-real-ip", b"").decode("latin-1").strip())
    if real and _from_cloudflare(real):
        real = _visitor_ip(headers.get(b"cf-connecting-ip", b"").decode("latin-1").strip()) or real
    if real:
        scope["client"] = (real, 0)
        return
    values = [v.decode("latin-1") for k, v in scope["headers"] if k == b"x-forwarded-for"]
    last = _visitor_ip(",".join(values).rsplit(",", 1)[-1].strip())
    if last:
        scope["client"] = (last, 0)


def _cache_policy(path: str, cfg: SecuritySettings) -> bytes | None:
    if path.startswith("/assets/"):
        return b"public, max-age=31536000, immutable"
    if path.startswith(PUBLIC_API):
        return f"public, max-age={cfg.public_cache_seconds}, stale-while-revalidate={cfg.public_stale_seconds}".encode()
    return None


# What a person opening a page sees instead of bare JSON when blocked (403) or rate limited (429).
_BLOCKED_PAGE = """<!doctype html><html lang="he" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>SPOTX</title>
<style>body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#06040b;color:#eee;
font:16px/1.6 system-ui,sans-serif;text-align:center;padding:24px}}h1{{font-size:22px;margin:0 0 8px}}
p{{margin:4px 0;color:#bbb}}</style></head><body><main><h1>{he_title}</h1><p>{he_text}</p>
<p dir="ltr" lang="en">{en_text}</p></main></body></html>"""
_BLOCKED_TEXT = {
    403: ("הגישה לאתר נחסמה זמנית", "מהכתובת שלך הגיעו יותר מדי ניסיונות שנכשלו. הגישה תחזור אוטומטית תוך שעה.",
          "Access from your address is blocked for up to an hour after repeated failed attempts."),
    429: ("יותר מדי בקשות", "נסו שוב בעוד דקה.", "Too many requests. Try again in a minute."),
}



# A picture posted on /submit may be up to community.upload_max_bytes (10 MB): every other request stays under
# security.max_body_bytes (1 MB). A phone photo (2-6 MB) was refused with 413 before the route (1.12.2026).
UPLOAD_PATH = "/api/community/uploads"
_MULTIPART_ROOM = 64_000  # the form's boundaries and headers around the file


def _body_limit(path: str, cfg: Any, scope: dict[str, Any]) -> int:
    if path == UPLOAD_PATH and scope["method"] == "POST":
        community = getattr(scope["app"].state.settings, "community", None)
        if community is not None:
            return max(cfg.max_body_bytes, community.upload_max_bytes + _MULTIPART_ROOM)
    return cfg.max_body_bytes

class Guard:
    """In-memory counters (one process). ponytail: per-process state, move to Redis if the API
    ever runs as several workers."""

    def __init__(self) -> None:
        self.hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self.strikes: dict[str, deque[float]] = defaultdict(deque)
        self.banned: dict[str, float] = {}  # ip -> ban end (monotonic)
        # ip -> wrong admin tokens already counted (hashed): the admin page sends several requests
        # with one token, so a single typo must be one strike, not five (it banned the owner).
        self.bad_tokens: dict[str, set[str]] = defaultdict(set)
        self.scrape = ScrapeGuard()  # scrapers blocked outright, apart from bans (partylinks.scrape_guard)

    def bad_token(self, ip: str, token: str, cfg: SecuritySettings, now: float) -> None:
        """A wrong admin token: a strike the first time this IP sends it."""
        digest = hashlib.sha256(token.encode()).hexdigest()[:16]
        if digest in self.bad_tokens[ip]:
            return
        if len(self.bad_tokens) > MAX_TRACKED:
            self.bad_tokens.clear()
        self.bad_tokens[ip].add(digest)
        self.strike(ip, cfg, "bad admin token", now)

    @staticmethod
    def _count(window: deque[float], now: float, seconds: float) -> int:
        while window and window[0] <= now - seconds:
            window.popleft()
        return len(window)

    def pardon(self, ip: str | None = None) -> list[str]:
        """Lift the ban and strikes of ``ip``, or of every address; the addresses that were banned."""
        lifted = list(self.banned) if ip is None else [ip] if ip in self.banned else []
        lifted += [a for a in self.scrape.pardon(ip) if a not in lifted]
        for table in (self.banned, self.strikes, self.bad_tokens):
            if ip is None:
                table.clear()
            else:
                table.pop(ip, None)
        for key in [k for k in self.hits if ip is None or k[0] == ip]:  # its request counts too: no instant 429
            del self.hits[key]
        return lifted

    def is_banned(self, ip: str, now: float) -> bool:
        until = self.banned.get(ip)
        if until is not None and until <= now:
            del self.banned[ip]
            return False
        return until is not None

    def strike(self, ip: str, cfg: SecuritySettings, reason: str, now: float) -> None:
        if not cfg.bans:  # bans off (security.bans): no strike leads anywhere
            return
        window = self.strikes[ip]
        window.append(now)
        if self._count(window, now, cfg.ban_minutes * 60) >= cfg.ban_after_strikes:
            self.banned[ip] = now + cfg.ban_minutes * 60
            self.strikes.pop(ip, None)
            self.bad_tokens.pop(ip, None)
            log.warning("banned %s for %g min (last strike: %s)", ip, cfg.ban_minutes, reason)
        if len(self.strikes) > MAX_TRACKED or len(self.banned) > MAX_TRACKED:  # many addresses: drop expired
            for key in [k for k, w in self.strikes.items() if not w or w[-1] <= now - cfg.ban_minutes * 60]:
                del self.strikes[key]
            for key in [k for k, until in self.banned.items() if until <= now]:
                del self.banned[key]

    def over_limit(self, ip: str, bucket: str, limit: int, now: float, seconds: float = 60) -> bool:
        window = self.hits[(ip, bucket)]
        if self._count(window, now, seconds) >= limit:
            return True
        window.append(now)
        if len(self.hits) > MAX_TRACKED:  # drop idle clients so memory stays bounded
            for key in [k for k, w in self.hits.items() if not w or w[-1] <= now - 3600]:
                del self.hits[key]
        return False


class SecurityMiddleware:
    def __init__(self, app: Any) -> None:
        self.app = app
        self.guard = Guard()

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        state = scope["app"].state
        state.guard = self.guard  # the admin API lists and lifts bans (/admin/api/bans)
        cfg: SecuritySettings = state.settings.security
        if not cfg.enabled:
            return await self.app(scope, receive, send)

        _forwarded_client(scope, cfg)
        ip = scope["client"][0] if scope.get("client") else "unknown"
        local = ip in LOOPBACK
        path: str = scope["path"]
        raw = scope.get("raw_path", b"").decode("latin-1") + "?" + scope.get("query_string", b"").decode("latin-1")
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        agent = headers.get("user-agent", "")
        admin = path.startswith("/admin/api")
        now = time.monotonic()

        async def reject(code: int, detail: str, extra: list[tuple[bytes, bytes]] | None = None) -> None:
            body, kind = json.dumps({"detail": detail}).encode(), b"application/json"
            if code in _BLOCKED_TEXT and "text/html" in headers.get("accept", ""):  # a browser page: words, not JSON
                he_title, he_text, en_text = _BLOCKED_TEXT[code]
                body, kind = _BLOCKED_PAGE.format(he_title=he_title, he_text=he_text, en_text=en_text).encode(), b"text/html; charset=utf-8"
            await send({"type": "http.response.start", "status": code, "headers": [
                (b"content-type", kind), (b"content-length", str(len(body)).encode()),
                *HEADERS, *(extra or []),
            ]})  # fmt: skip
            await send({"type": "http.response.body", "body": body})
            if code == 429 and not local:  # told to stop: going on regardless is a scraper (partylinks.scrape_guard)
                await self.guard.scrape.refused(ip, agent, cfg, time.monotonic())

        if cfg.bans and not local and self.guard.is_banned(ip, now):  # first, token or not: a ban also stops token guessing
            return await reject(403, "forbidden")
        # The owner's own scripts (the valid admin token) are not rate limited: checks that sent many
        # requests banned the owner for an hour. A wrong token still strikes (below), so guessing is not helped.
        token = state.settings.admin.token
        given = headers.get("authorization", "").removeprefix("Bearer ").strip()
        owner = token is not None and bool(given) and hmac.compare_digest(given.encode(), token.get_secret_value().encode())
        if cfg.scraper_block and not local and not owner and self.guard.scrape.is_blocked(ip, now):
            return await reject(403, "forbidden")
        if path == "/api/me" and scope["method"] == "GET":  # the app ran in a browser here
            self.guard.scrape.app_load(ip, now)
        host = headers.get("host", "").rsplit(":", 1)[0].strip("[]").lower()
        if cfg.allowed_hosts and host not in LOOPBACK | {"testserver"} | {h.lower() for h in cfg.allowed_hosts}:
            return await reject(400, "unknown host")
        if host in {h.lower() for h in cfg.redirect_hosts} and path != "/health":
            base = scope["app"].state.settings.site.base_url.rstrip("/")
            if urlsplit(base).hostname not in (None, host):
                query = scope.get("query_string", b"").decode("latin-1")
                location = base + scope.get("raw_path", b"").decode("latin-1") + (f"?{query}" if query else "")
                await send({"type": "http.response.start", "status": 301, "headers": [
                    (b"location", location.encode("latin-1")), (b"content-length", b"0"), *HEADERS,
                ]})  # fmt: skip
                return await send({"type": "http.response.body", "body": b""})
        if PROBE.search(raw) or SCANNER_AGENTS.search(agent):
            if not local:
                self.guard.strike(ip, cfg, f"probe {path[:80]}", now)
            return await reject(410, "gone")  # as every missing address (api.py _gone)
        # RFC 8058 one-click unsubscribe comes from mail providers, some of which send no User-Agent.
        if not agent and path not in ("/health", "/api/email/unsubscribe", *WEBHOOK_PATHS):
            return await reject(403, "forbidden")
        # Local calls (the startup cache warm-up runs through httpx) and health probes pass.
        blocked = any(bot.lower() in agent.lower() for bot in cfg.blocked_bots)
        if blocked and not local and path not in ("/robots.txt", "/health"):
            return await reject(403, "forbidden")
        script = any(c.lower() in agent.lower() for c in cfg.blocked_clients)
        if script and not local and path.startswith((*DATA_PATHS, *APP_API_PATHS, "/go/", "/images/")):
            return await reject(403, "forbidden")
        # Artwork: Cloudflare serves the cached copies, so only misses arrive here. Walking the ids to copy
        # every picture is a 429 to come back later (no strike: one cold home page draws a hundred).
        if not local and not owner and path.startswith("/images/") and (
            self.guard.over_limit(ip, "images", cfg.images_rate_limit_per_minute, now)
            or self.guard.over_limit(ip, "images-hour", cfg.images_rate_limit_per_hour, now, 3600)
        ):
            return await reject(429, "too many requests", [(b"retry-after", b"60")])
        # Forecasts: a page of cards asks one per cell, a burst a browser sends on its own. Their own limit,
        # outside the site-wide one: a 429 there drops a card's pill, never a strike (40 at once banned the owner).
        if not local and not owner and path.startswith(WEATHER_PATHS) and self.guard.over_limit(
            ip, "weather", cfg.weather_rate_limit_per_minute, now
        ):
            return await reject(429, "too many requests", [(b"retry-after", b"60")])
        if not local and not owner and not path.startswith((*STATIC_PATHS, *WEBHOOK_PATHS, *WEATHER_PATHS)):
            limit = cfg.admin_rate_limit_per_minute if admin else cfg.rate_limit_per_minute
            if self.guard.over_limit(ip, "admin" if admin else "all", limit, now):
                self.guard.strike(ip, cfg, "rate limit", now)
                return await reject(429, "too many requests", [(b"retry-after", b"60")])
            # Ticket links (/go/...) are what a harvester wants: a person clicks a handful a minute. Over
            # the limit is a 429 to come back later, not a strike: search engines and AI crawlers follow
            # every event's link (offers.url) faster than that, and a ban shut them out of the whole site.
            if path.startswith("/go/") and self.guard.over_limit(ip, "go", cfg.go_rate_limit_per_minute, now):
                return await reject(429, "too many requests", [(b"retry-after", b"60")])
            # Google renders a page by fetching its JSON like a browser (39% of Googlebot's requests): a 429 there
            # left the page empty to it. A search engine that checks out in DNS is not limited (partylinks.page_guard).
            if path.startswith(DATA_PATHS) and (
                self.guard.over_limit(ip, "data", cfg.data_rate_limit_per_minute, now)
                or self.guard.over_limit(ip, "data-hour", cfg.data_rate_limit_per_hour, now, 3600)
            ) and not await page_guard.real_crawler(ip, agent, cfg):
                return await reject(429, "too many requests", [(b"retry-after", b"60")])
        # The trap link (partylinks.page_guard): only a client ignoring robots.txt and nofollow gets here.
        if cfg.trap_path and path == cfg.trap_path and not local and not await page_guard.real_crawler(ip, agent, cfg):
            if cfg.bans:
                self.guard.banned[ip] = now + cfg.ban_minutes * 60
                log.warning("banned %s for %g min: fetched the trap link (%s)", ip, cfg.ban_minutes, agent[:80])
            if not owner:
                await self.guard.scrape.block(ip, agent, "fetched the trap link", cfg, now)
            return await reject(410, "gone")
        # Pages: a share per IP, so the event pages can't all be copied (partylinks.page_guard).
        pages = not local and not owner and scope["method"] == "GET" and not path.startswith(
            (*DATA_PATHS, *APP_API_PATHS, *STATIC_PATHS, *WEBHOOK_PATHS, "/api/", "/admin", "/auth/", "/go/", "/site", "/health")
        )  # JSON, files and redirects have their own limits; the rest of the GETs are pages
        if pages and page_guard.pages_over(self.guard.hits, ip, cfg, now, agent) and not await page_guard.real_crawler(ip, agent, cfg):
            return await reject(429, "too many requests", [(b"retry-after", b"60")])
        try:
            length = int(headers.get("content-length") or 0)
        except ValueError:
            return await reject(400, "bad content-length")
        if length > _body_limit(path, cfg, scope):
            return await reject(413, "request too large")
        # A body with no stated length (chunked) was counted as 0 and read whole, up to the proxy's 100 MB, into the
        # one web process before any route check (1.12.2026). Our pages, Telegram and Meta always state it.
        if not length and "content-length" not in headers and "chunked" in headers.get("transfer-encoding", "").lower():
            return await reject(411, "length required")

        docs = path.startswith(DOCS_PATHS)  # Swagger UI needs inline scripts and a CDN
        https = scope.get("scheme") == "https"
        cache = _cache_policy(path, cfg) if scope["method"] in ("GET", "HEAD") else None

        async def send_with_headers(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                out = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"server"]
                out += HEADERS
                if not docs:
                    tg_app = b"src=tg-app" in scope.get("query_string", b"") and not path.startswith("/admin")
                    out.append((b"content-security-policy", (CSP_TG_APP if tg_app else CSP).encode()))
                if https:
                    out.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
                if admin:
                    out.append((b"cache-control", b"no-store"))
                elif cache and message["status"] == 200 and not any(k.lower() == b"cache-control" for k, _ in out):
                    out.append((b"cache-control", cache))
                # A wrong admin token on any route: brute-force guard. Only when a token was sent: a signed-out
                # visitor's GET /api/me is a 401 too, and must not count against their address.
                if message["status"] == 401 and not local and headers.get("authorization"):
                    self.guard.bad_token(ip, headers.get("authorization", ""), cfg, time.monotonic())
                message = {**message, "headers": out}
                if pages and message["status"] == 200 and any(k.lower() == b"content-type" and v.startswith(b"text/html") for k, v in out):
                    page_guard.count(self.guard.hits, ip, time.monotonic())
                    await self.guard.scrape.page(ip, agent, cfg, time.monotonic())
            await send(message)

        return await self.app(scope, receive, send_with_headers)
