"""The command line: listen to the bus, read a capture, run the bridge, play the panel."""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import threading
import time
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from types import FrameType
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit

from . import __version__
from .capture import anonymise, capture_line, read_capture, replay, write_capture
from .changes import changes, parse_moment, select, time_at
from .link import Link, open_port
from .modbus import Frame, Kind
from .module import Module
from .panel import run_panel
from .record import Recorder
from .stove import DAY_NAMES, MODULE, Stove, day_text

if TYPE_CHECKING:
    import paho.mqtt.client as mqtt
    from paho.mqtt.properties import Properties
    from paho.mqtt.reasoncodes import ReasonCode

log = logging.getLogger("thermorossi_rs485")

DEFAULT_TOPIC = "thermorossi/stove"
DEFAULT_NAME = "Pellet stove"
STATS_EVERY = 5.0
FIRMWARE_REGISTERS = range(128, 177)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    try:
        return int(args.run(args))
    except (OSError, ValueError) as e:  # a port, a file, a capture that is not one
        log.error("%s", e)  # noqa: TRY400 — the message is the whole story
        return 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="thermorossi-rs485",
        description="Talk to a Thermorossi pellet stove through the RS-485 bus of its RJ45 port.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true", help="log every answer")
    commands = parser.add_subparsers(required=True, metavar="command")
    port_help = "serial port of the RS-485 adapter (default: $THERMOROSSI_PORT, or /dev/ttyUSB0)"
    default_port = os.environ.get("THERMOROSSI_PORT", "/dev/ttyUSB0")

    capture = commands.add_parser("capture", help="record the bus, without ever sending")
    capture.add_argument("file", type=Path, help="capture file to write")
    capture.add_argument("--port", default=default_port, help=port_help)
    capture.add_argument("--seconds", type=float, help="stop after this long (default: Ctrl-C)")
    capture.set_defaults(run=_capture)

    decode = commands.add_parser("decode", help="what a capture says")
    decode.add_argument("file", type=Path, help="capture file")
    decode.set_defaults(run=_decode)

    changed = commands.add_parser(
        "changes", help="each register's changes in a capture, to tell what one means"
    )
    changed.add_argument("file", type=Path, help="capture file, or a day of the bridge's recording")
    changed.add_argument(
        "--from",
        dest="start",
        type=_moment,
        help="from this time, HH:MM[:SS] of the recording's day in local time, or seconds",
    )
    changed.add_argument("--to", dest="end", type=_moment, help="until this time, as --from")
    changed.add_argument(
        "--register",
        type=int,
        action="append",
        help="only this register, measurement or not; may be given more than once",
    )
    changed.add_argument(
        "--all", action="store_true", help="the measurements too (fan speed, temperatures…)"
    )
    changed.set_defaults(run=_changes)

    anon = commands.add_parser(
        "anonymise", help="copy a capture with its times, clock and schedule replaced"
    )
    anon.add_argument("file", type=Path, help="capture file")
    anon.add_argument("out", type=Path, help="anonymised capture to write")
    anon.set_defaults(run=_anonymise)

    bridge = commands.add_parser("bridge", help="answer as the Wi-Fi module and bridge to MQTT")
    bridge.add_argument("--port", default=default_port, help=port_help)
    bridge.add_argument(
        "--mqtt",
        default=os.environ.get("THERMOROSSI_MQTT"),
        help="broker, mqtt://user:password@host:1883 (default: $THERMOROSSI_MQTT)",
    )
    bridge.add_argument("--topic", default=DEFAULT_TOPIC, help=f"default: {DEFAULT_TOPIC}")
    bridge.add_argument(
        "--name", default=DEFAULT_NAME, help=f"device name, default: {DEFAULT_NAME}"
    )
    bridge.add_argument(
        "--record",
        type=Path,
        default=os.environ.get("THERMOROSSI_RECORD") or None,
        help="keep everything that goes over the bus in this folder, a capture a day "
        "(default: $THERMOROSSI_RECORD, or no recording)",
    )
    bridge.set_defaults(run=_bridge)

    simulate = commands.add_parser(
        "simulate", help="play the stove's panel, to try a module on the bench, never on a stove"
    )
    simulate.add_argument("--port", required=True, help="serial port of the bench's adapter")
    simulate.add_argument("--seconds", type=float, default=60.0, help="default: 60")
    simulate.set_defaults(run=_simulate)
    return parser


