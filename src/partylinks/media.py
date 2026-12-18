"""Event artwork storage: downloads the images referenced by ``event_images``.

Storage is configurable: image bytes in the ``event_images.data`` column, or files
under ``<media.directory>/<source>/<sha1(url)>.<ext>``. Either way the API serves
them at ``/images/{id}``. Each source downloads with its own client after its own
run, so artwork fetching stays isolated per source like scraping.

Every stored file becomes two resized WebP copies, ``<file>.640.webp`` (cards) and
``<file>.960.webp`` (the event page), served at ``/images/{id}/{width}.webp``, and the original
is deleted: ``/images/{id}`` then serves the 960 copy. Animations become animated WebP. Only a
picture that can't be converted (too many pixels to decode, unreadable) keeps its original. Copies
are made when the file is stored (every source goes through ``_store``); ``build_missing_variants``
converts the files stored before and downloads again stored rows whose files are gone. Copies
1280 wide (before 2026-11-23: 11 GB of the 17 GB volume) are shrunk to 960 by ``shrink_legacy_copies``
and served until then.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import logging
import mimetypes
import os
import re
import socket
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageFile, ImageOps, ImageSequence, UnidentifiedImageError
from pillow_heif import register_heif_opener
from sqlalchemy import or_, select, update

from partylinks.community.models import CommunityUploadRow
from partylinks.config import HttpSettings, MediaSettings, get_settings, project_path
from partylinks.db import Database, EventRow, ImageRow, bulk_update_by_id, utcnow, with_db_retry
from partylinks.poster_hash import phash_bytes, phash_file


async def _public_host(request: httpx.Request) -> None:
    """A picture's address comes from another site: never a host inside our network (loopback, the private
    network, link-local, Railway's *.railway.internal), redirects included (every hop passes here). Security
    audit 5.12.2026: a hostile source could make the worker GET internal services. An address that does not
    resolve here is left to fail on its own (the source's proxy may still reach it); placeinfo/refresh.py
    checks a website's address the same way."""
    host = request.url.host
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, request.url.port or 443, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError):
        return
    if not all(ipaddress.ip_address(str(i[4][0]).split("%")[0]).is_global for i in infos):
        raise httpx.RequestError(f"not a public host: {host}", request=request)


_BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
log = logging.getLogger(__name__)


_SIGNATURES = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)


def sniff_image_type(data: bytes) -> str | None:
    """Detect the image format from its magic bytes."""
    for signature, mime in _SIGNATURES:
        if data.startswith(signature):
            return mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[4:12] in (b"ftypavif", b"ftypavis"):
        return "image/avif"
    if data[4:8] == b"ftyp" and data[8:12] in _HEIF_BRANDS:  # iPhone photos; posh labels them image/jpeg
        return "image/heic"
    return None


