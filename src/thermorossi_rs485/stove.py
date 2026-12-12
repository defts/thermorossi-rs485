"""The stove's state, rebuilt from what the panel says on the bus.

The panel writes its state into the Wi-Fi module (slave 66) and exchanges with the power board
(slave 55) every cycle. `Stove` listens to both and keeps the registers; `StoveState` is what they
mean. The register map is in docs/protocol.md.
"""

from __future__ import annotations

import re
import threading
from dataclasses import asdict, dataclass
from datetime import datetime
from itertools import pairwise
from typing import Any

from .modbus import Frame, Kind

MODULE = 66
BOARD = 55

# A module the panel has not polled for this long is no longer adopted.
LINK_TIMEOUT = 10.0
# Longer than this between two readings of the auger, the time in between is not counted.
AUGER_MAX_STEP = 2.0

STATUSES = {
    0: "off",
    1: "off",
    2: "starting",
    3: "working",
    4: "waiting_to_start",
    5: "temperature_reached",
    6: "no_schedule",
    7: "waiting_for_schedule",
    8: "alarm",
    9: "summer_shutdown",
}
STATUS_OPTIONS = list(dict.fromkeys(STATUSES.values()))
# Statuses in which the stove is on.
ON_STATUSES = frozenset({2, 3, 4, 5})
ALARM_STATUS = 8

# Register 35 of the board, the sub-step bit removed.
PHASES = {
    0: "off",
    2: "off",  # the fire out, the exhaust fan stopped: the fans cool the stove down
    12: "igniting",
    13: "igniting",
    15: "igniting",
    14: "burning",
    4: "shutting_down",
    6: "shutting_down",
}
PHASE_OPTIONS = list(dict.fromkeys(PHASES.values()))
SUB_STEP = 0x20

ALARMS = [
    "no_pellets",
    "ignition_failed",
    "flue_gas_blocked",
    "maximum_temperature",
    "flue_gas_probe_disconnected",
    "exhaust_fan_speed_sensor",
    "exhaust_fan_fault",
    "seismic",
    "probe_s1_disconnected",
    "probe_s2_disconnected",
    "domestic_water_probe_disconnected",
    "sta_probe_disconnected",
    "cleaning_motor",
    "ash_drawer_full",
    "ash_drawer_missing",
    "display_timeout",
    "stg_probe_disconnected",
]

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
SLOTS_A_DAY = 3
HOURS, MINUTES = 24, 60
WEEK_MINUTES = 7 * 1440

# Module registers (written by the panel).
STATUS, FLAGS, ALARMS_LOW, ALARMS_HIGH, PELLETS = 6, 7, 8, 9, 10
POWER, FAN, SETPOINT, FLUE_GAS, CLOCK = 12, 13, 15, 21, 22
SCHEDULE = range(24, 66)
# Board registers (read from it, or written by the panel).
AUGER, EXHAUST_FAN, BOARD_TEMPERATURE, PHASE = 2, 5, 10, 35


@dataclass(frozen=True)
class StoveState:
    """What the stove is doing. None: not known yet. Field names are the entity keys of
    docs/home-assistant.md."""

    stove: str | None = None
    status: str | None = None
    status_code: int | None = None
    phase: str | None = None
    phase_code: int | None = None
    flue_gas_temperature: int | None = None
    power_level: int | None = None
    fan_level: int | None = None
    setpoint: float | None = None
    alarm: str | None = None
    alarms: tuple[str, ...] = ()
    alarm_code: int | None = None
    pellets_low: str | None = None
    schedule: str | None = None
    # Each day's slots, `06:30-09:00 17:30-22:00`, empty for none.
    monday: str | None = None
    tuesday: str | None = None
    wednesday: str | None = None
    thursday: str | None = None
    friday: str | None = None
    saturday: str | None = None
    sunday: str | None = None
    panel_link: str = "OFF"
    stove_clock: str | None = None
    clock_offset: int | None = None
    exhaust_fan_speed: int | None = None
    board_temperature: int | None = None
    auger: str | None = None
    auger_run_time: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["alarms"] = list(self.alarms)
        return data


