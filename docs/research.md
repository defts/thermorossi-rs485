# What is left to find, and how

The open questions of [protocol.md](protocol.md#open-questions), with the trials that should answer
them, safest first.

## Rules

- **Listen before sending.** A capture runs through every trial
  (`thermorossi-rs485 capture`, or the module's own log).
- **Only the module's registers change.** Nothing is ever sent to the power board (slave 55): the
  panel drives the combustion through it. A trial changes what the module answers, and the panel
  decides.
- **One change at a time**, with someone at the stove who watches the panel's display and can turn
  the stove off there. Undo it before the next one.
- **The stove off and cold** for every trial that does not need it burning.

## What is known of the panel's side

It reads registers 0-3 of the module, and nothing else after detection: not when the counter
(register 0) changes, not after a command. So whatever the official module does to pass a power
level, a fan level or a setpoint, it goes through registers 1 to 3, or through what the module
declares at detection.

## Trials

### 1. Long silences (no stove action)

Stop the module for 1 min, then 5, then 30. Does the panel keep polling, and take the module back
at once? This tells whether the bridge can be restarted or updated at any time.

### 2. Back after a power cut (no stove action)

Time how long the computer takes, from power-on, to answer the panel: from its boot log and the
bridge's first answer. Over 27 s, the bridge misses the panel after a power cut. Measure the same
for the ESP32 once built.

A Raspberry Pi 4 on Raspberry Pi OS Lite reaches its basic services 9 s after its kernel starts
(`systemd-analyze`), plus a few seconds of firmware before: the bridge, which does not wait for
the network, should answer within 15 to 20 s. To confirm with a real power cut, stove cold.

### 3. How much current pin 1 gives (stove off)

The voltage of pin 1 against pin 2, first unloaded, then with a 100 Ω resistor (80 mA, 1 W
resistor) for a few seconds, watching the panel's display. If it holds above 7.5 V and the panel
does not flicker, an ESP32 can run from it through a small switching regulator: with its Wi-Fi
on, an ESP32 draws around 100 mA at 3.3 V, about 50 mA from 8 V, and three times that in peaks.

### 4. What the module declares (stove off, then a power cycle)

The fresh module answers register 3 = `0x2006`. The official module's page names bit 6 of this
register *room control*, and register 16 *room temperature*. With bit 6 set (`0x2046`), does the
panel then read more than registers 0-3, register 16 in particular? If it does, the module could
give the stove a room temperature, and the stove regulate on it. Needs the stove's main switch
off and on, cold, for each value tried.

### 5. Register 2 (stove off)

Always 0 so far. Answer 1, then `0x0100`, then `0x8000`, each for a minute: does the panel read
anything new, write anything back, or show anything?

### 6. Other commands in register 1 (stove off, last)

On and off are `0x5A00` and `0xA500`, two bytes that complement each other. Other commands may
follow the same pattern with another high byte, and a value in the low byte. Only if trials 4 and
5 found nothing: try a few such codes, each once, stove off, and stop at the first effect.

If none of this finds the power level: listen to an official iControl module on the bus, with the
computer only listening.

## Done

- The panel takes on and off from register 1 (`0x5A00`, `0xA500`).
- An off sent to a stove already off stays in register 1: the module clears it itself.
- The panel keeps polling a module that restarts within a second or two.
