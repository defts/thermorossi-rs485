import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.components import number

from . import (
    CONF_THERMOROSSI_RS485_ID,
    HUB_SCHEMA,
    ThermorossiRS485,
    thermorossi_rs485_ns,
)

StoveNumber = thermorossi_rs485_ns.class_(
    "StoveNumber", number.Number, cg.Parented.template(ThermorossiRS485)
)

# The levels the panel takes from the module: the setting of module.h, its range, its icon.
NUMBERS = {
    "power_level": ("POWER_LEVEL", 1, 5, "mdi:fire"),
    "fan_level": ("FAN_LEVEL", 1, 6, "mdi:fan"),
}

CONFIG_SCHEMA = HUB_SCHEMA.extend(
    {
        cv.Optional(key): number.number_schema(StoveNumber, icon=icon)
        for key, (_, _, _, icon) in NUMBERS.items()
    }
)


async def to_code(config):
    hub = await cg.get_variable(config[CONF_THERMOROSSI_RS485_ID])
    for key, (setting, lowest, highest, _) in NUMBERS.items():
        if key not in config:
            continue
        entity = await number.new_number(config[key], min_value=lowest, max_value=highest, step=1)
        await cg.register_parented(entity, hub)
        cg.add(entity.set_setting(getattr(thermorossi_rs485_ns, setting)))
        cg.add(getattr(hub, f"set_{key}_number")(entity))
