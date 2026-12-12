"""Answers a Thermorossi pellet stove's panel as its Wi-Fi module, on the RS-485 bus of its RJ45
port, and exposes the stove to Home Assistant: the entities of docs/home-assistant.md."""

import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.components import time as time_
from esphome.components import uart
from esphome.const import CONF_DISABLED_BY_DEFAULT, CONF_TIME_ID

DEPENDENCIES = ["uart"]
AUTO_LOAD = ["binary_sensor", "number", "sensor", "switch", "text", "text_sensor"]

CONF_THERMOROSSI_RS485_ID = "thermorossi_rs485_id"

thermorossi_rs485_ns = cg.esphome_ns.namespace("thermorossi_rs485")
ThermorossiRS485 = thermorossi_rs485_ns.class_("ThermorossiRS485", cg.Component, uart.UARTDevice)

CONFIG_SCHEMA = (
    cv.Schema(
        {
            cv.GenerateID(): cv.declare_id(ThermorossiRS485),
            cv.Optional(CONF_TIME_ID): cv.use_id(time_.RealTimeClock),
        }
    )
    .extend(cv.COMPONENT_SCHEMA)
    .extend(uart.UART_DEVICE_SCHEMA)
)

FINAL_VALIDATE_SCHEMA = uart.final_validate_device_schema(
    "thermorossi_rs485",
    baud_rate=38400,
    require_tx=True,
    require_rx=True,
    data_bits=8,
    parity="NONE",
    stop_bits=1,
)

# What the entity platforms add to their schema.
HUB_SCHEMA = cv.Schema({cv.GenerateID(CONF_THERMOROSSI_RS485_ID): cv.use_id(ThermorossiRS485)})
# The diagnostics docs/home-assistant.md does not enable.
DISABLED_BY_DEFAULT = cv.Schema({cv.Optional(CONF_DISABLED_BY_DEFAULT, default=True): cv.boolean})


async def to_code(config):
    hub = await uart.new_uart_component(config)
    if CONF_TIME_ID in config:
        cg.add(hub.set_time(await cg.get_variable(config[CONF_TIME_ID])))
