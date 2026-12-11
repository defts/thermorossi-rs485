# The bus behind the RJ45 port

What travels on the RJ45 port at the back of a Thermorossi pellet stove, and how the Wi-Fi module
talks to the stove. Everything here was measured on one stove, a **7000 TCOM** whose control panel
reports the firmware `Nome Firmware xx 23-09-2020`. Other models may differ: check with a
read-only capture before writing anything.

```mermaid
flowchart LR
  P["Control panel<br>bus master"] -- "each cycle:<br>read 0-31, write 32-95" --> B["Power board<br>slave 55"]
  P -- "after power-on:<br>read 0-3, write its state" --> M["Wi-Fi module<br>slave 66"]
  M -. "commands in<br>its register 1" .-> P
```

- **The panel runs the stove.** It is the only master on the bus. It reads the power board's
  measurements, writes its orders back, and holds the clock and the weekly schedule.
- **The Wi-Fi module is a slave at address 66.** The panel writes its whole state into it and reads
  its first four registers to pick up commands. This project answers at that address.
- **The panel looks for the module only right after power-on**, for about 27 seconds.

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
- The bus is biased (A above B at rest); a USB adapter with its own 470 Ω bias resistors and no
  termination works.
- Pins 3, 6, 7 and 8 read 0 V against both the supply and the ground. A continuity check, stove
  unplugged, would tell whether one of them is wired to anything.

## The panel and the power board

One exchange repeats every **0.45 s** (every 0.8 s once a module is present), between the panel
(master) and the power board (slave **55**, `0x37`):

1. function 3, read holding registers **0-31** (the board's measurements);
2. function 16, write registers **32-95** (the panel's orders).

Timing without a module, from the end of one frame to the next: after the board answers the read,
the bus is silent
for **190 to 420 ms** before the panel writes; after the board acknowledges the write, about **65
ms** before the next read. A third party that wants to talk should do it in the first window.

The board answers function 3 for registers 0 to 127 (64-127 read 0) and **ignores everything else
silently**: no exception for an unknown range, no answer to function 4. Do not write to the board:
the panel rewrites registers 32-95 twice a second, and they drive the combustion.

### Registers read from the board (0-31)

| Reg | Meaning | Seen |
|---|---|---|
| 2 | bit 0 toggles every 3-4 s while running (pellet auger, probably) | 96 / 97 |
| 3 | unknown | 3 at rest, 1 during the start |
| 4 | analog input, noisy | 49-51 |
| 5 | exhaust fan speed, measured (rpm) | follows register 40 within ~6 s |
| 7 | room fan level, echoed × 10 | 170 to 650 |
| 8 | tied to the exhaust fan (drive level?) | 210 to 1000 |
| 10, 13 | an internal temperature (°C); the stove has no room probe | 24 to 31 |
| 12 | flue gas temperature (°C) | 25 cold, ~160 at power 2 |
| 14-17 | analog inputs, signed, constant (unconnected probes?) | about −183, −143, −118, −102 |
| 1, 20 | constants | 8371, 16384 |

### Registers written by the panel (32-95)

| Reg | Meaning | Seen |
|---|---|---|
| 35 | phase; +32 marks a sub-step | 0 off, 12 start, 13 igniter on, 15 flame detected, 14 burning, 4 or 6 shutting down (36, 38 later in the shutdown) |
| 37 | room fan level | 17, 22, 28, 36, 45, 65 for levels 1 to 6; 0 when off |
| 40 | exhaust fan speed setpoint (rpm), ramped | 2600 at start, 1600 during ignition, 1800 to 2050+ burning, 2400 while shutting down |
| 44 | `0x50nn` while burning, 0 when off; low byte = pellet load per power level | 37, 41, 60, 76, 100 for power 1 to 5 |
| 32, 33, 42, 43, 46 | constants (42 holds 55, the board's address) | 26025, 2, 55, 450, 32 |

## The panel and the Wi-Fi module

### Detection

After power-on, the panel sends to address **66** (`0x42`) a read of registers 0-3
(`42 03 00 00 00 04 4a fa`), about every 0.8 s. With no answer for about 27 seconds, it stops and
does not ask again until the next power-on.

Answering with register 0 = `0x8000` and register 3 = `0x2006` (registers 1 and 2 at 0) is enough:
the panel adopts the module at once.

### What the panel writes into the module

Right after detection, function 16:

- registers **128-176**: two ASCII strings, the panel firmware (`Nome Firmware xx 23-09-2020`) and
  the power board version (`PWB.v. 2000-00-00`);
- registers **0-65**: its whole state, including the weekly schedule.

Then, while the module answers:

| What | How often |
|---|---|
| read registers 0-3 | every cycle, about 0.8 s |
| write register 3 = `0x2000` | about every 1.6 s |
| write register 22 (clock) | every minute |
| write registers 1-24 | whenever something changes |

This is the register map the official module serves over HTTP (see
[thermorossi-ha](https://github.com/notarobot63/thermorossi-ha/blob/master/WINET_API.md)):

| Reg | Meaning | Encoding |
|---|---|---|
| 0 | command counter | `0x8000` + n |
| 1 | command mailbox | see below; the panel clears it |
| 3 | model flags | the panel writes `0x2000` (bit 13: Wi-Fi) |
| 6 | status (low byte) | 0 or 1 off, 2 start, 3 work, 4 wait on, 5 temperature reached, 6 no schedule, 7 wait time (off, schedule armed), 8 stop (alarm), 9 sun out |
| 7 | flags | bit 0 schedule enabled, bit 6 room control, bit 7 eco; 129 seen while starting |
| 8, 9 | alarms (bits 0-15, 16-31) | |
| 10 | pellets | 0 OK |
| 12 | power level | 0 off, 1-5 |
| 13 | room fan level | 1-6 |
| 15 | temperature setpoint | °C = value × 0.25 − 18 (160 = 22 °C) |
| 16 | room temperature (room control) | same encoding |
| 17-20 | water probes | 99 on an air stove |
| 21 | flue gas temperature | °C |
| 22 | clock | day × 2048 + hour × 64 + minute, day 0 = Monday |
| 24-65 | weekly schedule | 6 registers a day from Monday: three (on, off) slots, each `hour << 8 \| minute` |

### Commands

The panel reads the module's registers 0-3, runs the command it finds in register 1, then writes
register 1 back to 0.

| Command | Register 1 | Seen |
|---|---|---|
| on | `0x5A00` | status 2 (start) at power 2 within 2 s |
| off | `0xA500` | status 7 (wait time, schedule kept) within 3 s; nothing visible if already off |

Register 0 was incremented with each command (`0x8001`, `0x8002`, …); whether the panel needs it
is not known yet.

## Open questions

- How the module passes a power level, a fan level or a setpoint: the official module accepts them
  (HTTP registers 12, 13, 15), but the panel only reads registers 0-3.
- Whether register 0 must change for a command to be taken.
- What the panel does when the module stops answering.
- After a power cut, whether the module can come up within the 27-second window, or the panel can
  be made to look again without a power cycle.
- The unknown board registers, and the alarms.
