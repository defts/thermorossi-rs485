# Contributing

How the project is worked on, by its maintainer, by contributors and by coding agents
([AGENTS.md](AGENTS.md) points here).

## Before you start

- A fix: open a pull request. Anything larger: open an issue first.
- Another stove model: an issue with an anonymised capture is the most useful thing
  ([hardware.md](docs/hardware.md#check-before-anything-else)).

## Set up

Needs [uv](https://docs.astral.sh/uv/), GNU Make and a C++17 compiler.

```sh
uv sync
make              # lint, types, Python tests, C++ tests of the ESPHome core
make esphome      # compiles the ESPHome example (downloads its toolchain the first time)
```

## How the code is written

- **Two implementations, one behaviour.** The Python package (`src/`) and the ESPHome component
  (`esphome/`) follow [protocol.md](docs/protocol.md) and
  [home-assistant.md](docs/home-assistant.md). A change of behaviour goes in both, and in the docs.
  `tests/test_esphome_parity.py` decodes every capture with both and compares.
- **Pure first.** Frames (`modbus`), the stove's state (`stove`) and the module (`module`) know
  nothing of ports, threads or MQTT; `link`, `bridge` and `cli` wire them. The C++ core, the same
  three in `esphome/components/thermorossi_rs485/` (`modbus.*`, `stove.*`, `module.*`), includes
  nothing from ESPHome; `thermorossi_rs485.*` wires it.
- **Nothing to the power board.** The module only answers; no code sends to slave 55.
- **Typed**, mypy in strict mode, and ruff for the rest.
- **Small modules with one job.** No dead code, no option nobody asked for.
- **English** in code, comments, docs and commits.

## Tests

- No test needs a stove: recorded captures (`tests/fixtures/`, anonymised) and a simulated panel
  stand in for it.
- A test's name says what it shows: `test_a_command_the_panel_ignores_is_cleared`.
- Coverage stays above 90 %.

## What a change brings along

| Change | Also |
|---|---|
| An entity | `discovery.py`, `StoveState`, the ESPHome platforms and example, [home-assistant.md](docs/home-assistant.md). |
| Something learnt about the bus | [protocol.md](docs/protocol.md), saying what was seen; an anonymised fixture when it comes from a capture. |
| A command | Both implementations, [home-assistant.md](docs/home-assistant.md#commands), and a trial in [research.md](docs/research.md) that showed it. |
| Anything a user sees | The docs, which say how things are now, briefly: history stays in git. |

## Personal data

None, anywhere: not in fixtures, tests, docs, commits or issues. A capture holds the stove's clock
and its schedule: anonymise it before sharing.

## Commits and pull requests

- [Conventional commits](https://www.conventionalcommits.org): `feat:`, `fix:`, `docs:`, `test:`,
  `chore:`.
- One change per pull request, `make` passing.
- No attribution lines for tools (`Co-authored-by`, "Generated with"). Whatever helped write it,
  you answer for the change: you ran it, and you understand it.
