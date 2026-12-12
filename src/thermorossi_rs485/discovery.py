"""Home Assistant's MQTT discovery: one message describes the stove and all its entities.

The entities are those of docs/home-assistant.md; each reads its value from the state topic.
"""

from __future__ import annotations

from typing import Any

from . import __version__
from .module import Setting
from .stove import DAYS, PHASE_OPTIONS, SLOTS_A_DAY, STATUS_OPTIONS

PREFIX = "homeassistant"
URL = "https://github.com/defts/thermorossi-rs485"

# A day's slots, as Home Assistant checks them before sending: up to three, `HH:MM-HH:MM`.
DAY_MAX_LENGTH = len(" ".join(["06:30-09:00"] * SLOTS_A_DAY))
DAY_PATTERN = rf"^(\d\d:\d\d-\d\d:\d\d( \d\d:\d\d-\d\d:\d\d){{0,{SLOTS_A_DAY - 1}}})?$"

# What is set once in a while, apart from what is used every day: Home Assistant shows it under
# Configuration.
CONFIG: dict[str, Any] = {"entity_category": "config"}
DIAGNOSTIC: dict[str, Any] = {"entity_category": "diagnostic"}
HIDDEN: dict[str, Any] = {"entity_category": "diagnostic", "enabled_by_default": False}
TEMPERATURE: dict[str, Any] = {
    "device_class": "temperature",
    "unit_of_measurement": "°C",
    "state_class": "measurement",
}

ENTITIES: dict[str, dict[str, Any]] = {
    "stove": {"p": "switch", "name": None, "icon": "mdi:fire"},
    "status": {"p": "sensor", "name": "Status", "device_class": "enum", "options": STATUS_OPTIONS},
    "phase": {"p": "sensor", "name": "Phase", "device_class": "enum", "options": PHASE_OPTIONS},
    "flue_gas_temperature": {"p": "sensor", "name": "Flue gas temperature", **TEMPERATURE},
    "power_level": {
        "p": "number",
        "name": "Power level",
        "icon": "mdi:fire",
        "min": Setting.POWER_LEVEL.lowest,
        "max": Setting.POWER_LEVEL.highest,
    },
    "fan_level": {
        "p": "number",
        "name": "Fan level",
        "icon": "mdi:fan",
        "min": Setting.FAN_LEVEL.lowest,
        "max": Setting.FAN_LEVEL.highest,
    },
    "setpoint": {"p": "sensor", "name": "Setpoint", **TEMPERATURE},
    "alarm": {
        "p": "binary_sensor",
        "name": "Alarm",
        "device_class": "problem",
        "attributes": ["alarms", "alarm_code"],
    },
    "pellets_low": {"p": "binary_sensor", "name": "Pellets", "device_class": "problem"},
    "schedule": {"p": "switch", "name": "Schedule", "icon": "mdi:calendar-clock", **CONFIG},
    **{
        day: {"p": "text", "name": day.capitalize(), "icon": "mdi:calendar-clock", **CONFIG}
        for day in DAYS
    },
    "panel_link": {
        "p": "binary_sensor",
        "name": "Panel link",
        "device_class": "connectivity",
        **DIAGNOSTIC,
    },
    "stove_clock": {
        "p": "sensor",
        "name": "Stove clock",
        "icon": "mdi:clock-outline",
        **DIAGNOSTIC,
    },
    "clock_offset": {
        "p": "sensor",
        "name": "Clock offset",
        "device_class": "duration",
        "unit_of_measurement": "min",
        "state_class": "measurement",
        **DIAGNOSTIC,
    },
    "exhaust_fan_speed": {
        "p": "sensor",
        "name": "Exhaust fan speed",
        "unit_of_measurement": "rpm",
        "state_class": "measurement",
        "icon": "mdi:fan",
        **HIDDEN,
    },
    "board_temperature": {"p": "sensor", "name": "Board temperature", **TEMPERATURE, **HIDDEN},
    "auger": {"p": "binary_sensor", "name": "Auger", "device_class": "running", **HIDDEN},
    "auger_run_time": {
        "p": "sensor",
        "name": "Auger run time",
        "device_class": "duration",
        "unit_of_measurement": "s",
        "state_class": "total_increasing",
        **HIDDEN,
    },
}


def discovery_topic(object_id: str) -> str:
    return f"{PREFIX}/device/{object_id}/config"


def discovery(topic: str, object_id: str, name: str) -> dict[str, Any]:
    """The discovery payload of the stove whose topics start with `topic`."""
    components = {}
    for key, entity in ENTITIES.items():
        config = {k: v for k, v in entity.items() if k != "attributes"}
        config["unique_id"] = f"{object_id}_{key}"
        config["value_template"] = f"{{{{ value_json.{key} }}}}"
        if entity["p"] == "number":
            # 0 when the stove is off, outside the range: a number takes "None" as unknown.
            config["value_template"] = f"{{{{ value_json.{key} or None }}}}"
        if entity["p"] == "text":
            # A text has no unknown: empty until the panel sends its schedule.
            config["value_template"] = f"{{{{ value_json.{key} or '' }}}}"
            config["max"] = DAY_MAX_LENGTH
            config["pattern"] = DAY_PATTERN
        if entity["p"] in ("switch", "number", "text"):
            config["command_topic"] = f"{topic}/{key}/set"
        if "attributes" in entity:
            pairs = ", ".join(f"'{a}': value_json.{a}" for a in entity["attributes"])
            config["json_attributes_topic"] = f"{topic}/state"
            config["json_attributes_template"] = f"{{{{ {{{pairs}}} | tojson }}}}"
        components[key] = config
    return {
        "dev": {"ids": [object_id], "name": name, "mf": "Thermorossi"},
        "o": {"name": "thermorossi-rs485", "sw": __version__, "url": URL},
        "availability_topic": f"{topic}/availability",
        "state_topic": f"{topic}/state",
        "cmps": components,
    }
