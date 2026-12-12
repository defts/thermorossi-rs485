"""The ESPHome component's C++ core does as the Python does: it decodes the fixtures to the same
state after every frame, and once the link has dropped; and its module answers a session of the
panel and of commands with the same bytes and the same refusals."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fakes import FIXTURES, fixture

from thermorossi_rs485.capture import replay
from thermorossi_rs485.modbus import FrameParser, read_request, read_response, write_request
from thermorossi_rs485.module import Command, Module, Setting
from thermorossi_rs485.stove import LINK_TIMEOUT, Stove

ESPHOME = Path(__file__).parent.parent / "esphome"
COMPONENT = ESPHOME / "components" / "thermorossi_rs485"
CORE = [COMPONENT / "modbus.cpp", COMPONENT / "stove.cpp", COMPONENT / "module.cpp"]
# The flags of `make cpp-test`.
FLAGS = ["-std=c++17", "-Wall", "-Wextra", "-Wpedantic", "-Werror"]
# A Monday, 30 s into the minute, 3 min behind the fixtures' stove clock (Monday 12:00): the
# offset is compared too, with its sign.
LOCAL_TIME = datetime(2026, 12, 14, 11, 57, 30, tzinfo=UTC)
LOCAL_WEEK_MINUTE = LOCAL_TIME.weekday() * 1440 + LOCAL_TIME.hour * 60 + LOCAL_TIME.minute


def build(tmp_path_factory: pytest.TempPathFactory, main: str) -> Path:
    """A program of the C++ core and `main`, built by $CXX or the g++ of the PATH."""
    compiler = shutil.which(os.environ.get("CXX", "g++"))
    if compiler is None:
        if os.environ.get("CI"):
            pytest.fail("no C++ compiler: the parity tests cannot be skipped in CI")
        pytest.skip("no C++ compiler")
    program = tmp_path_factory.mktemp("esphome") / Path(main).stem
    sources = [ESPHOME / "tests" / main, *CORE]
    subprocess.run(  # noqa: S603 — our own sources, built by the compiler of the environment
        [compiler, *FLAGS, f"-I{COMPONENT}", *map(str, sources), "-o", str(program)], check=True
    )
    return program


@pytest.fixture(scope="module")
def replay_program(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build(tmp_path_factory, "replay.cpp")


@pytest.fixture(scope="module")
def module_program(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build(tmp_path_factory, "module_replay.cpp")


def component_states(program: Path, name: str) -> list[dict[str, Any]]:
    run = subprocess.run(  # noqa: S603 — the program built above
        [str(program), str(FIXTURES / name), str(LOCAL_WEEK_MINUTE)],
        check=True,
        capture_output=True,
        text=True,
    )
    return [json.loads(line) for line in run.stdout.splitlines()]


def python_states(name: str) -> list[dict[str, Any]]:
    stove = Stove()
    states = []
    last = 0.0
    for time, frame in replay(fixture(name)):
        stove.observe(frame, time)
        states.append(stove.state(time, LOCAL_TIME).as_dict())
        last = time
    states.append(stove.state(last + LINK_TIMEOUT + 1, LOCAL_TIME).as_dict())
    decoded: list[dict[str, Any]] = json.loads(json.dumps(states))
    return decoded


@pytest.mark.parametrize("name", sorted(path.name for path in FIXTURES.glob("*.txt")))
def test_the_component_decodes_a_capture_as_the_python_does(
    replay_program: Path, name: str
) -> None:
    component, python = component_states(replay_program, name), python_states(name)
    assert len(component) == len(python)
    for i, (theirs, ours) in enumerate(zip(component, python, strict=True)):
        assert theirs == ours, f"after frame {i}" if i < len(python) - 1 else "once unlinked"


# A session of the module's life: adopted, asked for its schedule, commanded, read, and the panel
# away and back. Each line as module_replay.cpp reads it.
WEEK = [6 << 8 | 30, 9 << 8, 17 << 8 | 30, 22 << 8, 0, 0] * 7


def _state(status: int, power: int, flags: int = 1) -> list[int]:
    registers = [0] * 24
    registers[3 - 1], registers[6 - 1], registers[7 - 1] = 0x2000, status, flags
    registers[12 - 1], registers[13 - 1], registers[15 - 1] = power, 1, 160
    return registers


def _everything() -> list[int]:
    """Registers 0-65, as the panel writes them all: 0, its state 1-23, the week 24-65."""
    return [0x8000, *_state(7, 0)[:23], *WEEK]


def session() -> list[str]:
    poll = read_request(66, 0, 4).hex()
    lines = [f"0.0 frame {poll}", f"0.2 frame {write_request(66, 1, _state(7, 0)).hex()}"]
    lines += [f"{t}.0 frame {poll}" for t in range(1, 7)]  # no schedule: the module asks
    lines += [
        f"7.0 frame {write_request(66, 0, _everything()).hex()}",
        "7.5 change power_level 3",  # off: for the next start
        "7.6 day 0 0 0 0 0 0 0",  # another command waits: refused
        f"8.0 frame {poll}",
        f"8.5 frame {read_request(66, 7, 9).hex()}",
        f"9.0 frame {write_request(66, 1, _state(7, 0)).hex()}",
        "9.5 schedule off",
        f"10.0 frame {poll}",
        f"10.5 frame {read_request(66, 7, 9).hex()}",
        f"11.0 frame {write_request(66, 1, _state(7, 0, flags=0)).hex()}",
        "11.5 day 2 1792 2304 0 0 0 0",
        "11.6 day 3 0 0 0 0 0 0",
        f"12.0 frame {poll}",
        f"12.5 frame {read_request(66, 24, 42).hex()}",
        f"13.0 frame {write_request(66, 1, _state(7, 0, flags=0)).hex()}",
        "13.5 day 4 0 0 0 0 0 0",  # the week taken is not known yet: refused
        f"14.0 frame {poll}",  # the module asks for it
        f"14.5 frame {write_request(66, 0, _everything()).hex()}",
        "15.0 send on",
        "15.1 change fan_level 2",  # on waits: refused
        f"16.0 frame {poll}",
        f"16.5 frame {write_request(66, 1, _state(2, 2, flags=129)).hex()}",
        f"16.7 frame {read_response(66, [0] * 4).hex()}",  # someone else's answer: ignored
    ]
    lines += [f"{t}.0 frame {poll}" for t in range(17, 34)]
    lines += ["33.5 send off"]
    lines += [f"{t}.0 frame {poll}" for t in range(34, 51)]  # off never taken: cleared
    lines += [f"70.0 frame {poll}", "70.5 change fan_level 3"]  # back after silence: afresh
    return lines


def python_answers(lines: list[str]) -> list[str]:
    module, parser, out = Module(), FrameParser(), []
    for line in lines:
        words = line.split()
        now, what = float(words[0]), words[1]
        if what == "frame":
            for frame in parser.feed(bytes.fromhex(words[2])):
                answer = module.answer(frame, now)
                out.append("-" if answer is None else answer.hex())
            parser.gap()
        elif what == "send":
            module.send(Command.ON if words[2] == "on" else Command.OFF)
            out.append("-")
        elif what == "change":
            out.append(module.change(Setting[words[2].upper()], int(words[3])) or "-")
        elif what == "schedule":
            out.append(module.switch_schedule(on=words[2] == "on") or "-")
        elif what == "day":
            out.append(module.set_day(int(words[2]), [int(w) for w in words[3:9]]) or "-")
    return out


def test_the_component_module_answers_as_the_python_does(
    module_program: Path, tmp_path: Path
) -> None:
    path = tmp_path / "session.txt"
    lines = session()
    path.write_text("\n".join(lines) + "\n")
    run = subprocess.run(  # noqa: S603 — the program built above
        [str(module_program), str(path)], check=True, capture_output=True, text=True
    )
    ours = python_answers(lines)
    assert "-" in ours
    assert any(len(answer) > 1 for answer in ours)
    assert run.stdout.splitlines() == ours
