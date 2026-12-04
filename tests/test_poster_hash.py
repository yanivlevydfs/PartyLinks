"""A poster's fingerprint (pHash): imagehash's own value without numpy, stable across resizing and re-encoding,
stored with the picture and backfilled in batches, read by the dedup only when its poster rule is on."""

from __future__ import annotations

import io
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from sqlalchemy import select

from partylinks.config import MediaSettings, Settings
from partylinks.db import Database, EventRow, ImageRow, upsert_events
from partylinks.dedup import Deduplicator
from partylinks.media import MediaStore
from partylinks.models import ScrapedEvent
from partylinks.poster_hash import backfill, distance, phash, phash_bytes, phash_file


def _poster(seed: int, size: tuple[int, int] = (600, 840)) -> Image.Image:
    rng = random.Random(seed)
    im = Image.new("RGB", size, tuple(rng.randrange(256) for _ in range(3)))
    draw = ImageDraw.Draw(im)
    for _ in range(25):
        x, y = rng.randrange(size[0]), rng.randrange(size[1])
        box = (x, y, x + rng.randrange(20, 300), y + rng.randrange(20, 300))
        draw.ellipse(box, fill=tuple(rng.randrange(256) for _ in range(3)))
    return im


def _png(im: Image.Image) -> bytes:
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def test_the_hash_is_imagehash_phash() -> None:
    imagehash = pytest.importorskip("imagehash")
    for seed in range(12):
        im = _poster(seed, (100 + 37 * seed, 900 - 41 * seed))
        assert phash(im) == str(imagehash.phash(im))


def test_one_flyer_resized_and_recompressed_stays_close_another_flyer_does_not() -> None:
    flyer = _poster(1)
    small = io.BytesIO()
    flyer.resize((300, 420)).save(small, "JPEG", quality=60)
    assert distance(phash(flyer), phash_bytes(small.getvalue())) <= 6
    assert distance(phash(flyer), phash(_poster(2))) > 12
    assert phash_bytes(b"not a picture") == ""


def test_a_stored_picture_gets_its_hash_from_its_small_copy(tmp_path: Path) -> None:
    store = MediaStore(MediaSettings(directory=tmp_path), db=None)  # type: ignore[arg-type]
    value = store._store("src/a.png", _png(_poster(3)))
    assert len(value) == 16 and value == phash_file(tmp_path / "src/a.png.640.webp")
    assert store._store("src/a.png", _png(_poster(3))) == value  # the same flyer again: its copies are there


def test_backfill_hashes_stored_pictures_once_and_the_dedup_reads_them(tmp_path: Path) -> None:
    settings = Settings(scheduler={"enabled": False}, media={"directory": str(tmp_path)})
    db = Database(settings.database.url)
    db.create_schema()
    store = MediaStore(settings.media, db)
    store._write("src/a.png", _png(_poster(4)))
    start = datetime.now(UTC).replace(microsecond=0) + timedelta(days=2)
    event = ScrapedEvent(
        source="src", source_event_id="1", url="https://src.example/1", title="אוזן על פטיפון", start_at=start
    )
    with db.session() as s:
        upsert_events(s, [event])
        now = datetime.now(UTC)
        s.add_all([
            ImageRow(event_id="src:1", position=0, url="https://src.example/a.png", local_path="src/a.png", downloaded_at=now),
            ImageRow(event_id="src:1", position=1, url="https://src.example/gone.png", local_path="src/gone.png", downloaded_at=now),
            ImageRow(event_id="src:1", position=2, url="https://src.example/later.png"),  # not stored yet
        ])  # fmt: skip
    assert backfill(db, store, batch=1, pause=0) == 2
    assert backfill(db, store, batch=1, pause=0) == 0  # once: a vanished file gets "" and is not read again
    with db.session() as s:
        hashes = dict(s.execute(select(ImageRow.url, ImageRow.poster_hash)).all())
        assert hashes["https://src.example/gone.png"] == "" and hashes["https://src.example/later.png"] is None
        stored = hashes["https://src.example/a.png"]
        assert stored is not None and len(stored) == 16
        off = Deduplicator(settings.dedup).read(s)
        on = Deduplicator(settings.dedup.model_copy(update={"poster_match": True})).read(s)
        assert s.scalar(select(EventRow.id)) == "src:1"
    assert off.posters == {} and on.posters == {"src:1": stored}


def test_the_dedup_reads_each_coming_events_first_real_picture(tmp_path: Path) -> None:
    """Its first downloaded picture that is no site logo, as the event page shows; past days not at all."""
    settings = Settings(scheduler={"enabled": False}, media={"directory": str(tmp_path)})
    db = Database(settings.database.url)
    db.create_schema()
    soon = datetime.now(UTC).replace(microsecond=0) + timedelta(days=2)
    events = [
        ScrapedEvent(
            source="src", source_event_id=n, url=f"https://src.example/{n}", title="אוזן על פטיפון", start_at=at
        )
        for n, at in (("1", soon), ("2", soon - timedelta(days=30)))
    ]
    with db.session() as s:
        upsert_events(s, events)
        for row in s.scalars(select(EventRow)):
            row.local_date = row.start_at.date() if row.start_at else None  # enrichment's
        now = datetime.now(UTC)
        s.add_all([
            ImageRow(event_id="src:1", position=0, url="https://src.example/favicon.ico", downloaded_at=now, poster_hash="1" * 16),
            ImageRow(event_id="src:1", position=1, url="https://src.example/gone.png", poster_hash="2" * 16),  # refetching
            ImageRow(event_id="src:1", position=2, url="https://src.example/a.png", downloaded_at=now, poster_hash="3" * 16),
            ImageRow(event_id="src:2", position=0, url="https://src.example/b.png", downloaded_at=now, poster_hash="4" * 16),
        ])  # fmt: skip
    with db.session(write=False) as s:
        on = Deduplicator(settings.dedup.model_copy(update={"poster_match": True})).read(s)
    assert on.posters == {"src:1": "3" * 16}


def test_a_jpegs_hash_is_imagehash_phash_of_the_whole_picture() -> None:
    """No reduced JPEG decode: the bytes' hash is imagehash.phash of the picture as decoded."""
    imagehash = pytest.importorskip("imagehash")
    for seed in range(6):
        out = io.BytesIO()
        _poster(seed, (1200 - 90 * seed, 1600)).save(out, "JPEG", quality=85)
        with Image.open(io.BytesIO(out.getvalue())) as im:
            assert phash_bytes(out.getvalue()) == str(imagehash.phash(im))


def test_a_picture_queued_to_download_again_loses_its_hash(tmp_path: Path) -> None:
    """MediaStore._refetch clears the stored file's row; its old fingerprint goes with it."""
    settings = Settings(scheduler={"enabled": False}, media={"directory": str(tmp_path)})
    db = Database(settings.database.url)
    db.create_schema()
    store = MediaStore(settings.media, db)
    start = datetime.now(UTC).replace(microsecond=0) + timedelta(days=2)
    event = ScrapedEvent(source="src", source_event_id="1", url="https://src.example/1", title="אדום", start_at=start)
    with db.session() as s:
        upsert_events(s, [event])
        s.add(ImageRow(event_id="src:1", position=0, url="https://src.example/a.png", local_path="src/a.png",
                       downloaded_at=datetime.now(UTC), poster_hash="e990126ee47b8967"))  # fmt: skip
    store._refetch(["src/a.png"])
    with db.session(write=False) as s:
        row = s.scalars(select(ImageRow)).one()
        assert row.downloaded_at is None and row.poster_hash is None