class Stove:
    """Listens to the bus and keeps what the panel said. Safe to share between threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._module: dict[int, int] = {}
        self._board: dict[int, int] = {}
        self._last_poll: float | None = None
        self._auger: tuple[float, bool] | None = None
        self._auger_run_time = 0.0
        self._clock: tuple[int, datetime] | None = None

    def observe(self, frame: Frame, now: float) -> None:
        """Take in one frame heard on the bus at `now` (seconds, monotonic)."""
        with self._lock:
            if frame.address == MODULE:
                if frame.kind is Kind.READ_REQUEST:
                    self._last_poll = now
                elif frame.kind is Kind.WRITE_REQUEST:
                    self._module.update(frame.registers())
            elif frame.address == BOARD and frame.kind in (Kind.READ_RESPONSE, Kind.WRITE_REQUEST):
                registers = frame.registers()
                self._board.update(registers)
                if AUGER in registers:
                    self._count_auger(now, on=bool(registers[AUGER] & 1))

    def _count_auger(self, now: float, *, on: bool) -> None:
        if self._auger is not None:
            then, was_on = self._auger
            if was_on and 0 <= now - then <= AUGER_MAX_STEP:
                self._auger_run_time += now - then
        self._auger = (now, on)

    def state(self, now: float, local_time: datetime | None = None) -> StoveState:
        """The state at `now`; with the local time, the stove's clock offset too.

        The offset compares the stove's clock with the local time of the first call that saw it
        change: the panel writes it as its minute turns, and a later comparison would be up to a
        minute off.
        """
        with self._lock:
            module, board = dict(self._module), dict(self._board)
            linked = self._last_poll is not None and now - self._last_poll <= LINK_TIMEOUT
            auger_run_time = round(self._auger_run_time, 1)
            clock_time = None
            if local_time is not None and CLOCK in module:
                if self._clock is None or self._clock[0] != module[CLOCK]:
                    self._clock = (module[CLOCK], local_time)
                clock_time = self._clock[1]
        return decode(
            module, board, linked=linked, auger_run_time=auger_run_time, local_time=clock_time
        )


def decode(
    module: dict[int, int],
    board: dict[int, int],
    *,
    linked: bool,
    auger_run_time: float,
    local_time: datetime | None,
) -> StoveState:
    """The meaning of the module's and the board's registers. What the module holds is the
    panel's word only while the panel polls it: unknown otherwise."""
    if not linked:
        module = {}
    status_code = module[STATUS] & 0xFF if STATUS in module else None
    phase_code = board.get(PHASE)
    alarm_code = None
    if ALARMS_LOW in module and ALARMS_HIGH in module:
        alarm_code = module[ALARMS_HIGH] << 16 | module[ALARMS_LOW]
    clock = clock_minutes(module.get(CLOCK))
    alarm = None
    if alarm_code is not None or status_code is not None:
        alarm = _on((alarm_code or 0) != 0 or status_code == ALARM_STATUS)
    return StoveState(
        stove=None if status_code is None else _on(status_code in ON_STATUSES),
        status=None if status_code is None else STATUSES.get(status_code),
        status_code=status_code,
        phase=None if phase_code is None else _phase(phase_code),
        phase_code=phase_code,
        flue_gas_temperature=module.get(FLUE_GAS),
        power_level=module.get(POWER),
        fan_level=module.get(FAN),
        setpoint=_temperature(module.get(SETPOINT)),
        alarm=alarm,
        alarms=_alarm_names(alarm_code or 0),
        alarm_code=alarm_code,
        pellets_low=None if PELLETS not in module else _on(module[PELLETS] != 0),
        schedule=None if FLAGS not in module else _on(bool(module[FLAGS] & 1)),
        **_days(module),
        panel_link=_on(linked),
        stove_clock=None if clock is None else _clock_text(clock),
        clock_offset=None if clock is None or local_time is None else _offset(clock, local_time),
        exhaust_fan_speed=board.get(EXHAUST_FAN),
        board_temperature=board.get(BOARD_TEMPERATURE),
        auger=None if AUGER not in board else _on(bool(board[AUGER] & 1)),
        auger_run_time=auger_run_time,
    )


