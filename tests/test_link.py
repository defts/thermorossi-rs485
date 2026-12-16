import threading

from fakes import Clock, FakePort

from thermorossi_rs485.link import Link
from thermorossi_rs485.modbus import read_request, read_response
from thermorossi_rs485.module import Module
from thermorossi_rs485.stove import Stove

POLL = read_request(66, 0, 4)


def test_the_link_answers_the_panel_as_the_module() -> None:
    port = FakePort([POLL])
    link = Link(port, Stove(), Module(), clock=Clock())
    link.step()
    assert port.written == [read_response(66, [0x8000, 0, 0, 0x2006])]
    assert link.frames == 1


def test_without_a_module_the_link_only_listens() -> None:
    port = FakePort([POLL])
    stove = Stove()
    link = Link(port, stove, clock=Clock())
    assert link.step() == [(1000.0, POLL)]
    assert port.written == []
    assert stove.state(1000.0).panel_link == "ON"


def test_a_silence_drops_what_could_not_be_completed() -> None:
    clock = Clock()
    port = FakePort([POLL[:3]])
    link = Link(port, Stove(), Module(), clock=clock)
    link.step()
    clock.sleep(0.1)
    assert link.step() == []
    assert link.dropped == 3
    port.incoming.append(POLL)
    link.step()
    assert len(port.written) == 1


def test_run_steps_until_stopped() -> None:
    stop = threading.Event()
    ticks: list[float] = []

    def tick(now: float) -> None:
        ticks.append(now)
        if len(ticks) == 3:
            stop.set()

    Link(FakePort([POLL]), Stove(), Module(), clock=Clock()).run(stop, tick)
    assert len(ticks) == 3


def test_a_request_the_panel_did_not_wait_on_gets_no_answer() -> None:
    port = FakePort([POLL + read_request(55, 0, 32)])
    stove = Stove()
    Link(port, stove, Module(), clock=Clock()).step()
    assert port.written == []
    assert stove.state(1000.0).panel_link == "ON"


def test_no_answer_while_the_next_frame_is_coming() -> None:
    port = FakePort([POLL + read_request(55, 0, 32)[:3]])
    Link(port, Stove(), Module(), clock=Clock()).step()
    assert port.written == []


def test_what_the_link_answers_goes_over_the_bus_after_what_it_heard() -> None:
    port = FakePort([POLL])
    chunks = Link(port, Stove(), Module(), clock=Clock()).step()
    assert chunks == [(1000.0, POLL), (1000.0, port.written[0])]


def test_run_hands_what_went_over_the_bus_on() -> None:
    stop = threading.Event()
    heard: list[bytes] = []

    def on_bus(_at: float, data: bytes) -> None:
        heard.append(data)
        stop.set()

    Link(FakePort([POLL]), Stove(), clock=Clock()).run(stop, lambda _now: None, on_bus)
    assert heard == [POLL]
