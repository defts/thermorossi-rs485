"""The MQTT side: the stove's state out, Home Assistant's commands in.

Topics and payloads are in docs/home-assistant.md#mqtt-bridge.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from datetime import datetime
from typing import Any, Protocol

from .discovery import PREFIX, discovery, discovery_topic
from .module import Command, Module, Setting, refusal, setting_refusal
from .stove import Stove

log = logging.getLogger(__name__)

# Changes to these are published at once; the rest at most every SLOW seconds.
URGENT = (
    "stove",
    "status",
    "phase",
    "power_level",
    "fan_level",
    "alarm",
    "alarms",
    "pellets_low",
    "panel_link",
    "schedule",
)
SLOW = 10.0
HA_STATUS = f"{PREFIX}/status"


class Publisher(Protocol):
    """What the bridge needs of an MQTT client."""

    def publish(self, topic: str, payload: str, *, retain: bool) -> None: ...

    def subscribe(self, topic: str) -> None: ...


class Bridge:
    def __init__(
        self,
        mqtt: Publisher,
        stove: Stove,
        module: Module,
        *,
        topic: str,
        name: str,
        local_time: Callable[[], datetime],
    ) -> None:
        self._mqtt = mqtt
        self._stove = stove
        self._module = module
        self._topic = topic
        self._name = name
        self._local_time = local_time
        self._object_id = topic.replace("/", "_")
        self._published: dict[str, Any] | None = None
        self._published_at = 0.0
        # Set from the MQTT client's thread, read from the bus's.
        self._online = threading.Event()
        self._republish = threading.Event()

    @property
    def availability_topic(self) -> str:
        return f"{self._topic}/availability"

    @property
    def command_topic(self) -> str:
        return f"{self._topic}/stove/set"

    def setting_topic(self, setting: Setting) -> str:
        return f"{self._topic}/{setting.key}/set"

    def connected(self) -> None:
        """The broker accepted the connection: announce the stove, listen for commands."""
        self._mqtt.subscribe(self.command_topic)
        for setting in Setting:
            self._mqtt.subscribe(self.setting_topic(setting))
        self._mqtt.subscribe(HA_STATUS)
        self._announce()
        self._mqtt.publish(self.availability_topic, "online", retain=True)
        self._republish.set()
        self._online.set()

    def disconnected(self) -> None:
        """The broker is gone: nothing is published until it is back, rather than queued."""
        self._online.clear()

    def _announce(self) -> None:
        payload = discovery(self._topic, self._object_id, self._name)
        self._mqtt.publish(discovery_topic(self._object_id), json.dumps(payload), retain=True)

    def message(self, topic: str, payload: bytes, *, retained: bool, now: float) -> None:
        """A message on a topic the bridge listens to."""
        text = payload.decode(errors="replace").strip()
        if topic == HA_STATUS:
            if text == "online":
                self._announce()
                self._republish.set()
            return
        setting = next((s for s in Setting if topic == self.setting_topic(s)), None)
        if topic != self.command_topic and setting is None:
            return
        if retained:
            log.warning("retained command %r on %s ignored: clear it from the broker", text, topic)
            return
        if setting is not None:
            self._change(setting, text, now)
            return
        try:
            command = Command[text.upper()]
        except KeyError:
            log.warning("unknown command %r on %s", text, topic)
            return
        reason = refusal(command, self._stove.state(now))
        if reason is not None:
            log.warning("%s refused: %s", command.name.lower(), reason)
            return
        self._module.send(command)

    def _change(self, setting: Setting, text: str, now: float) -> None:
        try:
            value = float(text)
        except ValueError:
            log.warning("%s: %r is not a number", setting.label, text)
            return
        if not value.is_integer():
            log.warning("%s: %r is not a whole number", setting.label, text)
            return
        reason = setting_refusal(setting, int(value), self._stove.state(now))
        if reason is None:
            reason = self._module.change(setting, int(value))
        if reason is not None:
            log.warning("%s %s refused: %s", setting.label, text, reason)

    def tick(self, now: float) -> None:
        """Publish the state if it changed: at once for what matters, slowly for the rest."""
        state = self._stove.state(now, self._local_time()).as_dict()
        if not self._online.is_set():
            return
        previous = self._published
        if self._republish.is_set():  # cleared before publishing: a new request is kept
            self._republish.clear()
            previous = None
        if state == previous:
            return
        urgent = previous is None or any(state[k] != previous[k] for k in URGENT)
        if not urgent and now - self._published_at < SLOW:
            return
        self._mqtt.publish(f"{self._topic}/state", json.dumps(state), retain=True)
        self._published = state
        self._published_at = now
