from fakes import mailbox

from thermorossi_rs485.modbus import Frame, FrameParser, read_request, with_crc, write_request
from thermorossi_rs485.module import COMMAND_TTL, Command, Module, refusal
from thermorossi_rs485.stove import LINK_TIMEOUT, StoveState

# What the module answered to the panel's first poll, as sent on the bus.
FRESH_ANSWER = bytes.fromhex("42 03 08 80 00 00 00 00 00 20 06 5e f0")


def frame(data: bytes) -> Frame:
    (parsed,) = FrameParser().feed(data)
    return parsed


POLL = frame(read_request(66, 0, 4))


def panel_writes(module: Module, start: int, values: list[int], now: float) -> bytes | None:
    return module.answer(frame(write_request(66, start, values)), now)


def test_a_fresh_module_answers_as_the_official_one() -> None:
    assert Module().answer(POLL, 0.0) == FRESH_ANSWER


def test_a_command_goes_in_the_mailbox_with_the_counter_up() -> None:
    module = Module()
    module.send(Command.ON)
    assert mailbox(module, 0.0) == (0x8001, 0x5A00)
    module.send(Command.OFF)
    assert mailbox(module, 0.1) == (0x8002, 0xA500)


def test_the_counter_wraps_and_keeps_its_high_bit() -> None:
    module = Module()
    panel_writes(module, 0, [0xFFFF], 0.0)
    module.send(Command.OFF)
    assert mailbox(module, 0.0)[0] == 0x8000


def test_the_panel_clears_the_command_it_took() -> None:
    module = Module()
    module.send(Command.ON)
    mailbox(module, 0.0)
    assert panel_writes(module, 1, [0] * 24, 1.0) == with_crc(bytes([66, 16, 0, 1, 0, 24]))
    assert mailbox(module, 2.0) == (0x8001, 0)


def test_the_panel_does_not_wipe_a_command_it_has_not_read() -> None:
    module = Module()
    module.send(Command.ON)
    panel_writes(module, 1, [0, 0, 0x2000], 0.0)
    assert mailbox(module, 0.1) == (0x8001, 0x5A00)
    assert mailbox(module, 0.2)[1] == 0x5A00


def test_a_command_the_panel_ignores_is_cleared() -> None:
    module = Module()
    module.send(Command.OFF)
    mailbox(module, 10.0)
    assert mailbox(module, 10.0 + COMMAND_TTL - 0.1)[1] == 0xA500
    assert mailbox(module, 10.0 + COMMAND_TTL)[1] == 0


def test_the_panel_state_is_kept_and_read_back() -> None:
    module = Module()
    panel_writes(module, 0, [0x8000, 0, 0, 0x2000], 0.0)
    assert mailbox(module, 0.0) == (0x8000, 0)
    answer = module.answer(frame(read_request(66, 3, 1)), 0.0)
    assert answer == with_crc(bytes([66, 3, 2, 0x20, 0x00]))


def test_registers_past_the_end_read_zero_and_are_not_stored() -> None:
    module = Module()
    panel_writes(module, 255, [1, 2], 0.0)
    answer = module.answer(frame(read_request(66, 255, 2)), 0.0)
    assert answer == with_crc(bytes([66, 3, 4, 0, 1, 0, 0]))


def test_a_single_write_is_echoed() -> None:
    request = with_crc(bytes([66, 6, 0, 3, 0x20, 0]))
    assert Module().answer(frame(request), 0.0) == request


def test_the_module_stays_silent_for_others() -> None:
    module = Module()
    assert module.answer(frame(read_request(55, 0, 32)), 0.0) is None
    answer = module.answer(POLL, 0.0)
    assert answer is not None
    assert module.answer(frame(answer), 0.0) is None
    assert module.answer(frame(with_crc(bytes([66, 0x83, 2]))), 0.0) is None


def test_commands_need_the_panel_to_poll() -> None:
    assert refusal(Command.OFF, StoveState(panel_link="OFF")) is not None
    assert refusal(Command.OFF, StoveState(panel_link="ON")) is None


def test_no_start_while_the_fire_shuts_down() -> None:
    shutting = StoveState(panel_link="ON", phase="shutting_down")
    assert refusal(Command.ON, shutting) is not None
    assert refusal(Command.OFF, shutting) is None


def test_the_panel_never_fills_the_mailbox() -> None:
    module = Module()
    panel_writes(module, 1, [0x5A00], 0.0)
    assert mailbox(module, 0.1) == (0x8000, 0)


def test_after_a_long_silence_the_module_starts_afresh() -> None:
    module = Module()
    panel_writes(module, 0, [0x8005, 0, 0, 0x2000], 0.0)
    module.send(Command.ON)  # never read: the stove went off at its main switch
    answer = module.answer(POLL, LINK_TIMEOUT + 1.0)
    assert answer == FRESH_ANSWER
