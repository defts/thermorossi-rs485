import json
from datetime import UTC, datetime

import pytest
from fakes import FakePublisher, mailbox

from thermorossi_rs485.bridge import SLOW, Bridge
from thermorossi_rs485.modbus import FrameParser, read_request, read_response, write_request
from thermorossi_rs485.module import Module
from thermorossi_rs485.stove import Stove

TOPIC = "thermorossi/stove"
STATE = f"{TOPIC}/state"
SET = f"{TOPIC}/stove/set"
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
        registers = [0] * 24
        registers[6 - 1] = status
        registers[21 - 1] = flue_gas
        registers[22 - 1] = 12 * 64
        self.hear(read_request(66, 0, 4), now)
        self.hear(write_request(66, 1, registers), now)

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
    assert setup.mqtt.subscribed == [SET, "homeassistant/status"]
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


def test_no_start_while_the_fire_shuts_down(setup: Setup) -> None:
    setup.panel_polls(0.0)
    orders = [0] * 64
    orders[35 - 32] = 6
    setup.hear(read_request(55, 0, 32) + read_response(55, [0] * 32), 0.0)
    setup.hear(write_request(55, 32, orders), 0.0)
    setup.bridge.message(SET, b"ON", retained=False, now=0.5)
    assert mailbox(setup.module, 0.6)[1] == 0


def test_a_retained_command_is_ignored(setup: Setup) -> None:
    setup.panel_polls(0.0)
    setup.bridge.message(SET, b"ON", retained=True, now=0.5)
    assert mailbox(setup.module, 0.6)[1] == 0


def test_an_unknown_command_is_ignored(setup: Setup) -> None:
    setup.panel_polls(0.0)
    setup.bridge.message(SET, b"TOGGLE", retained=False, now=0.5)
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
