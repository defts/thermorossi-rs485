# ESPHome

An ESP32 in place of the stove's Wi-Fi module: it answers the panel at address 66, listens to the
panel and the power board, and gives Home Assistant the entities of
[home-assistant.md](home-assistant.md) through ESPHome's API. No computer, no MQTT broker.

```mermaid
flowchart LR
  S[Stove panel] <-- RS-485 --> E["ESP32<br>thermorossi_rs485"]
  E -- ESPHome API --> H[Home Assistant]
```

Parts and wiring: an ESP32, a 3.3 V RS-485 transceiver and an RJ45 breakout, in
[hardware.md](hardware.md#an-esp32).

## Firmware

The component is `esphome/components/thermorossi_rs485`;
[esphome/thermorossi-rs485.yaml](../esphome/thermorossi-rs485.yaml) is a complete configuration
for a classic ESP32. Set its pins to your wiring: `tx_pin` to the transceiver's DI, `rx_pin` to its
RO, and `flow_control_pin` to its DE and RE for a transceiver without automatic direction control.
Next to it, a `secrets.yaml`:

```yaml
api_encryption_key: "..."  # openssl rand -base64 32; OTA updates use it too
wifi_ssid: "..."
wifi_password: "..."
```

Then, with the ESPHome command line:

```sh
cd esphome
uvx esphome compile thermorossi-rs485.yaml  # build only
uvx esphome run thermorossi-rs485.yaml      # build and flash: over USB the first time, then Wi-Fi
uvx esphome logs thermorossi-rs485.yaml
```

The first build downloads the ESP32 toolchain. From an ESPHome dashboard, or a configuration
outside this repository, take the component from GitHub instead:

```yaml
external_components:
  - source: github://defts/thermorossi-rs485@main
    components: [thermorossi_rs485]
```

The ESP32 answers the panel as soon as it boots, Wi-Fi or not. A `time` component (`time_id`)
gives the clock offset; without one, `clock_offset` stays unknown.

The example needs ESPHome 2026.11 or later (`min_version`), and never reboots for want of Home
Assistant or Wi-Fi (`reboot_timeout: 0s` under `api` and `wifi`, where ESPHome's default reboots
after 15 minutes): the module answers the panel without them. After a reboot, it asks the panel
for its schedule again.

**Updates.** An OTA update keeps the ESP32 busy for the whole transfer, the panel unanswered: flash
with the stove off, or check `panel_link` afterwards.

## In Home Assistant

The ESPHome integration finds the device. Its entities are those of
[home-assistant.md](home-assistant.md#entities), with the same keys and names, except:

| Bridge (MQTT) | ESPHome |
|---|---|
| `status`, `phase`: enum sensors | text sensors: ESPHome has no enum sensor |
| `stove_clock`: sensor | text sensor |
| `alarm`'s attributes `alarms`, `alarm_code` | text sensor `alarms`: the names, comma-separated, or `none` |
| `schedule`'s attribute `week` | text sensor `week`, below |
| `stove` switch: unknown once the panel stops polling | keeps its last state: an ESPHome switch cannot go back to unknown |

`week` reads `Mon-Fri 06:30-09:00 17:30-22:00; Sat 08:00-23:00`: days in a row with the same slots
together, days without a slot left out, `none` for an empty schedule. Home Assistant takes no state
longer than 255 characters: a longer one is cut.

The `stove` switch and the `power_level` and `fan_level` numbers follow the
[command rules](home-assistant.md#commands).

## Logs

- `Turning the stove on refused: …`, `Setting the power level to 3 refused: …`: a command the
  [command rules](home-assistant.md#commands) refuse; the switch or the number stays where the
  stove's state puts it.
- `Module: …`: what becomes of a command (`power level 3 in the mailbox`, taken by the panel,
  cleared), `asking the panel for its schedule`, and
  `the panel is back after … s: the module starts afresh`.
- `Too late to answer …`: the ESP32 read a request only once the next frame had started, and stayed
  silent rather than talk over the bus ([timing](protocol.md#timing)). Now and then is harmless:
  the panel asks again at its next cycle.
