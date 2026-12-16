"""The serial port: what is heard goes to the stove's state, what is asked of the module is
answered."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Protocol

from .capture import GAP
from .modbus import Frame, FrameParser
from .module import Module
from .stove import MODULE, Stove

log = logging.getLogger(__name__)

BAUD_RATE = 38400
# How long a read waits for a first byte: also how often `on_tick` runs when the bus is quiet.
READ_TIMEOUT = 0.01


class Port(Protocol):
    """What the link needs of a serial port; pyserial's `Serial` is one."""

    @property
    def in_waiting(self) -> int: ...

    def read(self, size: int = 1) -> bytes: ...

    def write(self, data: bytes, /) -> int | None: ...


def open_port(device: str) -> Port:
    import serial  # noqa: PLC0415 — only the commands that use a port need pyserial

    # Exclusive: a capture started beside the bridge would take half of its bytes.
    return serial.Serial(device, BAUD_RATE, timeout=READ_TIMEOUT, exclusive=True)


class Link:
    """Owns the port. With a module, answers the panel at address 66; without, only listens."""

    def __init__(
        self,
        port: Port,
        stove: Stove,
        module: Module | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._port = port
        self._stove = stove
        self._module = module
        self._clock = clock
        self._parser = FrameParser()
        self._last_byte: float | None = None
        self.frames = 0

    @property
    def dropped(self) -> int:
        """Bytes heard that made no frame."""
        return self._parser.dropped

    def step(self) -> list[tuple[float, bytes]]:
        """Read what the port has, answer what needs it. Returns what went over the bus, read
        and written, each with its time: what a capture beside the link would hear."""
        data = self._port.read(1)
        if data:
            data += self._port.read(self._port.in_waiting)
        now = self._clock()
        if not data:
            if self._last_byte is not None and now - self._last_byte > GAP:
                self._parser.gap()
                self._last_byte = None
            return []
        self._last_byte = now
        chunks = [(now, data)]
        frames = self._parser.feed(data)
        for i, frame in enumerate(frames):
            self.frames += 1
            # Anything heard after a request means the panel did not wait: answering now would
            # talk over it.
            late = i < len(frames) - 1 or self._parser.buffered > 0
            answer = self._handle(frame, now, late=late)
            if answer is not None:
                chunks.append((self._clock(), answer))
        return chunks

    def _handle(self, frame: Frame, now: float, *, late: bool) -> bytes | None:
        self._stove.observe(frame, now)
        if self._module is None:
            return None
        if late:
            if frame.address == MODULE:
                log.warning("too late to answer %s: the bus has moved on", frame.raw.hex(" "))
            return None
        answer = self._module.answer(frame, now)
        if answer is None:
            return None
        self._port.write(answer)
        log.debug("answered %s with %s", frame.raw.hex(" "), answer.hex(" "))
        return answer

    def run(
        self,
        stop: threading.Event,
        on_tick: Callable[[float], None],
        on_bus: Callable[[float, bytes], None] | None = None,
    ) -> None:
        """Step until `stop` is set, calling `on_tick` with the time after each step, and
        `on_bus` with what went over the bus."""
        while not stop.is_set():
            chunks = self.step()
            if on_bus is not None:
                for at, data in chunks:
                    on_bus(at, data)
            on_tick(self._clock())
