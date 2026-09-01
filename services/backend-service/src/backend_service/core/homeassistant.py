"""Announce the box to Home Assistant over MQTT discovery.

Home Assistant finds a device by reading one retained message from the
discovery prefix (``homeassistant`` by default). Everything this publisher
needs already travels the internal bus, so there is no new service here: it
subscribes to ``audio/status`` like any other handler, reads the database for
temperature and listening time, and re-publishes both in the shape Home
Assistant expects.

**There is no MQTT media player.** Home Assistant's MQTT integration has no
``media_player`` platform - the supported ones are sensor, number, switch,
button and friends. The box therefore appears as one device with a state, a
title and an artist sensor, a volume number, a mute switch and four transport
buttons, rather than as a single player card. A template media player can be
layered on top of those entities inside Home Assistant; that is a decision for
the user's configuration, not something the box can publish.

Two things are deliberate:

- **Everything is retained.** Home Assistant restarts, and a box that only
  announced itself once would come back as an empty device. The retained
  discovery message and the retained state topics mean a restarted Home
  Assistant is complete again the moment it subscribes.
- **Commands cannot start content.** Volume, mute and the transport buttons
  act on what is already loaded; there is no "play this playlist" command.
  Anything that can reach the broker would otherwise be able to play whatever
  it liked, at any time, past the usage windows the parents set.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import TYPE_CHECKING, Any

import structlog

import backend_service.core.db_manager as _db_module
from backend_service import __version__
from backend_service.core.general_settings import (
    read_general_settings,
    update_general_settings,
)
from backend_service.core.playback_stats import (
    get_live_listened_minutes,
    get_today_listened_minutes,
)
from backend_service.models.database import TemperatureReading

if TYPE_CHECKING:
    from backend_service.core.mqtt_client import MQTTClient
    from backend_service.core.mqtt_handlers import MQTTHandlers

logger = structlog.get_logger(__name__)

DEFAULT_DISCOVERY_PREFIX = "homeassistant"

#: How often the slow half of the state is refreshed. The player state is
#: published the moment ``audio/status`` arrives; temperature, listening time
#: and the two parental switches move slowly enough for a poll, and this is
#: also the tick that notices the setting being switched on or off.
REFRESH_INTERVAL_SECONDS = 30.0

PAYLOAD_AVAILABLE = "online"
PAYLOAD_NOT_AVAILABLE = "offline"
PAYLOAD_ON = "ON"
PAYLOAD_OFF = "OFF"

#: Every state the audio service can report. Home Assistant rejects an `enum`
#: sensor whose value is not in this list, so it has to stay in step with
#: ``PlaybackState`` in the audio service.
PLAYBACK_STATES = ["playing", "paused", "stopped", "error"]

TRANSPORT_ACTIONS = ("play_pause", "stop", "next", "previous")


def read_discovery_settings() -> tuple[bool, str]:
    """Whether the announcement is on, and the discovery prefix to use."""
    data = read_general_settings()
    enabled = bool(data.get("homeassistant_discovery_enabled", False))
    return enabled, clamp_discovery_prefix(data.get("homeassistant_discovery_prefix"))


def clamp_discovery_prefix(raw: Any) -> str:
    """Normalise a user-supplied discovery prefix.

    A prefix goes into a topic, so a leading or trailing slash would produce an
    empty level and a wildcard would make the box publish somewhere it was
    never meant to. Anything unusable falls back to the default rather than
    being rejected: the setting is a text field, and a typo must not leave the
    box publishing to a topic nobody is listening on.
    """
    if not isinstance(raw, str):
        return DEFAULT_DISCOVERY_PREFIX
    value = raw.strip().strip("/")
    if not value or any(ch in value for ch in ("+", "#", " ", "\t")):
        return DEFAULT_DISCOVERY_PREFIX
    return value[:64]


def sanitize_object_id(device_id: str) -> str:
    """Home Assistant allows only alphanumerics, underscore and hyphen here."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "_", device_id.strip())
    return cleaned or "minabox"


def device_display_name(device_id: str) -> str:
    """What the device is called in Home Assistant.

    A household can have two boxes, so the id is part of the name - unless the
    id is the default, where "Minabox minabox" would just look broken.
    """
    label = device_id.strip()
    if not label or label.lower() == "minabox":
        return "Minabox"
    return f"Minabox {label}"


