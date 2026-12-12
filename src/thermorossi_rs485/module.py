"""The Wi-Fi module the panel looks for at address 66: its registers, and its command mailbox.

The panel reads registers 0-3 about every 0.8 s and runs the command it finds in register 1. The
rules of the mailbox are in docs/home-assistant.md#commands.
"""

from __future__ import annotations

import logging
import threading
from enum import Enum

from .modbus import (
    READ_HOLDING,
    WRITE_MULTIPLE,
    WRITE_SINGLE,
    Frame,
    Kind,
    read_response,
    write_response,
)
from .stove import FAN, LINK_TIMEOUT, MODULE, POWER, SCHEDULE, StoveState

log = logging.getLogger(__name__)

REGISTERS = 256
COUNTER, MAILBOX, FLAGS = 0, 1, 3
COUNTER_BASE = 0x8000
# What a fresh official module answers: enough for the panel to adopt it.
FRESH_FLAGS = 0x2006
# A command the panel read but did not clear is cleared this long after.
COMMAND_TTL = 5.0
# Polled this long without the schedule, the module asks the panel for all its registers: long
# enough for the panel to send them on its own after adopting the module at its power-on.
ASK_AFTER = 5.0
ASK_AGAIN = 60.0

# The command that makes the panel read registers 7-15 and take the settings in them.
SETTINGS_COMMAND = 0x0001
SETTINGS = range(7, 16)


class Command(Enum):
    ON = 0x5A00
    OFF = 0xA500


class Setting(Enum):
    """A setting the panel takes from the module: its register, its lowest and highest value."""

    POWER_LEVEL = (POWER, 1, 5)
    FAN_LEVEL = (FAN, 1, 6)

    @property
    def key(self) -> str:
        """Its entity key, and the topic its MQTT commands come on."""
        return self.name.lower()

    @property
    def label(self) -> str:
        return self.name.lower().replace("_", " ")

    @property
    def register(self) -> int:
        return self.value[0]

    @property
    def lowest(self) -> int:
        return self.value[1]

    @property
    def highest(self) -> int:
        return self.value[2]


def refusal(command: Command, state: StoveState) -> str | None:
    """Why `command` must not be sent in `state`; None when it can be."""
    if state.panel_link != "ON":
        return "the panel does not poll the module"
    if command is Command.ON and state.phase == "shutting_down":
        return "the fire is shutting down"
    return None


def setting_refusal(setting: Setting, value: int, state: StoveState) -> str | None:
    """Why `setting` must not be changed to `value` in `state`; None when it can be."""
    if state.panel_link != "ON":
        return "the panel does not poll the module"
    if state.power_level is None:
        return "the stove's power level is not known yet"
    if state.power_level == 0:
        return "the stove is off: the panel would get power level 0 back"
    if not setting.lowest <= value <= setting.highest:
        return f"{value} is not within {setting.lowest}-{setting.highest}"
    return None