def _stop_on_signals() -> threading.Event:
    stop = threading.Event()

    def handler(_signum: int, _frame: FrameType | None) -> None:
        stop.set()

    signal.signal(signal.SIGINT, handler)
    signal.signal(signal.SIGTERM, handler)
    return stop


def _capture(args: argparse.Namespace) -> int:
    link = Link(open_port(args.port), Stove())
    stop = _stop_on_signals()
    start = time.monotonic()
    end = None if args.seconds is None else start + args.seconds
    shown = start
    total = 0
    with args.file.open("w") as out:
        write_capture(out, [])
        while not stop.is_set() and (end is None or time.monotonic() < end):
            for at, data in link.step():
                out.write(capture_line(at - start, data))
                total += len(data)
            if time.monotonic() - shown >= STATS_EVERY:
                shown = time.monotonic()
                log.info("%d frames, %d bytes, %d dropped", link.frames, total, link.dropped)
    log.info("%d frames, %d bytes, %d dropped: %s", link.frames, total, link.dropped, args.file)
    return 0


def _decode(args: argparse.Namespace) -> int:
    stove = Stove()
    kinds: Counter[str] = Counter()
    firmware: dict[int, int] = {}
    shown = None
    now = 0.0
    for now, frame in replay(read_capture(args.file)):
        kinds[_describe(frame)] += 1
        if frame.address == MODULE and frame.kind is Kind.WRITE_REQUEST:
            firmware.update((r, v) for r, v in frame.registers().items() if r in FIRMWARE_REGISTERS)
        stove.observe(frame, now)
        state = stove.state(now)
        summary = (state.status, state.phase, state.power_level, state.panel_link, state.alarm)
        if summary != shown:
            print(
                f"{now:9.3f}  status {state.status}, phase {state.phase}, "
                f"power {state.power_level}, panel link {state.panel_link}, alarm {state.alarm}"
            )
            shown = summary
    print("\nframes:")
    for kind, count in sorted(kinds.items()):
        print(f"  {count:6}  {kind}")
    if firmware:
        text = "".join(_char(firmware.get(r, 0)) for r in FIRMWARE_REGISTERS)
        print(f"\nfirmware: {' '.join(text.split())}")
    print("\nlast state:")
    print(json.dumps(stove.state(now).as_dict(), indent=2))
    return 0


def _char(value: int) -> str:
    return chr(value) if 32 <= value < 127 else " "


def _describe(frame: Frame) -> str:
    where = "" if frame.start is None else f" {frame.start}-{frame.start + frame.count - 1}"
    return f"slave {frame.address:3} {frame.kind.value}{where}"


def _changes(args: argparse.Namespace) -> int:
    chunks = read_capture(args.file)
    if not chunks:
        return 0
    first = chunks[0][0]
    start = None if args.start is None else time_at(args.start, first)
    end = None if args.end is None else time_at(args.end, first)
    if start is not None and end is not None and end < start:
        log.error("--to comes before --from")
        return 2
    found = changes(replay(chunks))
    for change in select(found, start=start, end=end, registers=args.register, noisy=args.all):
        print(change.line())
    return 0


