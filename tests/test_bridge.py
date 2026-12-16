import json
from datetime import UTC, datetime

import pytest
from fakes import FakePublisher, mailbox

from thermorossi_rs485.bridge import SLOW, Bridge
from thermorossi_rs485.modbus import FrameParser, read_request, read_response, write_request
from thermorossi_rs485.module import SCHEDULE_COMMAND, SETTINGS_COMMAND, Module
from thermorossi_rs485.stove import DAYS, Stove

TOPIC = "thermorossi/stove"
STATE = f"{TOPIC}/state"
SET = f"{TOPIC}/stove/set"
POWER = f"{TOPIC}/power_level/set"
SCHEDULE = f"{TOPIC}/schedule/set"
MONDAY = f"{TOPIC}/monday/set"
FAN = f"{TOPIC}/fan_level/set"
DISCOVERY = "homeassistant/device/thermorossi_stove/config"
MONDAY_NOON = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


class Setup:
    def __init__(self) -> None:
        self.mqtt = FakePublisher()
        self.stove = Stove()
        self.module = Module()
        self.bridge = Bridge(
            self.mqtt,
            self.stove,
            self.module,
            topic=TOPIC,
            name="Pellet stove",
            local_time=lambda: MONDAY_NOON,
        )
        self.parser = FrameParser()

    def hear(self, data: bytes, now: float) -> None:
        for frame in self.parser.feed(data):
            self.stove.observe(frame, now)

    def panel_polls(self, now: float, *, status: int = 7, flue_gas: int = 30) -> None:
        """The panel polls, and writes its state into the module as it does on a change."""
        registers = [0] * 24
        registers[6 - 1] = status
        registers[12 - 1], registers[13 - 1] = (2 if status == 2 else 0), 1
        registers[21 - 1] = flue_gas
        registers[22 - 1] = 12 * 64
        for request in (read_request(66, 0, 4), write_request(66, 1, registers)):
            self.hear(request, now)
            (frame,) = FrameParser().feed(request)
            self.module.answer(frame, now)

    def panel_sends_everything(
        self, now: float, *, monday: tuple[int, int] = (6 << 8 | 30, 9 << 8)
    ) -> None:
        """The panel writes all its registers, as when the module asks: off, power 2 seen."""
        self.panel_polls(now - 0.1, status=2)
        registers = [0] * 66
        registers[0], registers[6], registers[7], registers[13] = 0x8000, 7, 1, 1
        registers[22] = 12 * 64
        registers[24:66] = [*monday, 0, 0, 0, 0] * 7
        for request in (read_request(66, 0, 4), write_request(66, 0, registers)):
            self.hear(request, now)
            (frame,) = FrameParser().feed(request)
            self.module.answer(frame, now)

    def settings_read(self, now: float) -> list[int]:
        """Registers 7-15 of the module, as the panel reads them after the settings command."""
        (request,) = FrameParser().feed(read_request(66, 7, 9))
        answer = self.module.answer(request, now)
        assert answer is not None
        return [int.from_bytes(answer[3 + 2 * i : 5 + 2 * i], "big") for i in range(9)]

    def states(self) -> list[dict[str, object]]:
        return [json.loads(p) for p in self.mqtt.on(STATE)]


@pytest.fixture
def setup() -> Setup:
    """A bridge connected to its broker."""
    setup = Setup()
    setup.bridge.connected()
    setup.mqtt.published.clear()
    setup.mqtt.subscribed.clear()
    return setup


def test_on_connection_the_stove_is_announced() -> None:
    setup = Setup()
    setup.bridge.connected()
    days = [f"{TOPIC}/{day}/set" for day in DAYS]
    assert setup.mqtt.subscribed == [SET, SCHEDULE, POWER, FAN, *days, "homeassistant/status"]
    (discovery,) = setup.mqtt.on(DISCOVERY)
    assert json.loads(discovery)["dev"]["name"] == "Pellet stove"
    assert setup.mqtt.on(f"{TOPIC}/availability") == ["online"]
    assert all(retain for _, _, retain in setup.mqtt.published)


