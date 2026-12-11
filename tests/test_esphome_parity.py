"""The ESPHome component's C++ core decodes the fixtures as the Python does: the same state after
every frame, and once the link has dropped."""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fakes import FIXTURES, fixture

from thermorossi_rs485.capture import replay
from thermorossi_rs485.stove import LINK_TIMEOUT, Stove

ESPHOME = Path(__file__).parent.parent / "esphome"
COMPONENT = ESPHOME / "components" / "thermorossi_rs485"
SOURCES = [ESPHOME / "tests" / "replay.cpp", COMPONENT / "modbus.cpp", COMPONENT / "stove.cpp"]
# The flags of `make cpp-test`.
FLAGS = ["-std=c++17", "-Wall", "-Wextra", "-Wpedantic", "-Werror"]
# A Monday, 30 s into the minute, 3 min behind the fixtures' stove clock (Monday 12:00): the
# offset is compared too, with its sign.
LOCAL_TIME = datetime(2026, 12, 14, 11, 57, 30, tzinfo=UTC)
LOCAL_WEEK_MINUTE = LOCAL_TIME.weekday() * 1440 + LOCAL_TIME.hour * 60 + LOCAL_TIME.minute


@pytest.fixture(scope="module")
def replay_program(tmp_path_factory: pytest.TempPathFactory) -> Path:
    compiler = shutil.which("g++")
    if compiler is None:
        pytest.skip("g++ is missing")
    program = tmp_path_factory.mktemp("esphome") / "replay"
    subprocess.run(  # noqa: S603 — our own sources, built by the g++ of the PATH
        [compiler, *FLAGS, f"-I{COMPONENT}", *map(str, SOURCES), "-o", str(program)], check=True
    )
    return program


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
