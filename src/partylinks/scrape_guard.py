"""Catches a client copying the events and blocks it (the owner, 4.12.2026: not only limit it, don't allow it).

The rate limits (partylinks.security, partylinks.page_guard) only answer 429: a patient scraper waits a minute
and goes on, from one address for days. This blocks the address for security.scraper_block_minutes (403 on the
whole site) when it behaves like a copier, not like a person:

* pages without the app: many server pages (text/html) and not one GET /api/me, which the app sends on every
  load. A browser runs the app; a script reading the HTML does not.
* goes on after being told to stop: many 429 answers in a few minutes. A person stops at the first one. Not when
  the address loaded the app several times: many phones share one carrier address (and its limits).
* the trap link (security.trap_path), which no person sees: with bans off it was only a 410.

Its own switch (security.scraper_block), apart from security.bans, which the owner turned off (26.11.2026)
after their own checks banned them: the owner's token and localhost are never blocked, and a person browsing
never matches either rule. Search engines that check out in DNS and the AI crawlers in
security.scraper_allowed_agents are let through (they are limited per page as before).
Each block is logged ("scraper blocked") and listed at GET /admin/api/scrapers; /admin/api/bans/lift lifts it.
"""

from __future__ import annotations

import logging
from collections import defaultdict, deque
from dataclasses import dataclass

from partylinks import page_guard
from partylinks.config import SecuritySettings

log = logging.getLogger(__name__)
MAX_TRACKED = 50_000
REFUSAL_WINDOW = 600  # seconds: the 429s counted for "goes on after being told to stop"
CROWD_APP_LOADS = 3  # app loads from one address in the window: people (a carrier's shared address), not one script


@dataclass
class Block:
    until: float  # monotonic
    reason: str
    agent: str


class ScrapeGuard:
    """In-memory, one process (as security.Guard)."""

    def __init__(self) -> None:
        self.pages: dict[str, deque[float]] = defaultdict(deque)
        self.app_loads: dict[str, deque[float]] = defaultdict(deque)
        self.refusals: dict[str, deque[float]] = defaultdict(deque)
        self.blocked: dict[str, Block] = {}

    @staticmethod
    def _trim(window: deque[float], now: float, seconds: float) -> int:
        while window and window[0] <= now - seconds:
            window.popleft()
        return len(window)

    def _bound(self, now: float, cfg: SecuritySettings) -> None:
        keep = max(cfg.scraper_window_minutes * 60, REFUSAL_WINDOW)
        for table in (self.pages, self.app_loads, self.refusals):
            if len(table) > MAX_TRACKED:
                for ip in [ip for ip, w in table.items() if not w or w[-1] <= now - keep]:
                    del table[ip]
        if len(self.blocked) > MAX_TRACKED:
            for ip in [ip for ip, b in self.blocked.items() if b.until <= now]:
                del self.blocked[ip]

    def is_blocked(self, ip: str, now: float) -> bool:
        block = self.blocked.get(ip)
        if block is not None and block.until <= now:
            del self.blocked[ip]
            return False
        return block is not None

    def allowed(self, agent: str, cfg: SecuritySettings) -> bool:
        low = agent.lower()
        return any(a.lower() in low for a in cfg.scraper_allowed_agents)

    async def block(self, ip: str, agent: str, reason: str, cfg: SecuritySettings, now: float) -> bool:
        """Block ``ip`` unless it is a verified search engine or an allowed crawler; True when blocked."""
        if not cfg.scraper_block or self.allowed(agent, cfg) or await page_guard.real_crawler(ip, agent, cfg):
            return False
        self.blocked[ip] = Block(now + cfg.scraper_block_minutes * 60, reason, agent[:200])
        for table in (self.pages, self.app_loads, self.refusals):
            table.pop(ip, None)
        log.warning("scraper blocked %s for %g min: %s (%s)", ip, cfg.scraper_block_minutes, reason, agent[:120])
        self._bound(now, cfg)
        return True

    def app_load(self, ip: str, now: float) -> None:
        """GET /api/me: the app ran in a browser at this address."""
        self.app_loads[ip].append(now)

    async def page(self, ip: str, agent: str, cfg: SecuritySettings, now: float) -> None:
        """One server page (200 text/html) served to ``ip``."""
        window = cfg.scraper_window_minutes * 60
        pages = self.pages[ip]
        pages.append(now)
        if self._trim(pages, now, window) >= cfg.scraper_pages_without_app and not self._trim(
            self.app_loads.get(ip, deque()), now, window
        ):
            await self.block(
                ip, agent, f"{len(pages)} pages in {cfg.scraper_window_minutes:g} min, the app never ran", cfg, now
            )
        self._bound(now, cfg)

    async def refused(self, ip: str, agent: str, cfg: SecuritySettings, now: float) -> None:
        """A 429 answered to ``ip``."""
        window = self.refusals[ip]
        window.append(now)
        # Many phones behind one carrier address share its limits: each of them loads the app, a script doesn't.
        crowd = self._trim(self.app_loads.get(ip, deque()), now, cfg.scraper_window_minutes * 60) >= CROWD_APP_LOADS
        if self._trim(window, now, REFUSAL_WINDOW) >= cfg.scraper_refusals and not crowd:
            await self.block(
                ip, agent, f"{len(window)} requests refused (429) in {REFUSAL_WINDOW // 60} min, kept going", cfg, now
            )
        self._bound(now, cfg)

    def pardon(self, ip: str | None = None) -> list[str]:
        lifted = list(self.blocked) if ip is None else [ip] if ip in self.blocked else []
        for table in (self.blocked, self.pages, self.app_loads, self.refusals):
            if ip is None:
                table.clear()
            else:
                table.pop(ip, None)
        return lifted

    def listing(self, now: float) -> list[dict[str, object]]:
        return [
            {"ip": ip, "minutes_left": round((b.until - now) / 60, 1), "reason": b.reason, "agent": b.agent}
            for ip, b in self.blocked.items()
            if b.until > now
        ]
