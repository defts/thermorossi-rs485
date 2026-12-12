from dataclasses import replace

from fakes import mailbox

from thermorossi_rs485.modbus import Frame, FrameParser, read_request, with_crc, write_request
from thermorossi_rs485.module import (
    ASK_AFTER,
    ASK_AGAIN,
    COMMAND_TTL,
    SETTINGS_COMMAND,
    Command,
    Module,
    Setting,
    refusal,
    setting_refusal,
)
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


def panel_sends_its_settings(module: Module, now: float) -> None:
    """The panel's state, registers 1-24, as it writes it: power 2, fan 1, setpoint 22 °C."""
    registers = [0] * 24
    registers[3 - 1], registers[6 - 1], registers[7 - 1] = 0x2000, 3, 129
    registers[12 - 1], registers[13 - 1], registers[15 - 1] = 2, 1, 160
    panel_writes(module, 1, registers, now)


def settings_read(module: Module, now: float) -> list[int]:
    """Registers 7-15, as the panel reads them after the settings command."""
    answer = module.answer(frame(read_request(66, 7, 9)), now)
    assert answer is not None
    return [int.from_bytes(answer[3 + 2 * i : 5 + 2 * i], "big") for i in range(9)]


def test_a_setting_makes_the_panel_read_the_settings_back_changed() -> None:
    module = Module()
    panel_sends_its_settings(module, 0.0)
    assert module.change(Setting.POWER_LEVEL, 3) is None
    assert mailbox(module, 0.1) == (0x8001, SETTINGS_COMMAND)
    assert settings_read(module, 0.2) == [129, 0, 0, 0, 0, 3, 1, 0, 160]


def test_the_panel_state_does_not_undo_a_setting_it_has_not_read() -> None:
    module = Module()
    panel_sends_its_settings(module, 0.0)
    module.change(Setting.FAN_LEVEL, 4)
    mailbox(module, 0.1)
    panel_sends_its_settings(module, 0.2)  # the flue gas temperature changed
    assert settings_read(module, 0.3)[13 - 7] == 4
    assert settings_read(module, 0.4)[13 - 7] == 4  # the panel sometimes reads them twice


def test_settings_waiting_together_are_sent_together() -> None:
    module = Module()
    panel_sends_its_settings(module, 0.0)
    module.change(Setting.POWER_LEVEL, 4)
    module.change(Setting.FAN_LEVEL, 3)
    assert settings_read(module, 0.1)[12 - 7 : 13 - 7 + 1] == [4, 3]


def test_once_the_panel_took_the_settings_its_own_come_back() -> None:
    module = Module()
    panel_sends_its_settings(module, 0.0)
    module.change(Setting.POWER_LEVEL, 3)
    mailbox(module, 0.1)
    settings_read(module, 0.2)
    panel_sends_its_settings(module, 0.3)  # register 1 at 0: taken; power 2, as the panel says
    assert mailbox(module, 0.4)[1] == 0
    assert settings_read(module, 0.5)[12 - 7] == 2


def test_on_or_off_replaces_settings_still_waiting() -> None:
    module = Module()
    panel_sends_its_settings(module, 0.0)
    module.change(Setting.POWER_LEVEL, 3)
    module.send(Command.OFF)
    assert mailbox(module, 0.1)[1] == Command.OFF.value
    assert settings_read(module, 0.2)[12 - 7] == 2


def test_no_setting_before_the_panel_sent_its_own() -> None:
    module = Module()
    panel_writes(module, 3, [0x2000], 0.0)
    assert module.change(Setting.POWER_LEVEL, 3) is not None
    assert mailbox(module, 0.1) == (0x8000, 0)


def test_after_a_long_silence_a_setting_waits_for_the_panel_settings_again() -> None:
    module = Module()
    panel_sends_its_settings(module, 0.0)
    mailbox(module, LINK_TIMEOUT + 1.0)  # the module starts afresh
    assert module.change(Setting.FAN_LEVEL, 2) is not None


def test_a_setting_does_not_replace_on_or_off() -> None:
    module = Module()
    panel_sends_its_settings(module, 0.0)
    module.send(Command.OFF)
    assert module.change(Setting.FAN_LEVEL, 1) is not None
    assert mailbox(module, 0.1)[1] == Command.OFF.value


def test_settings_the_panel_never_reads_are_cleared() -> None:
    module = Module()
    panel_sends_its_settings(module, 0.0)
    module.change(Setting.POWER_LEVEL, 3)
    mailbox(module, 1.0)
    assert mailbox(module, 1.0 + COMMAND_TTL)[1] == 0
    assert settings_read(module, 1.1 + COMMAND_TTL)[12 - 7] == 2


def test_a_setting_needs_the_panel_to_poll_the_stove_on_and_a_value_in_range() -> None:
    polled = StoveState(panel_link="ON", power_level=2)
    assert setting_refusal(Setting.POWER_LEVEL, 3, replace(polled, panel_link="OFF")) is not None
    assert setting_refusal(Setting.FAN_LEVEL, 2, replace(polled, power_level=0)) is not None
    assert setting_refusal(Setting.POWER_LEVEL, 3, polled) is None
    assert setting_refusal(Setting.POWER_LEVEL, 6, polled) is not None
    assert setting_refusal(Setting.FAN_LEVEL, 6, polled) is None
    assert setting_refusal(Setting.FAN_LEVEL, 0, polled) is not None


def test_without_the_schedule_the_module_asks_for_it() -> None:
    module = Module()
    panel_sends_its_settings(module, 0.0)
    assert mailbox(module, ASK_AFTER - 0.1)[0] == 0x8000
    assert mailbox(module, ASK_AFTER)[0] == 0x0000
    # The panel writes everything, register 0 back to 0x8000 with it.
    panel_writes(module, 0, [0x8000] + [0] * 65, ASK_AFTER + 1)
    assert mailbox(module, ASK_AFTER + ASK_AGAIN + 2)[0] == 0x8000


def test_no_question_when_the_schedule_comes_first() -> None:
    module = Module()
    mailbox(module, 0.0)
    panel_writes(module, 0, [0x8000] + [0] * 65, 1.0)  # adopted at power-on: everything comes
    assert mailbox(module, ASK_AFTER + 1)[0] == 0x8000


def test_the_module_asks_again_if_the_panel_did_not_answer() -> None:
    module = Module()
    mailbox(module, 0.0)
    assert mailbox(module, ASK_AFTER)[0] == 0x0000
    module.send(Command.OFF)  # the counter takes its high bit back
    for second in range(int(ASK_AFTER) + 1, int(ASK_AFTER + ASK_AGAIN)):
        assert mailbox(module, second)[0] == 0x8001
    assert mailbox(module, ASK_AFTER + ASK_AGAIN)[0] == 0x0000