def test_the_state_is_published_retained_when_it_changes(setup: Setup) -> None:
    setup.panel_polls(0.0)
    setup.bridge.tick(0.0)
    setup.bridge.tick(1.0)
    (state,) = setup.states()
    assert state["status"] == "waiting_for_schedule"
    assert state["clock_offset"] == 0
    assert setup.mqtt.published[-1][2] is True


def test_a_new_status_is_published_at_once(setup: Setup) -> None:
    setup.panel_polls(0.0)
    setup.bridge.tick(0.0)
    setup.panel_polls(1.0, status=2)
    setup.bridge.tick(1.0)
    assert [s["stove"] for s in setup.states()] == ["OFF", "ON"]


def test_a_temperature_is_published_at_most_every_few_seconds(setup: Setup) -> None:
    setup.panel_polls(0.0)
    setup.bridge.tick(0.0)
    setup.panel_polls(1.0, flue_gas=31)
    setup.bridge.tick(1.0)
    assert len(setup.states()) == 1
    setup.panel_polls(SLOW, flue_gas=31)
    setup.bridge.tick(SLOW)
    assert [s["flue_gas_temperature"] for s in setup.states()] == [30, 31]


def test_a_command_goes_to_the_module(setup: Setup) -> None:
    setup.panel_polls(0.0)
    setup.bridge.message(SET, b"ON", retained=False, now=0.5)
    assert mailbox(setup.module, 0.6)[1] == 0x5A00


def test_a_command_is_refused_when_the_panel_does_not_poll(setup: Setup) -> None:
    setup.bridge.message(SET, b"OFF", retained=False, now=0.5)
    assert mailbox(setup.module, 0.6)[1] == 0


def test_a_start_cut_short_can_start_again_at_once(setup: Setup) -> None:
    setup.panel_polls(0.0)
    orders = [0] * 64
    orders[35 - 32] = 36  # shutting down after a start cut short
    setup.hear(read_request(55, 0, 32) + read_response(55, [0] * 32), 0.0)
    setup.hear(write_request(55, 32, orders), 0.0)
    setup.bridge.message(SET, b"ON", retained=False, now=0.5)
    assert mailbox(setup.module, 0.6)[1] == 0x5A00


def test_a_retained_command_is_ignored(setup: Setup) -> None:
    setup.panel_polls(0.0)
    setup.bridge.message(SET, b"ON", retained=True, now=0.5)
    assert mailbox(setup.module, 0.6)[1] == 0


def test_an_unknown_command_is_ignored(setup: Setup) -> None:
    setup.panel_polls(0.0)
    setup.bridge.message(SET, b"TOGGLE", retained=False, now=0.5)
    assert mailbox(setup.module, 0.6)[1] == 0


def test_a_setting_goes_to_the_module(setup: Setup) -> None:
    setup.panel_polls(0.0, status=2)
    setup.bridge.message(POWER, b"4", retained=False, now=0.5)
    setup.bridge.message(FAN, b"3.0", retained=False, now=0.5)
    assert mailbox(setup.module, 0.6)[1] == SETTINGS_COMMAND
    assert setup.settings_read(0.7)[12 - 7 : 13 - 7 + 1] == [4, 3]


def test_a_new_level_is_published_at_once(setup: Setup) -> None:
    setup.panel_polls(0.0, status=2)
    setup.bridge.tick(0.0)
    setup.bridge.message(FAN, b"3", retained=False, now=0.5)
    setup.settings_read(0.6)
    fan_three = [0] * 24
    fan_three[6 - 1], fan_three[12 - 1], fan_three[13 - 1] = 2, 2, 3
    setup.hear(write_request(66, 1, fan_three), 1.0)
    setup.bridge.tick(1.0)
    assert [s["fan_level"] for s in setup.states()] == [1, 3]


@pytest.mark.parametrize("payload", [b"6", b"0", b"2.5", b"high"])
def test_a_setting_out_of_range_or_not_a_level_is_refused(setup: Setup, payload: bytes) -> None:
    setup.panel_polls(0.0, status=2)
    setup.bridge.message(POWER, payload, retained=False, now=0.5)
    assert mailbox(setup.module, 0.6)[1] == 0


