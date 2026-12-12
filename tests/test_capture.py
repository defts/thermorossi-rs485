import io
from pathlib import Path

import pytest
from fakes import fixture

from thermorossi_rs485.capture import anonymise, read_capture, replay, write_capture
from thermorossi_rs485.modbus import (
    FrameParser,
    Kind,
    read_request,
    read_response,
    with_crc,
    write_request,
)
from thermorossi_rs485.stove import Stove

(read_frame,) = FrameParser().feed(read_request(66, 0, 4))  # the panel's poll keeps the link


def test_a_capture_reads_back_what_was_written(tmp_path: Path) -> None:
    chunks = [(0.0, b"\x42\x03"), (0.012, b"\x00\x00\x00\x04\x4a\xfa")]
    out = io.StringIO()
    write_capture(out, chunks)
    path = tmp_path / "capture.txt"
    path.write_text(out.getvalue() + "\n# a comment\n")
    assert read_capture(path) == chunks


def test_hex_with_spaces_reads_too(tmp_path: Path) -> None:
    path = tmp_path / "capture.txt"
    path.write_text("1.5 42 03 00\n")
    assert read_capture(path) == [(1.5, b"\x42\x03\x00")]


def test_a_bad_line_says_where(tmp_path: Path) -> None:
    path = tmp_path / "capture.txt"
    path.write_text("# header\nnot a line\n")
    with pytest.raises(ValueError, match=r"capture.txt:2"):
        read_capture(path)


def test_anonymising_moves_the_clock_and_replaces_the_schedule() -> None:
    wednesday = 2 * 2048 + 7 * 64 + 45  # Wednesday 07:45
    schedule = [7 << 8, 7 << 8 | 30, 12 << 8, 14 << 8, 20 << 8, 23 << 8] * 7
    chunks = [
        (5000.0, read_request(66, 0, 4)),
        (5000.1, write_request(66, 0, [0x8000] + [0] * 21 + [0, 0, *schedule])),
        (5002.5, write_request(66, 22, [wednesday])),
        (5062.5, with_crc(bytes([66, 6, 0, 22]) + (wednesday + 1).to_bytes(2, "big"))),
    ]
    anonymous = anonymise(chunks)
    assert [t for t, _ in anonymous] == [0.0, 0.1, 2.5, 62.5]
    stove = Stove()
    for now, frame in replay(anonymous):
        stove.observe(frame, now)
        stove.observe(read_frame, now)
    state = stove.state(62.5)
    assert state.stove_clock == "Mon 12:01"
    assert state.wednesday == "06:30-09:00 17:30-22:00"


def test_anonymising_replaces_the_schedule_the_panel_reads_too() -> None:
    schedule = [7 << 8, 7 << 8 | 30, 12 << 8, 14 << 8, 20 << 8, 23 << 8] * 7
    chunks = [(0.0, read_request(66, 24, 42)), (0.01, read_response(66, schedule))]
    _, (_, answer) = anonymise(chunks)
    assert answer == read_response(66, [0x061E, 0x0900, 0x111E, 0x1600, 0, 0] * 7)


def test_anonymising_leaves_out_what_it_cannot_rewrite() -> None:
    wednesday = (2 * 2048 + 7 * 64 + 45).to_bytes(2, "big")
    single_write = with_crc(bytes([66, 6, 0, 22]) + wednesday)
    chunks = [
        (0.0, single_write),
        (0.01, single_write),  # the module's echo
        (0.5, read_response(66, [wednesday[0] << 8 | wednesday[1]])),  # its request not heard
    ]
    anonymous = b"".join(data for _, data in anonymise(chunks))
    assert wednesday not in anonymous
    assert len(anonymise(chunks)) == 1


@pytest.mark.parametrize("name", ["adoption.txt", "on-off.txt", "burning.txt"])
def test_the_fixtures_hold_no_real_clock_or_schedule(name: str) -> None:
    for time, frame in replay(fixture(name)):
        assert time < 3600, "times start at 0"
        if frame.address == 66 and frame.kind is Kind.WRITE_REQUEST:
            for register, value in frame.registers().items():
                if 24 <= register < 66:
                    assert value in {0x061E, 0x0900, 0x111E, 0x1600, 0}, register
                if register == 22 and value:
                    assert value >> 6 == 12, "Monday, 12:xx"
