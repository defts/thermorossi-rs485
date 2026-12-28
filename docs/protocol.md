# The bus behind the RJ45 port

What travels on the RJ45 port at the back of a Thermorossi pellet stove, and how the Wi-Fi module
talks to the stove. Everything here was measured on one stove, a **7000 TCOM** whose control panel
reports the firmware `Nome Firmware xx 23-09-2020`. Two captures from a **POPSTAR 10** (panel
`Nome Firmware xx 07-02-2024`, power board `PWB.v. 2016-05-19`), one idle, one from power-on with a
module that only answers, show the same frames; its differences are noted where they fall. Other
models may differ: check with a read-only capture before writing anything.

```mermaid
flowchart LR
  P["Control panel<br>bus master"] -- "each cycle:<br>read 0-31, write 32-95" --> B["Power board<br>slave 55"]
  P -- "read 0-3, write its state" --> M["Wi-Fi module<br>slave 66"]
  M -. "commands in<br>its register 1" .-> P
```

- **The panel runs the stove.** It is the only master on the bus. It reads the power board's
  measurements, writes its orders back, and holds the clock and the weekly schedule.
- **The Wi-Fi module is a slave at address 66.** The panel writes its whole state into it and reads
  its first four registers to pick up commands. This project answers at that address.
- **The panel looks for the module only right after power-on**, for about 27 seconds. Once it has
  adopted a module, it keeps polling it.

## Physical layer

The RJ45 socket carries an RS-485 bus and a supply for the module. **It is not Ethernet**: an
Ethernet port puts a transformer across each pair, and pins 1-2 carry the supply.

| Pin | T568B colour | Role | At rest, stove powered |
|---|---|---|---|
| 1 | white-orange | supply for the module | +8 V |
| 2 | orange | ground | 0 V |
| 4 | blue | RS-485 B (−) | +0.9 V |
| 5 | white-blue | RS-485 A (+) | +3.6 V |
| 3, 6, 7, 8 | | not driven (floating) | |

- **Modbus RTU, 38400 baud, 8 data bits, no parity.** The panel's frames read cleanly as 8N1, and
  frames sent in 8N1 are accepted.
- The bus is biased by the stove (A 2.7 V above B at rest). A USB adapter with its own 470 Ω bias
  resistors and no termination works. A 120 Ω terminator, which many adapters carry, has not been
  tried.
- How much current pin 1 can give is not known: the official module runs from it, and so does an
  ESP32-C6 with its transceiver (7.97 V under that load).
- Pins 3, 6, 7 and 8 read 0 V against both the supply and the ground. A continuity check, stove
  unplugged, would tell whether one of them is wired to anything.

## The panel and the power board

One exchange repeats every **0.45 s** (every 0.8 s once a module is present), between the panel
(master) and the power board (slave **55**, `0x37`):

