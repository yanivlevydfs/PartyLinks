"""One logging setup for every process (CLI, API, `serve --reload` workers, uvicorn).

* every line has the same shape, uvicorn's own and access lines included;
* DEBUG/INFO go to stdout and WARNING+ to stderr (hosts such as Railway show stderr as errors);
* ``format: json`` writes one JSON object per line (``level`` / ``message`` / ``logger`` / ``time``)
  for log platforms; ``text`` is for people;
* streams are UTF-8 with ``\\n`` endings whatever the console code page (Hebrew titles never
  crash a log call on Windows);
* an optional rotating UTF-8 file (``logging.file``) gets the same lines;
* quiet by default (``level: WARNING``, request lines only for 5xx); debug mode logs
  everything and can be switched on at runtime with :func:`set_debug`.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import sys
from datetime import UTC, date, datetime
from io import TextIOWrapper
from pathlib import Path
from typing import IO, Any, cast
from zoneinfo import ZoneInfo

from partylinks.accounts.redact import Redact, scrub
from partylinks.config import LOG_FORMAT, LoggingSettings, project_path

# Libraries that log every request; only their problems are worth a line.
_QUIET = ("httpx", "httpcore", "watchfiles.main", "apscheduler")  # their INFO is per request / per job
_UVICORN = ("uvicorn", "uvicorn.error", "uvicorn.access")
_MARK = "_partylinks_handler"


def first_line(exc: BaseException) -> str:
    """An error's first line: httpx adds a second, "For more information check: <MDN link>"."""
    return next(iter(str(exc).splitlines()), "")


class _OneLineErrors(logging.Filter):
    """An exception given as a log argument (``log.warning("...: %s", exc)``) shows its first line only."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and any(isinstance(a, BaseException) for a in record.args):
            record.args = tuple(first_line(a) if isinstance(a, BaseException) else a for a in record.args)
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            entry["exception"] = scrub(self.formatException(record.exc_info))
            # Log viewers show the message and fold the traceback: the error itself belongs on the line.
            exc = record.exc_info[1]
            if exc is not None:
                entry["message"] += scrub(f": {type(exc).__name__}: {first_line(exc)}")[:300]
        return json.dumps(entry, ensure_ascii=False)


class _Below(logging.Filter):
    def __init__(self, level: int) -> None:
        super().__init__()
        self.level = level

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno < self.level


_ISRAEL = ZoneInfo("Asia/Jerusalem")


def _today() -> date:
    return datetime.now(_ISRAEL).date()


class _DailyFile(logging.FileHandler):
    """Today's log only (the owner, 4.12.2026: 60 MB of old logs on disk): the first line of a new day (Israel
    time) empties the file, no copies are kept, and past ``max_bytes`` in one day it starts over too. Several
    processes write it (the web servers, the worker): only one whose file is still from an earlier day empties it."""

    def __init__(self, path: Path, max_bytes: int) -> None:
        super().__init__(path, encoding="utf-8")
        self.max_bytes = max_bytes

    def _open(self) -> TextIOWrapper:  # "\n" endings on Windows too (the stdlib opens in text mode)
        return cast(
            TextIOWrapper, open(self.baseFilename, self.mode, encoding=self.encoding, errors=self.errors, newline="\n")
        )  # the mode is a str variable, so the stubs cannot tell it is text

    def emit(self, record: logging.LogRecord) -> None:
        try:
            path = Path(self.baseFilename)
            stat = path.stat() if path.exists() else None
            old = stat is not None and datetime.fromtimestamp(stat.st_mtime, _ISRAEL).date() < _today()
            if old or (stat is not None and stat.st_size > self.max_bytes):
                self.acquire()
                try:
                    if self.stream:
                        self.stream.close()
                        self.stream = None  # pyrefly: ignore[bad-assignment]  # reopened by emit
                    path.write_bytes(b"")
                finally:
                    self.release()
        except OSError:
            pass  # a log line is never worth an error
        super().emit(record)


class _FailedRequestsOnly(logging.Filter):
    """uvicorn access lines carry (client, method, path, http_version, status): keep 5xx only. 4xx are the
    visitor's or a scanner's doing (410 gone, 401 signed out, 403 blocked), noise at INFO; debug shows them.
    503 too: the build gate's "busy, come back" to bots (api.BuildGate), hundreds an hour, not a failure."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args if isinstance(record.args, tuple) else ()
        try:
            return len(args) < 5 or int(str(args[4])) >= 500 and int(str(args[4])) != 503
        except (TypeError, ValueError):
            return True


_failed_only = _FailedRequestsOnly()
_level = logging.INFO  # the configured level, restored when debug is switched off


def debug_enabled() -> bool:
    return (
        logging.getLogger().level == logging.DEBUG and _failed_only not in logging.getLogger("uvicorn.access").filters
    )


def set_debug(on: bool) -> None:
    """Everything (DEBUG, every request, HTTP client lines) or back to the configured level."""
    logging.getLogger().setLevel(logging.DEBUG if on else _level)
    access = logging.getLogger("uvicorn.access")
    access.setLevel(logging.INFO)  # request lines are INFO: kept below a WARNING root, filtered instead
    if on:
        access.removeFilter(_failed_only)
    else:
        access.addFilter(_failed_only)
    for name in _QUIET:
        logging.getLogger(name).setLevel(logging.DEBUG if on else logging.WARNING)


class _UvicornName(logging.Filter):
    """uvicorn logs its lifecycle as "uvicorn.error" even at INFO; show it as "uvicorn"."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name == "uvicorn.error":
            record.name = "uvicorn"
        return True


def _utf8(stream: IO[str]) -> IO[str]:
    reconfigure = getattr(stream, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8", errors="replace", newline="\n")
    return stream


def setup_logging(settings: LoggingSettings, verbose: bool = False) -> None:
    """Idempotent: replaces the handlers this function added before, keeps any others."""
    formatter: logging.Formatter = JsonFormatter() if settings.format == "json" else logging.Formatter(LOG_FORMAT)
    out = logging.StreamHandler(_utf8(sys.stdout))
    out.addFilter(_Below(logging.ERROR))  # INFO and WARNING on stdout: Railway flags everything on stderr as "error"
    err = logging.StreamHandler(_utf8(sys.stderr))
    err.setLevel(logging.ERROR)  # only ERROR and above on stderr (throttle / queue-wait WARNINGs are not errors)
    handlers: list[logging.Handler] = [out, err]
    if settings.file:
        path = project_path(settings.file)
        path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(_DailyFile(path, settings.file_max_mb * 1024 * 1024))

    root = logging.getLogger()
    for old in [h for h in root.handlers if getattr(h, _MARK, False)]:
        root.removeHandler(old)
        old.close()
    for handler in handlers:
        handler.setFormatter(formatter)
        handler.addFilter(_UvicornName())
        handler.addFilter(_OneLineErrors())
        handler.addFilter(Redact())  # no email address or sign-in / unsubscribe token in a log line
        setattr(handler, _MARK, True)
        root.addHandler(handler)
    global _level
    _level = getattr(logging, settings.level)
    # uvicorn's loggers go through the root handlers instead of their own colour-coded ones.
    for name in _UVICORN:
        log = logging.getLogger(name)
        log.handlers.clear()
        log.propagate = True
    logging.getLogger("uvicorn.access").disabled = not settings.access_log
    set_debug(verbose or settings.debug)
