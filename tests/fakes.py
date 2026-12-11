"""Stand-ins for the serial port, the MQTT client and the clock."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from pathlib import Path

from thermorossi_rs485.capture import Chunk, read_capture
from thermorossi_rs485.modbus import FrameParser, read_request
from thermorossi_rs485.module import Module

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> list[Chunk]:
    return read_capture(FIXTURES / name)


class Clock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class FakePort:
    """Hands out queued bytes, one queued chunk per read; keeps what is written."""

    def __init__(self, chunks: list[bytes] | None = None) -> None:
        self.incoming: deque[bytes] = deque(chunks or [])
        self.written: list[bytes] = []
        self._current = b""

    @property
    def in_waiting(self) -> int:
        if not self._current and self.incoming:
            self._current = self.incoming.popleft()
        return len(self._current)

    def read(self, size: int = 1) -> bytes:
        if not self._current and self.incoming:
            self._current = self.incoming.popleft()
        data, self._current = self._current[:size], self._current[size:]
        return data

    def write(self, data: bytes, /) -> int:
        self.written.append(bytes(data))
        return len(data)


class WiredPort(FakePort):
    """A port whose writes are answered at once by `respond`, as a device on the bus would."""

    def __init__(self, respond: Callable[[bytes], bytes | None]) -> None:
        super().__init__()
        self._respond = respond

    def write(self, data: bytes, /) -> int:
        super().write(data)
        answer = self._respond(bytes(data))
        if answer:
            self.incoming.append(answer)
        return len(data)


class FakePublisher:
    def __init__(self) -> None:
        self.published: list[tuple[str, str, bool]] = []
        self.subscribed: list[str] = []

    def publish(self, topic: str, payload: str, *, retain: bool) -> None:
        self.published.append((topic, payload, retain))

    def subscribe(self, topic: str) -> None:
        self.subscribed.append(topic)

    def on(self, topic: str) -> list[str]:
        return [payload for t, payload, _ in self.published if t == topic]


def mailbox(module: Module, now: float) -> tuple[int, int]:
    """Registers 0 and 1 of the module, as the panel reads them at `now`."""
    (poll,) = FrameParser().feed(read_request(66, 0, 4))
    answer = module.answer(poll, now)
    assert answer is not None
    return int.from_bytes(answer[3:5], "big"), int.from_bytes(answer[5:7], "big")
