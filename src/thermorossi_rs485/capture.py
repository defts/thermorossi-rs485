"""Captures of the bus: what was heard, when, in a text file.

One line per read from the port: the time in seconds, then the bytes in hex. Lines starting with
`#` are comments.

    # thermorossi-rs485 capture
    0.000 3703000000204184
    0.027 370340000020b3006000030032...
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import TextIO

from .modbus import (
    WRITE_SINGLE,
    Frame,
    FrameParser,
    Kind,
    read_response,
    with_crc,
    write_request,
)
from .stove import CLOCK, MODULE, SCHEDULE, clock_minutes, clock_register

HEADER = "# thermorossi-rs485 capture, 38400 baud 8N1\n"

# A silence this long ends any frame. The bus is never quiet for less than about 65 ms between
# a frame and the next request; reads from a USB adapter can come late by a few tens of ms.
GAP = 0.05

# What replaces a real clock and schedule in a shared capture.
FAKE_CLOCK_START = 12 * 60  # Monday 12:00, in minutes
FAKE_DAY = [(6, 30), (9, 0), (17, 30), (22, 0), (0, 0), (0, 0)]


Chunk = tuple[float, bytes]


def read_capture(path: Path) -> list[Chunk]:
    chunks = []
    with path.open() as f:
        for number, line in enumerate(f, 1):
            text = line.strip()
            if not text or text.startswith("#"):
                continue
            time, _, data = text.partition(" ")
            try:
                chunks.append((float(time), bytes.fromhex(data.replace(" ", ""))))
            except ValueError as e:
                raise ValueError(f"{path}:{number}: not a capture line") from e
    return chunks


def capture_line(time: float, data: bytes) -> str:
    return f"{time:.3f} {data.hex()}\n"


def write_capture(out: TextIO, chunks: Iterable[Chunk]) -> None:
    out.write(HEADER)
    for time, data in chunks:
        out.write(capture_line(time, data))


def replay(chunks: Iterable[Chunk]) -> Iterator[tuple[float, Frame]]:
    """The frames of a capture, each with the time its last bytes were heard."""
    parser = FrameParser()
    last = None
    for time, data in chunks:
        if last is not None and time - last > GAP:
            parser.gap()
        last = time
        for frame in parser.feed(data):
            yield time, frame


def anonymise(chunks: Iterable[Chunk]) -> list[Chunk]:
    """The capture, one frame a line, with its times starting at 0, the stove's clock moved to a
    Monday at noon and its weekly schedule replaced."""
    out: list[Chunk] = []
    t0 = None
    first_clock: list[int] = []  # the first real clock heard, the reference of the others
    for time, frame in replay(chunks):
        if t0 is None:
            t0 = time
        raw = frame.raw
        if _unrewritable(frame):
            continue
        if _module_registers(frame) and frame.start is not None:
            values = [
                _anonymous(register, value, first_clock)
                for register, value in frame.registers().items()
            ]
            if values != list(frame.values):
                raw = _rewritten(frame, frame.start, values)
        out.append((round(time - t0, 3), raw))
    return out


def _unrewritable(frame: Frame) -> bool:
    """A frame of the module whose registers cannot be told: a read answered to a request not
    heard, or the echo of a single write. It may carry the clock or the schedule: left out."""
    if frame.address != MODULE:
        return False
    if frame.kind is Kind.READ_RESPONSE:
        return frame.start is None
    return frame.kind is Kind.WRITE_RESPONSE and frame.function == WRITE_SINGLE


def _module_registers(frame: Frame) -> bool:
    """Whether `frame` carries the module's registers: written by the panel, or read by it."""
    return frame.address == MODULE and frame.kind in (Kind.WRITE_REQUEST, Kind.READ_RESPONSE)


def _anonymous(register: int, value: int, first_clock: list[int]) -> int:
    if register in SCHEDULE:
        hour, minute = FAKE_DAY[(register - SCHEDULE.start) % 6]
        return hour << 8 | minute
    if register != CLOCK or not value:  # 0: no clock yet
        return value
    minutes = clock_minutes(value)
    if minutes is None:
        return clock_register(FAKE_CLOCK_START)
    if not first_clock:
        first_clock.append(minutes)
    return clock_register(FAKE_CLOCK_START + minutes - first_clock[0])


def _rewritten(frame: Frame, start: int, values: list[int]) -> bytes:
    """`frame` carrying `values` instead: a read response, a single write (function 6) or a
    multiple one."""
    if frame.kind is Kind.READ_RESPONSE:
        return read_response(frame.address, values)
    if frame.function == WRITE_SINGLE:
        body = bytes([frame.address, WRITE_SINGLE]) + start.to_bytes(2, "big")
        return with_crc(body + values[0].to_bytes(2, "big"))
    return write_request(frame.address, start, values)
