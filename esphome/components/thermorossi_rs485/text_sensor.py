import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.components import text_sensor
from esphome.const import ENTITY_CATEGORY_DIAGNOSTIC

from . import CONF_THERMOROSSI_RS485_ID, HUB_SCHEMA

# ESPHome has no enum sensor: status and phase are text sensors. `alarms` and `week` stand for
# the attributes of the bridge's `alarm` and `schedule`.
TEXT_SENSORS = {
    "status": text_sensor.text_sensor_schema(),
    "phase": text_sensor.text_sensor_schema(),
    "stove_clock": text_sensor.text_sensor_schema(
        icon="mdi:clock-outline", entity_category=ENTITY_CATEGORY_DIAGNOSTIC
    ),
    "alarms": text_sensor.text_sensor_schema(icon="mdi:alert-circle-outline"),
    "week": text_sensor.text_sensor_schema(icon="mdi:calendar-clock"),
}

CONFIG_SCHEMA = HUB_SCHEMA.extend(
    {cv.Optional(key): schema for key, schema in TEXT_SENSORS.items()}
)


async def to_code(config):
    hub = await cg.get_variable(config[CONF_THERMOROSSI_RS485_ID])
    for key in TEXT_SENSORS:
        if key in config:
            entity = await text_sensor.new_text_sensor(config[key])
            cg.add(getattr(hub, f"set_{key}_text_sensor")(entity))
