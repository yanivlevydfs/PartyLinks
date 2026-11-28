"""Artist profile photos stored here, never hotlinked (partylinks.artist_photos)."""

from __future__ import annotations

import asyncio
import io
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import update

from partylinks import artist_photos
from partylinks.api import create_app
from partylinks.artistdb import ArtistBook, lineup_images, photo_path, shown_image
from partylinks.artists import ArtistProfile
from partylinks.config import HttpSettings
from partylinks.db import EventRow
from partylinks.media import MediaStore
from tests.test_storage_api import event, seed, settings_for


def _jpeg() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (1200, 800), (200, 30, 90)).save(out, "JPEG")
    return out.getvalue()


def test_the_site_shows_the_stored_copy_never_a_failed_link() -> None:
    url = "https://airdrop.co.il/a.jpg"
    assert shown_image("astrix", url, None, stored=False) is None  # not stored yet: never the site's URL
    assert shown_image("astrix", url, url, stored=False) is None  # failed: an event picture instead
    assert shown_image("astrix", url, url, stored=True) == "/artist-photos/astrix.webp"
    assert shown_image("astrix", "https://x/new.jpg", url, stored=True) == "/artist-photos/astrix.webp"
    assert photo_path("asher swissa") == "/artist-photos/asher%20swissa.webp"


def test_photos_are_downloaded_after_a_run_and_served(tmp_path: Path, monkeypatch) -> None:
    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [event("a", future), event("b", future, country="DE")])
    with db.session() as session:  # the lineups as saved (enrichment keeps only names it knows)
        session.execute(update(EventRow).where(EventRow.id == "test:a").values(lineup=["ASTRIX", "Asher Swissa"]))
        session.execute(update(EventRow).where(EventRow.id == "test:b").values(lineup=["Abroad DJ"]))
    book = ArtistBook(db)
    book.save_profiles([
        ArtistProfile("ASTRIX", "airdrop", image_url="https://airdrop.co.il/astrix.webp"),
        ArtistProfile("Asher Swissa", "airdrop", image_url="https://airdrop.co.il/asher.jpg"),
        ArtistProfile("Abroad DJ", "airdrop", image_url="https://airdrop.co.il/abroad.jpg"),
        ArtistProfile("Other Site", "dice", image_url="https://dice/other.jpg"),
    ])  # fmt: skip
    jpeg = _jpeg()
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        if "asher" in str(request.url):
            return httpx.Response(200, content=jpeg, headers={"content-type": "image/jpeg"})
        return httpx.Response(403)

    monkeypatch.setattr(
        MediaStore, "client", staticmethod(lambda http: httpx.AsyncClient(transport=httpx.MockTransport(answer)))
    )
    media = MediaStore(settings.media, db)
    try:
        result = asyncio.run(artist_photos.download(book, media, db, settings.media, "airdrop", [], HttpSettings()))
    finally:
        media.stop()
    # Israel only: the abroad artist and the other site's artist are not fetched.
    assert result == (1, 1)
    assert sorted(asked) == ["https://airdrop.co.il/asher.jpg", "https://airdrop.co.il/astrix.webp"]

    profiles = book.profiles()
    assert profiles["asher swissa"].image_url == "/artist-photos/asher%20swissa.webp"
    assert profiles["astrix"].image_url is None  # the index falls back to an event picture
    assert profiles["abroad dj"].image_url is None  # not downloaded (abroad): never the site's URL
    with db.session(write=False) as session:
        assert lineup_images(session, ["ASTRIX", "Asher Swissa"]) == {
            "Asher Swissa": "/artist-photos/asher%20swissa.webp"
        }

    # Done: the next run fetches nothing again (the failure waits for retry_failed_after_hours).
    asked.clear()
    media = MediaStore(settings.media, db)
    try:
        assert asyncio.run(artist_photos.download(book, media, db, settings.media, "airdrop", [], HttpSettings())) == (
            0,
            0,
        )
    finally:
        media.stop()
    assert asked == []

    with TestClient(create_app(settings, start_scheduler=False)) as client:
        photo = client.get("/artist-photos/asher%20swissa.webp")
        assert photo.status_code == 200 and photo.headers["content-type"] == "image/webp"
        with Image.open(io.BytesIO(photo.content)) as im:
            assert im.format == "WEBP" and im.width == settings.media.artist_photo_width
        assert client.get("/artist-photos/astrix.webp").status_code in (404, 410)  # failed: none stored


def test_an_event_picture_stands_in_only_for_an_artist_its_title_names(tmp_path: Path) -> None:
    """A conference's speakers, a trio's sideman: their lineup name is not the event's picture (Aslan, Assaf)."""
    import json
    from types import SimpleNamespace

    from partylinks.db import ImageRow
    from partylinks.facet_list.routes import pictures_body

    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(
        settings, [event("a", future, title="ASTRIX all night long"), event("b", future, title="Adi Gigi - Trio Live")]
    )
    with db.session() as session:
        session.execute(update(EventRow).where(EventRow.id == "test:a").values(lineup=["ASTRIX", "Aslan"]))
        session.execute(update(EventRow).where(EventRow.id == "test:b").values(lineup=["Assaf"]))
        for image in session.query(ImageRow):
            image.data, image.content_type, image.downloaded_at = b"\x89PNG", "image/png", datetime.now(UTC)
        ids = {i.event_id: i.id for i in session.query(ImageRow)}
    found = json.loads(pictures_body(SimpleNamespace(db=db)))["a"]
    assert found == {"astrix": f"/images/{ids['test:a']}/640.webp"}
