# Hardware

What it takes to plug into the stove, two ways: a Linux computer with a USB adapter, or an ESP32
with ESPHome. Both tried on a stove.

```mermaid
flowchart LR
  S["Stove's RJ45<br>pins 2, 4, 5"] --- T["RS-485 adapter"]
  T --- L["Linux computer<br>thermorossi-rs485 bridge"]
  T --- E["or ESP32<br>ESPHome"]
```

## On the stove's side

The RJ45 port at the back of the stove, in T568B colours (full table in
[protocol.md](protocol.md#physical-layer)):

| Stove pin | Colour | To the adapter |
|---|---|---|
| 5 | white-blue | A (+) |
| 4 | blue | B (−) |
| 2 | orange | GND |
| 1 | white-orange | **nothing**: the stove's +8 V, insulate it |

- **An RJ45 breakout with screw terminals** beats a cut patch cable: nothing to cut, and no bare
  cable end that someone could one day plug into a network switch.
- **Never into a network port**: pins 1-2 carry the stove's supply.
- **Wire it with the stove off and cold.** Never cut the stove's power while it burns or shuts
  down: the exhaust fan must keep running.
- No terminator: the stove biases the bus, and a short cable needs none. An adapter with its own
  bias resistors works; one with a 120 Ω terminator has not been tried: if a capture drops bytes,
  take the terminator off.

### Check before anything else

Listen first: it sends nothing. With a computer and a USB adapter:

```sh
thermorossi-rs485 capture --seconds 30 capture.txt
thermorossi-rs485 decode capture.txt
```

The capture should hold frames to and from slave 55 every half second, and drop no bytes. A
stove that shows something else: please open an issue with the capture, anonymised first
(`thermorossi-rs485 anonymise capture.txt shared.txt`: it replaces the times, the stove's clock and
its schedule).

## A Linux computer

| Part | Notes |
|---|---|
| Raspberry Pi, or any Linux computer within cable reach | |
| USB to RS-485 adapter, automatic direction control | a CP2102 adapter in RS-485 mode is the one tried |
| RJ45 breakout, or a patch cable | |

Installed for the whole system, where a service can run it (Python 3.11 or later):

```sh
sudo python3 -m venv /opt/thermorossi-rs485
sudo /opt/thermorossi-rs485/bin/pip install git+https://github.com/defts/thermorossi-rs485
export THERMOROSSI_MQTT=mqtt://user:password@broker:1883  # kept out of the command line
/opt/thermorossi-rs485/bin/thermorossi-rs485 bridge --port /dev/serial/by-id/usb-…
```

As a service: [examples/thermorossi-rs485.service](../examples/thermorossi-rs485.service). Give
the port by its `/dev/serial/by-id/` name: `/dev/ttyUSB0` can change at the next boot. The port is
opened for the bridge alone: stop it before a `capture`.

**A recording of the bus.** With `--record` and a folder (or `THERMOROSSI_RECORD`), the bridge
keeps there everything that goes over the bus, what it hears and what it answers, one capture a
day (`2026-12-16.txt`). Its times are seconds since the epoch, to line up with Home Assistant's
history; `decode` and `changes` read a day, `anonymise` makes it fit to share. It takes about
75 MB a day, and the bridge deletes nothing: with the example service, a line
`e /var/lib/private/thermorossi-rs485 - - - m:60d` in `/etc/tmpfiles.d/thermorossi-rs485.conf`
keeps 60 days (systemd 252 or later). A Raspberry Pi has no clock of its own: until it has the
time from the network, the first seconds after a power cut carry the time it last saved.

**After a power cut** the panel looks for the module only during the 27 s after it powers on. The
bridge must be answering by then, which a Raspberry Pi booting from the same power cut may not
manage. Until this is measured ([research.md](research.md)), a stove that came back without its
module needs its main switch turned off and on again, once it is cold: Home Assistant's
`panel_link` tells. Once adopted, the bridge can be restarted at any time: the panel keeps polling
([protocol.md](protocol.md#detection)).

## An ESP32

| Part | Notes |
|---|---|
| ESP32 board supported by ESPHome | |
| 3.3 V RS-485 transceiver board | automatic direction control, or a DE/RE pin driven by the ESP32 (a MAX3485 board with automatic direction tried) |
| 5 V switching regulator, from pin 1 | a Traco TSR 1-2450 tried; or a 5 V USB supply |
| RJ45 breakout | |

| ESP32 | Transceiver | Stove |
|---|---|---|
| TX pin | DI (or TXD) | |
| RX pin | RO (or RXD) | |
| a GPIO, only without automatic direction | DE and RE together | |
| 3V3 | VCC | |
| GND | GND | pin 2 |
| | A | pin 5 |
| | B | pin 4 |

| Regulator | ESP32 | Stove |
|---|---|---|
| input | | pin 1 |
| ground | GND | |
| 5 V output | 5V | |

The pins and the firmware: [esphome.md](esphome.md).

- **TXD and RXD are named either way**: some boards name them from the ESP32's side, others from
  their own, where TXD carries what the board hears. An ESP32 that hears nothing at all, not even
  `bytes heard made no frame`, has the two wires crossed: swap them.
- **Powered from pin 1**, the ESP32 starts with the panel and shares the bus's ground. Pin 1 held
  7.97 V with an ESP32-C6 and its transceiver running from it, the panel's display steady. The
  panel adopted it at 2 of 3 power-ons ([research.md](research.md)).
- **Never pin 1 and USB together**: the USB's 5 V would feed the regulator's output.
- On a separate USB supply, the ESP32 dropped a few bytes at every cycle; powered from pin 1, none.

### Try it on the bench first

A computer with a USB adapter can play the stove's panel: wire its A, B and GND to the ESP32's
transceiver, and nothing else, then

```sh
thermorossi-rs485 simulate --port /dev/ttyUSB0 --seconds 120
```

The simulated panel adopts the module, writes its state into it, obeys on and off and takes the
levels, the schedule and its switch the module gives: from Home Assistant meanwhile, turn the
switch on, change the levels and a day, then turn it off. It ends
with what it saw:

```text
module adopted; commands obeyed: on, off; power level 3, fan level 2; schedule on: Mon 06:30-09:00
```

There is no board on the bench: `phase` and the other board values stay unknown.

**Never on a stove**: the simulator would be a second master on the panel's bus. It listens for a
second first and gives up if anything talks.