1. function 3, read holding registers **0-31** (the board's measurements);
2. function 16, write registers **32-95** (the panel's orders).

Timing without a module, from the end of one frame to the next: after the board answers the read,
the bus is silent for **190 to 420 ms** before the panel writes; after the board acknowledges the
write, about **65 ms** before the next read. On the POPSTAR 10, the board answers every other
write only, and the panel waits about 0.64 s after a write left unanswered.

The board answers function 3 for registers 0 to 127 (64-127 read 0) and **ignores everything else
silently**: no exception for an unknown range, no answer to function 4. Do not write to the board:
the panel rewrites registers 32-95 twice a second, and they drive the combustion.

Listening to this exchange costs nothing and gives more than the module receives: the exhaust fan
speed, the phase of the fire, the auger.

### Registers read from the board (0-31)

| Reg | Meaning | Seen |
|---|---|---|
| 2 | bit 0: the pellet auger, on once per cycle while burning, as [register 44](#the-auger) orders | 96 / 97 |
| 3 | unknown | 3 at rest, 1 during the start |
| 4 | analog input, noisy | 49-51 |
| 5 | exhaust fan speed, measured (rpm) | follows register 40 within ~6 s |
| 7 | room fan level, echoed × 10 | 170 to 650 |
| 8 | tied to the exhaust fan (drive level?) | 210 to 1000 |
| 10, 13 | the power board's temperature (°C), confirmed by the POPSTAR 10's owner; neither stove has a room probe | 20 to 31 |
| 12 | flue gas temperature (°C) | 25 cold, ~160 at power 2 |
| 14-17 | analog inputs, signed, constant (unconnected probes?); on the POPSTAR 10, 17 is the pellet hopper's temperature (°C), confirmed by its owner | about −183, −143, −118, −102; 1111, 1111, 1111, 22 to 26 on the POPSTAR 10 |
| 1, 20 | constants | 8371, 16384 |

### Registers written by the panel (32-95)

| Reg | Meaning | Seen |
|---|---|---|
| 35 | phase, + 32 for a sub-step | see below |
| 37 | room fan level | 17, 22, 28, 36, 45, 65 for levels 1 to 6; 0 when off; on the POPSTAR 10, 41 and 48 for levels 3 and 4, 0 in natural convection |
| 40 | exhaust fan speed setpoint (rpm), ramped | 2600 at start, 1600 during ignition, 1800 to 2050+ burning, 2400 while shutting down |
| 44 | [the auger](#the-auger): high byte, its cycle in tenths of a second; low byte, the percentage of it the auger runs | 0 when off; `0x50nn` while burning, `nn` 37, 41, 60, 76, 100 for power 1 to 5; on the POPSTAR 10, `0x28nn`, `nn` 17 during ignition, 20, 32, 45 for power 1 to 3 |
| 32, 33, 43, 46 | constants | 26025, 2, 450, 32 |
| 42 | a constant that differs between models | 55; 10 on the POPSTAR 10 |

Phases of register 35, the sub-step bit (32) removed:

| Phase | Meaning | Seen |
|---|---|---|
| 0 | off | |
| 12 | start | about 10 s |
| 13 | igniter on | 7.5 minutes |
| 15 | flame detected | about 2 minutes; 47 for a few seconds. Started still hot, the panel skips 13 and stays here 9 minutes |
| 14 | burning | 46 for 2 s about every 70 s |
| 6 | shutting down after burning | 38 for about 20 minutes, then 2 (once 36), then 0 |
| 4 | shutting down during the start | a few seconds, then 36 for about 22 minutes, the exhaust fan at 2400 rpm; the panel can start again from 36 |
| 2 | cooling down: the fire out, the exhaust fan stopped, the room fan on | about 8 minutes; the panel can start again from 2 |

The status (module register 6) stays 2, start, until well after the flame: 24 minutes from the
command on a stove started still hot.

### The auger

Register 44 sets it, as the POPSTAR 10's service menu confirms:

- **High byte: the cycle**, in tenths of a second. `0x50`, 8 s; `0x28`, 4 s on the POPSTAR 10.
- **Low byte: the part of the cycle the auger runs**, in percent. On the POPSTAR 10, 17, 20, 32 and
  45 are the 0.7, 0.8, 1.3 and 1.8 s of its service menu.

**Bit 0 of register 2 is on about 87 % of that time**, on both stoves: 32, 36, 53 and 66 % of the
time for 37, 41, 60 and 76 (60 hours of burning), 17.4 and 27.9 % for 20 and 32 on the POPSTAR 10.
Runs of 0.8 s and of 6 s lose the same part, so these are not runs missed between two readings.

## The panel and the Wi-Fi module

### Detection

After power-on, the panel sends to address **66** (`0x42`) a read of registers 0-3
(`42 03 00 00 00 04 4a fa`), about every 0.8 s. With no answer for about 27 seconds, it stops and
does not ask again until the next power-on.

The 7000 TCOM's panel asks for it in its first second. The POPSTAR 10's first tries two other
addresses, once each and with no answer: **33** (`0x21`, read 96-103, write 104-111) then **11**
(`0x0B`, read 112-119, write 120-127); it comes to 66 after about 4 s.

Answering with register 0 = `0x8000` and register 3 = `0x2006` (registers 1 and 2 at 0) is enough:
the panel adopts the module at once. Once adopted, the module is polled for good: with no answer
for five minutes, the stove off, the panel kept polling every 0.8 s and took the module back at
its first answer. Longer silences, and silences while burning, have not been tried.

### Registers 0, 2 and 3

- **Register 0 is a handshake.** The panel writes `0x8000` into it at detection. A module that
  clears bit 15 (`0x0000` and `0x4000` tried) asks for everything again: within a few seconds the
  panel writes registers 128-176 and 0-65 (each twice), register 0 back to `0x8000` with them.
  The other bits change nothing (0 to 14 tried, bit 15 set).
- **Register 2 is the module's.** The panel keeps what it reads there and writes it back with
  registers 1-24. Values 1, `0x0100`, `0x8000` and 3 showed no other effect.
- **Register 3 is the panel's.** It writes `0x2000` (`0x3004` on the POPSTAR 10) into it at
  detection and again whenever it reads anything else. No value the module put there changed what
  the panel does (every bit tried, with register 0 asking for everything or not).

### Timing

The panel waits about 100 ms for an answer. When one is missing, its next read can be of registers
0-1 instead of 0-3. Answers from a USB adapter on a Raspberry Pi, a few milliseconds after the
request, are taken. A module that hears anything after a request answers nothing: the panel has
moved on, and the answer would talk over it.

### What the panel writes into the module

Right after detection, function 16:

- registers **128-176**: two ASCII strings, the panel firmware (`Nome Firmware xx 23-09-2020`) and
  the power board version (`PWB.v. 2000-00-00`);
- registers **0-65**: its whole state, including the weekly schedule.

Then, while the module answers:

| What | How often |
|---|---|
| read registers 0-3 | every cycle, about 0.8 s |
| write register 3 = `0x2000` (`0x3004` on the POPSTAR 10) | about every 1.6 s |
| write register 22 (clock) | every minute |
| write registers 1-24 | whenever one of them changes, flue gas temperature included; on the POPSTAR 10, every 2 to 3 s, changed or not |

Most of the schedule (registers 25-65; 24 also comes with 1-24) and the firmware strings are
written only at detection, or when the module asks for them through register 0.

The register map is the one the official module serves over HTTP (see
[thermorossi-ha](https://github.com/notarobot63/thermorossi-ha/blob/master/WINET_API.md)); the
values in *Seen* were checked on this stove, the others come from there.

| Reg | Meaning | Encoding | Seen |
|---|---|---|---|
| 0 | handshake | bit 15: the module holds the panel's registers ([above](#registers-0-2-and-3)) | `0x8000` |
| 1 | command mailbox | [see below](#commands) | |
| 2 | the module's, kept by the panel | | 0 |
| 3 | model flags | what the stove has, from the panel: bit 13 Wi-Fi, bit 6 room control, bit 2 "Air ARM" (official module's page) | `0x2000`: Wi-Fi only; `0x3004` on the POPSTAR 10: Wi-Fi, "Air ARM", and bit 12, unknown |
| 4, 5 | firmware versions (official module's page) | | 0; 1884 and 1884 after the info command |
| 6 | status (low byte) | 0 or 1 off, 2 start, 3 work, 4 wait on, 5 temperature reached, 6 no schedule, 7 wait time (off, schedule armed), 8 stop (alarm), 9 summer shutdown | 1, 2, 3, 7 |
| 7 | flags | bit 0 schedule enabled, the module can set it; bit 6 room control, refused by a panel without it (register 3); bit 7 set while burning | 1 off, 129 burning, 0 schedule disabled |
| 8, 9 | alarms (bits 0-15, 16-31) | see below | 0, 1, 4 |
| 10 | pellets | 0 OK, else low | 0 |
| 12 | power level | 0 off, 1-5; the module can set it | 0, 2, 3 |
| 13 | room fan level | 1-6; the module can set it | 1, 2 |
| 15 | temperature setpoint | °C = value × 0.25 − 18; the module can set it, this stove's display (no room probe) does not offer it | 156, 160 |
| 16 | room temperature (room control) | same encoding; 0 without a probe | 0; never read by a panel without room control |
| 17-20 | water probes | 99 on an air stove | 99; 99, 26, 1111, 99 on the POPSTAR 10 (18 the hopper's temperature?) |
| 21 | flue gas temperature | °C | 31 to 35 cold |
| 22 | clock | day × 2048 + hour × 64 + minute, day 0 = Monday | checked against the date |
| 23 | unknown | | 0; 44-45 after the info command |
| 24-65 | weekly schedule | 6 registers a day from Monday: three (on, off) slots, each `hour << 8 \| minute`; 0, 0 unused | |

Alarm bits (registers 8 and 9, from the official module's page). Two were seen, both with
register 6 at off (0 or 1), not 8:

- bit 0, the tank empty: the panel did not take an off from the module; switching the stove off
  and on cleared it;
- bit 2, 34 s into a start, the exhaust fan at full speed: the panel showed SMOKE NO OUT and
  stopped the igniter.

| Bit | Alarm | Bit | Alarm |
|---|---|---|---|
| 0 | no pellets | 9 | probe S2 disconnected |
| 1 | ignition failed | 10 | domestic water probe disconnected |
| 2 | flue gas blocked | 11 | STA probe disconnected |
| 3 | maximum temperature | 12 | cleaning motor |
| 4 | flue gas probe disconnected | 13 | ash drawer full |
| 5 | exhaust fan speed sensor | 14 | ash drawer missing |
| 6 | exhaust fan fault | 15 | display timeout |
| 7 | seismic | 16 | STG probe disconnected |
| 8 | probe S1 disconnected | | |

### Commands

The panel reads the module's registers 0-3 and runs the command it finds in register 1.

| Command | Register 1 | Seen |
|---|---|---|
| on | `0x5A00` | status 2 (start) at power 2 within 2 s |
| off | `0xA500` | status 7 (wait time, schedule kept) within 3 s; nothing visible if already off |
| settings | `0x0001` | the panel reads registers 7-15 of the module, sometimes twice, within 0.5 to 7 s (the longest the stove off), and takes the flags (7: the schedule on or off), the power level (12), the fan level (13) and the setpoint (15) in them |
| schedule | `0x0002` | the panel reads registers 24-65 of the module within a second and takes the schedule in them |
| **never send** | `0x86nn`, `0x87nn` | `0x8600` to `0x8803`, the stove burning: the panel wrote registers 4, 5 and 23, and the power board's version in the firmware strings; with registers 1-24, 422 in register 22 until the next minute, and 99 in register 24 until it writes all its registers again. `0x8601`, the stove off: besides, it turned its schedule off and its setpoint to 0, its fan level to 0 then back to 1 |

- **The panel writes registers 1-24 back, register 1 at 0, whenever one of them changes**: after
  a command that changes its state, and as the flue gas temperature moves. A command is thus
  cleared within seconds while the stove burns, whether the panel ran it or not.
- **A command that changes nothing stays in the mailbox** when nothing else changes: after an off
  sent to a stove already off, register 1 kept `0xA500`. The module must clear it itself.
- **Settings and schedule:** the module answers the panel's own values but for the ones that
  change. Power, fan and setpoint were each changed while burning, then all three back in one
  command. The stove off, the schedule was turned off (status 7 to 1) then on again through
  register 7, power 2 given in register 12; one slot of the schedule was moved by a minute, then
  back. A command that turned the schedule back on left the setpoint it carried; the next one
  took it.
- **The stove off, the panel writes power 0 in register 12**, and ignores a 0 handed back: the
  schedule turned off then on with 0 there, the stove then started at power 2, its level. Off, it
  takes a level too, for its next start, without writing it back: power 3 and fan 2 given off, it
  started at 3 and 2.
- Register 0 was incremented with each command (`0x8001`, `0x8002`, …); whether the panel needs it
  is not known.
- An off keeps the schedule armed: the stove starts again at its next slot.
- No other code made the panel read anything, or changed anything seen: `0xnn03` and `0xnn00`
  (`nn` from `0x00` to `0xFF`, `0xA5nn` skipped), register 2 at 3, the stove burning; `0x0003` to
  `0x00FF`, register 2 at 0, then at a clock a few minutes ahead, the stove off; `0x0101` to
  `0x8501`, register 2 at that clock. The clock stayed as it was.
- The official module's page writes power, fan, setpoint, the schedule and turns the schedule on
  and off; it has nothing for the clock.

## Open questions

The method and the next trials: [research.md](research.md).

- How to set the clock, if anything does.
- Whether the panel takes settings while shutting down: one, in phase 36, was not read within 7 s.
- Whether register 0 must change for a command to be taken.
- Whether the panel still polls a module silent for more than five minutes, or silent while the
  stove burns.
- After a power cut, whether the module can come up within the 27-second window, or the panel can
  be made to look again without a power cycle.
- The unknown board registers, and the alarms other than bits 0 and 2.
- Why the auger's bit is on 87 % of the time register 44 orders, and which of the two the auger
  follows.
- On the POPSTAR 10: what addresses 33 and 11 are for, bit 12 of register 3, and whether the
  module's register 18 is the hopper's temperature: both it and the flue gas were at 26.
