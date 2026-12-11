import re
from dataclasses import fields
from pathlib import Path

from thermorossi_rs485.discovery import ENTITIES, discovery, discovery_topic
from thermorossi_rs485.stove import StoveState

DOC = Path(__file__).parent.parent / "docs" / "home-assistant.md"


def test_every_entity_reads_its_key_from_the_state() -> None:
    payload = discovery("thermorossi/stove", "thermorossi_stove", "Pellet stove")
    assert payload["state_topic"] == "thermorossi/stove/state"
    assert payload["availability_topic"] == "thermorossi/stove/availability"
    for key, entity in payload["cmps"].items():
        assert entity["unique_id"] == f"thermorossi_stove_{key}"
        assert entity["value_template"] == f"{{{{ value_json.{key} }}}}"
        assert "attributes" not in entity


def test_the_switch_listens_for_commands() -> None:
    switch = discovery("thermorossi/stove", "thermorossi_stove", "Stove")["cmps"]["stove"]
    assert switch["p"] == "switch"
    assert switch["command_topic"] == "thermorossi/stove/stove/set"
    assert switch["name"] is None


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
