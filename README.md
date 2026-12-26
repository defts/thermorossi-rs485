# thermorossi-rs485

Read a Thermorossi pellet stove, turn it on and off, set its power and fan levels and its weekly
schedule through the RJ45 port at its back, from Home Assistant, without the iControl Wi-Fi module
and without the cloud.

```mermaid
flowchart LR
  P[Stove control panel] <-- RS-485 --> B[Power board]
  P <-- RS-485 --> T["thermorossi-rs485<br>as the Wi-Fi module"]
  T <-- "MQTT or ESPHome" --> H[Home Assistant]
```

The stove's panel drives an RS-485 bus (Modbus RTU, 38400 baud). After power-on it looks for a
Wi-Fi module at address 66; this project answers there, like the official module. The panel then
sends it its whole state (status, power, fan, setpoint, flue gas temperature, clock, schedule) and
takes commands from it: on, off, the power and fan levels, the weekly schedule. Listening to the
panel and the power board adds the fire's phase, the exhaust fan speed and the auger.

**Status: early.** Reading works, and so do on, off, the power and fan levels, the weekly schedule
and its switch. Setting the clock is not found ([research.md](docs/research.md)).

## Two ways

- **A Linux computer** near the stove (a Raspberry Pi is plenty) with a USB RS-485 adapter, running
  `thermorossi-rs485 bridge`: MQTT, with Home Assistant's discovery. Tried on a stove.
- **An ESP32** with an RS-485 transceiver, running the ESPHome component of this repository, and
  powered from the stove's own port. Tried on a stove.

Both expose the same entities: [docs/home-assistant.md](docs/home-assistant.md).

## Install

- **Linux bridge**: in a virtual environment,
  `pip install git+https://github.com/defts/thermorossi-rs485`, then `thermorossi-rs485 bridge`.
  Wiring, the service and the first capture: [docs/hardware.md](docs/hardware.md).
- **ESP32**: the ESPHome component, [docs/esphome.md](docs/esphome.md).

| Doc | What |
|---|---|
| [hardware.md](docs/hardware.md) | parts, wiring, the first capture, the bench test |
| [home-assistant.md](docs/home-assistant.md) | entities, commands, MQTT topics, examples |
| [esphome.md](docs/esphome.md) | the ESP32 firmware |
| [protocol.md](docs/protocol.md) | the bus, the registers, the commands |
| [research.md](docs/research.md) | what is left to find, and the trials |

## First start

The panel looks for the module only during the 27 seconds after the stove is powered on:

1. Switch the stove off at its main switch, once it is cold, and wire the cable.
2. Start the bridge, or power the ESP32.
3. Switch the stove on: the panel adopts the module within seconds (`panel_link` on).

Once adopted, the module is polled for good: the bridge can be restarted or updated at any time
(five minutes of silence tried). A stove that comes back from a power cut without its module needs
its main switch turned off and on again, once it is cold.

## The command line

| Command | What it does | Sends |
|---|---|---|
| `thermorossi-rs485 capture FILE` | records the bus | nothing |
| `thermorossi-rs485 decode FILE` | tells what a capture says: frames, state changes, last state | |
| `thermorossi-rs485 changes FILE` | lists each register's changes in a capture, by source: to tell what a register means | |
| `thermorossi-rs485 anonymise FILE OUT` | copies a capture with its times, clock and schedule replaced, to share it | |
| `thermorossi-rs485 bridge` | answers as the Wi-Fi module and bridges to MQTT | answers to the panel |
| `thermorossi-rs485 simulate --port P` | plays the stove's panel, to try a module on the bench; gives up on a bus that already talks | polls of address 66 |

## Safety

- **The RJ45 port is not Ethernet.** Never plug it into a network port: pins 1-2 carry the stove's
  supply.
- **Never connect the adapter's power pins** (3V3, 5V) to the stove.
- **Never cut the stove's power while it burns or shuts down**: the exhaust fan must keep running.
  Wire the cable with the stove off.
- **Never write to the power board** (slave 55): the panel drives the combustion through it. This
  project only does what the official module does.
- **If the bridge stops, the stove does not**: the panel stays in charge, with its buttons and its
  schedule.
- Unofficial, not affiliated with Thermorossi, at your own risk.

## Tested on

| Model | Panel firmware | Read | On/off | Power and fan levels | Schedule and its switch |
|---|---|---|---|---|---|
| 7000 TCOM | 23-09-2020 | yes | yes | yes | yes |
| POPSTAR 10 | 07-02-2024 | yes, with its owner's own module | not tried | power 1 to 3, with the same module; fan not tried | not tried |

Tried with the Linux bridge; the ESP32 has run against recordings and the simulated panel only.

Other models: please open an issue with an anonymised capture
([hardware.md](docs/hardware.md#check-before-anything-else)).

## License

[MIT](LICENSE).
