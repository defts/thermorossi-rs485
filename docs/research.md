# What is left to find, and how

The open questions of [protocol.md](protocol.md#open-questions), with the trials that should answer
them, safest first.

## Rules

- **Listen before sending.** A capture runs through every trial
  (`thermorossi-rs485 capture`, the bridge's recording, or the module's own log);
  `thermorossi-rs485 changes` lists what each register did during it.
- **Only the module's registers change.** Nothing is ever sent to the power board (slave 55): the
  panel drives the combustion through it. A trial changes what the module answers, and the panel
  decides.
- **One change at a time**, with someone at the stove who watches the panel's display and can turn
  the stove off there. Undo it before the next one.
- **The stove off and cold** for every trial that does not need it burning.
- **A sweep answers the panel's own values.** When a code may make the panel read the module, the
  module answers only registers the panel wrote, with what it wrote: a read changes nothing, and
  shows which code reads what.

## Trials

### 1. Long silences (no stove action)

Stop the module for 1 min, then 5, then 30. Does the panel keep polling, and take the module back
at once? This tells whether the bridge can be restarted or updated at any time. Done for 1 and
5 minutes, the stove off (below); left: 30 minutes, and a few minutes while burning.

### 2. Back after a power cut (no stove action)

Time how long the computer takes, from power-on, to answer the panel: from its boot log and the
bridge's first answer. Over 27 s, the bridge misses the panel after a power cut.

An ESP32 powered from pin 1 starts with the panel. It was adopted at 2 of 3 power-ons. Left: more
power-ons, with the ESP32's reset reason, to tell how often it misses and why.

A Raspberry Pi 4 on Raspberry Pi OS Lite reaches its basic services 9 s after its kernel starts
(`systemd-analyze`), plus a few seconds of firmware before: the bridge, which does not wait for
the network, should answer within 15 to 20 s. To confirm with a real power cut, stove cold.

### 3. How much current pin 1 gives (stove off)

The voltage of pin 1 against pin 2, first unloaded, then with a 100 Ω resistor (80 mA, 1 W
resistor) for a few seconds, watching the panel's display. If it holds above 7.5 V and the panel
does not flicker, an ESP32 can run from it through a small switching regulator: with its Wi-Fi
on, an ESP32 draws around 100 mA at 3.3 V, about 50 mA from 8 V, and three times that in peaks.

An ESP32-C6 and its transceiver run from it through a TSR 1-2450: pin 1 held 7.97 V, the display
steady. Left: the current itself, and the margin left for a Zigbee module or anything else.

### 4. The clock (stove off, someone at the panel)

No code of the sweeps made the panel read register 22 or change its clock, and the official
module's page has no clock either: perhaps nothing sets it. Blind sweeps are over: `0x8601`
changed settings, and a code that moved the clock could only be undone at the panel. Left, with
someone at the panel to set it back: `0x8701` to `0xFF01` and `0xnn02`, register 2 at a clock a
few minutes ahead; or listen to an official iControl module.

## Done

- The panel takes on and off from register 1 (`0x5A00`, `0xA500`).
- An off sent to a stove already off stays in register 1: the module clears it itself.
- The panel keeps polling a silent module, the stove off: a second or two, one minute, five
  minutes, every 0.8 s throughout; it takes the module back at its first answer.
- `0x0001` in register 1 makes the panel read registers 7-15 and take the power level, the fan
  level and the setpoint in them: each changed while burning, then all three back.
- `0x0002` makes the panel read registers 24-65 and take the schedule: one slot moved by a minute,
  then back.
- Register 7 through `0x0001`, the stove off: the schedule turned off, then on again.
- Room control (register 7, bit 6) set by the module, the stove off: cleared by the panel, and
  register 16 never read. Register 3 says this stove has no room control.
- Settings the stove off: a 0 in register 12 is ignored (it started at its own power 2 after);
  power 3 and fan 2 are taken for the next start (it started at 3 and 2).
- Bit 15 of register 0 cleared makes the panel write all its registers again.
- Register 3 is the panel's, and register 2 the module's: no value in either changed anything.
- Codes `0xnn03` and `0xnn00` in register 1 (`nn` from `0x00` to `0xFF`, `0xA5` skipped), the
  stove burning: besides on, only `0x86nn` and `0x87nn`. `0x0003` to `0x00FF` and `0x0101` to
  `0x8501`, the stove off: nothing for the clock; `0x8601` turned the schedule off and the setpoint
  to 0 (both set back).
