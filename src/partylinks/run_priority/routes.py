"""Admin API for run priority: /admin/api/run-priority (every source's level, the live run queue, set a level).

A level the admin sets is a config override (`sources.<name>.run_priority`, partylinks.config_store): versioned,
kept across deploys, shown in the config tab. It applies at once in both processes (live.py)."""

from __future__ import annotations

import logging
from typing import Any

import yaml
from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel

from partylinks.admin import AdminDep, ask_worker, validate_config
from partylinks.config import Settings
from partylinks.config_store import store
from partylinks.run_priority.levels import FIELD, LEVELS, Priority, resolve
from partylinks.run_priority.live import APPLY_COMMAND, QUEUE_COMMAND, with_levels
from partylinks.scrapers import SCRAPERS

log = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/api/run-priority", tags=["admin"], dependencies=[AdminDep])


class LevelIn(BaseModel):
    level: Priority | None = None  # None: back to settings.yaml's level


def _path(name: str) -> str:
    return f"sources.{name}.{FIELD}"


def _queue(request: Request) -> tuple[dict[str, Any] | None, str | None]:
    """The run queue where the runs are (the worker, or this process); an unreachable worker is no error here."""
    if not request.app.state.worker:
        return request.app.state.service.run_queue(), None
    try:
        return ask_worker(request, QUEUE_COMMAND), None
    except HTTPException as exc:
        log.warning("run priority: the worker did not send its run queue: %s", exc.detail)
        return None, str(exc.detail)


def _view(request: Request) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    default = settings.run_priority.default
    file_sources = store.file_data().get("sources") or {}
    overrides = store.flatten(store.latest(request.app.state.db))
    rows = []
    for name in sorted(n for n in settings.sources if n in SCRAPERS):
        block = settings.sources[name]
        file_block = file_sources.get(name)
        rows.append(
            {
                "name": name,
                "enabled": bool(isinstance(block, dict) and block.get("enabled", True)),
                "level": resolve(name, block, default),
                "file_level": file_block.get(FIELD) if isinstance(file_block, dict) else None,
                "overridden": _path(name) in overrides,
            }
        )
    queue, queue_error = _queue(request)
    return {
        "levels": list(LEVELS),
        "default": default,
        "policy": settings.run_priority.model_dump(mode="json"),
        "sources": rows,
        "queue": queue,
        "queue_error": queue_error,
    }


@router.get("")
def get_levels(request: Request) -> dict[str, Any]:
    return _view(request)


@router.put("/{name}")
def put_level(name: str, body: LevelIn, request: Request) -> dict[str, Any]:
    """Set a source's level (an override), or back to the file's with ``level: null``; applied at once."""
    settings: Settings = request.app.state.settings
    if name not in SCRAPERS or name not in settings.sources:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no source {name!r}")
    db = request.app.state.db
    data = store.without(store.latest(db), _path(name))
    file_block = (store.file_data().get("sources") or {}).get(name)
    file_level = resolve(name, file_block, settings.run_priority.default)
    if body.level is not None and body.level != file_level:
        data = store.merge(data, {"sources": {name: {FIELD: str(body.level)}}})
    _, errors = validate_config(yaml.safe_dump(store.merge(store.file_data(), data), allow_unicode=True))
    if errors:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, {"errors": errors})
    version = store.save(db, data, f"run priority: {name} -> {body.level or 'file'}")
    log.info(
        "admin: run priority of %s set to %s (config version %d)", name, body.level or f"file ({file_level})", version
    )
    return {"version": version, **_apply(request), **_view(request)}


def _apply(request: Request) -> dict[str, Any]:
    """The newest levels in force now: here, and in the worker when it runs the sources."""
    app = request.app
    newest = store.newest_settings(app.state.db)
    app.state.settings = with_levels(app.state.settings, newest)
    app.state.service.settings = with_levels(app.state.service.settings, newest)
    if not app.state.worker:
        return {"applied": True}
    try:
        return {"applied": bool(ask_worker(request, APPLY_COMMAND).get("applied"))}
    except HTTPException as exc:
        # Saved: the worker takes it at its next reload or restart.
        log.error("run priority: saved, but the worker did not apply it now: %s", exc.detail)
        return {"applied": False, "reason": str(exc.detail)}
