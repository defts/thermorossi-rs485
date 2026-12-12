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
from .stove import DAYS, FAN, FLAGS, LINK_TIMEOUT, MODULE, POWER, SCHEDULE, StoveState

log = logging.getLogger(__name__)

REGISTERS = 256
COUNTER, MAILBOX, MODEL = 0, 1, 3
COUNTER_BASE = 0x8000
# What a fresh official module answers: enough for the panel to adopt it.
FRESH_FLAGS = 0x2006
# A command the panel read but did not clear is cleared this long after.
COMMAND_TTL = 5.0
# Polled this long without the schedule, the module asks the panel for all its registers: long
# enough for the panel to send them on its own after adopting the module at its power-on.
ASK_AFTER = 5.0
ASK_AGAIN = 60.0

# The commands that make the panel read the module's registers and take what is in them: the
# settings (the flags, the power and fan levels, the setpoint), and the schedule.
SETTINGS_COMMAND, SCHEDULE_COMMAND = 0x0001, 0x0002
SETTINGS = range(7, 16)
READS = {SETTINGS_COMMAND: SETTINGS, SCHEDULE_COMMAND: SCHEDULE}
SCHEDULE_ON = 1  # bit 0 of the flags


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
        return "the stove is off: what the panel does with a level then is not known"
    if not setting.lowest <= value <= setting.highest:
        return f"{value} is not within {setting.lowest}-{setting.highest}"
    return None


def schedule_refusal(state: StoveState) -> str | None:
    """Why the schedule must not be changed, or turned on or off, in `state`; None when it can
    be."""
    if state.panel_link != "ON":
        return "the panel does not poll the module"
    return None


class Module:
    """Slave 66. `answer` is called by the bus for every frame; `send`, `change`,
    `switch_schedule` and `set_day` by whoever commands. Safe to share between threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._registers = [0] * REGISTERS
        self._known: set[int] = set()
        # What the module answers in place of the panel's own registers, while the command that
        # makes the panel read them waits; and whether the panel has read them.
        self._pending: dict[int, int] = {}
        self._pending_read = False
        self._power: int | None = None  # the power level the panel last said, the stove burning
        self._delivered: float | None = None
        self._last_heard: float | None = None
        self._first_heard: float | None = None
        self._asked: float | None = None
        self._reset()

    def _reset(self) -> None:
        """As fresh as at power-on: what the panel adopts, and an empty mailbox."""
        self._registers = [0] * REGISTERS
        self._registers[COUNTER] = COUNTER_BASE
        self._registers[MODEL] = FRESH_FLAGS
        self._known = set()
        self._pending = {}
        self._pending_read = False
        self._power = None
        self._delivered = None
        self._first_heard = None
        self._asked = None

    def send(self, command: Command) -> None:
        """Put `command` in the mailbox, in place of one still waiting."""
        with self._lock:
            self._pending = {}
            self._post(command.value)
        log.info("command %s in the mailbox", command.name.lower())

    def change(self, setting: Setting, value: int) -> str | None:
        """Ask the panel to take `value` for `setting`, with any other setting still waiting.
        Returns why the module did not, None when it did."""
        with self._lock:
            reason = self._post_settings({setting.register: value})
        if reason is None:
            log.info("%s %d in the mailbox", setting.label, value)
        return reason

    def switch_schedule(self, *, on: bool) -> str | None:
        """Ask the panel to turn its weekly schedule on or off. Returns why the module did not,
        None when it did."""
        with self._lock:
            flags = self._registers[FLAGS]
            if self._registers[MAILBOX] == SETTINGS_COMMAND:
                flags = self._pending.get(FLAGS, flags)
            flags = flags | SCHEDULE_ON if on else flags & ~SCHEDULE_ON
            reason = self._post_settings({FLAGS: flags})
        if reason is None:
            log.info("schedule %s in the mailbox", "on" if on else "off")
        return reason

    def _post_settings(self, changes: dict[int, int]) -> str | None:
        """With the lock held."""
        if not self._known.issuperset(SETTINGS):
            # The panel reads all of registers 7-15: it must get its own back but for the ones
            # that change.
            return "the panel has not sent its settings yet"
        mailbox = self._registers[MAILBOX]
        if mailbox not in (0, SETTINGS_COMMAND):
            return "another command still waits for the panel"
        pending = {**(self._pending if mailbox == SETTINGS_COMMAND else {}), **changes}
        if not self._registers[POWER] and POWER not in pending:
            # Off, the panel says power 0: it gets back the level it last burnt at.
            if self._power is None:
                return "the panel's power level is not known yet: it tells it once the stove burns"
            pending[POWER] = self._power
        self._pending = pending
        self._post(SETTINGS_COMMAND)
        return None

    def set_day(self, day: int, registers: list[int]) -> str | None:
        """Ask the panel to take `registers`, the 6 of a schedule day (0: Monday), with any other
        day still waiting. Returns why the module did not, None when it did."""
        with self._lock:
            if not self._known.issuperset(SCHEDULE):
                # The panel reads the whole week: it must get its own days back.
                return "the panel has not sent its schedule yet"
            mailbox = self._registers[MAILBOX]
            if mailbox not in (0, SCHEDULE_COMMAND):
                return "another command still waits for the panel"
            base = SCHEDULE.start + 6 * day
            changes = dict(zip(range(base, base + 6), registers, strict=True))
            self._pending = {**(self._pending if mailbox == SCHEDULE_COMMAND else {}), **changes}
            self._post(SCHEDULE_COMMAND)
        log.info("%s's slots in the mailbox", DAYS[day])
        return None

    def _post(self, command: int) -> None:
        counter = self._registers[COUNTER]
        self._registers[COUNTER] = COUNTER_BASE | ((counter + 1) & 0x7FFF)
        self._registers[MAILBOX] = command
        self._pending_read = False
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
        mailbox = self._registers[MAILBOX]
        needed = READS.get(mailbox)
        if self._pending and needed and start <= needed.start and needed.stop <= start + count:
            for register, value in self._pending.items():
                values[register - start] = value
            self._pending_read = True
            if mailbox == SCHEDULE_COMMAND:
                # The panel has another schedule now, and writes it only when asked: the module
                # asks, and does not know it until it comes.
                self._known -= set(SCHEDULE)
                self._registers[COUNTER] = 0
                self._asked = now
        if start <= MAILBOX < start + count and values[MAILBOX - start] and self._delivered is None:
            self._delivered = now
        return read_response(MODULE, values)

    def _write(self, start: int, values: tuple[int, ...]) -> None:
        for register, value in enumerate(values, start):
            if register == MAILBOX:
                # Only a 0 after the panel read the command means something: it took it. The
                # panel also pushes register 1 with its state, which must not wipe a command;
                # nor registers it has not read yet.
                if value == 0 and self._delivered is not None and self._taken():
                    log.info("command taken by the panel")
                    self._clear()
            elif register < REGISTERS:
                self._registers[register] = value
                self._known.add(register)
                if register == POWER and value:
                    self._power = value

    def _taken(self) -> bool:
        return self._registers[MAILBOX] not in READS or self._pending_read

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
        self._pending = {}
        self._pending_read = False
        self._delivered = None
