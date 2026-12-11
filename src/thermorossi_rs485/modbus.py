"""Modbus RTU frames: the CRC, and cutting the bytes of the bus into frames.

The bytes of a request and of its answer follow each other with no marker but a short silence,
which a USB adapter blurs. Frames are cut by their length and their CRC instead; the request just
seen tells which of two possible lengths to try first.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

READ_HOLDING = 3
WRITE_SINGLE = 6
WRITE_MULTIPLE = 16

MAX_FRAME = 5 + 255 + 1  # longer than any frame


def crc16(data: bytes) -> int:
    """The Modbus CRC of `data`."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def with_crc(body: bytes) -> bytes:
    """`body` followed by its CRC, low byte first."""
    return body + crc16(body).to_bytes(2, "little")


def crc_ok(frame: bytes) -> bool:
    return len(frame) >= 4 and crc16(frame[:-2]) == int.from_bytes(frame[-2:], "little")


class Kind(Enum):
    READ_REQUEST = "read request"
    READ_RESPONSE = "read response"
    WRITE_REQUEST = "write request"
    WRITE_RESPONSE = "write response"
    EXCEPTION = "exception"


@dataclass(frozen=True)
class Frame:
    """One frame of the bus.

    `start` is the first register concerned; for a read response, it comes from the request it
    answers, and is None when that request was not seen. `values` are the registers carried: by a
    write request, or by a read response.
    """

    raw: bytes
    kind: Kind
    address: int
    function: int
    start: int | None = None
    count: int = 0
    values: tuple[int, ...] = ()

    def registers(self) -> dict[int, int]:
        """The registers this frame carries, by number."""
        if self.start is None:
            return {}
        return {self.start + i: v for i, v in enumerate(self.values)}


_Builder = Callable[[bytes], Frame | None]


def read_request(address: int, start: int, count: int) -> bytes:
    return with_crc(bytes([address, READ_HOLDING]) + _words([start, count]))


def read_response(address: int, values: list[int]) -> bytes:
    return with_crc(bytes([address, READ_HOLDING, 2 * len(values)]) + _words(values))


def write_request(address: int, start: int, values: list[int]) -> bytes:
    head = bytes([address, WRITE_MULTIPLE]) + _words([start, len(values)])
    return with_crc(head + bytes([2 * len(values)]) + _words(values))


def write_response(address: int, start: int, count: int) -> bytes:
    return with_crc(bytes([address, WRITE_MULTIPLE]) + _words([start, count]))


def _words(values: list[int]) -> bytes:
    return b"".join(v.to_bytes(2, "big") for v in values)


def _unwords(data: bytes) -> tuple[int, ...]:
    return tuple(int.from_bytes(data[i : i + 2], "big") for i in range(0, len(data) - 1, 2))


def _word(data: bytes, at: int) -> int:
    return int.from_bytes(data[at : at + 2], "big")


class FrameParser:
    """Cuts a stream of bytes into frames.

    `feed` takes the bytes as they come and returns the frames they complete. Bytes that start no
    valid frame are dropped one by one and counted in `dropped`.
    """

    def __init__(self) -> None:
        self._buf = bytearray()
        self._last: Frame | None = None
        self.dropped = 0

    def feed(self, data: bytes) -> list[Frame]:
        self._buf += data
        frames = []
        while self._buf:
            frame, decided = self._next()
            if not decided:
                break
            if frame is None:
                del self._buf[0]
                self.dropped += 1
                continue
            del self._buf[: len(frame.raw)]
            frames.append(frame)
            self._last = frame
        return frames

    @property
    def buffered(self) -> int:
        """Bytes waiting for the rest of their frame."""
        return len(self._buf)

    def gap(self) -> None:
        """The line went silent: what is left can no longer be completed. The last frame still
        tells what may come next: a slave can take its time to answer."""
        self.dropped += len(self._buf)
        self._buf.clear()

    def _next(self) -> tuple[Frame | None, bool]:
        """The frame at the start of the buffer: (frame, True), (None, True) when there is none,
        (None, False) when more bytes are needed to tell."""
        buf = bytes(self._buf)
        if len(buf) < 2:
            return None, False
        address, function = buf[0], buf[1]
        if not 1 <= address <= 247:
            return None, True
        for length, build in self._candidates(buf, address, function):
            if length is None or len(buf) < length:
                if len(buf) >= MAX_FRAME:
                    continue
                return None, False
            frame = build(buf[:length]) if crc_ok(buf[:length]) else None
            if frame is not None:
                return frame, True
        return None, True

    def _candidates(  # noqa: PLR0911 — one return per function code and order
        self, buf: bytes, address: int, function: int
    ) -> list[tuple[int | None, _Builder]]:
        """The lengths a frame starting here can have, the likeliest first."""
        last = self._last
        follows = last is not None and last.address == address and last.function == function
        if function == READ_HOLDING:
            response = (5 + buf[2] if len(buf) > 2 else None, self._read_response)
            request = (8, _read_request)
            if follows and last is not None and last.kind is Kind.READ_REQUEST:
                return [response, request]
            return [request, response]
        if function == WRITE_MULTIPLE:
            request_m = (9 + buf[6] if len(buf) > 6 else None, _write_request)
            response_m = (8, _write_response)
            if follows and last is not None and last.kind is Kind.WRITE_REQUEST:
                return [response_m, request_m]
            return [request_m, response_m]
        if function == WRITE_SINGLE:
            echo = follows and last is not None and last.kind is Kind.WRITE_REQUEST
            return [(8, _single_response if echo else _single_request)]
        if function & 0x80:
            return [(5, _exception)]
        return []

    def _read_response(self, raw: bytes) -> Frame | None:
        size = raw[2]
        if size % 2:
            return None
        last = self._last
        start = None
        if (
            last is not None
            and last.kind is Kind.READ_REQUEST
            and last.address == raw[0]
            and last.count * 2 == size
        ):
            start = last.start
        values = _unwords(raw[3:-2])
        return Frame(raw, Kind.READ_RESPONSE, raw[0], raw[1], start, len(values), values)


def _read_request(raw: bytes) -> Frame | None:
    count = _word(raw, 4)
    if not 1 <= count <= 125:
        return None
    return Frame(raw, Kind.READ_REQUEST, raw[0], raw[1], _word(raw, 2), count)


def _write_request(raw: bytes) -> Frame | None:
    count = _word(raw, 4)
    if not 1 <= count <= 123 or raw[6] != 2 * count:
        return None
    values = _unwords(raw[7:-2])
    return Frame(raw, Kind.WRITE_REQUEST, raw[0], raw[1], _word(raw, 2), count, values)


def _write_response(raw: bytes) -> Frame | None:
    count = _word(raw, 4)
    if not 1 <= count <= 123:
        return None
    return Frame(raw, Kind.WRITE_RESPONSE, raw[0], raw[1], _word(raw, 2), count)


def _single_request(raw: bytes) -> Frame:
    return Frame(raw, Kind.WRITE_REQUEST, raw[0], raw[1], _word(raw, 2), 1, (_word(raw, 4),))


def _single_response(raw: bytes) -> Frame:
    return Frame(raw, Kind.WRITE_RESPONSE, raw[0], raw[1], _word(raw, 2), 1, ())


def _exception(raw: bytes) -> Frame:
    return Frame(raw, Kind.EXCEPTION, raw[0], raw[1])
