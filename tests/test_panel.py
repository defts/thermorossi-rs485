import pytest
from fakes import Clock, FakePort, WiredPort, mailbox

from thermorossi_rs485.modbus import Frame, FrameParser, read_request, read_response
from thermorossi_rs485.module import Command, Module
from thermorossi_rs485.panel import CYCLE, BusBusyError, Panel, run_panel
from thermorossi_rs485.stove import Stove


def wired(module: Module | None, stove: Stove, clock: Clock) -> WiredPort:
    """A bus with the simulated panel on one side, and `module` (if any) on the other."""
    parser = FrameParser()

    def respond(data: bytes) -> bytes | None:
        answers = []
        for frame in parser.feed(data):
            stove.observe(frame, clock())
            answer = None if module is None else module.answer(frame, clock())
            if answer is not None:
                answers.append(answer)
                parser.feed(answer)
        return b"".join(answers) or None

    return WiredPort(respond)


def test_the_simulated_panel_adopts_the_module_and_fills_it() -> None:
    clock, stove = Clock(), Stove()
    panel = run_panel(wired(Module(), stove, clock), seconds=3, clock=clock, sleep=clock.sleep)
    assert panel.adopted
    state = stove.state(clock())
    assert state.panel_link == "ON"
    assert state.status == "waiting_for_schedule"
    assert state.stove_clock == "Mon 12:00"
    assert state.phase is None  # no board on the bench


def test_the_simulated_panel_obeys_on_and_off() -> None:
    clock, stove, module = Clock(), Stove(), Module()
    start = clock()
    sent: list[Command] = []

    def sleep(seconds: float) -> None:
        clock.sleep(seconds)
        if not sent and clock() > start + 2:
            module.send(Command.ON)
            sent.append(Command.ON)

    panel = run_panel(wired(module, stove, clock), seconds=2 + 3 * CYCLE, clock=clock, sleep=sleep)
    assert panel.commands == [Command.ON]
    assert stove.state(clock()).stove == "ON"
    assert mailbox(module, clock())[1] == 0


def test_a_command_that_changes_nothing_gets_no_answer() -> None:
    panel = Panel()
    assert len(panel.on_answer(_answer(0))) == 2  # firmware, then the whole state
    assert panel.on_answer(_answer(Command.OFF.value)) == []
    assert panel.commands == [Command.OFF]


def test_without_a_module_the_panel_gives_up_on_it() -> None:
    clock, stove = Clock(), Stove()
    panel = run_panel(wired(None, stove, clock), seconds=1, clock=clock, sleep=clock.sleep)
    assert not panel.adopted


def test_an_unknown_command_is_ignored() -> None:
    panel = Panel()
    panel.on_answer(_answer(0))
    assert panel.on_answer(_answer(0x1234)) == []
    assert panel.commands == []


def _answer(mailbox: int) -> Frame:
    (frame,) = FrameParser().feed(read_response(66, [0x8000, mailbox, 0, 0x2000]))
    return frame


def test_the_simulator_keeps_quiet_on_a_bus_that_talks() -> None:
    clock = Clock()
    port = FakePort([read_request(55, 0, 32)])
    with pytest.raises(BusBusyError):
        run_panel(port, seconds=10, clock=clock, sleep=clock.sleep)
    assert port.written == []


def test_the_simulator_only_talks_to_the_module() -> None:
    clock = Clock()
    port = wired(Module(), Stove(), clock)
    run_panel(port, seconds=3, clock=clock, sleep=clock.sleep)
    assert port.written
    assert {frame[0] for frame in port.written} == {66}
