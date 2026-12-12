from datetime import UTC, datetime, timedelta

import pytest
from fakes import fixture

from thermorossi_rs485.capture import Chunk, replay
from thermorossi_rs485.modbus import FrameParser, read_request, read_response, write_request
from thermorossi_rs485.stove import (
    LINK_TIMEOUT,
    Stove,
    StoveState,
    day_text,
    decode,
    parse_day,
)


def heard(chunks: list[Chunk]) -> tuple[Stove, float, list[StoveState]]:
    """The stove after a capture, the time of its last frame, and its successive states."""
    stove, now = Stove(), 0.0
    states: list[StoveState] = []
    for now, frame in replay(chunks):
        stove.observe(frame, now)
        state = stove.state(now)
        if not states or state != states[-1]:
            states.append(state)
    return stove, now, states


def test_after_adoption_the_whole_state_is_known() -> None:
    stove, now, _ = heard(fixture("adoption.txt"))
    state = stove.state(now)
    assert state.panel_link == "ON"
    assert state.stove == "OFF"
    assert state.status == "waiting_for_schedule"
    assert state.status_code == 7
    assert state.phase == "off"
    assert state.power_level == 0
    assert state.fan_level == 1
    assert state.setpoint == 22.0
    assert state.flue_gas_temperature == 34
    assert state.alarm == "OFF"
    assert state.alarms == ()
    assert state.pellets_low == "OFF"
    assert state.schedule == "ON"
    assert state.stove_clock == "Mon 12:00"
    assert state.sunday == "06:30-09:00 17:30-22:00"


def test_on_then_off_as_the_panel_reports_them() -> None:
    _, _, states = heard(fixture("on-off.txt"))
    stoves = [s.stove for s in states if s.stove is not None]
    assert stoves[0] == "ON"
    assert stoves[-1] == "OFF"
    phases = [s.phase for s in states]
    assert phases.index("igniting") < phases.index("shutting_down")
    assert max(s.power_level or 0 for s in states) == 2


def test_after_a_restart_the_schedule_is_unknown() -> None:
    stove, now, _ = heard(fixture("on-off.txt"))
    assert stove.state(now).monday is None


def test_the_board_alone_tells_the_fire_and_the_auger() -> None:
    stove, now, states = heard(fixture("burning.txt"))
    assert states[0].phase == "burning"
    state = stove.state(now)
    assert state.phase == "shutting_down"
    assert state.phase_code == 38
    assert state.status is None
    assert state.panel_link == "OFF"
    assert state.exhaust_fan_speed is not None
    assert state.exhaust_fan_speed > 2000
    assert state.board_temperature == 33
    assert 5 < state.auger_run_time < 40


def test_the_link_drops_when_the_panel_stops_polling() -> None:
    stove = Stove()
    for frame in FrameParser().feed(read_request(66, 0, 4) + write_request(66, 6, [3])):
        stove.observe(frame, 100.0)
    assert stove.state(100.0 + LINK_TIMEOUT).status == "working"
    state = stove.state(100.0 + LINK_TIMEOUT + 0.1)
    assert state.panel_link == "OFF"
    assert state.status is None  # no longer the panel's word


def test_a_long_silence_of_the_board_does_not_count_as_auger_time() -> None:
    stove = Stove()
    parser = FrameParser()
    on = [0] * 32
    on[2] = 97
    for now in (0.0, 1.0, 10.0):
        for frame in parser.feed(read_request(55, 0, 32) + read_response(55, on)):
            stove.observe(frame, now)
    assert stove.state(10.0).auger_run_time == 1.0


def module(**registers: int) -> dict[int, int]:
    names = {"status": 6, "flags": 7, "low": 8, "high": 9, "pellets": 10, "clock": 22}
    return {names[k]: v for k, v in registers.items()}


def state_of(
    registers: dict[int, int],
    board: dict[int, int] | None = None,
    local_time: datetime | None = None,
) -> StoveState:
    return decode(registers, board or {}, linked=True, auger_run_time=0.0, local_time=local_time)


def test_alarms_are_named_from_both_registers() -> None:
    state = state_of(module(status=3, low=0b11, high=1 << 1))
    assert state.alarm == "ON"
    assert state.alarms == ("no_pellets", "ignition_failed", "bit_17")
    assert state.alarm_code == (1 << 17) | 0b11


