"""The bridge's recording: everything that goes over the bus, one capture file a day.

The files are captures (`capture.py`) whose times are seconds since the epoch, so that what was
heard lines up with Home Assistant's history. `decode`, `changes` and `anonymise` read them.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TextIO

from .capture import HEADER, capture_line

log = logging.getLogger(__name__)


class Recorder:
    """Writes into `directory`, one file a local day, `2026-12-16.txt`. A restart appends to the
    day's file. A folder it cannot write to fails at once; a write that fails later (a full
    disk) is logged and dropped: the bus comes first."""

    def __init__(self, directory: Path, now: float | None = None) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self._directory = directory
        self._day: date | None = None
        self._file: TextIO | None = None
        self._failing = False
        self._open(_day(time.time() if now is None else now))

    def write(self, at: float, data: bytes) -> None:
        """`data` heard or sent at `at`, in seconds since the epoch."""
        try:
            day = _day(at)
            out = self._file if self._file is not None and day == self._day else self._open(day)
            out.write(capture_line(at, data))
        except OSError as e:
            if not self._failing:
                log.error("recording stopped: %s", e)  # noqa: TRY400 — the message is enough
            self._failing = True
            return
        if self._failing:
            log.info("recording again")
            self._failing = False

    def close(self) -> None:
        if self._file is None:
            return
        try:
            self._file.close()
        except OSError as e:
            log.warning("recording not closed cleanly: %s", e)
        self._file = None

    def _open(self, day: date) -> TextIO:
        self.close()
        path = self._directory / f"{day.isoformat()}.txt"
        size = path.stat().st_size if path.exists() else 0
        # A line at a time: a crash of the bridge loses nothing; a power cut, the last seconds.
        out = path.open("a", buffering=1)
        if size == 0:
            out.write(HEADER)
        elif not _ends_a_line(path, size):
            out.write("\n")  # a line cut short (full disk, power cut) stays apart from the next
        self._file, self._day = out, day
        return out


def _day(at: float) -> date:
    return datetime.fromtimestamp(at, UTC).astimezone().date()


def _ends_a_line(path: Path, size: int) -> bool:
    with path.open("rb") as f:
        f.seek(size - 1)
        return f.read(1) == b"\n"