class Module:
    """Slave 66. `answer` is called by the bus for every frame; `send` and `change` by whoever
    commands. Safe to share between threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._registers = [0] * REGISTERS
        self._known: set[int] = set()
        self._settings: dict[int, int] = {}
        self._settings_read = False
        self._delivered: float | None = None
        self._last_heard: float | None = None
        self._first_heard: float | None = None
        self._asked: float | None = None
        self._reset()

    def _reset(self) -> None:
        """As fresh as at power-on: what the panel adopts, and an empty mailbox."""
        self._registers = [0] * REGISTERS
        self._registers[COUNTER] = COUNTER_BASE
        self._registers[FLAGS] = FRESH_FLAGS
        self._known = set()
        self._settings = {}
        self._settings_read = False
        self._delivered = None
        self._first_heard = None
        self._asked = None

    def send(self, command: Command) -> None:
        """Put `command` in the mailbox, in place of one still waiting."""
        with self._lock:
            self._settings = {}
            self._post(command.value)
        log.info("command %s in the mailbox", command.name.lower())

    def change(self, setting: Setting, value: int) -> str | None:
        """Ask the panel to take `value` for `setting`, with any other change still waiting.
        Returns why the module did not, None when it did."""
        with self._lock:
            if not self._known.issuperset(SETTINGS):
                # The panel reads all of registers 7-15: it must get its own back but for the
                # one that changes.
                return "the panel has not sent its settings yet"
            mailbox = self._registers[MAILBOX]
            if mailbox not in (0, SETTINGS_COMMAND):
                return "on or off still waits for the panel"
            waiting = mailbox == SETTINGS_COMMAND
            self._settings = {**(self._settings if waiting else {}), setting.register: value}
            self._post(SETTINGS_COMMAND)
        log.info("%s %d in the mailbox", setting.label, value)
        return None

    def _post(self, command: int) -> None:
        counter = self._registers[COUNTER]
        self._registers[COUNTER] = COUNTER_BASE | ((counter + 1) & 0x7FFF)
        self._registers[MAILBOX] = command
        self._settings_read = False
        self._delivered = None

    def answer(self, frame: Frame, now: float) -> bytes | None:
        """What the module answers to `frame`, heard at `now`; None when it stays silent."""
        if (
            frame.address != MODULE
            or frame.kind not in (Kind.READ_REQUEST, Kind.WRITE_REQUEST)
            or frame.start is None
        ):
            return None
        with self._lock:
            if self._last_heard is not None and now - self._last_heard > LINK_TIMEOUT:
                log.info(
                    "the panel is back after %.0f s: the module starts afresh",
                    now - self._last_heard,
                )
                self._reset()
            self._last_heard = now
            if self._first_heard is None:
                self._first_heard = now
            self._expire(now)
            if frame.function == READ_HOLDING:
                self._ask(now)
                return self._read(frame.start, frame.count, now)
            if frame.function in (WRITE_MULTIPLE, WRITE_SINGLE):
                self._write(frame.start, frame.values)
                if frame.function == WRITE_SINGLE:
                    return frame.raw
                return write_response(MODULE, frame.start, frame.count)
        return None

    def _ask(self, now: float) -> None:
        """Without the schedule, put 0 in register 0: the panel then writes all its registers
        again, register 0 back to 0x8000 with them."""
        if self._known.issuperset(SCHEDULE) or self._first_heard is None:
            return
        if now - self._first_heard < ASK_AFTER:
            return
        if self._asked is not None and now - self._asked < ASK_AGAIN:
            return
        self._asked = now
        self._registers[COUNTER] = 0
        log.info("asking the panel for its schedule")

    def _read(self, start: int, count: int, now: float) -> bytes:
        values = [self._registers[r] if r < REGISTERS else 0 for r in range(start, start + count)]
        if self._settings and start <= SETTINGS.start and SETTINGS.stop <= start + count:
            for register, value in self._settings.items():
                values[register - start] = value
            self._settings_read = True
        if start <= MAILBOX < start + count and values[MAILBOX - start] and self._delivered is None:
            self._delivered = now
        return read_response(MODULE, values)

    def _write(self, start: int, values: tuple[int, ...]) -> None:
        for register, value in enumerate(values, start):
            if register == MAILBOX:
                # Only a 0 after the panel read the command means something: it took it. The
                # panel also pushes register 1 with its state, which must not wipe a command;
                # nor settings it has not read yet.
                if value == 0 and self._delivered is not None and self._taken():
                    log.info("command taken by the panel")
                    self._clear()
            elif register < REGISTERS:
                self._registers[register] = value
                self._known.add(register)

    def _taken(self) -> bool:
        return self._registers[MAILBOX] != SETTINGS_COMMAND or self._settings_read

    def _expire(self, now: float) -> None:
        if (
            self._registers[MAILBOX]
            and self._delivered is not None
            and now - self._delivered >= COMMAND_TTL
        ):
            log.info("command not taken by the panel: cleared")
            self._clear()

    def _clear(self) -> None:
        self._registers[MAILBOX] = 0
        self._settings = {}
        self._settings_read = False
        self._delivered = None
