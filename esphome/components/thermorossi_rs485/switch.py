import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.components import switch
from esphome.const import ENTITY_CATEGORY_CONFIG

from . import (
    CONF_THERMOROSSI_RS485_ID,
    HUB_SCHEMA,
    ThermorossiRS485,
    thermorossi_rs485_ns,
)

CONF_STOVE = "stove"
CONF_SCHEDULE = "schedule"

StoveSwitch = thermorossi_rs485_ns.class_(
    "StoveSwitch", switch.Switch, cg.Parented.template(ThermorossiRS485)
)
ScheduleSwitch = thermorossi_rs485_ns.class_(
    "ScheduleSwitch", switch.Switch, cg.Parented.template(ThermorossiRS485)
)

# Nothing is restored at boot: the state comes from the panel, and a command only from a user.
CONFIG_SCHEMA = HUB_SCHEMA.extend(
    {
        cv.Required(CONF_STOVE): switch.switch_schema(
            StoveSwitch,
            icon="mdi:fire",
            block_inverted=True,
            default_restore_mode="DISABLED",
        ),
        cv.Optional(CONF_SCHEDULE): switch.switch_schema(
            ScheduleSwitch,
            icon="mdi:calendar-clock",
            entity_category=ENTITY_CATEGORY_CONFIG,
            block_inverted=True,
            default_restore_mode="DISABLED",
        ),
    }
)


async def to_code(config):
    hub = await cg.get_variable(config[CONF_THERMOROSSI_RS485_ID])
    entity = await switch.new_switch(config[CONF_STOVE])
    await cg.register_parented(entity, hub)
    cg.add(hub.set_stove_switch(entity))
    if CONF_SCHEDULE in config:
        entity = await switch.new_switch(config[CONF_SCHEDULE])
        await cg.register_parented(entity, hub)
        cg.add(hub.set_schedule_switch(entity))
