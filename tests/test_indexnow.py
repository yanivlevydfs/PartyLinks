"""IndexNow: the sitemap read runs in a long read session (the 2-minute cut-off cancelled it, 30.11.2026)."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from partylinks import indexnow, seo
from partylinks.config import Settings


class _Db:
    def __init__(self) -> None:
        self.long_reads = 0

    @contextmanager
    def long_read(self) -> Generator[object]:
        self.long_reads += 1
        yield object()

    def session(self, **_: Any) -> Any:
        raise AssertionError("the sitemap read must not use a short session")


def test_submit_reads_the_sitemap_in_a_long_read_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings()
    settings.site.base_url = "https://spotx.example"
    settings.site.indexnow.key = "k"
    settings.site.indexnow.state_file = str(tmp_path / "sent.txt")
    monkeypatch.setattr(seo, "sitemap_urls", lambda session, cfg: [])
    db = _Db()
    assert indexnow.submit(settings, db) == 0  # type: ignore[arg-type]
    assert db.long_reads == 1
