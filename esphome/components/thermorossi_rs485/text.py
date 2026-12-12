import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.components import text
from esphome.const import ENTITY_CATEGORY_CONFIG

from . import (
    CONF_THERMOROSSI_RS485_ID,
    HUB_SCHEMA,
    ThermorossiRS485,
    thermorossi_rs485_ns,
)

DayText = thermorossi_rs485_ns.class_("DayText", text.Text, cg.Parented.template(ThermorossiRS485))

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
# Up to three slots, as Home Assistant checks them before sending: "06:30-09:00 17:30-22:00".
PATTERN = r"^(\d\d:\d\d-\d\d:\d\d( \d\d:\d\d-\d\d:\d\d){0,2})?$"
MAX_LENGTH = len("06:30-09:00 17:30-21:00 21:30-23:00")

CONFIG_SCHEMA = HUB_SCHEMA.extend(
    {
        cv.Optional(day): text.text_schema(
            DayText, icon="mdi:calendar-clock", entity_category=ENTITY_CATEGORY_CONFIG, mode="TEXT"
        )
        for day in DAYS
    }
)


async def to_code(config):
    hub = await cg.get_variable(config[CONF_THERMOROSSI_RS485_ID])
    for index, day in enumerate(DAYS):
        if day not in config:
            continue
        entity = await text.new_text(config[day], max_length=MAX_LENGTH, pattern=PATTERN)
        await cg.register_parented(entity, hub)
        cg.add(entity.set_day(index))
        cg.add(hub.set_day_text(index, entity))