def _moment(text: str) -> float:
    try:
        return parse_moment(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e


def _anonymise(args: argparse.Namespace) -> int:
    chunks = anonymise(read_capture(args.file))  # read before writing: the two may be one file
    with args.out.open("w") as out:
        write_capture(out, chunks)
    return 0


def _bridge(args: argparse.Namespace) -> int:
    from .bridge import Bridge  # noqa: PLC0415 — paho is only needed here

    if not args.mqtt:
        log.error("no broker: give --mqtt or set THERMOROSSI_MQTT")
        return 2
    url = urlsplit(args.mqtt)
    if url.scheme != "mqtt" or not url.hostname:
        log.error("the broker must be mqtt://[user:password@]host[:port]")
        return 2
    port = open_port(args.port)
    recorder = None if args.record is None else Recorder(args.record)
    stove, module = Stove(), Module()
    client = _mqtt_client(args.topic)
    bridge = Bridge(
        _Paho(client),
        stove,
        module,
        topic=args.topic,
        name=args.name,
        local_time=lambda: datetime.now().astimezone(),
    )
    if url.username:
        client.username_pw_set(unquote(url.username), unquote(url.password or "") or None)
    client.will_set(bridge.availability_topic, "offline", qos=1, retain=True)

    def on_connect(
        _client: mqtt.Client,
        _userdata: object,
        _flags: mqtt.ConnectFlags,
        reason: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        if reason.is_failure:
            log.error("broker refused the connection: %s", reason)
            return
        log.info("connected to the broker")
        bridge.connected()

    def on_message(_client: object, _userdata: object, message: mqtt.MQTTMessage) -> None:
        bridge.message(
            message.topic,
            bytes(message.payload),
            retained=bool(message.retain),
            now=time.monotonic(),
        )

    def on_disconnect(*_args: object) -> None:
        log.warning("disconnected from the broker")
        bridge.disconnected()

    client.on_connect = on_connect
    client.on_message = on_message
    client.on_disconnect = on_disconnect
    client.reconnect_delay_set(1, 60)
    client.connect_async(url.hostname, url.port or 1883)
    client.loop_start()
    stop = _stop_on_signals()
    log.info("answering as the Wi-Fi module on %s", args.port)
    on_bus = None
    if recorder is not None:
        log.info("recording the bus in %s", args.record)
        on_bus = _recording(recorder)
    try:
        Link(port, stove, module).run(stop, bridge.tick, on_bus)
    finally:
        try:
            if client.is_connected():  # otherwise the broker already holds the last will
                client.publish(
                    bridge.availability_topic, "offline", qos=1, retain=True
                ).wait_for_publish(2)
        except (RuntimeError, ValueError) as e:
            log.warning("could not say offline: %s", e)
        client.disconnect()
        client.loop_stop()
        if recorder is not None:
            recorder.close()
    return 0


def _recording(recorder: Recorder) -> Callable[[float, bytes], None]:
    def on_bus(at: float, data: bytes) -> None:
        # The link's times are monotonic; the recording's are the wall clock's, as in Home
        # Assistant's history.
        recorder.write(time.time() - (time.monotonic() - at), data)

    return on_bus


def _mqtt_client(topic: str) -> mqtt.Client:
    import paho.mqtt.client as mqtt  # noqa: PLC0415
    from paho.mqtt.enums import CallbackAPIVersion  # noqa: PLC0415

    client_id = "thermorossi-rs485-" + topic.replace("/", "-")
    return mqtt.Client(CallbackAPIVersion.VERSION2, client_id=client_id)


class _Paho:
    """paho's client, as the bridge sees it."""

    def __init__(self, client: mqtt.Client) -> None:
        self._client = client

    def publish(self, topic: str, payload: str, *, retain: bool) -> None:
        self._client.publish(topic, payload, qos=1, retain=retain)

    def subscribe(self, topic: str) -> None:
        self._client.subscribe(topic, qos=1)


def _simulate(args: argparse.Namespace) -> int:
    panel = run_panel(open_port(args.port), seconds=args.seconds)
    commands = ", ".join(c.name.lower() for c in panel.commands) or "none"
    levels = f"power level {panel.power_level}, fan level {panel.fan_level}"
    days = []
    for d, name in enumerate(DAY_NAMES):
        slots = panel.schedule[6 * d : 6 * d + 6]
        text = day_text(list(zip(slots[::2], slots[1::2], strict=True)))
        if text:
            days.append(f"{name} {text}")
    schedule = f"schedule {'on' if panel.schedule_on else 'off'}: {', '.join(days) or 'no slot'}"
    adopted = "adopted" if panel.adopted else "NOT adopted"
    print(f"module {adopted}; commands obeyed: {commands}; {levels}; {schedule}")
    return 0 if panel.adopted else 1
