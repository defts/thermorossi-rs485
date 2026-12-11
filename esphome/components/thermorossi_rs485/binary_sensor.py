import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.components import binary_sensor
from esphome.const import (
    DEVICE_CLASS_CONNECTIVITY,
    DEVICE_CLASS_PROBLEM,
    DEVICE_CLASS_RUNNING,
    ENTITY_CATEGORY_DIAGNOSTIC,
)

from . import CONF_THERMOROSSI_RS485_ID, DISABLED_BY_DEFAULT, HUB_SCHEMA

BINARY_SENSORS = {
    "alarm": binary_sensor.binary_sensor_schema(device_class=DEVICE_CLASS_PROBLEM),
    "pellets_low": binary_sensor.binary_sensor_schema(device_class=DEVICE_CLASS_PROBLEM),
    "schedule": binary_sensor.binary_sensor_schema(icon="mdi:calendar-clock"),
    "panel_link": binary_sensor.binary_sensor_schema(
        device_class=DEVICE_CLASS_CONNECTIVITY,
        entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
    ),
    "auger": binary_sensor.binary_sensor_schema(
        device_class=DEVICE_CLASS_RUNNING,
        entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
    ).extend(DISABLED_BY_DEFAULT),
}

CONFIG_SCHEMA = HUB_SCHEMA.extend(
    {cv.Optional(key): schema for key, schema in BINARY_SENSORS.items()}
)


async def to_code(config):
    hub = await cg.get_variable(config[CONF_THERMOROSSI_RS485_ID])
    for key in BINARY_SENSORS:
        if key in config:
            entity = await binary_sensor.new_binary_sensor(config[key])
            cg.add(getattr(hub, f"set_{key}_binary_sensor")(entity))
