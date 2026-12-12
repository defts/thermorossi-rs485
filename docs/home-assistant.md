# Home Assistant

The stove appears in Home Assistant as one device, with the same entities whichever way it is
reached:

- **the bridge** (`thermorossi-rs485 bridge`, Linux) publishes them over MQTT, with discovery: no
  integration to install, Home Assistant's MQTT integration is enough;
- **the ESPHome component** ([esphome.md](esphome.md)) exposes them through ESPHome's API, with
  [a few differences](esphome.md#in-home-assistant) where ESPHome has no attributes.

```mermaid
flowchart LR
  S[Stove panel] <-- RS-485 --> B["bridge (Linux)<br>or ESPHome (ESP32)"]
  B -- "MQTT + discovery<br>or ESPHome API" --> H[Home Assistant]
```

## Entities

Main entities:

| Key | Type | Name | What | Source |
|---|---|---|---|---|
| `stove` | switch | *(the device's name)* | on while the status is 2 to 5; turns the stove on and off | module reg 6 |
| `status` | sensor, enum | Status | `off`, `starting`, `working`, `waiting_to_start`, `temperature_reached`, `no_schedule`, `waiting_for_schedule`, `alarm`, `summer_shutdown` | module reg 6 |
| `phase` | sensor, enum | Phase | `off` (the fire out, the fans perhaps still cooling the stove), `igniting`, `burning`, `shutting_down`: what the fire does | board reg 35 |
| `flue_gas_temperature` | sensor, °C | Flue gas temperature | | module reg 21 |
| `power_level` | number, 1-5 | Power level | the power level the stove burns at; unknown when off; sets it | module reg 12 |
| `fan_level` | number, 1-6 | Fan level | the room fan's level; sets it | module reg 13 |
| `setpoint` | sensor, °C | Setpoint | the panel's temperature setpoint | module reg 15 |
| `alarm` | binary sensor, problem | Alarm | on with any alarm bit or status 8; attributes `alarms` (names), `alarm_code` | module reg 6, 8, 9 |
| `pellets_low` | binary sensor, problem | Pellets | on when the panel reports low pellets | module reg 10 |
| `schedule` | binary sensor | Schedule | on when the panel's weekly schedule is enabled; attribute `week` (the slots, once known) | module reg 7, 24-65 |

Diagnostics:

| Key | Type | Name | What | Source | Enabled |
|---|---|---|---|---|---|
| `panel_link` | binary sensor, connectivity | Panel link | the panel polled the module in the last 10 s | bus | yes |
| `stove_clock` | sensor | Stove clock | `Mon 12:04` | module reg 22 | yes |
| `clock_offset` | sensor, min | Clock offset | stove clock minus the local time, taken when the panel writes its clock | module reg 22 | yes |
| `exhaust_fan_speed` | sensor, rpm | Exhaust fan speed | measured | board reg 5 | no |
| `board_temperature` | sensor, °C | Board temperature | inside the stove | board reg 10 | no |
| `auger` | binary sensor, running | Auger | probably the pellet auger | board reg 2 bit 0 | no |
| `auger_run_time` | sensor, s, total increasing | Auger run time | time with `auger` on since the start; calibrated against the pellets burnt, it estimates the consumption | board reg 2 bit 0 | no |

- A value the panel has not sent yet is unknown. After the bridge restarts, the module asks the
  panel for all its registers once it has polled for 5 s: the schedule's slots come back with
  them ([protocol](protocol.md#registers-0-2-and-3)); it asks again every minute until they come.
- While the panel does not poll the module (`panel_link` off: stove switched off at its main
  switch, or not adopted), the values that come from the module are unknown, not left as they
  were.
- Values from the board come from listening to the panel and the board; they are known even when
  the panel has not adopted the module.
- The setpoint is read-only: the module can change it too, but without a room probe it does
  nothing.

## Commands

The switch sends **on** (`0x5A00`) or **off** (`0xA500`) through the module's mailbox; the power
and fan levels send the **settings** command (`0x0001`), with the new level in the module's
register.

- **Refused** while the panel does not poll the module (`panel_link` off): it would never be read.
- **Refused** to turn on while the fire is shutting down (`phase` = `shutting_down`).
- **A level is refused** outside its range, not whole, while the stove is off, while on or off
  still waits for the panel, or before the panel has written its own settings into the module:
  the panel reads all of registers 7-15, and must get its own back but for the level that
  changes; off, it says power level 0.
- Until the panel has read the levels, the module answers them in place of the panel's own state,
  which the panel keeps writing; levels changed together go together.
- The module increments its counter (register 0) with each command, as the official module does.
- The panel's writes into register 1 only count when they put it back to 0 after reading the
  command. The panel pushes its whole state (registers 1-24) whenever a temperature changes: that
  must not wipe a command not read yet, nor ever put one in.
- Once the panel has read the command, the module clears its mailbox as soon as the panel writes
  register 1 back to 0, or 5 s after that first read. A command the panel ignores (off while
  already off) can then not fire later.
- When the panel comes back after more than 10 s without polling, the module starts afresh, as at
  power-on: a command it never read is dropped.
- A new command replaces one still waiting.
- The state of the switch and of the levels follows what the panel reports, within 2 to 3 seconds:
  a refused or ignored command leaves them where they were, and the refusal is logged.

## MQTT (bridge)

With the default `--topic thermorossi/stove`:

| Topic | Retained | Payload |
|---|---|---|
| `thermorossi/stove/availability` | yes | `online`, or `offline` (last will) |
| `thermorossi/stove/state` | yes | JSON, below |
| `thermorossi/stove/stove/set` | no | `ON` or `OFF`, from Home Assistant |
| `thermorossi/stove/power_level/set`, `thermorossi/stove/fan_level/set` | no | the level, from Home Assistant |
| `homeassistant/device/thermorossi_stove/config` | yes | the discovery of the device and all its entities |

- **Retained commands are ignored**: a forgotten retained `ON` would turn the stove on at every
  restart of the bridge.
- The state is published when it changes: at once for the switch, the status, the phase, the
  levels, the alarms, the pellets, the schedule and the link; at most every 10 s for the rest
  (temperatures, fan speed, clock).
- Nothing is published while the broker is away; the state goes out again on reconnection.
- Discovery is published again when Home Assistant comes back online (`homeassistant/status`).

The state, with every key:

```json
{
  "stove": "OFF",
  "status": "waiting_for_schedule",
  "status_code": 7,
  "phase": "off",
  "phase_code": 0,
  "flue_gas_temperature": 33,
  "power_level": 0,
  "fan_level": 1,
  "setpoint": 22.0,
  "alarm": "OFF",
  "alarms": [],
  "alarm_code": 0,
  "pellets_low": "OFF",
  "schedule": "ON",
  "week": {
    "monday": [["06:30", "09:00"], ["17:30", "22:00"]],
    "tuesday": [["06:30", "09:00"], ["17:30", "22:00"]]
  },
  "panel_link": "ON",
  "stove_clock": "Mon 12:04",
  "clock_offset": 1,
  "exhaust_fan_speed": 0,
  "board_temperature": 27,
  "auger": "OFF",
  "auger_run_time": 0.0
}
```

`week` lists the slots in use for each of the seven days (shortened here); `null` until the panel
has sent its schedule.

## Examples

Notify on an alarm:

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.pellet_stove_alarm
    to: "on"
actions:
  - action: notify.notify
    data:
      message: >-
        Stove alarm: {{ state_attr('binary_sensor.pellet_stove_alarm', 'alarms') | join(', ') }}
```

Warn when the stove's clock drifts, as it does at each change of daylight saving time:

```yaml
triggers:
  - trigger: numeric_state
    entity_id: sensor.pellet_stove_clock_offset
    above: 10
    for: "01:00:00"
  - trigger: numeric_state
    entity_id: sensor.pellet_stove_clock_offset
    below: -10
    for: "01:00:00"
actions:
  - action: notify.notify
    data:
      message: "The stove's clock is off by {{ trigger.to_state.state }} min: its schedule too."
```

Warn when the panel no longer polls the module (it only looks for one at power-on):

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.pellet_stove_panel_link
    to: "off"
    for: "00:05:00"
actions:
  - action: notify.notify
    data:
      message: >-
        The stove's panel no longer talks to the module: switch the stove off and on at its
        main switch, once it is cold.
```
