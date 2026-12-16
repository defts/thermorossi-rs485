"""What changes on the bus, register by register: the way to find what an unknown register means.

Four sources:

- `board`: what the power board answers to the panel's read (registers 0-31, its measurements);
- `orders`: what the panel writes into the board (32-95);
- `panel`: what the panel writes into the module (its state);
- `module`: what the module answers to the panel's reads.

Times: a capture's count from 0; a recording's are seconds since the epoch, shown and windowed in
the local time of the computer that reads (`TZ=…` to read another's).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from datetime import time as midnight

from .modbus import Frame, Kind
from .stove import AUGER, BOARD, CLOCK, FLUE_GAS, MODULE

SOURCES = {
    (BOARD, Kind.READ_RESPONSE): "board",
    (BOARD, Kind.WRITE_REQUEST): "orders",
    (MODULE, Kind.WRITE_REQUEST): "panel",
    (MODULE, Kind.READ_RESPONSE): "module",
}

# Registers that move all the time (measurements, the auger, the clock): left out unless asked for.
NOISY = frozenset(
    {("board", r) for r in (AUGER, 4, 5, 8, 10, 12, 13, 14, 15, 16, 17)}
    | {("orders", 40), ("panel", FLUE_GAS), ("panel", CLOCK)}
)

# Times from this one on are seconds since the epoch: a recording's. Before, a capture's, from 0.
EPOCH_TIMES = 1e9


@dataclass(frozen=True)
class Change:
    time: float
    source: str
    register: int
    before: int
    after: int

    @property
    def noisy(self) -> bool:
        return (self.source, self.register) in NOISY

    def line(self) -> str:
        return (
            f"{when(self.time)}  {self.source:6} {self.register:3}  {self.before:6} → "
            f"{self.after:6}  (0x{self.before:04x} → 0x{self.after:04x})"
        )


def changes(frames: Iterable[tuple[float, Frame]]) -> Iterator[Change]:
    """Each register's changes, from its first value heard on. Frames whose registers cannot be
    told (a read answered to a request not heard) have none."""
    known: dict[tuple[str, int], int] = {}
    for time, frame in frames:
        source = SOURCES.get((frame.address, frame.kind))
        if source is None:
            continue
        for register, value in frame.registers().items():
            before = known.get((source, register))
            known[(source, register)] = value
            if before is not None and before != value:
                yield Change(time, source, register, before, value)


def select(
    found: Iterable[Change],
    *,
    start: float | None = None,
    end: float | None = None,
    registers: Iterable[int] | None = None,
    noisy: bool = False,
) -> Iterator[Change]:
    """The changes between `start` and `end` (times as the changes'), of `registers` only if
    given, noisy ones included if asked or if their register is."""
    wanted = None if registers is None else set(registers)
    for change in found:
        if start is not None and change.time < start:
            continue
        if end is not None and change.time > end:
            continue
        if wanted is not None:
            if change.register in wanted:
                yield change
        elif noisy or not change.noisy:
            yield change


def parse_moment(text: str) -> float:
    """`HH:MM[:SS]`, a time of day, or seconds: as seconds. Raises ValueError."""
    if ":" not in text:
        seconds = float(text)
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError(f"{text}: not a number of seconds")
        return seconds
    parts = text.split(":")
    if len(parts) > 3 or not all(p.isdigit() for p in parts):
        raise ValueError(f"{text}: not HH:MM[:SS]")
    hours, minutes, seconds = (int(p) for p in [*parts, "0"][:3])
    if hours > 23 or minutes > 59 or seconds > 59:
        raise ValueError(f"{text}: not a time of day")
    return hours * 3600 + minutes * 60 + seconds


def time_at(moment: float, first: float) -> float:
    """`moment` as a time of the capture whose first time is `first`: for a recording, that time
    of the local day it starts on; for a capture, as it is."""
    if first < EPOCH_TIMES:
        return moment
    day = datetime.fromtimestamp(first, UTC).astimezone().date()
    # Naive, then local: the offset is the one of that time of day, daylight saving or not.
    local = datetime.combine(day, midnight()) + timedelta(seconds=moment)
    return local.astimezone().timestamp()


def when(time: float) -> str:
    if time < EPOCH_TIMES:
        return f"{time:10.3f}"
    return datetime.fromtimestamp(time, UTC).astimezone().strftime("%H:%M:%S.%f")[:-3]