def test_the_alarm_status_is_an_alarm_even_without_bits() -> None:
    assert state_of(module(status=8, low=0, high=0)).alarm == "ON"


def test_low_pellets() -> None:
    assert state_of(module(pellets=1)).pellets_low == "ON"


def test_statuses_of_a_stove_that_is_on() -> None:
    on = [code for code in range(10) if state_of(module(status=code)).stove == "ON"]
    assert on == [2, 3, 4, 5]


def test_cooling_down_counts_as_off() -> None:
    assert state_of({}, {35: 2}).phase == "off"


def test_an_unknown_phase_is_unknown() -> None:
    assert state_of({}, {35: 14 + 32}).phase == "burning"
    assert state_of({}, {35: 9}).phase is None
    assert state_of({}, {35: 70}).phase is None


def test_the_clock_offset_goes_the_short_way_round_the_week() -> None:
    sunday_late = datetime(2026, 12, 13, 23, 58, tzinfo=UTC)  # a Sunday
    monday_early = 0 * 2048 + 0 * 64 + 3  # Monday 00:03
    state = state_of(module(clock=monday_early), local_time=sunday_late)
    assert state.stove_clock == "Mon 00:03"
    assert state.clock_offset == 5
    hour_behind = sunday_late - timedelta(hours=-1)
    assert state_of(module(clock=monday_early), local_time=hour_behind).clock_offset == -55


def test_an_impossible_clock_is_unknown() -> None:
    assert state_of(module(clock=0)).stove_clock is None
    assert state_of(module(clock=7 * 2048)).stove_clock is None


def test_a_schedule_with_a_missing_register_is_unknown() -> None:
    registers = dict.fromkeys(range(24, 65), 0)
    assert state_of(registers).sunday is None
    assert state_of({**registers, 65: 0}).sunday == ""


def test_the_state_reads_as_json_values() -> None:
    stove, now, _ = heard(fixture("adoption.txt"))
    data = stove.state(now).as_dict()
    assert data["alarms"] == []
    assert data["monday"] == "06:30-09:00 17:30-22:00"


def test_writes_to_the_board_are_heard_too() -> None:
    stove = Stove()
    orders = [0] * 64
    orders[35 - 32] = 14
    for frame in FrameParser().feed(write_request(55, 32, orders)):
        stove.observe(frame, 0.0)
    assert stove.state(0.0).phase == "burning"


def test_the_clock_offset_is_taken_when_the_clock_turns() -> None:
    stove = Stove()
    noon = 12 * 64
    for frame in FrameParser().feed(read_request(66, 0, 4) + write_request(66, 22, [noon])):
        stove.observe(frame, 0.0)
    turned = datetime(2026, 12, 14, 11, 59, 30, tzinfo=UTC)  # the stove is 30 s ahead
    assert stove.state(0.0, turned).clock_offset == 1
    assert stove.state(5.0, turned + timedelta(seconds=40)).clock_offset == 1
    assert stove.state(5.0).clock_offset is None


def test_a_day_reads_its_slots_in_use() -> None:
    assert day_text([(6 << 8 | 30, 9 << 8), (0, 0), (0, 0)]) == "06:30-09:00"
    assert day_text([(0, 0)] * 3) == ""


def test_a_day_written_as_it_reads() -> None:
    assert parse_day("06:30-09:00 17:30-22:00") == [
        6 << 8 | 30,
        9 << 8,
        17 << 8 | 30,
        22 << 8,
        0,
        0,
    ]
    assert parse_day("  ") == [0] * 6
    assert parse_day("5:00-8:05") == [5 << 8, 8 << 8 | 5, 0, 0, 0, 0]


@pytest.mark.parametrize(
    "text",
    [
        "05:00-06:00 07:00-08:00 09:00-10:00 11:00-12:00",  # four slots
        "07:00-09:00 08:00-10:00",  # overlapping
        "09:00-07:00",  # ends before it starts
        "07:00-07:00",
        "24:00-24:30",
        "07:60-08:00",
        "07:00",
        "7h-8h",
        "07:0-08:00",
        "007:00-08:00",
        "\u0660\u0665:\u0660\u0660-\u0660\u0668:\u0660\u0660",  # digits, but not ASCII
        "22:00-00:00",  # a slot ends the same day
    ],
)
def test_a_day_that_cannot_be_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match=r"."):
        parse_day(text)
