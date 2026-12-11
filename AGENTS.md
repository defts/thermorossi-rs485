# thermorossi-rs485 — notes for agents

Talks to a Thermorossi pellet stove through the RS-485 bus of its RJ45 port, as the Wi-Fi module
would. Read [docs/protocol.md](docs/protocol.md) before any change.

- This repository is public: no personal data, ever (addresses, host names, serial numbers,
  someone's schedule or habits), and no attribution lines in commits or pull requests.
- A real stove is touched only when the person you work for says so. Reading the bus is harmless;
  sending anything is not: one frame at a time, in the bus's silences, and never to the power board
  (slave 55).
- English in code, comments, docs and commits (conventional commits).
- Captures used as test data are anonymised: the clock and the schedule are replaced.
- `.scratch/` is ignored by git: spikes and one-off scripts go there.