class HomeAssistantBridge:
    """Publishes the discovery message, the state topics and takes commands.

    The bridge owns no connection of its own: it publishes through the
    backend's MQTT client, onto the same broker every service already uses.
    Pointing Home Assistant at that broker (or bridging it) is the user's side
    of the arrangement.
    """

    def __init__(self, mqtt_client: MQTTClient, handlers: MQTTHandlers) -> None:
        self._mqtt = mqtt_client
        self._handlers = handlers
        self._device_id = mqtt_client.config.device_id
        # One name for the device everywhere: the discovery topic, the
        # device identifier and the prefix of every entity id. Namespaced
        # so a box cannot collide with another integration's device.
        self._object_id = f"minabox_{sanitize_object_id(self._device_id)}"

        # What the last tick decided, so a change of the setting is noticed
        # without anyone having to tell the bridge about it.
        self._enabled = False
        self._published_config: str | None = None
        self._published_topic: str | None = None

        # Volume bounds are configurable and travel in every audio status; the
        # discovery message carries them as the slider's range, so a change has
        # to re-announce the device.
        self._volume_bounds = (0, 100, 5)

    # ------------------------------------------------------------------
    # Topics
    # ------------------------------------------------------------------

    @property
    def availability_topic(self) -> str:
        return self._mqtt.config.get_mqtt_topic("ha", "availability")

    @property
    def player_state_topic(self) -> str:
        return self._mqtt.config.get_mqtt_topic("ha", "player")

    @property
    def system_state_topic(self) -> str:
        return self._mqtt.config.get_mqtt_topic("ha", "system")

    @property
    def limits_state_topic(self) -> str:
        return self._mqtt.config.get_mqtt_topic("ha", "limits")

    def command_topic(self, name: str) -> str:
        return self._mqtt.config.get_mqtt_topic("ha", f"cmd/{name}")

    def discovery_topic(self, prefix: str) -> str:
        return f"{prefix}/device/{self._object_id}/config"

    # ------------------------------------------------------------------
    # Wiring
    # ------------------------------------------------------------------

    async def setup(self) -> None:
        """Subscribe to what the bridge needs. Publishing happens in the loop.

        Subscribing regardless of the setting keeps the picture simple: a
        command that arrives while the announcement is off is dropped in the
        handler, and switching the setting on needs no new subscription (which
        the base client would have to replay).
        """
        await self._mqtt.subscribe(
            self._mqtt.config.get_mqtt_topic("audio", "status"),
            self._on_audio_status,
        )
        await self._mqtt.subscribe_raw(
            self.command_topic("+"),
            self._on_command,
        )

    # ------------------------------------------------------------------
    # The discovery message
    # ------------------------------------------------------------------

    def build_discovery_payload(self) -> dict[str, Any]:
        """The one retained message that defines the whole device.

        Device-based discovery: a single config topic carries the device, the
        origin and every entity. Removing the device later is then one empty
        payload instead of one per entity.
        """
        base = self._object_id
        min_volume, max_volume, volume_step = self._volume_bounds
        player = self.player_state_topic
        system = self.system_state_topic
        limits = self.limits_state_topic

        components: dict[str, Any] = {
            "state": {
                "p": "sensor",
                "name": "Playback",
                "unique_id": f"{base}_state",
                "state_topic": player,
                "value_template": "{{ value_json.state }}",
                "device_class": "enum",
                "options": PLAYBACK_STATES,
            },
            "title": {
                "p": "sensor",
                "name": "Title",
                "unique_id": f"{base}_title",
                "state_topic": player,
                "value_template": "{{ value_json.title }}",
                "icon": "mdi:music-note",
            },
            "artist": {
                "p": "sensor",
                "name": "Artist",
                "unique_id": f"{base}_artist",
                "state_topic": player,
                "value_template": "{{ value_json.artist }}",
                "icon": "mdi:account-music",
            },
            "volume": {
                "p": "number",
                "name": "Volume",
                "unique_id": f"{base}_volume",
                "state_topic": player,
                "value_template": "{{ value_json.volume }}",
                "command_topic": self.command_topic("volume"),
                "min": min_volume,
                "max": max_volume,
                "step": volume_step,
                "unit_of_measurement": "%",
                "mode": "slider",
                "icon": "mdi:volume-high",
            },
            "mute": {
                "p": "switch",
                "name": "Mute",
                "unique_id": f"{base}_mute",
                "state_topic": player,
                "value_template": "{{ value_json.muted }}",
                "command_topic": self.command_topic("mute"),
                "payload_on": PAYLOAD_ON,
                "payload_off": PAYLOAD_OFF,
                "state_on": PAYLOAD_ON,
                "state_off": PAYLOAD_OFF,
                "icon": "mdi:volume-off",
            },
            "temperature": {
                "p": "sensor",
                "name": "Temperature",
                "unique_id": f"{base}_temperature",
                "state_topic": system,
                "value_template": "{{ value_json.temperature }}",
                "device_class": "temperature",
                "unit_of_measurement": "°C",
                "state_class": "measurement",
            },
            "listening_today": {
                "p": "sensor",
                "name": "Listening time today",
                "unique_id": f"{base}_listening_today",
                "state_topic": system,
                "value_template": "{{ value_json.listening_minutes_today }}",
                "device_class": "duration",
                "unit_of_measurement": "min",
                "state_class": "measurement",
            },
            "daily_limit": {
                "p": "switch",
                "name": "Daily limit",
                "unique_id": f"{base}_daily_limit",
                "state_topic": limits,
                "value_template": "{{ value_json.daily_limit }}",
                "command_topic": self.command_topic("daily-limit"),
                "payload_on": PAYLOAD_ON,
                "payload_off": PAYLOAD_OFF,
                "state_on": PAYLOAD_ON,
                "state_off": PAYLOAD_OFF,
                "icon": "mdi:timer-lock-outline",
            },
            "usage_times": {
                "p": "switch",
                "name": "Usage windows",
                "unique_id": f"{base}_usage_times",
                "state_topic": limits,
                "value_template": "{{ value_json.usage_times }}",
                "command_topic": self.command_topic("usage-times"),
                "payload_on": PAYLOAD_ON,
                "payload_off": PAYLOAD_OFF,
                "state_on": PAYLOAD_ON,
                "state_off": PAYLOAD_OFF,
                "icon": "mdi:calendar-clock",
            },
        }

        # One command topic for all four, told apart by the payload - the
        # alternative is four topics that always mean the same thing.
        transport_labels = {
            "play_pause": ("Play / pause", "mdi:play-pause"),
            "stop": ("Stop", "mdi:stop"),
            "next": ("Next", "mdi:skip-next"),
            "previous": ("Previous", "mdi:skip-previous"),
        }
        for action in TRANSPORT_ACTIONS:
            label, icon = transport_labels[action]
            components[action] = {
                "p": "button",
                "name": label,
                "unique_id": f"{base}_{action}",
                "command_topic": self.command_topic("transport"),
                "payload_press": action,
                "icon": icon,
            }

        return {
            "dev": {
                "ids": [base],
                "name": device_display_name(self._device_id),
                "mf": "Minabox",
                "mdl": "Minabox",
                "sw": __version__,
            },
            "o": {
                "name": "minabox",
                "sw": __version__,
                "url": "https://github.com/Opnek90/Minabox",
            },
            # Root-level availability applies to every component below.
            "availability_topic": self.availability_topic,
            "payload_available": PAYLOAD_AVAILABLE,
            "payload_not_available": PAYLOAD_NOT_AVAILABLE,
            "cmps": components,
        }

    # ------------------------------------------------------------------
    # Publishing
    # ------------------------------------------------------------------

    async def _publish_discovery(self, prefix: str) -> None:
        """Announce the device, but only when something actually changed.

        The payload is compared as text rather than re-published every tick:
        a retained message that changes twice a minute is a retained message
        Home Assistant re-processes twice a minute.
        """
        topic = self.discovery_topic(prefix)
        payload = json.dumps(self.build_discovery_payload(), ensure_ascii=False)
        if topic == self._published_topic and payload == self._published_config:
            return

        # A prefix change leaves the old topic behind; clear it, or Home
        # Assistant keeps a second, stale copy of the same box.
        if self._published_topic and self._published_topic != topic:
            await self._mqtt.publish_state(self._published_topic, "", retain=True)

        await self._mqtt.publish_state(topic, payload, retain=True)
        self._published_topic = topic
        self._published_config = payload
        logger.info("homeassistant_discovery_published", topic=topic)

    async def _retract_discovery(self) -> None:
        """Remove the device from Home Assistant again.

        An empty retained payload on the config topic is how discovery says
        "this is gone". Without it, switching the setting off would leave a
        device behind that answers nothing.
        """
        if not self._published_topic:
            return
        await self._mqtt.publish_state(self.availability_topic, PAYLOAD_NOT_AVAILABLE, retain=True)
        await self._mqtt.publish_state(self._published_topic, "", retain=True)
        logger.info("homeassistant_discovery_retracted", topic=self._published_topic)
        self._published_topic = None
        self._published_config = None

    def _current_status(self) -> dict[str, Any]:
        """The last audio status, enriched with title and artist where possible.

        The payload on ``audio/status`` carries a track id, not a title - the
        lookup happens in the backend's own handler on the way to the web
        socket. Reading the raw status here would leave both text sensors
        permanently empty.
        """
        websockets = self._handlers.websocket_manager
        if websockets is not None:
            enriched = websockets.get_last_audio_status_payload()
            if enriched:
                return enriched
        return self._handlers.last_audio_status

    def _build_player_state(self) -> dict[str, Any]:
        """The player half of the state, from the last audio status.

        Text fields are empty strings rather than null: an empty string is a
        valid sensor state, whereas a null renders as the literal "None".
        """
        status = self._current_status()
        state = status.get("state")
        if state not in PLAYBACK_STATES:
            state = "stopped"
        volume = status.get("volume")
        return {
            "state": state,
            "title": str(status.get("track_title") or ""),
            "artist": str(status.get("track_artist") or ""),
            "album": str(status.get("track_album") or ""),
            "volume": int(volume) if isinstance(volume, (int, float)) else 0,
            "muted": PAYLOAD_ON if status.get("muted") else PAYLOAD_OFF,
        }

    async def publish_player_state(self) -> None:
        if not self._enabled:
            return
        await self._mqtt.publish_state(
            self.player_state_topic, self._build_player_state(), retain=True
        )

    def _read_system_state(self) -> dict[str, Any]:
        """Temperature and today's listening time, straight from the database.

        Temperature stays ``None`` when there is no reading - the box may run
        without a host-helper key, and a null renders as "None", which Home
        Assistant turns into `unknown` for a numeric sensor. That is the honest
        answer; a zero would look like a reading.
        """
        temperature: float | None = None
        minutes = 0.0
        if _db_module.db_manager:
            session = _db_module.db_manager.get_session()
            try:
                reading = (
                    session.query(TemperatureReading)
                    .order_by(TemperatureReading.recorded_at.desc())
                    .first()
                )
                if reading is not None:
                    temperature = reading.temperature_celsius
                # The open event is added in: the dashboard shows a running
                # total, and a sensor that only moves when a track ends would
                # look stuck for the length of an audiobook.
                minutes = get_today_listened_minutes(session) + get_live_listened_minutes(session)
            except Exception as exc:  # noqa: BLE001 - a state publish must not fail the loop
                logger.warning("homeassistant_system_state_failed", error=str(exc))
            finally:
                session.close()
        return {
            "temperature": temperature,
            "listening_minutes_today": round(minutes, 1),
        }

    def _read_limits_state(self) -> dict[str, str]:
        data = read_general_settings()
        return {
            "daily_limit": PAYLOAD_ON if data.get("daily_limit_enabled") else PAYLOAD_OFF,
            "usage_times": PAYLOAD_ON if data.get("usage_times_enabled") else PAYLOAD_OFF,
        }

    async def publish_limits_state(self) -> None:
        if not self._enabled:
            return
        await self._mqtt.publish_state(
            self.limits_state_topic, self._read_limits_state(), retain=True
        )

    # ------------------------------------------------------------------
    # Incoming
    # ------------------------------------------------------------------

    async def _on_audio_status(self, topic: str, data: dict[str, Any]) -> None:
        """Mirror an audio status into the player state topic.

        Runs alongside the backend's own audio handler on the same topic - the
        handler registry keeps a list per topic for exactly this. It reads
        ``last_audio_status`` rather than the payload it was handed, because
        that one is enriched with the title and artist.
        """
        bounds = (
            int(data.get("min_volume", 0) or 0),
            int(data.get("max_volume", 100) or 100),
            max(1, int(data.get("volume_step", 5) or 5)),
        )
        if bounds != self._volume_bounds:
            self._volume_bounds = bounds
            # The slider range lives in the discovery message; the next tick
            # notices the payload changed and re-announces.
            self._published_config = None
        await self.publish_player_state()

    async def _on_command(self, topic: str, payload: str) -> None:
        """Act on a command from Home Assistant.

        Payloads here are written by Home Assistant, not by Minabox: they are
        bare text (`ON`, `55`, `play_pause`), never JSON.
        """
        if not self._enabled:
            logger.debug("homeassistant_command_ignored_disabled", topic=topic)
            return

        action = topic.rsplit("/", 1)[-1]
        value = payload.strip()
        logger.info("homeassistant_command", action=action, payload=value)

        try:
            if action == "transport":
                await self._handle_transport(value)
            elif action == "volume":
                await self._handle_volume(value)
            elif action == "mute":
                await self._handle_mute(value)
            elif action == "daily-limit":
                await self._set_limit_flag("daily_limit_enabled", value)
            elif action == "usage-times":
                await self._set_limit_flag("usage_times_enabled", value)
            else:
                logger.warning("homeassistant_command_unknown", action=action)
        except Exception as exc:  # noqa: BLE001 - one bad command must not stop the rest
            logger.warning("homeassistant_command_failed", action=action, error=str(exc))

    async def _handle_transport(self, action: str) -> None:
        if action not in TRANSPORT_ACTIONS:
            logger.warning("homeassistant_transport_unknown", action=action)
            return

        buttons = self._handlers.button_handler
        if action == "stop":
            self._handlers.mark_deliberate_stop()
            self._handlers.playback_intent_active = False
            await self._mqtt.publish_audio_command("stop", {})
            return

        # Same order the physical buttons use: the intent is set before the
        # action, because pausing clears it again on its way through.
        self._handlers.playback_intent_active = True
        if action == "play_pause":
            await buttons._handle_play_pause()
        elif action == "next":
            await buttons._handle_next()
        elif action == "previous":
            await buttons._handle_prev()

    async def _handle_volume(self, raw: str) -> None:
        try:
            volume = int(round(float(raw)))
        except (TypeError, ValueError):
            logger.warning("homeassistant_volume_invalid", payload=raw)
            return
        min_volume, max_volume, _ = self._volume_bounds
        volume = max(min_volume, min(max_volume, volume))
        await self._mqtt.publish_audio_command("set-volume", {"volume": volume})

    async def _handle_mute(self, raw: str) -> None:
        """Turn a wanted mute state into the toggle the audio service offers.

        The audio service has ``mute-toggle`` and nothing else, so a switch
        that is already in the wanted position must send nothing at all -
        otherwise Home Assistant turning mute "on" twice would turn it off.
        """
        wanted = raw.upper() == PAYLOAD_ON
        current = bool(self._current_status().get("muted"))
        if wanted == current:
            await self.publish_player_state()
            return
        await self._mqtt.publish_audio_command("mute-toggle", {})

    async def _set_limit_flag(self, key: str, raw: str) -> None:
        update_general_settings({key: raw.upper() == PAYLOAD_ON})
        await self.publish_limits_state()

    # ------------------------------------------------------------------
    # The loop
    # ------------------------------------------------------------------

    async def tick(self) -> None:
        """One pass: pick up the setting, then announce and refresh.

        Reading the setting here rather than being told about it means the
        bridge follows a change in the web UI on its own, and that a box which
        was switched on while the broker was away catches up by itself.
        """
        enabled, prefix = read_discovery_settings()

        if not enabled:
            if self._enabled:
                self._enabled = False
                await self._retract_discovery()
            return

        first_run = not self._enabled
        self._enabled = True

        await self._publish_discovery(prefix)
        await self._mqtt.publish_state(
            self.availability_topic, PAYLOAD_AVAILABLE, retain=True
        )
        if first_run:
            await self.publish_player_state()
        await self._mqtt.publish_state(
            self.system_state_topic, self._read_system_state(), retain=True
        )
        await self.publish_limits_state()

    async def run(self) -> None:
        """Refresh forever. Never raises - a failed tick is skipped."""
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("homeassistant_tick_failed", error=str(exc))
            await asyncio.sleep(REFRESH_INTERVAL_SECONDS)


__all__ = [
    "DEFAULT_DISCOVERY_PREFIX",
    "HomeAssistantBridge",
    "clamp_discovery_prefix",
    "device_display_name",
    "read_discovery_settings",
    "sanitize_object_id",
]