def _on(value: bool) -> str:  # noqa: FBT001 — a mapping, not a flag
    return "ON" if value else "OFF"


def _phase(code: int) -> str | None:
    if code >= 2 * SUB_STEP:
        return None
    return PHASES.get(code & ~SUB_STEP)


def _temperature(value: int | None) -> float | None:
    """A setpoint or room temperature: quarter degrees from -18 °C; 0 means none."""
    if not value:
        return None
    return value * 0.25 - 18


def _alarm_names(code: int) -> tuple[str, ...]:
    return tuple(
        ALARMS[bit] if bit < len(ALARMS) else f"bit_{bit}" for bit in range(32) if code >> bit & 1
    )


def clock_minutes(value: int | None) -> int | None:
    """Minutes since Monday 00:00 on the stove's clock register. The panel sends 0 before its
    clock, so 0 is unknown."""
    if not value:
        return None
    day, hour, minute = value >> 11, (value >> 6) & 0x1F, value & 0x3F
    if day > 6 or hour > 23 or minute > 59:
        return None
    return day * 1440 + hour * 60 + minute


def clock_register(minutes: int) -> int:
    """The clock register for `minutes` since Monday 00:00."""
    day, rest = divmod(minutes % WEEK_MINUTES, 1440)
    return day * 2048 + (rest // 60) * 64 + rest % 60


def _clock_text(minutes: int) -> str:
    day, rest = divmod(minutes, 1440)
    return f"{DAY_NAMES[day]} {rest // 60:02d}:{rest % 60:02d}"


def _offset(clock: int, local_time: datetime) -> int:
    """The stove's clock minus the local time, in minutes, the shortest way round the week."""
    local = local_time.weekday() * 1440 + local_time.hour * 60 + local_time.minute
    return (clock - local + WEEK_MINUTES // 2) % WEEK_MINUTES - WEEK_MINUTES // 2


Slot = tuple[int, int]  # on and off, each hour << 8 | minute


def _days(module: dict[int, int]) -> dict[str, str | None]:
    """Each day's slots as text, once the panel has sent the whole schedule."""
    if any(r not in module for r in SCHEDULE):
        return dict.fromkeys(DAYS)
    days: dict[str, str | None] = {}
    for d, day in enumerate(DAYS):
        base = SCHEDULE.start + 6 * d
        slots = [(module[base + 2 * s], module[base + 2 * s + 1]) for s in range(SLOTS_A_DAY)]
        days[day] = day_text(slots)
    return days


def day_text(slots: list[Slot]) -> str:
    """`06:30-09:00 17:30-22:00`: the slots in use (on and off differ), empty for none."""
    return " ".join(f"{_time(on)}-{_time(off)}" for on, off in slots if on != off)


def parse_day(text: str) -> list[int]:
    """A day's 6 schedule registers for slots written as `day_text` writes them. Raises
    ValueError with what is wrong."""
    slots = [_slot(word) for word in text.split()]
    if len(slots) > SLOTS_A_DAY:
        raise ValueError(f"{SLOTS_A_DAY} slots a day at most")
    for before, after in pairwise(slots):
        if after[0] < before[1]:
            raise ValueError("slots must follow each other")
    registers = [0] * 2 * SLOTS_A_DAY
    for s, (on, off) in enumerate(slots):
        registers[2 * s : 2 * s + 2] = [on, off]
    return registers


def _slot(word: str) -> Slot:
    on, sep, off = word.partition("-")
    start, end = _parse_time(on), _parse_time(off)
    if not sep or start is None or end is None:
        raise ValueError(f"{word}: a slot is written 06:30-09:00")
    if end <= start:
        raise ValueError(f"{word}: a slot ends after it starts")
    return start, end


def _parse_time(text: str) -> int | None:
    match = re.fullmatch(r"([0-9]{1,2}):([0-9]{2})", text)
    if match is None:
        return None
    hour, minute = int(match[1]), int(match[2])
    if hour >= HOURS or minute >= MINUTES:
        return None
    return hour << 8 | minute


def _time(value: int) -> str:
    return f"{value >> 8:02d}:{value & 0xFF:02d}"
