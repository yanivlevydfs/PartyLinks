"""Artist profile photos, stored here (``artist_profiles.photo``, one WebP) and served at
``/artist-photos/<key>.webp``.

Profiles carry the ticket site's picture URL. Shown as is, Israeli sites (airdrop, Mevalim, Gray Club,
Eventer...) refuse browsers abroad and the artists index drew a letter instead (ASTRIX, Asher Swissa, Nov
2026). After each source's run its profiles' pictures are downloaded with that source's own client (its proxy):
a stored photo is shown, a failed one is not (the index then shows one of the artist's event pictures,
``facet_list.pictures_body``), and so is one not tried yet: never the site's URL (artistdb.shown_image).
"""

from __future__ import annotations

import asyncio
import logging
import time
import weakref
from collections.abc import Callable, Iterable

import httpx
from sqlalchemy import select

from partylinks.artistdb import ArtistBook
from partylinks.config import HttpSettings, MediaSettings
from partylinks.db import Database, EventRow, upcoming_filter
from partylinks.media import MediaStore
from partylinks.venue_profiles import to_webp

log = logging.getLogger(__name__)

CHUNK = 50  # downloads saved together


KEYS_MAX_AGE_S = 900.0  # israel_lineup_keys: one query per 15 minutes, not one per source run
_keys_cache: weakref.WeakKeyDictionary[Database, tuple[float, set[str]]] = weakref.WeakKeyDictionary()


def israel_lineup_keys(db: Database) -> set[str]:
    """Casefolded lineup names of the upcoming events in Israel."""
    if (hit := _keys_cache.get(db)) and time.monotonic() - hit[0] < KEYS_MAX_AGE_S:
        return hit[1]
    keys = _israel_lineup_keys(db)
    _keys_cache[db] = (time.monotonic(), keys)
    return keys


def _israel_lineup_keys(db: Database) -> set[str]:
    with db.session(write=False) as session:
        rows = session.execute(
            select(EventRow.lineup).where(
                upcoming_filter(),
                EventRow.is_primary.is_(True),
                EventRow.country.is_(None),
                EventRow.lineup.is_not(None),
            )
        ).all()
    return {str(n).strip().casefold() for (lineup,) in rows for n in lineup or [] if n and str(n).strip()}


async def download(
    book: ArtistBook,
    media: MediaStore,
    db: Database,
    settings: MediaSettings,
    source: str,
    names: Iterable[str],
    http: HttpSettings,
    progress: Callable[[], None] = lambda: None,
) -> tuple[int, int]:
    """Store the photos of ``source``'s profiles (and of the artists its run named). Returns (stored, failed)."""
    pending = await asyncio.to_thread(book.pending_photos, source, list(names), media.retry_after, None)
    if pending and settings.artist_photos_israel_only:  # the lineups only when there is something to filter
        wanted = await asyncio.to_thread(israel_lineup_keys, db)
        pending = [(k, u) for k, u in pending if k in wanted]
    pending = pending[: settings.artist_photos_per_run]
    if not pending:
        return 0, 0
    semaphore = asyncio.Semaphore(http.concurrency)
    stored = failed = 0

    async def one(client: httpx.AsyncClient, key: str, url: str) -> tuple[str, str, bytes | None]:
        async with semaphore:
            try:
                data, _ = await media.fetch(client, url)
            except Exception as exc:  # noqa: BLE001 - recorded; the site shows an event picture instead
                log.debug("artist photo %s (%s): %s", key, url, exc)
                return key, url, None
        webp = await asyncio.to_thread(to_webp, data, settings.webp_quality, settings.artist_photo_width)
        return key, url, webp

    async with media.client(http) as client:
        for start in range(0, len(pending), CHUNK):
            results = await asyncio.gather(*(one(client, k, u) for k, u in pending[start : start + CHUNK]))
            await asyncio.to_thread(book.save_photos, list(results))
            ok = sum(1 for r in results if r[2] is not None)
            stored, failed = stored + ok, failed + len(results) - ok
            progress()
    log.info("%s artist photos: %d stored, %d failed", source, stored, failed)
    return stored, failed
