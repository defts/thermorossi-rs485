"""A stand-in for the stove's panel, to try a module on the bench, without a stove.

It polls the module at address 66 as the real panel does (docs/protocol.md); once it has adopted
it, it writes its state into it, obeys on and off, takes the power and fan levels, the schedule
and the schedule's switch the module gives, and writes everything again when the module asks. It
only talks to address 66, and only on a silent bus: it gives up if it hears anything before its
first poll, a real panel for one.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from .link import Port
from .modbus import Frame, FrameParser, Kind, read_request, write_request
from .module import Command
from .stove import FAN, MODULE, POWER

log = logging.getLogger(__name__)

CYCLE = 0.8
ANSWER_TIMEOUT = 0.1
# How long the bus must stay silent before the simulator speaks.
LISTEN = 1.0
FIRMWARE = "Panel simulator"
BOARD_VERSION = "no board"

# From docs/protocol.md, not from the module: the simulator checks the module against them.
OFF, STARTING, OFF_UNSCHEDULED = 7, 2, 1  # statuses
SETTINGS_COMMAND, SCHEDULE_COMMAND = 0x0001, 0x0002
SETTINGS_START, SETTINGS_COUNT = 7, 9  # the registers the panel then reads
SCHEDULE_START, SCHEDULE_COUNT = 24, 42
FLAGS, SCHEDULE_ON = 7, 1
POWER_LEVELS, FAN_LEVELS = range(1, 6), range(1, 7)


class BusBusyError(OSError):
    """Something else talks on the bus: perhaps a real panel."""


class Panel:
    """The panel's decisions, without the timing: tests drive it frame by frame."""

    def __init__(self) -> None:
        self.status = OFF
        self.power_level = 2  # the level it burns at once on
        self.fan_level = 1
        self.schedule_on = True
        self.schedule = [0] * SCHEDULE_COUNT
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
        if not self.adopted or not answer.values[0] & 0x8000:
            if not self.adopted:
                log.info("module adopted")
            self.adopted = True
            return [self._firmware(), write_request(MODULE, 0, self._state(66))]
        mailbox = answer.values[1]
        if mailbox == SETTINGS_COMMAND:
            return [self.settings_request()]
        if mailbox == SCHEDULE_COMMAND:
            return [self.schedule_request()]
        return self._run(mailbox)

    def _run(self, mailbox: int) -> list[bytes]:
        if mailbox == 0:
            return []
        try:
            command = Command(mailbox)
        except ValueError:
            log.warning("unknown command 0x%04x", mailbox)
            return []
        self.commands.append(command)
        before = self.status
        self.status = STARTING if command is Command.ON else OFF
        log.info("command %s: status %d", command.name.lower(), self.status)
        if self.status == before:
            return []  # nothing changed: the real panel writes nothing back
        return [self._state_write()]

    def settings_request(self) -> bytes:
        return read_request(MODULE, SETTINGS_START, SETTINGS_COUNT)

    def schedule_request(self) -> bytes:
        return read_request(MODULE, SCHEDULE_START, SCHEDULE_COUNT)

    def on_reply(self, request: bytes, reply: Frame | None) -> list[bytes]:
        """What the panel writes after the module answered `reply` to `request`."""
        if reply is None or reply.kind is not Kind.READ_RESPONSE:
            return []
        if request == self.schedule_request() and len(reply.values) == SCHEDULE_COUNT:
            self.schedule = list(reply.values)
            log.info("schedule taken")
            return [self._state_write()]
        if request != self.settings_request() or len(reply.values) != SETTINGS_COUNT:
            return []
        self.schedule_on = bool(reply.values[FLAGS - SETTINGS_START] & SCHEDULE_ON)
        power, fan = (reply.values[r - SETTINGS_START] for r in (POWER, FAN))
        if power in POWER_LEVELS:
            self.power_level = power
        if fan in FAN_LEVELS:
            self.fan_level = fan
        log.info(
            "power level %d, fan level %d, schedule %s",
            self.power_level,
            self.fan_level,
            "on" if self.schedule_on else "off",
        )
        return [self._state_write()]

    def _state_write(self) -> bytes:
        return write_request(MODULE, 1, self._state(25)[1:])

    def _state(self, count: int) -> list[int]:
        """Registers 0 to count - 1 of the module, as the panel fills them."""
        registers = [0] * 66
        registers[0] = 0x8000
        registers[3] = 0x2000
        registers[6] = (
            OFF_UNSCHEDULED if self.status == OFF and not self.schedule_on else self.status
        )
        registers[FLAGS] = SCHEDULE_ON if self.schedule_on else 0
        registers[POWER] = 0 if self.status == OFF else self.power_level
        registers[FAN] = self.fan_level
        registers[15] = 160
        registers[17:21] = [99] * 4
        registers[21] = self.flue_gas
        registers[22] = self.clock
        registers[SCHEDULE_START:] = self.schedule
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
        frames = panel.on_answer(answer)
        while frames:
            frame = frames.pop(0)
            port.write(frame)
            frames += panel.on_reply(frame, _wait_answer(port, frame, clock, sleep))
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
