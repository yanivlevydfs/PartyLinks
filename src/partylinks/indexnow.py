"""IndexNow: tell Bing, Yandex, Seznam and Naver about new pages as soon as they exist, instead of
waiting for a crawl. Bing's index is what ChatGPT search and Copilot answer from.

The key is public by design: it is served at ``/<key>.txt`` to prove the site owns the URLs.
URLs already sent are remembered in ``site.indexnow.state_file``, so each run sends only new ones
(new events, venues, artists, landing pages). Only for a public https base_url: never from localhost.
"""

from __future__ import annotations

import html
import logging
import re
from pathlib import Path

import httpx

from partylinks.config import Settings
from partylinks.db import Database

log = logging.getLogger(__name__)

ENDPOINT = "https://api.indexnow.org/indexnow"
BATCH = 10_000  # the protocol's per-request limit
LOC = re.compile(r"<loc>([^<]+)</loc>")


def _sent(state: Path) -> set[str]:
    return set(state.read_text(encoding="utf-8").split()) if state.is_file() else set()


def new_urls(urls: list[str], state: Path) -> list[str]:
    sent = _sent(state)
    return [u for u in dict.fromkeys(urls) if u not in sent]


def prune(urls: list[str], state: Path) -> int:
    """Keep only the sent URLs still in the sitemap: a past event's page is gone and never comes back,
    so the file stays the sitemap's size instead of growing forever (113 MB, 1.15M lines, 2026-11-23).
    Returns how many were dropped."""
    if not urls or not state.is_file():  # an empty sitemap is a problem, not a reason to forget everything
        return 0
    sent = _sent(state)
    keep = [u for u in dict.fromkeys(urls) if u in sent]
    if len(keep) == len(sent):
        return 0
    tmp = state.with_name(state.name + ".tmp")
    tmp.write_text("".join(u + "\n" for u in keep), encoding="utf-8")
    tmp.replace(state)  # atomic: a crash leaves the old file, never a half-written one
    return len(sent) - len(keep)


def submit(settings: Settings, db: Database) -> int:
    """Send pages not sent before; returns how many were accepted."""
    cfg = settings.site
    if not cfg.indexnow.key or not cfg.base_url.startswith("https://"):
        return 0
    from partylinks.seo import sitemap_urls  # local: seo is heavy and imports the API's models

    # Every upcoming event's page (~300k rows): the 2-minute statement cut-off cancelled it while sources
    # ran (30.11.2026), and an hourly background job may wait, so it reads in a long read session.
    with db.long_read() as session:
        urls = [html.unescape(m) for entry in sitemap_urls(session, settings) for m in LOC.findall(entry)]
    state = Path(cfg.indexnow.state_file)
    dropped = prune(urls, state)
    if dropped:
        log.info("indexnow: forgot %d URLs no longer in the sitemap", dropped)
    todo = new_urls(urls, state)
    host = cfg.base_url.split("://", 1)[1]
    sent = 0
    for i in range(0, len(todo), BATCH):
        chunk = todo[i : i + BATCH]
        body = {"host": host, "key": cfg.indexnow.key, "keyLocation": f"{cfg.base_url}/{cfg.indexnow.key}.txt", "urlList": chunk}
        response = httpx.post(ENDPOINT, json=body, timeout=cfg.indexnow.timeout_seconds)
        if response.status_code not in (200, 202):  # 403: key file not reachable yet, 422: URL off-host
            log.warning("indexnow: %s refused %d URLs: %s", response.status_code, len(chunk), response.text[:200])
            break
        state.parent.mkdir(parents=True, exist_ok=True)
        with state.open("a", encoding="utf-8") as f:
            f.write("\n".join(chunk) + "\n")
        sent += len(chunk)
    log.info("indexnow: sent %d new URLs (%d known)", sent, len(urls) - len(todo))
    return sent


if __name__ == "__main__":  # self-check: only unseen URLs, in order, without duplicates
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp) / "sent.txt"
        state.write_text("https://a/1\nhttps://a/2\n", encoding="utf-8")
        assert new_urls(["https://a/2", "https://a/3", "https://a/1", "https://a/3"], state) == ["https://a/3"]
        assert new_urls(["https://a/9"], Path(tmp) / "missing.txt") == ["https://a/9"]
        assert prune(["https://a/2", "https://a/3"], state) == 1  # a/1 left the sitemap
        assert state.read_text(encoding="utf-8").split() == ["https://a/2"]
        assert prune(["https://a/2"], state) == 0
    print("ok")
