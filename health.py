"""What the screen capture has been doing: a small log file, and since when pictures fail.

The log (~/.mac-remote/mac-remote.log) holds events only: never the token, typed text or clipboard.
"""
from __future__ import annotations

import logging
import logging.handlers
import threading
import time
from pathlib import Path

log = logging.getLogger("mac-remote")
log.addHandler(logging.NullHandler())
log.propagate = False
_file: list = [None]


def open_log(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    h = logging.handlers.RotatingFileHandler(path, maxBytes=512_000, backupCount=1, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(h)
    log.setLevel(logging.INFO)
    _file[0] = path


def tail(lines: int = 40) -> list[str]:
    if _file[0] is None:
        return []
    try:
        return _file[0].read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]
    except OSError:
        return []


class Health:
    """Counts failing pictures. `needs_restart` says when waiting longer is pointless."""

    def __init__(self, heal_after_s: float = 45.0, clock=time.monotonic):
        self.heal_after_s = heal_after_s
        self.clock = clock
        self.started = clock()
        self.lock = threading.Lock()
        self.last_ok = None
        self.failing_since = None
        self.error = ""
        self.permission = False

    def ok(self) -> None:
        with self.lock:
            since, self.failing_since = self.failing_since, None
            self.last_ok = self.clock()
        if since is not None:
            log.info("gambar balik normal setelah %.0f detik", self.last_ok - since)

    def failed(self, exc: BaseException) -> None:
        msg = f"{type(exc).__name__}: {exc}"[:300]
        with self.lock:
            news = self.failing_since is None or msg != self.error
            if self.failing_since is None:
                self.failing_since = self.clock()
            self.error = msg
            self.permission = isinstance(exc, PermissionError)
        if news:
            log.warning("gambar gagal: %s", msg)

    def nobody_watching(self) -> None:
        with self.lock:
            self.failing_since = None                   # no attempts, so no failure that keeps going

    def needs_restart(self) -> bool:
        with self.lock:                                 # a missing permission is not fixed by a restart
            return (self.failing_since is not None and not self.permission
                    and self.clock() - self.failing_since >= self.heal_after_s)

    def report(self) -> dict:
        with self.lock:
            now = self.clock()
            return {"failing": self.failing_since is not None,
                    "failingS": round(now - self.failing_since) if self.failing_since is not None else 0,
                    "lastFrameS": round(now - self.last_ok) if self.last_ok is not None else None,
                    "lastError": self.error, "uptimeS": round(now - self.started)}
