"""The website's script and style files of earlier versions, kept on the volume.

Every build names its files by their content (``/assets/index-DdAfoH6_.js``) and a deploy replaced them all, so a page
from before it (a tab left open, a copy Google kept and renders later) asked for files that were gone and stayed without
its scripts: Googlebot got 410 for them three times in an hour (16.12.2026). Each start copies its own files here, and
the site serves from here what the running version lacks. A name never changes its content, so nothing is overwritten."""

from __future__ import annotations

import logging
import os
import shutil
import time
from pathlib import Path

log = logging.getLogger(__name__)


def keep(built: Path, folder: Path, days: float) -> int:
    """Copy the running version's files from ``built`` (web/dist/assets) to ``folder``, and delete those no version had
    for ``days``. Returns how many were copied. Never raises: without the copies the site works as before."""
    copied = 0
    try:
        if not built.is_dir():
            return 0
        folder.mkdir(parents=True, exist_ok=True)
        for file in built.iterdir():
            kept = folder / file.name
            if kept.exists():
                os.utime(kept)  # its age counts from the last version that had it
                continue
            part = folder / f".{file.name}.{os.getpid()}"  # the web processes start together: never a half-written file
            shutil.copyfile(file, part)
            part.replace(kept)
            copied += 1
        oldest = time.time() - days * 86400
        for kept in folder.iterdir():
            if kept.stat().st_mtime < oldest:
                kept.unlink(missing_ok=True)
    except OSError:
        log.exception("old assets: could not keep this version's files")
    return copied
