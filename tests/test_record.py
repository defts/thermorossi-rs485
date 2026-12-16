import logging
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from thermorossi_rs485.capture import HEADER, read_capture
from thermorossi_rs485.record import Recorder

NOON = datetime(2026, 1, 5, 12, tzinfo=UTC).timestamp()


@pytest.fixture
def paris(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("TZ", "Europe/Paris")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.usefixtures("paris")
def test_a_recording_reads_back_as_a_capture(tmp_path: Path) -> None:
    recorder = Recorder(tmp_path / "bus", now=NOON)
    recorder.write(NOON, b"\x42\x03")
    recorder.write(NOON + 0.012, b"\x00\x00")
    recorder.close()
    assert read_capture(tmp_path / "bus" / "2026-01-05.txt") == [
        (NOON, b"\x42\x03"),
        (NOON + 0.012, b"\x00\x00"),
    ]


@pytest.mark.usefixtures("paris")
def test_each_local_day_has_its_file(tmp_path: Path) -> None:
    late = datetime(2026, 1, 5, 23, 30, tzinfo=UTC).timestamp()  # 00:30 the next day in Paris
    recorder = Recorder(tmp_path, now=NOON)
    recorder.write(NOON, b"\x01")
    recorder.write(late, b"\x02")
    recorder.close()
    assert read_capture(tmp_path / "2026-01-05.txt") == [(NOON, b"\x01")]
    assert read_capture(tmp_path / "2026-01-06.txt") == [(late, b"\x02")]


@pytest.mark.usefixtures("paris")
def test_a_restart_appends_to_the_days_file(tmp_path: Path) -> None:
    for at, data in [(NOON, b"\x01"), (NOON + 60, b"\x02")]:
        recorder = Recorder(tmp_path, now=at)
        recorder.write(at, data)
        recorder.close()
    path = tmp_path / "2026-01-05.txt"
    assert path.read_text().count(HEADER) == 1
    assert [data for _, data in read_capture(path)] == [b"\x01", b"\x02"]


@pytest.mark.usefixtures("paris")
def test_a_line_cut_short_stays_apart_from_the_next(tmp_path: Path) -> None:
    path = tmp_path / "2026-01-05.txt"
    path.write_text(HEADER + f"{NOON:.3f} 4203\n{NOON + 1:.3f} 42")
    recorder = Recorder(tmp_path, now=NOON + 2)
    recorder.write(NOON + 2, b"\x01")
    recorder.close()
    assert path.read_text().endswith(f"{NOON + 1:.3f} 42\n{NOON + 2:.3f} 01\n")


def test_a_folder_it_cannot_write_to_fails_at_once(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("")
    with pytest.raises(OSError):  # noqa: PT011 — which one depends on the system
        Recorder(tmp_path / "file")


class FullDisk:
    def __init__(self) -> None:
        self.closed = False

    def write(self, _text: str) -> int:
        raise OSError(28, "No space left on device")

    def close(self) -> None:
        self.closed = True
        raise OSError(28, "No space left on device")


def test_a_failing_write_is_logged_once_and_the_bus_goes_on(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    recorder = Recorder(tmp_path)
    good = recorder._file
    full = FullDisk()
    recorder._file = full  # type: ignore[assignment]
    now = time.time()
    recorder.write(now, b"\x01")
    recorder.write(now, b"\x02")
    assert caplog.text.count("recording stopped") == 1
    recorder._file = good
    recorder.write(now, b"\x03")
    assert "recording again" in caplog.text
    recorder._file = full  # type: ignore[assignment]
    recorder.close()
    assert full.closed
    assert "not closed cleanly" in caplog.text
    assert good is not None
    good.close()
