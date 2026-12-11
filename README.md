# thermorossi-rs485

Read a Thermorossi pellet stove and turn it on and off through the RJ45 port at its back, without
the iControl Wi-Fi module and without the cloud.

```mermaid
flowchart LR
  P[Stove control panel] <-- RS-485 --> B[Power board]
  P <-- RS-485 --> T[thermorossi-rs485<br>as the Wi-Fi module]
  T <-- MQTT --> H[Home Assistant]
```

The stove's panel drives an RS-485 bus (Modbus RTU, 38400 baud). After power-on it looks for a
Wi-Fi module at address 66; this project answers there, like the official module. The panel then
sends it its whole state (status, power, fan, setpoint, flue gas temperature, clock, schedule) and
takes on/off commands from it.

**Status: early.** Reading works, and so do on and off. Power level, fan level and setpoint
commands are not found yet. The Home Assistant bridge is in progress.

The protocol, the pinout and the registers: [docs/protocol.md](docs/protocol.md).

## Hardware

- A Linux computer near the stove (a Raspberry Pi is plenty).
- A USB to RS-485 adapter with automatic direction control.
- An Ethernet cable, cut: one end goes into the stove, the bare wires to the adapter.

| Stove RJ45 pin | T568B colour | Adapter |
|---|---|---|
| 5 | white-blue | A (+) |
| 4 | blue | B (−) |
| 2 | orange | GND |
| 1 | white-orange | **nothing**: the stove's supply, insulate it |

## Safety

- **The RJ45 port is not Ethernet.** Never plug it into a network port: pins 1-2 carry the stove's
  supply.
- **Never connect the adapter's power pins** (3V3, 5V) to the stove.
- **Never cut the stove's power while it burns or shuts down**: the exhaust fan must keep running.
  Wire the cable with the stove off.
- **Never write to the power board** (slave 55): the panel drives the combustion through it. This
  project only does what the official module does.
- Unofficial, not affiliated with Thermorossi, at your own risk.

## Tested on

| Model | Panel firmware | Read | On/off |
|---|---|---|---|
| 7000 TCOM | 23-09-2020 | yes | yes |

Other models: please open an issue with a read-only capture.

## License

[MIT](LICENSE).
