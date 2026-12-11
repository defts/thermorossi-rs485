import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.components import sensor
from esphome.const import (
    DEVICE_CLASS_DURATION,
    DEVICE_CLASS_TEMPERATURE,
    ENTITY_CATEGORY_DIAGNOSTIC,
    STATE_CLASS_MEASUREMENT,
    STATE_CLASS_TOTAL_INCREASING,
    UNIT_CELSIUS,
    UNIT_MINUTE,
    UNIT_SECOND,
)

from . import CONF_THERMOROSSI_RS485_ID, DISABLED_BY_DEFAULT, HUB_SCHEMA


def _temperature(**kwargs):
    return sensor.sensor_schema(
        unit_of_measurement=UNIT_CELSIUS,
        device_class=DEVICE_CLASS_TEMPERATURE,
        state_class=STATE_CLASS_MEASUREMENT,
        **kwargs,
    )


SENSORS = {
    "flue_gas_temperature": _temperature(accuracy_decimals=0),
    "power_level": sensor.sensor_schema(
        icon="mdi:fire", accuracy_decimals=0, state_class=STATE_CLASS_MEASUREMENT
    ),
    "fan_level": sensor.sensor_schema(
        icon="mdi:fan", accuracy_decimals=0, state_class=STATE_CLASS_MEASUREMENT
    ),
    "setpoint": _temperature(accuracy_decimals=1),
    "clock_offset": sensor.sensor_schema(
        unit_of_measurement=UNIT_MINUTE,
        accuracy_decimals=0,
        device_class=DEVICE_CLASS_DURATION,
        state_class=STATE_CLASS_MEASUREMENT,
        entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
    ),
    "exhaust_fan_speed": sensor.sensor_schema(
        unit_of_measurement="rpm",
        icon="mdi:fan",
        accuracy_decimals=0,
        state_class=STATE_CLASS_MEASUREMENT,
        entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
    ).extend(DISABLED_BY_DEFAULT),
    "board_temperature": _temperature(
        accuracy_decimals=0, entity_category=ENTITY_CATEGORY_DIAGNOSTIC
    ).extend(DISABLED_BY_DEFAULT),
    "auger_run_time": sensor.sensor_schema(
        unit_of_measurement=UNIT_SECOND,
        accuracy_decimals=1,
        device_class=DEVICE_CLASS_DURATION,
        state_class=STATE_CLASS_TOTAL_INCREASING,
        entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
    ).extend(DISABLED_BY_DEFAULT),
}

CONFIG_SCHEMA = HUB_SCHEMA.extend({cv.Optional(key): schema for key, schema in SENSORS.items()})


async def to_code(config):
    hub = await cg.get_variable(config[CONF_THERMOROSSI_RS485_ID])
    for key in SENSORS:
        if key in config:
            entity = await sensor.new_sensor(config[key])
            cg.add(getattr(hub, f"set_{key}_sensor")(entity))
