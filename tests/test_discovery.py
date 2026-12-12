import re
from dataclasses import fields
from datetime import datetime
from pathlib import Path

from fakes import FakePublisher

from thermorossi_rs485.bridge import Bridge
from thermorossi_rs485.discovery import ENTITIES, discovery, discovery_topic
from thermorossi_rs485.module import Module, Setting
from thermorossi_rs485.stove import Stove, StoveState

DOC = Path(__file__).parent.parent / "docs" / "home-assistant.md"


def test_every_entity_reads_its_key_from_the_state() -> None:
    payload = discovery("thermorossi/stove", "thermorossi_stove", "Pellet stove")
    assert payload["state_topic"] == "thermorossi/stove/state"
    assert payload["availability_topic"] == "thermorossi/stove/availability"
    for key, entity in payload["cmps"].items():
        assert entity["unique_id"] == f"thermorossi_stove_{key}"
        assert entity["value_template"].startswith(f"{{{{ value_json.{key} ")
        assert "attributes" not in entity


def test_the_switch_listens_for_commands() -> None:
    switch = discovery("thermorossi/stove", "thermorossi_stove", "Stove")["cmps"]["stove"]
    assert switch["p"] == "switch"
    assert switch["command_topic"] == "thermorossi/stove/stove/set"
    assert switch["name"] is None


def test_the_levels_are_numbers_unknown_when_off() -> None:
    components = discovery("thermorossi/stove", "thermorossi_stove", "Stove")["cmps"]
    for key, highest in (("power_level", 5), ("fan_level", 6)):
        number = components[key]
        assert number["p"] == "number"
        assert (number["min"], number["max"]) == (1, highest)
        assert number["command_topic"] == f"thermorossi/stove/{key}/set"
        assert number["value_template"] == f"{{{{ value_json.{key} or None }}}}"


def test_the_days_are_texts_checked_before_sending() -> None:
    components = discovery("thermorossi/stove", "thermorossi_stove", "Stove")["cmps"]
    monday = components["monday"]
    assert monday["p"] == "text"
    assert monday["value_template"] == "{{ value_json.monday or '' }}"
    assert re.match(monday["pattern"], "06:30-09:00 17:30-22:00")
    assert re.match(monday["pattern"], "")
    assert not re.match(monday["pattern"], "06:30-09:00 17:30-21:00 21:30-22:00 22:30-23:00")
    assert components["schedule"]["p"] == "switch"
    assert {components[k]["entity_category"] for k in ("schedule", "monday")} == {"config"}


def test_the_commands_listen_where_the_bridge_does() -> None:
    components = discovery("thermorossi/stove", "thermorossi_stove", "Stove")["cmps"]
    bridge = Bridge(
        FakePublisher(),
        Stove(),
        Module(),
        topic="thermorossi/stove",
        name="Stove",
        local_time=datetime.now,
    )
    for key, component in components.items():
        if component["p"] in ("switch", "number", "text"):
            assert component["command_topic"] == bridge.set_topic(key)
    assert {s.key for s in Setting} <= set(components)


def test_attributes_come_from_the_state_too() -> None:
    alarm = discovery("t", "t", "Stove")["cmps"]["alarm"]
    assert alarm["json_attributes_topic"] == "t/state"
    assert alarm["json_attributes_template"] == (
        "{{ {'alarms': value_json.alarms, 'alarm_code': value_json.alarm_code} | tojson }}"
    )


def test_the_discovery_topic() -> None:
    assert discovery_topic("thermorossi_stove") == "homeassistant/device/thermorossi_stove/config"


def test_every_entity_is_a_key_of_the_state() -> None:
    keys = {f.name for f in fields(StoveState)}
    assert set(ENTITIES) <= keys
    attributes = {a for e in ENTITIES.values() for a in e.get("attributes", [])}
    helpers = {"status_code", "phase_code"}
    assert keys == set(ENTITIES) | attributes | helpers


def test_the_documentation_lists_every_entity() -> None:
    documented = set(re.findall(r"^\| `(\w+)` \|", DOC.read_text(), re.MULTILINE))
    assert documented == set(ENTITIES)
