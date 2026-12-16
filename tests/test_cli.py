import json
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fakes import FIXTURES, FakePort

from thermorossi_rs485 import cli
from thermorossi_rs485.capture import read_capture, write_capture
from thermorossi_rs485.modbus import read_request, read_response
from thermorossi_rs485.module import Command
from thermorossi_rs485.panel import Panel


def test_decode_tells_the_story_and_the_last_state(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["decode", str(FIXTURES / "adoption.txt")]) == 0
    out = capsys.readouterr().out
    assert "status waiting_for_schedule" in out
    assert "slave  66 write request 128-176" in out
    assert "firmware: Nome Firmware xx 23-09-2020 PWB.v. 2000-00-00" in out
    last = json.loads(out.split("last state:\n", 1)[1])
    assert last["stove_clock"] == "Mon 12:00"


def test_changes_tells_the_phases_and_leaves_the_measurements_out(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["changes", str(FIXTURES / "on-off.txt")]) == 0
    out = capsys.readouterr().out
    assert "orders  35       0 →     12" in out
    assert "board    5" not in out
    assert cli.main(["changes", str(FIXTURES / "on-off.txt"), "--all"]) == 0
    assert "board    5" in capsys.readouterr().out


@pytest.mark.usefixtures("paris")
def test_changes_of_one_register_within_a_window(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    noon = datetime(2026, 1, 5, 12, tzinfo=UTC).timestamp()  # 13:00 in Paris
    recording = tmp_path / "2026-01-05.txt"
    request = read_request(55, 0, 32)
    with recording.open("w") as out:
        write_capture(
            out,
            [
                (noon + t, data)
                for i, t in enumerate([0.0, 60.0, 120.0, 180.0])
                for data in (
                    request,
                    read_response(55, [3, 3, 3, 3 - 2 * (i % 2), 50 + i] + [0] * 27),
                )
            ],
        )
    argv = ["changes", str(recording), "--from", "13:00:30", "--to", "13:02:30"]
    assert cli.main([*argv, "--register", "3", "--register", "4"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "13:01:00.000  board    3       3 →      1  (0x0003 → 0x0001)",
        "13:01:00.000  board    4      50 →     51  (0x0032 → 0x0033)",
        "13:02:00.000  board    3       1 →      3  (0x0001 → 0x0003)",
        "13:02:00.000  board    4      51 →     52  (0x0033 → 0x0034)",
    ]


def test_changes_of_a_capture_within_seconds(capsys: pytest.CaptureFixture[str]) -> None:
    argv = ["changes", str(FIXTURES / "on-off.txt"), "--from", "10", "--to", "20"]
    assert cli.main([*argv, "--register", "35"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "    16.906  orders  35      12 →     13  (0x000c → 0x000d)"
    ]


def test_a_window_the_wrong_way_round_is_refused() -> None:
    argv = ["changes", str(FIXTURES / "on-off.txt"), "--from", "20", "--to", "10"]
    assert cli.main(argv) == 2


def test_a_time_that_is_not_one_is_refused() -> None:
    with pytest.raises(SystemExit):
        cli.main(["changes", str(FIXTURES / "on-off.txt"), "--from", "12:xx"])


def test_an_empty_capture_has_no_changes(tmp_path: Path) -> None:
    empty = tmp_path / "empty.txt"
    empty.write_text("# nothing\n")
    assert cli.main(["changes", str(empty)]) == 0


def test_anonymise_writes_a_capture(tmp_path: Path) -> None:
    out = tmp_path / "anonymous.txt"
    assert cli.main(["anonymise", str(FIXTURES / "on-off.txt"), str(out)]) == 0
    assert len(read_capture(out)) == len(read_capture(FIXTURES / "on-off.txt"))


def test_anonymise_can_write_over_its_capture(tmp_path: Path) -> None:
    capture = tmp_path / "capture.txt"
    capture.write_text((FIXTURES / "adoption.txt").read_text())
    assert cli.main(["anonymise", str(capture), str(capture)]) == 0
    assert len(read_capture(capture)) > 0


def test_a_file_that_is_not_a_capture_is_said_so(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    capture = tmp_path / "capture.txt"
    capture.write_text("not a capture\n")
    assert cli.main(["decode", str(capture)]) == 1
    assert "capture.txt:1: not a capture line" in caplog.text


def test_capture_records_what_it_hears(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    poll = read_request(66, 0, 4)
    port = FakePort([poll])
    monkeypatch.setattr(cli, "open_port", lambda _device: port)
    monkeypatch.setattr(cli, "STATS_EVERY", 0.0)
    out = tmp_path / "capture.txt"
    assert cli.main(["capture", str(out), "--port", "/dev/null", "--seconds", "0.05"]) == 0
    assert [data for _, data in read_capture(out)] == [poll]
    assert port.written == []


def test_a_port_that_does_not_open_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(device: str) -> FakePort:
        raise OSError(f"could not open port {device}")

    monkeypatch.setattr(cli, "open_port", refuse)
    assert cli.main(["capture", "/dev/null", "--port", "/dev/nothing"]) == 1


class FakeClient:
    """paho's client, as far as the bridge command uses it."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.on_connect: Callable[..., None] | None = None
        self.on_message: Callable[..., None] | None = None

    def __getattr__(self, name: str) -> Callable[..., Any]:
        def record(*args: Any, **_kwargs: Any) -> Any:
            self.calls.append((name, args))
            return self

        return record

    def wait_for_publish(self, _timeout: float) -> None:
        self.calls.append(("wait_for_publish", ()))

    def is_connected(self) -> bool:
        return True

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]


class Reason:
    def __init__(self, *, failure: bool) -> None:
        self.is_failure = failure


class Message:
    topic = "thermorossi/stove/stove/set"
    payload = b"ON"
    retain = 0


def test_the_bridge_runs_until_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    client = FakeClient()
    stop = threading.Event()
    stop.set()
    monkeypatch.setattr(cli, "open_port", lambda _device: FakePort())
    monkeypatch.setattr(cli, "_mqtt_client", lambda _topic: client)
    monkeypatch.setattr(cli, "_stop_on_signals", lambda: stop)
    assert cli.main(["bridge", "--mqtt", "mqtt://user:secret@broker:1884"]) == 0
    assert ("username_pw_set", ("user", "secret")) in client.calls
    assert ("connect_async", ("broker", 1884)) in client.calls
    assert client.names()[-3:] == ["wait_for_publish", "disconnect", "loop_stop"]
    assert client.on_connect is not None
    assert client.on_message is not None
    client.on_connect(client, None, None, Reason(failure=True), None)
    assert "subscribe" not in client.names()
    client.on_connect(client, None, None, Reason(failure=False), None)
    assert "subscribe" in client.names()
    client.on_message(client, None, Message())  # refused: no panel; must not raise


class StoppingPort(FakePort):
    """Sets `stop` once it has handed out all it holds."""

    def __init__(self, chunks: list[bytes], stop: threading.Event) -> None:
        super().__init__(chunks)
        self._stop = stop

    def read(self, size: int = 1) -> bytes:
        data = super().read(size)
        if not data:
            self._stop.set()
        return data


def test_the_bridge_records_what_went_over_the_bus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stop = threading.Event()
    poll = read_request(66, 0, 4)
    port = StoppingPort([poll], stop)
    monkeypatch.setattr(cli, "open_port", lambda _device: port)
    monkeypatch.setattr(cli, "_mqtt_client", lambda _topic: FakeClient())
    monkeypatch.setattr(cli, "_stop_on_signals", lambda: stop)
    argv = ["bridge", "--mqtt", "mqtt://broker", "--record", str(tmp_path)]
    assert cli.main(argv) == 0
    (recording,) = tmp_path.glob("*.txt")
    chunks = read_capture(recording)
    assert [data for _, data in chunks] == [poll, *port.written]
    assert abs(chunks[0][0] - time.time()) < 60, "times are the wall clock's"


def test_an_empty_record_variable_records_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("THERMOROSSI_RECORD", "")
    assert cli._parser().parse_args(["bridge"]).record is None
    monkeypatch.setenv("THERMOROSSI_RECORD", "/var/lib/stove")
    assert cli._parser().parse_args(["bridge"]).record == Path("/var/lib/stove")


@pytest.mark.parametrize("broker", [None, "http://broker", "mqtt://"])
def test_the_bridge_needs_a_broker(monkeypatch: pytest.MonkeyPatch, broker: str | None) -> None:
    monkeypatch.delenv("THERMOROSSI_MQTT", raising=False)
    argv = ["bridge"] if broker is None else ["bridge", "--mqtt", broker]
    assert cli.main(argv) == 2


@pytest.mark.parametrize(("adopted", "code"), [(True, 0), (False, 1)])
def test_simulate_says_whether_the_module_was_adopted(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    adopted: bool,
    code: int,
) -> None:
    def run(_port: object, *, seconds: float) -> Panel:
        assert seconds == 60.0
        panel = Panel()
        panel.adopted = adopted
        panel.commands = [Command.ON] if adopted else []
        return panel

    monkeypatch.setattr(cli, "open_port", lambda _device: FakePort())
    monkeypatch.setattr(cli, "run_panel", run)
    assert cli.main(["simulate", "--port", "/dev/null"]) == code
    out = capsys.readouterr().out
    assert ("commands obeyed: on" in out) == adopted
    assert "power level 2, fan level 1; schedule on: no slot" in out


def test_the_module_runs_as_a_program() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "thermorossi_rs485", "--version"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.startswith("thermorossi-rs485 ")
