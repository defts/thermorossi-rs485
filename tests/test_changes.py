from datetime import UTC, datetime

import pytest

from thermorossi_rs485.capture import replay
from thermorossi_rs485.changes import Change, changes, parse_moment, select, time_at, when
from thermorossi_rs485.modbus import read_request, read_response, write_request


def test_a_change_is_told_once_the_first_value_is_known() -> None:
    chunks = [
        (0.0, read_request(55, 0, 32)),
        (0.01, read_response(55, [3] * 32)),
        (0.8, read_request(55, 0, 32)),
        (0.81, read_response(55, [3] * 3 + [1] + [3] * 28)),
    ]
    assert list(changes(replay(chunks))) == [Change(0.81, "board", 3, 3, 1)]


def test_each_change_says_who_said_it() -> None:
    chunks = [
        (0.0, write_request(55, 32, [0] * 64)),
        (0.1, write_request(66, 6, [7])),
        (0.2, read_request(66, 0, 4)),
        (0.21, read_response(66, [0x8000, 0, 0, 0x2006])),
        (1.0, write_request(55, 32, [0, 0, 0, 12] + [0] * 60)),
        (1.1, write_request(66, 6, [2])),
        (1.2, read_request(66, 0, 4)),
        (1.21, read_response(66, [0x8000, 0, 0, 0x2000])),
    ]
    assert [(c.source, c.register) for c in changes(replay(chunks))] == [
        ("orders", 35),
        ("panel", 6),
        ("module", 3),
    ]


def test_a_read_answered_to_a_request_not_heard_is_skipped() -> None:
    chunks = [(0.0, read_response(55, [1] * 32)), (0.8, read_response(55, [2] * 32))]
    assert list(changes(replay(chunks))) == []


def test_noisy_registers_are_left_out_unless_asked_for() -> None:
    found = [Change(1.0, "board", 2, 96, 97), Change(2.0, "board", 3, 3, 1)]
    assert list(select(found)) == found[1:]
    assert list(select(found, noisy=True)) == found
    assert list(select(found, registers=[2])) == found[:1]


def test_a_window_keeps_its_ends() -> None:
    found = [Change(float(t), "board", 3, 3, 1) for t in range(5)]
    assert [c.time for c in select(found, start=1.0, end=3.0)] == [1.0, 2.0, 3.0]


@pytest.mark.parametrize(
    ("text", "seconds"), [("05:04", 18240.0), ("05:04:30", 18270.0), ("12.5", 12.5)]
)
def test_a_moment_is_a_time_of_day_or_seconds(text: str, seconds: float) -> None:
    assert parse_moment(text) == seconds


@pytest.mark.parametrize("text", ["12:xx", "1:2:3:4", "12:75", "24:00", "-5", "nan", "abc"])
def test_what_is_not_a_moment_is_refused(text: str) -> None:
    with pytest.raises(ValueError):  # noqa: PT011 — the message says which
        parse_moment(text)


@pytest.mark.usefixtures("paris")
def test_a_recordings_window_is_its_local_day() -> None:
    first = datetime(2026, 3, 28, 23, 30, tzinfo=UTC).timestamp()  # 00:30 on the 29th in Paris
    noon = time_at(parse_moment("12:00"), first)  # summer time since 02:00
    assert datetime.fromtimestamp(noon, UTC) == datetime(2026, 3, 29, 10, tzinfo=UTC)
    assert when(noon) == "12:00:00.000"


def test_a_captures_window_is_in_seconds() -> None:
    assert time_at(12.5, 0.0) == 12.5
    assert when(12.5) == "    12.500"
