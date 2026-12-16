"""A page from before a deploy still finds its scripts (16.12.2026: Googlebot got 410 for them)."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from partylinks import api, old_assets
from tests.test_storage_api import settings_for


def _build(site: Path, name: str) -> None:
    """A deploy: web/dist with this version's script alone."""
    assets = site / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    for old in assets.iterdir():
        old.unlink()
    (assets / name).write_text(f"// {name}", encoding="utf-8")
    (site / "index.html").write_text("<html><head></head><body><div id='root'></div></body></html>", encoding="utf-8")


def test_an_earlier_versions_script_is_served_after_a_deploy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    site, kept = tmp_path / "dist", tmp_path / "old"
    monkeypatch.setattr(api, "SITE", site)
    settings = settings_for(tmp_path)
    settings.api.old_assets_dir = str(kept)
    _build(site, "index-one.js")
    assert old_assets.keep(site / "assets", kept, 30) == 1
    _build(site, "index-two.js")
    (kept / ".index-half.js.1").write_text("half", encoding="utf-8")
    (tmp_path / "secret.js").write_text("secret", encoding="utf-8")
    with TestClient(api.create_app(settings, start_scheduler=False)) as client:
        for name in ("index-one.js", "index-two.js"):
            found = client.get(f"/assets/{name}")
            assert (
                found.status_code == 200
                and found.text == f"// {name}"
                and "javascript" in found.headers["content-type"]
            )
            assert "immutable" in found.headers["cache-control"]
        for path in (
            "/assets/index-never.js",
            "/assets/.index-half.js.1",
            "/assets/..%2Fsecret.js",
            "/index-one.js",
            "/assets/",
        ):
            gone = client.get(path)
            assert gone.status_code == 410 and "secret" not in gone.text, path


def test_files_no_version_has_had_for_a_month_are_deleted(tmp_path: Path) -> None:
    site, kept = tmp_path / "dist", tmp_path / "old"
    _build(site, "index-one.js")
    old_assets.keep(site / "assets", kept, 30)
    long_ago = time.time() - 31 * 86400
    (kept / "index-old.js").write_text("", encoding="utf-8")
    for name in ("index-one.js", "index-old.js"):
        os.utime(kept / name, (long_ago, long_ago))
    assert old_assets.keep(site / "assets", kept, 30) == 0  # the running version's file stays, whatever its age
    assert [f.name for f in kept.iterdir()] == ["index-one.js"]


def test_without_a_built_site_nothing_happens(tmp_path: Path) -> None:
    assert old_assets.keep(tmp_path / "none", tmp_path / "old", 30) == 0 and not (tmp_path / "old").exists()
