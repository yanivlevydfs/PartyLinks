"""A poster's fingerprint: the perceptual hash (pHash) of an event's stored artwork.

Two sites' copies of one party carry one flyer, re-encoded, resized or a little cropped; its pHash stays within a few
bits. The value is ``imagehash.phash``'s (64 bits, 16 hex characters), computed without numpy and scipy: a 32 x 32
greyscale picture and the 8 x 8 lowest frequencies of its DCT are a few thousand multiplications, and the two
libraries would add ~100 MB to the image and to the worker's memory (tests/test_poster_hash.py checks it against
imagehash itself).

Stored once per picture (``event_images.poster_hash``) when it is stored (``MediaStore._store``), from the 640 px
WebP copy, so a backfill (``backfill``) reads the very same file. Used by the dedup's poster rule
(``dedup.poster_match``, off by default; docs/dedup.md).
"""

from __future__ import annotations

import io
import logging
import math
import time
from pathlib import Path

from PIL import Image
from sqlalchemy import select

log = logging.getLogger(__name__)

_SIZE = 32  # imagehash.phash: hash_size 8 x highfreq_factor 4
_LOW = 8
# DCT-II (scipy.fftpack.dct, type 2, unnormalized): 2 * sum x[n] cos(pi k (2n + 1) / 2N), only the 8 lowest k.
_COS = [[2 * math.cos(math.pi * k * (2 * n + 1) / (2 * _SIZE)) for n in range(_SIZE)] for k in range(_LOW)]


def phash(image: Image.Image) -> str:
    """imagehash.phash(image) as its 16 hex characters."""
    small = image.convert("L").resize((_SIZE, _SIZE), Image.Resampling.LANCZOS)
    px = small.tobytes()  # one byte per pixel (mode L)
    rows = [px[r * _SIZE : (r + 1) * _SIZE] for r in range(_SIZE)]
    # Along the columns (axis 0) first, then along the rows (axis 1), as imagehash does.
    cols = [[sum(c * rows[n][j] for n, c in enumerate(_COS[k])) for j in range(_SIZE)] for k in range(_LOW)]
    low = [sum(c * cols[i][n] for n, c in enumerate(_COS[k])) for i in range(_LOW) for k in range(_LOW)]
    ordered = sorted(low)
    median = (ordered[31] + ordered[32]) / 2
    bits = 0
    for value in low:
        bits = bits << 1 | (value > median)
    return f"{bits:016x}"


def phash_file(path: Path) -> str | None:
    """The file's pHash; None when it is missing or no picture."""
    try:
        with Image.open(path) as im:
            im.draft("L", (_SIZE * 4, _SIZE * 4))  # a JPEG decodes at a fraction of its size
            if getattr(im, "is_animated", False):
                im.seek(0)
            return phash(im)
    except Exception:  # noqa: BLE001 - a broken or vanished file has no fingerprint
        return None


def phash_bytes(data: bytes) -> str:
    """The picture's pHash from its bytes (database storage); "" when they are no picture."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.draft("L", (_SIZE * 4, _SIZE * 4))
            return phash(im)
    except Exception:  # noqa: BLE001 - not a picture: no fingerprint
        return ""


def distance(a: str, b: str) -> int:
    """Bits that differ between two hashes (Hamming distance)."""
    return (int(a, 16) ^ int(b, 16)).bit_count()


def backfill(db: object, store: object, batch: int = 200, limit: int | None = None, pause: float = 1.0) -> int:
    """Hash stored pictures that have no hash yet, ``batch`` at a time with a ``pause`` between batches (a light,
    stoppable job: one small decode per picture, one short write per batch). Returns how many it hashed.
    A picture whose file is gone gets "" (no fingerprint), so it is not read again."""
    from partylinks.db import ImageRow, bulk_update_by_id  # local: db imports nothing from here
    from partylinks.media import VARIANT_WIDTHS, variant_path

    done, last_id = 0, 0
    while limit is None or done < limit:
        size = batch if limit is None else min(batch, limit - done)
        with db.session(write=False) as session:  # type: ignore[attr-defined]
            rows = session.execute(
                select(ImageRow.id, ImageRow.local_path)
                .where(
                    ImageRow.id > last_id, ImageRow.downloaded_at.is_not(None), ImageRow.local_path.is_not(None),
                    ImageRow.poster_hash.is_(None),
                )
                .order_by(ImageRow.id)
                .limit(size)
            ).all()  # fmt: skip
        if not rows:
            break
        last_id = rows[-1].id
        updates = []
        for row in rows:
            copy = store.path_for(variant_path(row.local_path, VARIANT_WIDTHS[0]))  # type: ignore[attr-defined]
            original = store.path_for(row.local_path)  # type: ignore[attr-defined]
            value = phash_file(copy) if copy.is_file() else phash_file(original)
            updates.append({"id": row.id, "poster_hash": value or ""})
        with db.session() as session:  # type: ignore[attr-defined]
            bulk_update_by_id(session, ImageRow, updates)
        done += len(rows)
        log.info("poster hashes: %d pictures so far", done)
        if pause:
            time.sleep(pause)
    return done