def test_off_a_level_goes_for_the_next_start(setup: Setup) -> None:
    setup.panel_polls(0.0)  # off: the panel says power 0, and keeps its own
    setup.bridge.message(POWER, b"3", retained=False, now=0.5)
    assert mailbox(setup.module, 0.6)[1] == SETTINGS_COMMAND
    assert setup.settings_read(0.7)[12 - 7] == 3


def test_a_setting_is_refused_when_the_panel_does_not_poll(setup: Setup) -> None:
    setup.bridge.message(FAN, b"2", retained=False, now=0.5)
    assert mailbox(setup.module, 0.6)[1] == 0


def test_a_retained_setting_is_ignored(setup: Setup) -> None:
    setup.panel_polls(0.0, status=2)
    setup.bridge.message(POWER, b"3", retained=True, now=0.5)
    assert mailbox(setup.module, 0.6)[1] == 0


def test_the_schedule_is_turned_off(setup: Setup) -> None:
    setup.panel_sends_everything(0.0)
    setup.bridge.message(SCHEDULE, b"OFF", retained=False, now=0.5)
    assert mailbox(setup.module, 0.6)[1] == SETTINGS_COMMAND
    read = setup.settings_read(0.7)
    assert (read[0], read[12 - 7]) == (0, 0)  # off: the panel's own 0, which it ignores


def test_a_day_goes_to_the_module(setup: Setup) -> None:
    setup.panel_sends_everything(0.0)
    setup.bridge.message(MONDAY, b"06:00-07:30", retained=False, now=0.5)
    assert mailbox(setup.module, 0.6)[1] == SCHEDULE_COMMAND


@pytest.mark.parametrize("payload", [b"06:00", b"09:00-07:00", b"maybe"])
def test_a_day_that_cannot_be_is_refused(setup: Setup, payload: bytes) -> None:
    setup.panel_sends_everything(0.0)
    setup.bridge.message(MONDAY, payload, retained=False, now=0.5)
    assert mailbox(setup.module, 0.6)[1] == 0


def test_a_day_is_refused_when_the_panel_does_not_poll(setup: Setup) -> None:
    setup.bridge.message(MONDAY, b"", retained=False, now=0.5)
    assert mailbox(setup.module, 0.6)[1] == 0


def test_a_new_day_is_published_at_once(setup: Setup) -> None:
    setup.panel_sends_everything(0.0)
    setup.bridge.tick(0.0)
    setup.panel_sends_everything(1.0, monday=(7 << 8, 9 << 8))
    setup.bridge.tick(1.0)
    assert [s["monday"] for s in setup.states()] == ["06:30-09:00", "07:00-09:00"]


def test_an_unknown_schedule_command_is_ignored(setup: Setup) -> None:
    setup.panel_sends_everything(0.0)
    setup.bridge.message(SCHEDULE, b"MAYBE", retained=False, now=0.5)
    assert mailbox(setup.module, 0.6)[1] == 0


def test_home_assistant_back_online_gets_the_stove_again(setup: Setup) -> None:
    setup.panel_polls(0.0)
    setup.bridge.tick(0.0)
    setup.bridge.message("homeassistant/status", b"online", retained=False, now=0.0)
    setup.bridge.message("homeassistant/status", b"offline", retained=False, now=0.0)
    setup.bridge.tick(0.1)
    assert len(setup.mqtt.on(DISCOVERY)) == 1
    assert len(setup.states()) == 2


def test_nothing_is_queued_while_the_broker_is_away(setup: Setup) -> None:
    setup.bridge.disconnected()
    setup.panel_polls(0.0)
    setup.bridge.tick(0.0)
    assert setup.states() == []
    setup.bridge.connected()
    setup.bridge.tick(0.1)
    assert len(setup.states()) == 1


def test_other_topics_are_ignored(setup: Setup) -> None:
    setup.bridge.message("elsewhere", b"ON", retained=False, now=0.0)
    assert setup.mqtt.published == []
