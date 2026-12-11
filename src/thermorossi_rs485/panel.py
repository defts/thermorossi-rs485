"""A stand-in for the stove's panel, to try a module on the bench, without a stove.

It polls the module at address 66 as the real panel does (docs/protocol.md); once it has adopted
it, it writes its state into it and obeys on and off. It only talks to address 66, and only on a
silent bus: it gives up if it hears anything before its first poll, a real panel for one.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from .link import Port
from .modbus import Frame, FrameParser, Kind, read_request, write_request
from .module import Command
from .stove import MODULE

log = logging.getLogger(__name__)

CYCLE = 0.8
ANSWER_TIMEOUT = 0.1
# How long the bus must stay silent before the simulator speaks.
LISTEN = 1.0
FIRMWARE = "Panel simulator"
BOARD_VERSION = "no board"

# Statuses, from docs/protocol.md.
OFF, STARTING = 7, 2


class BusBusyError(OSError):
    """Something else talks on the bus: perhaps a real panel."""


class Panel:
    """The panel's decisions, without the timing: tests drive it frame by frame."""

    def __init__(self) -> None:
        self.status = OFF
        self.power = 0
        self.flue_gas = 30
        self.clock = 12 * 64  # Monday 12:00
        self.adopted = False
        self.commands: list[Command] = []

    def poll(self) -> bytes:
        return read_request(MODULE, 0, 4)

    def on_answer(self, answer: Frame | None) -> list[bytes]:
        """What the panel writes after the module answered `answer` to its poll (None: no
        answer)."""
        if answer is None or answer.kind is not Kind.READ_RESPONSE or len(answer.values) < 4:
            return []
        if not self.adopted:
            self.adopted = True
            log.info("module adopted")
            return [self._firmware(), write_request(MODULE, 0, self._state(66))]
        mailbox = answer.values[1]
        if mailbox == 0:
            return []
        try:
            command = Command(mailbox)
        except ValueError:
            log.warning("unknown command 0x%04x", mailbox)
            return []
        self.commands.append(command)
        before = self.status
        self.status, self.power = (STARTING, 2) if command is Command.ON else (OFF, 0)
        log.info("command %s: status %d", command.name.lower(), self.status)
        if self.status == before:
            return []  # nothing changed: the real panel writes nothing back
        return [write_request(MODULE, 1, self._state(25)[1:])]

    def _state(self, count: int) -> list[int]:
        """Registers 0 to count - 1 of the module, as the panel fills them."""
        registers = [0] * 66
        registers[0] = 0x8000
        registers[3] = 0x2000
        registers[6] = self.status
        registers[7] = 1
        registers[12] = self.power
        registers[13] = 1
        registers[15] = 160
        registers[17:21] = [99] * 4
        registers[21] = self.flue_gas
        registers[22] = self.clock
        return registers[:count]

    def _firmware(self) -> bytes:
        text = FIRMWARE.ljust(32, " ")[:32] + BOARD_VERSION.ljust(17, " ")[:17]
        return write_request(MODULE, 128, [ord(c) for c in text])


def run_panel(
    port: Port,
    *,
    seconds: float,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Panel:
    """Drive `port` as the panel would, for `seconds`, once the bus has stayed silent."""
    _listen(port, clock, sleep)
    panel = Panel()
    end = clock() + seconds
    while clock() < end:
        start = clock()
        poll = panel.poll()
        port.write(poll)
        answer = _wait_answer(port, poll, clock, sleep)
        for frame in panel.on_answer(answer):
            port.write(frame)
            _wait_answer(port, frame, clock, sleep)
        sleep(max(0.0, CYCLE - (clock() - start)))
    return panel


def _listen(port: Port, clock: Callable[[], float], sleep: Callable[[float], None]) -> None:
    deadline = clock() + LISTEN
    while clock() < deadline:
        if port.in_waiting or port.read(1):
            raise BusBusyError("the bus is not silent: the simulator only runs on a bench")
        sleep(0.01)


def _wait_answer(
    port: Port, request: bytes, clock: Callable[[], float], sleep: Callable[[float], None]
) -> Frame | None:
    """The module's answer to `request`, within the panel's timeout."""
    parser = FrameParser()
    parser.feed(request)  # what was asked tells how long the answer is
    deadline = clock() + ANSWER_TIMEOUT
    while clock() < deadline:
        for frame in parser.feed(port.read(port.in_waiting or 1)):
            if frame.address == MODULE and frame.kind in (Kind.READ_RESPONSE, Kind.WRITE_RESPONSE):
                return frame
        sleep(0.002)
    log.warning("no answer from the module")
    return None