_HEIF_BRANDS = (b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1")


PERSIST_CHUNK = 50
VARIANT_WIDTHS = (640, 960)  # cards (296px wide on desktop, 166px at 3x on phones) / event page (420px, 2x)
# The event page's copy used to be 1280 wide (2.2x the bytes of 960): such a file stands in for the 960 copy
# until shrink_legacy_copies replaces it, and /images/{id}/1280.webp (old pages, mails) serves the 960 one.
LEGACY_WIDTHS = (1280,)
# media.max_pixels (bigger pictures are not resized, the original is served) replaces PIL's own guard (warn past ~89M pixels, raise past ~179M): that one fires on open and
# filled the log, while make_variants reads only the header before the check below. PIL is used nowhere else.
Image.MAX_IMAGE_PIXELS = None
# A JPEG missing its last few bytes (movieland's end 1-93 bytes short) shows fine in a browser: decode it
# the same way. Only a file that isn't a picture at all is refused (see readable()).
ImageFile.LOAD_TRUNCATED_IMAGES = True  # pyrefly: ignore[bad-assignment]  (Pillow's stub types it Literal[False])
register_heif_opener()  # HEIC / HEIF open like any other picture (pillow-heif)
_ALPHA_MODES = ("RGBA", "LA", "PA")
mimetypes.add_type("image/heic", ".heic")
# Python 3.12 has no .webp type: the site's static WebP files (the /partners video poster) went out as
# application/octet-stream with nosniff, and a browser may refuse to draw that as an image.
mimetypes.add_type("image/webp", ".webp")


def variant_path(relative: str, width: int) -> str:
    """``goout/ab12.jpg`` -> ``goout/ab12.jpg.640.webp``: named after the file, so shared files share copies."""
    return f"{relative}.{width}.webp"


def has_variants(path: Path) -> bool:
    return all(path.with_name(variant_path(path.name, w)).is_file() for w in VARIANT_WIDTHS)


def _animated(im: Image.Image) -> bool:
    # MPO (a phone's JPEG with a depth / preview frame) says it is animated: it is one photo.
    return bool(getattr(im, "is_animated", False)) and im.format != "MPO"


def _upright(im: Image.Image) -> Image.Image:
    """The picture turned as its EXIF orientation says; as stored when its EXIF is broken: an APP1 block without
    the TIFF header ("not a TIFF file", mugics / tarbut posters, 18.12.2026) names no orientation, and Pillow's
    getexif raised on it, so the picture never got its WebP copies."""
    try:
        return ImageOps.exif_transpose(im)
    except SyntaxError:
        return im


def make_variants(path: Path, quality: int, targets: dict[int, Path] | None = None) -> bool:
    """Write the resized WebP copies of ``path`` beside it (animated WebP for an animation), or to
    ``targets`` (width -> file). Returns False (the original stays the only version) for pictures too
    big to decode or unreadable; never raises."""
    max_pixels = get_settings().media.max_pixels
    targets = targets or {w: path.with_name(variant_path(path.name, w)) for w in VARIANT_WIDTHS}
    biggest = max(targets)
    try:
        with Image.open(path) as im:
            im.draft(im.mode, (biggest, biggest))  # JPEG: decode at 1/2-1/8 scale, still >= the biggest copy
            animated = _animated(im)
            frames = im.n_frames if animated else 1  # pyrefly: ignore[missing-attribute]
            if im.width * im.height * frames > max_pixels:  # after draft: a huge JPEG decodes small
                return False
            # A CMYK profile would be wrong once converted to RGB.
            icc = im.info.get("icc_profile") if im.mode in ("RGB", "RGBA") else None
            durations: list[int] = []
            loop = 0
            if animated:
                pictures = [f.convert("RGBA") for f in ImageSequence.Iterator(im)]
                durations = [f.info.get("duration", 100) for f in ImageSequence.Iterator(im)]
                loop = im.info.get("loop", 0)
            else:
                alpha = im.mode in _ALPHA_MODES or (im.mode == "P" and "transparency" in im.info)
                pictures = [_upright(im).convert("RGBA" if alpha else "RGB")]
        for width, target in targets.items():
            copies = []
            for picture in pictures:
                copy = picture.copy()
                copy.thumbnail((width, width * 4), Image.Resampling.LANCZOS)  # never upscales; tall posters stay whole
                copies.append(copy)
            tmp = target.with_name(f"{target.name}.{os.getpid()}-{threading.get_ident()}.tmp")
            if animated:
                copies[0].save(tmp, "WEBP", quality=quality, method=4, save_all=True, append_images=copies[1:],
                               duration=durations, loop=loop)  # fmt: skip
            else:
                copies[0].save(tmp, "WEBP", quality=quality, method=4, icc_profile=icc)
            os.replace(tmp, target)  # atomic: a request never reads a half-written copy
        return True
    except FileNotFoundError:
        # The same URL downloaded twice at once: the other copy was already found unreadable and deleted.
        return False
    except UnidentifiedImageError:
        # Not a picture after all (a cut-off or empty body through a proxy: img.makore.app via the VPN,
        # 2026-11-17). The caller deletes it and downloads it again after the cooldown: no warning.
        log.debug("artwork copies of %s: not a readable image, fetched again later", path)
        return False
    except Exception as exc:  # noqa: BLE001 - a broken picture keeps its original only
        log.warning("artwork copies of %s failed: %s: %s", path, type(exc).__name__, exc)
        return False


def readable(path: Path) -> bool:
    """Whether the picture decodes: a cut-off download passes the header sniff but not this."""
    try:
        with Image.open(path) as im:
            if not getattr(im, "is_animated", False) and im.width * im.height <= get_settings().media.max_pixels:
                im.load()
        return True
    except Exception:  # noqa: BLE001 - any decode error means unreadable
        return False


def webp_only(path: Path, quality: int) -> bool:
    """Make the WebP copies of ``path`` (unless they exist) and delete the original. A picture that
    can't be converted keeps its original and returns False."""
    if not (has_variants(path) or make_variants(path, quality)):
        return False
    path.unlink(missing_ok=True)
    return True


def _relative_path(source: str, url: str, content_type: str) -> str:
    """``<source>/<sha1(url)>.<ext>``: files are named by URL, so listings sharing a flyer share its file."""
    extension = mimetypes.guess_extension(content_type) or Path(httpx.URL(url).path).suffix or ".img"
    return f"{source}/{hashlib.sha1(url.encode()).hexdigest()}{extension}"


def _chunks[X](items: list[X], size: int) -> Iterable[list[X]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]



def _throttled(error: str) -> bool:
    """A download error that means "slow down", not a broken picture: 429 / 503 from the image host."""
    return bool(re.search(r"\b(?:429|503)\b", error))


class MediaStore:
    def __init__(self, settings: MediaSettings, db: Database) -> None:
        self.settings = settings
        self.db = db
        self.root = project_path(settings.directory)
        self.retry_after = timedelta(hours=settings.retry_failed_after_hours)
        self._stop = threading.Event()
        # Resizing a big PNG takes ~200MB: at most this many at once across scrapes and the backfill.
        self._converting = threading.Semaphore(max(1, settings.variant_threads))

    def stop(self) -> None:
        """Make a running ``build_missing_variants`` return after its current files (shutdown)."""
        self._stop.set()

    def path_for(self, relative: str) -> Path:
        return self.root / relative

    def big_copy(self, relative: str) -> Path:
        """The event page's copy of ``relative``: the 960 one, or a 1280 one not shrunk yet."""
        path = self.path_for(variant_path(relative, VARIANT_WIDTHS[-1]))
        if not path.is_file():
            for width in LEGACY_WIDTHS:
                if (old := self.path_for(variant_path(relative, width))).is_file():
                    return old
        return path

    def copy_path(self, relative: str, width: int) -> Path:
        return self.big_copy(relative) if width == VARIANT_WIDTHS[-1] else self.path_for(variant_path(relative, width))

    def delete_files(self, relative_paths: Iterable[str | None]) -> int:
        """Delete artwork files no image row still references.

        Files are named by URL, so recurring flyers and per-promoter listings share one
        file; deleting it for one purged event must not break the others. A picture a user sent
        (community_uploads) is theirs until its row goes: never deleted with a listing.
        """
        candidates: list[str] = sorted({p for p in relative_paths if p is not None and p})
        if not candidates:
            return 0
        with self.db.session(write=False) as session:
            still_used = {
                p
                for chunk in _chunks(candidates, 500)
                for p in session.scalars(select(ImageRow.local_path).where(ImageRow.local_path.in_(chunk)))
            }
            still_used |= {
                p
                for chunk in _chunks(candidates, 500)
                for p in session.scalars(
                    select(CommunityUploadRow.local_path).where(CommunityUploadRow.local_path.in_(chunk))
                )
            }
        removed = 0
        for relative in (p for p in candidates if p not in still_used):
            try:
                self.path_for(relative).unlink(missing_ok=True)
                for width in VARIANT_WIDTHS + LEGACY_WIDTHS:
                    self.path_for(variant_path(relative, width)).unlink(missing_ok=True)
                removed += 1
            except OSError as exc:
                log.warning("could not delete %s: %s", relative, exc)
        return removed

    def sweep_orphans(self, dry_run: bool = False, min_age_seconds: float = 3600) -> dict[str, Any]:
        """Delete every file under the media directory that no image row claims (its ``local_path``
        or one of that path's WebP copies): leftovers of crashes, earlier bugs or temp files.

        Guards: files modified in the last ``min_age_seconds`` are kept (a download writes its file
        before its row is saved; copies and temp files are being written), and nothing is deleted
        when the image table returns no stored file at all, so a DB problem can't wipe the folder.
        A failing query raises before anything is touched."""
        result: dict[str, Any] = {"dry_run": dry_run, "files": 0, "bytes": 0, "skipped": None}
        if not self.root.is_dir():
            return result
        # Every stored image (~330k rows): the 2-minute statement cut-off cancelled the sweep beside the running
        # sources (1.12.2026 15:07), so it reads in a long read session (read-only, no row locks).
        with self.db.long_read() as session:
            claimed_paths = {p for p in session.scalars(select(ImageRow.local_path).where(ImageRow.local_path.is_not(None))) if p is not None}
            uploads = set(session.scalars(select(CommunityUploadRow.local_path)))  # users' pictures, posted or not
        if not claimed_paths:
            result["skipped"] = "no stored image rows: refusing to sweep"
            log.warning("artwork sweep: %s", result["skipped"])
            return result
        # A 1280 copy is still claimed: until shrink_legacy_copies replaces it, it is the event page's picture.
        claimed_paths |= uploads
        claimed = claimed_paths | {variant_path(p, w) for p in claimed_paths for w in VARIANT_WIDTHS + LEGACY_WIDTHS}
        cutoff = time.time() - min_age_seconds
        for directory, _, names in os.walk(self.root):
            for name in names:
                path = Path(directory) / name
                if path.relative_to(self.root).as_posix() in claimed:
                    continue
                try:
                    stat = path.stat()
                    if stat.st_mtime > cutoff:  # being written, or its row not saved yet
                        continue
                    if not dry_run:
                        path.unlink()
                except FileNotFoundError:  # a temp copy renamed into place meanwhile
                    continue
                except OSError as exc:
                    log.warning("artwork sweep: could not remove %s: %s", path, exc)
                    continue
                result["files"] += 1
                result["bytes"] += stat.st_size
        log.debug(
            "artwork sweep%s: %d orphan files, %.1f MB %s",
            " (dry run)" if dry_run else "", result["files"], result["bytes"] / 1e6, "found" if dry_run else "removed",
        )
        return result

    async def download_pending(
        self, source: str, http: HttpSettings, progress: Callable[[], None] | None = None
    ) -> tuple[int, int]:
        """Download every not-yet-stored image of ``source`` in parallel, then persist
        all results with bulk updates. Returns (stored, failed). ``progress`` is called after each
        chunk: thousands of images are a live run, not a stuck one (the run's stall watchdog)."""
        pending = await asyncio.to_thread(self._pending, source)
        if not pending:
            return 0, 0
        semaphore = asyncio.Semaphore(http.concurrency)
        stored_count = failed_count = 0
        async with self.client(http) as client:
            # Chunks bound memory (BLOBs) and SQL parameters, and keep what finished if a later chunk fails.
            for chunk in _chunks(pending, PERSIST_CHUNK):
                results = await asyncio.gather(
                    *(self._download(client, semaphore, source, image_id, url) for image_id, url in chunk)
                )
                # Success rows carry error=None (to clear an earlier failure), so test the value.
                stored = [r for r in results if r.get("error") is None]
                failed = [r for r in results if r.get("error") is not None]
                # A "slow down" (429 / 503) is no broken picture: not recorded, so the next batch tries it again. It
                # was saved with error_at like a dead link and waited retry_failed_after_hours (6 h) on a drawn card.
                throttled = [r for r in failed if _throttled(r.get("error") or "")]
                failed = [r for r in failed if not _throttled(r.get("error") or "")]
                await asyncio.to_thread(with_db_retry, f"{source} artwork", lambda s=stored, f=failed: self._persist(s, f))
                stored_count, failed_count = stored_count + len(stored), failed_count + len(failed)
                if progress is not None:
                    progress()
                # The host says slow down: the rest wait for the next batch, not marked failed for hours
                # (posh, 2026-11-08: a 6,800-image backlog in one burst, 4,284 refused, kept as errors).
                if throttled:
                    log.debug("%s artwork: 429 from the image host, %d left for later", source, len(pending) - stored_count - failed_count)
                    break
        log.debug("%s artwork: %d stored, %d failed", source, stored_count, failed_count)
        return stored_count, failed_count

    @staticmethod
    def client(http: HttpSettings) -> httpx.AsyncClient:
        """A source's client for pictures (its proxy, its User-Agent)."""
        from partylinks.scrapers.base import _ImpersonatingTransport  # the scrapers' own transport

        # A source that speaks as Chrome (http.impersonate) fetches its artwork as Chrome too: Eventim Light's
        # Akamai refuses the images to Python's handshake just as it refuses the pages.
        speak_as = http.impersonate
        timeouts = (min(10.0, http.timeout_seconds), http.timeout_seconds)
        transport = _ImpersonatingTransport(speak_as, http.proxy, timeouts) if speak_as else None
        return httpx.AsyncClient(
            timeout=http.timeout_seconds, follow_redirects=True, proxy=None if speak_as else http.proxy, transport=transport,
            headers={} if speak_as else {"User-Agent": http.user_agent}, event_hooks={"request": [_public_host]},
        )  # fmt: skip

    async def fetch(self, client: httpx.AsyncClient, url: str) -> tuple[bytes, str]:
        """One picture's bytes and type (checked: an allowed image, not too big)."""
        return await self._fetch(client, url)

    def _pending(self, source: str) -> list[tuple[int, str]]:
        with self.db.session(write=False) as session:  # a read: never queue behind the writers
            rows = session.execute(
                select(ImageRow.id, ImageRow.url)
                .join(EventRow)
                .where(
                    EventRow.source == source,
                    ImageRow.downloaded_at.is_(None),
                    # Transient failures (timeout, 503) are retried after a cooldown.
                    or_(ImageRow.error_at.is_(None), ImageRow.error_at < utcnow() - self.retry_after),
                )
            )
            return [(row.id, row.url) for row in rows]

    async def _download(
        self, client: httpx.AsyncClient, semaphore: asyncio.Semaphore, source: str, image_id: int, url: str
    ) -> dict[str, Any]:
        async with semaphore:
            try:
                data, content_type = await self._fetch(client, url)
                row: dict[str, Any] = {
                    "id": image_id, "content_type": content_type, "size_bytes": len(data), "downloaded_at": utcnow(),
                    "data": None, "local_path": None, "error": None, "error_at": None,
                }  # fmt: skip
                if self.settings.storage == "database":
                    row["data"] = data
                    row["poster_hash"] = await asyncio.to_thread(phash_bytes, data)
                else:
                    row["local_path"] = _relative_path(source, url, content_type)
                    # Off the event loop: resizing is CPU. The poster's fingerprint (dedup.poster_match) comes with it.
                    row["poster_hash"] = await asyncio.to_thread(self._store, row["local_path"], data)
            except Exception as exc:  # noqa: BLE001 - record and continue with other images
                from partylinks.scrapers.base import redact  # local: the scrapers import this module

                # The source's client may go through a proxy whose URL (user:password) the HTTP library echoes: the
                # error is stored and shown in the admin (1.12.2026).
                error = redact(f"{type(exc).__name__}: {exc}")[:500]
                return {"id": image_id, "error": error, "error_at": utcnow()}
        return row

    def _store(self, relative: str, data: bytes) -> str:
        """Every downloaded artwork file is stored here: the file, then its WebP copies, then the
        original is deleted (kept only when it can't be converted). Returns the picture's pHash (from its
        smallest copy, as ``poster_hash.backfill`` reads it; "" when it has none)."""
        target = self._write(relative, data)
        if has_variants(target):  # files are named by URL: the same flyer again already has them
            target.unlink(missing_ok=True)
            return self._poster_hash(relative)
        with self._converting:
            if not webp_only(target, self.settings.webp_quality) and not readable(target):
                # A cut-off download: not stored, so it is fetched again after the cooldown.
                target.unlink(missing_ok=True)
                raise ValueError("unreadable image (cut off?)")
        return self._poster_hash(relative)

    def _poster_hash(self, relative: str) -> str:
        """The stored picture's pHash: its smallest WebP copy, else the original kept as it is."""
        copy = self.path_for(variant_path(relative, VARIANT_WIDTHS[0]))
        return phash_file(copy if copy.is_file() else self.path_for(relative)) or ""

    def _write(self, relative: str, data: bytes) -> Path:
        target = self.path_for(relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Atomic: two events sharing a picture URL download it at once (kupatbravo, 2026-11-15); a plain write
        # truncated the file under the other thread's decode ("artwork copies ... UnidentifiedImageError").
        tmp = target.with_name(f"{target.name}.{os.getpid()}-{threading.get_ident()}.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, target)
        return target

    def build_missing_variants(self, threads: int | None = None) -> tuple[int, int]:
        """Convert every stored original still on disk (files from before WebP-only storage): make
        its copies if missing, then delete it, ``threads`` at a time. Resumable: converted files
        are gone, so a restart carries on. Returns (converted, failed). ponytail: animations and broken files are retried at each
        start (cheap, they fail on open); keep a skip list if that ever shows in the logs."""
        threads = self.settings.variant_threads if threads is None else threads
        if self.settings.storage != "filesystem" or threads < 1:
            return 0, 0
        relatives = self._stored_paths()
        self.shrink_legacy_copies(threads, relatives)
        todo = [p for p in (self.path_for(r) for r in relatives) if p.is_file()]
        # Stored rows with neither the file nor its copies: a broken picture that also blocks the drawn
        # card. Download them again (posh, 2026-11-15: 12 such rows). A 1280 copy that couldn't be shrunk counts.
        gone = [
            r for r in relatives
            if not self.path_for(r).is_file() and not has_variants(self.path_for(r)) and not self.big_copy(r).is_file()
        ]
        if gone:
            self._refetch(gone)
        if not todo:
            return 0, 0
        log.debug("artwork copies: %d of %d files still have their original, %d threads", len(todo), len(relatives), threads)
        made = failed = 0
        started = time.monotonic()

        broken: list[Path] = []

        def one(path: Path) -> bool | None:
            if self._stop.is_set():
                return None
            if has_variants(path):  # converted earlier, original not deleted yet: no decode needed
                return webp_only(path, self.settings.webp_quality)
            with self._converting:
                ok = webp_only(path, self.settings.webp_quality)
            if not ok and not readable(path):
                broken.append(path)
            return ok

        with ThreadPoolExecutor(threads, thread_name_prefix="artwork-copies") as pool:
            for done, ok in enumerate(pool.map(one, todo), 1):
                if ok is not None:
                    made, failed = made + ok, failed + (not ok)
                if done % 500 == 0:
                    log.debug("artwork copies: %d/%d (%d kept the original only), %.0fs", done, len(todo), failed, time.monotonic() - started)
        log.debug(
            "artwork copies: %s, %d converted (original deleted), %d kept the original only (animated, huge or unreadable), %.0fs",
            "stopped" if self._stop.is_set() else "done", made, failed, time.monotonic() - started,
        )
        if broken:  # cut-off downloads stored before they were checked: fetch them again
            self._refetch([p.relative_to(self.root).as_posix() for p in broken])
        return made, failed

    def _stored_paths(self) -> list[str]:
        with self.db.long_read() as session:  # every stored image: a whole-table read, as in sweep_orphans
            return [
                r for r in session.scalars(select(ImageRow.local_path).where(ImageRow.local_path.is_not(None)).distinct())
                if r is not None
            ]

    def shrink_legacy_copies(self, threads: int, relatives: list[str]) -> tuple[int, int]:
        """Replace each 1280-wide copy with a 960 one made from it, then delete it (a 960 copy already
        there: just delete it). Resumable: shrunk copies are gone. A copy that can't be re-encoded stays
        and keeps being served. Returns (shrunk, failed)."""
        todo = [
            (relative, old)
            for relative in relatives
            for width in LEGACY_WIDTHS
            if (old := self.path_for(variant_path(relative, width))).is_file()
        ]
        if not todo:
            return 0, 0
        log.debug("artwork copies: shrinking %d copies to %d wide, %d threads", len(todo), VARIANT_WIDTHS[-1], threads)
        started = time.monotonic()

        def one(item: tuple[str, Path]) -> bool | None:
            relative, old = item
            if self._stop.is_set():
                return None
            big = self.path_for(variant_path(relative, VARIANT_WIDTHS[-1]))
            if not big.is_file():
                with self._converting:
                    if not make_variants(old, self.settings.webp_quality, {VARIANT_WIDTHS[-1]: big}):
                        return False
            old.unlink(missing_ok=True)
            return True

        shrunk = failed = 0
        with ThreadPoolExecutor(threads, thread_name_prefix="artwork-shrink") as pool:
            for done, ok in enumerate(pool.map(one, todo), 1):
                if ok is not None:
                    shrunk, failed = shrunk + ok, failed + (not ok)
                if done % 5000 == 0:
                    log.debug("artwork copies: %d/%d shrunk (%d kept at 1280), %.0fs", done, len(todo), failed, time.monotonic() - started)
        log.info(
            "artwork copies: %s, %d shrunk to %d wide, %d kept at 1280, %.0fs",
            "stopped" if self._stop.is_set() else "done", shrunk, VARIANT_WIDTHS[-1], failed, time.monotonic() - started,
        )
        return shrunk, failed

    def _refetch(self, relatives: list[str]) -> None:
        with self.db.session() as session:
            session.execute(
                update(ImageRow)
                .where(ImageRow.local_path.in_(relatives))
                .values(downloaded_at=None, local_path=None, error=None, error_at=None, poster_hash=None)
            )
        for relative in relatives:
            self.path_for(relative).unlink(missing_ok=True)
        log.debug("artwork: %d unreadable files queued to download again", len(relatives))

    def move_to_files(self, batch: int = 200, log_every: int = 10) -> int:
        """With ``storage: filesystem``, move artwork still kept in the database to files, a batch at
        a time (each file is written before its BLOB is cleared, so a restart resumes where it
        stopped). Returns the images moved."""
        if self.settings.storage != "filesystem":
            return 0
        moved = batches = 0
        while True:
            with self.db.session() as session:
                rows = session.execute(
                    select(ImageRow.id, ImageRow.url, ImageRow.content_type, ImageRow.data, EventRow.source)
                    .join(EventRow)
                    .where(ImageRow.data.is_not(None))
                    .limit(batch)
                ).all()
                if not rows:
                    break
                updates: list[dict[str, Any]] = []
                written: set[str] = set()
                for row in rows:
                    relative = _relative_path(row.source, row.url, row.content_type or "")
                    self._write(relative, row.data)
                    updates.append({"id": row.id, "local_path": relative, "data": None})
                    written.add(relative)
                bulk_update_by_id(session, ImageRow, updates)
            for relative in written:  # after the commit: no write lock held while resizing
                webp_only(self.path_for(relative), self.settings.webp_quality)
            moved, batches = moved + len(rows), batches + 1
            if batches % log_every == 0:
                log.debug("artwork: %d images moved from the database to files", moved)
        if moved:
            log.debug("artwork: done, %d images moved from the database to files", moved)
        return moved

    async def _fetch(self, client: httpx.AsyncClient, url: str) -> tuple[bytes, str]:
        try:
            return await self._fetch_with(client, url)
        except Exception as exc:
            # PRES's storage labels plain JPEGs "Content-Encoding: base64": curl (the Chrome-impersonating
            # client) refuses them with error 61, plain httpx ignores the header (cinematheque_tlv: 72 of
            # 142 pictures, Nov 2026). Only that error is retried, with a plain client.
            # The shared proxy fails some pictures (ProxyError 500) and some image hosts refuse its addresses
            # (img.makore.app: 403 for 165 Bonire and all 35 Jerusalem Cinematheque pictures, yet 200 direct,
            # 29.11.2026): those are tried once more, directly.
            refused = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (403, 407, 502)
            if not (refused or isinstance(exc, httpx.ProxyError)) and (
                "(61)" not in str(exc) and "content encoding" not in str(exc).lower()
            ):
                raise
            async with self._plain_client(client.timeout) as plain:
                return await self._fetch_with(plain, url)

    @staticmethod
    def _plain_client(timeout: httpx.Timeout) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=timeout, follow_redirects=True, headers={"User-Agent": _BROWSER_UA}, event_hooks={"request": [_public_host]}
        )

    async def _fetch_with(self, client: httpx.AsyncClient, url: str) -> tuple[bytes, str]:
        async with client.stream("GET", url) as response:
            response.raise_for_status()
            declared = response.headers.get("content-type", "").split(";")[0].strip().lower()
            chunks, size = [], 0
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > self.settings.max_bytes:
                    raise ValueError(f"image larger than {self.settings.max_bytes} bytes")
                chunks.append(chunk)
        data = b"".join(chunks)
        # CDNs often mislabel images (application/octet-stream, image/jpg): trust the bytes.
        content_type = sniff_image_type(data) or declared
        if content_type not in self.settings.allowed_content_types:
            raise ValueError(f"not an image (declared {declared!r})")
        return data, content_type

    def _persist(self, stored: list[dict[str, Any]], failed: list[dict[str, Any]]) -> None:
        """Bulk UPDATE by primary key; images whose event was purged meanwhile are skipped."""
        with self.db.session() as session:
            # Core executemany: an image whose event was purged meanwhile is simply not updated.
            bulk_update_by_id(session, ImageRow, stored)
            bulk_update_by_id(session, ImageRow, failed)
