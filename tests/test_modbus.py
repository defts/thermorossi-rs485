import pytest
from fakes import fixture

from thermorossi_rs485.capture import replay
from thermorossi_rs485.modbus import (
    FrameParser,
    Kind,
    crc16,
    read_request,
    read_response,
    with_crc,
    write_request,
    write_response,
)

# The panel's poll of the module, as heard on the bus.
POLL = bytes.fromhex("42 03 00 00 00 04 4a fa")


def test_the_crc_is_the_one_on_the_bus() -> None:
    assert crc16(POLL[:-2]) == 0xFA4A
    assert with_crc(POLL[:-2]) == POLL
    assert read_request(66, 0, 4) == POLL


def test_a_read_response_takes_its_start_from_the_request_before_it() -> None:
    parser = FrameParser()
    frames = parser.feed(read_request(55, 30, 2) + read_response(55, [7, 8]))
    assert [f.kind for f in frames] == [Kind.READ_REQUEST, Kind.READ_RESPONSE]
    assert frames[1].registers() == {30: 7, 31: 8}


def test_a_read_response_without_its_request_has_no_start() -> None:
    (frame,) = FrameParser().feed(read_response(55, [7, 8]))
    assert frame.kind is Kind.READ_RESPONSE
    assert frame.start is None
    assert frame.registers() == {}


def test_a_write_and_its_answer() -> None:
    frames = FrameParser().feed(write_request(66, 1, [0, 7]) + write_response(66, 1, 2))
    assert [f.kind for f in frames] == [Kind.WRITE_REQUEST, Kind.WRITE_RESPONSE]
    assert frames[0].registers() == {1: 0, 2: 7}


def test_a_frame_split_across_reads_comes_out_whole() -> None:
    parser = FrameParser()
    data = read_request(55, 0, 32) + read_response(55, list(range(32)))
    assert [f.kind for f in parser.feed(data[:20])] == [Kind.READ_REQUEST]
    (frame,) = parser.feed(data[20:])
    assert frame.kind is Kind.READ_RESPONSE
    assert frame.values == tuple(range(32))


def test_garbage_before_a_frame_is_dropped() -> None:
    parser = FrameParser()
    frames = parser.feed(b"\x00\xff\x12" + POLL)
    assert [f.raw for f in frames] == [POLL]
    assert parser.dropped == 3


def test_a_gap_drops_an_unfinished_frame() -> None:
    parser = FrameParser()
    assert parser.feed(POLL[:5]) == []
    parser.gap()
    assert parser.dropped == 5
    assert [f.raw for f in parser.feed(POLL)] == [POLL]


def test_a_single_write_and_its_echo() -> None:
    request = with_crc(bytes([66, 6, 0, 1, 0x5A, 0]))
    frames = FrameParser().feed(request + request)
    assert [f.kind for f in frames] == [Kind.WRITE_REQUEST, Kind.WRITE_RESPONSE]
    assert frames[0].registers() == {1: 0x5A00}


def test_an_exception_answer() -> None:
    (frame,) = FrameParser().feed(with_crc(bytes([66, 0x83, 2])))
    assert frame.kind is Kind.EXCEPTION


def test_a_read_of_no_register_is_not_a_frame() -> None:
    parser = FrameParser()
    assert parser.feed(with_crc(bytes([66, 3, 0, 0, 0, 0]))) == []
    parser.gap()
    assert parser.dropped == 8


def test_a_write_whose_sizes_disagree_is_not_a_frame() -> None:
    bad = with_crc(bytes([66, 16, 0, 1, 0, 2, 2, 0, 0]))
    assert FrameParser().feed(bad) == []


def test_an_unknown_function_is_dropped() -> None:
    parser = FrameParser()
    assert parser.feed(with_crc(bytes([66, 43, 1, 2]))) == []
    parser.gap()
    assert parser.dropped == 6


@pytest.mark.parametrize("name", ["adoption.txt", "on-off.txt", "burning.txt"])
def test_every_byte_of_the_captures_makes_a_frame(name: str) -> None:
    parser = FrameParser()
    frames = [frame for _, data in fixture(name) for frame in parser.feed(data)]
    assert parser.dropped == 0
    assert len(frames) == len(fixture(name))
    responses = [f for f in frames if f.kind is Kind.READ_RESPONSE]
    assert all(f.start is not None for f in responses)


def test_replay_starts_afresh_after_a_silence() -> None:
    chunks = [(0.0, POLL[:5]), (1.0, POLL)]
    assert [f.raw for _, f in replay(chunks)] == [POLL]
