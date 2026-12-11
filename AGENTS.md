# thermorossi-rs485 — notes for agents

Talks to a Thermorossi pellet stove through the RS-485 bus of its RJ45 port, as the Wi-Fi module
would. Read before any change:

1. [CONTRIBUTING.md](CONTRIBUTING.md): how the code is written and tested; its rules are yours.
2. [docs/protocol.md](docs/protocol.md): the bus, the registers, the commands.
3. [docs/home-assistant.md](docs/home-assistant.md): the entities and the command rules, which the
   Python bridge and the ESPHome component both follow.

## For agents

- This repository is public: no personal data, ever (addresses, host names, serial numbers,
  someone's schedule or habits), and no attribution lines in commits or pull requests.
- A real stove is touched only when the person you work for says so. Reading the bus is harmless;
  sending anything is not: one change at a time, and never to the power board (slave 55).
- Captures used as test data are anonymised (`thermorossi-rs485 anonymise`): the times, the clock
  and the schedule are replaced.
- `.scratch/` is ignored by git: spikes and one-off scripts go there.
