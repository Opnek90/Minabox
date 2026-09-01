"""The Home Assistant announcement: discovery payload, state and commands.

Three things are worth pinning down here, because each of them is silent when
it breaks:

1. The discovery payload only reaches Home Assistant unchanged. An extra key -
   the timestamp the backend adds to its own dict payloads - makes Home
   Assistant reject the whole device, and nothing in the box notices.
2. Home Assistant's commands are bare text, not JSON. The backend's normal
   dispatch decodes every payload, so a command like ``ON`` would be dropped
   before any handler saw it.
3. Mute is a wanted state on one side and a toggle on the other. Turning it on
   twice must not turn it off.
"""

from __future__ import annotations

import json

import pytest

from backend_service.core import general_settings, homeassistant
from backend_service.core.homeassistant import (
    DEFAULT_DISCOVERY_PREFIX,
    HomeAssistantBridge,
    clamp_discovery_prefix,
    device_display_name,
    sanitize_object_id,
)


class FakeConfig:
    device_id = "testbox"

    def get_mqtt_topic(self, domain: str, action: str) -> str:
        return f"minabox/{self.device_id}/{domain}/{action}"


class FakeMQTTClient:
    """Only the surface the bridge uses: the two publishes and the subscribes."""

    def __init__(self) -> None:
        self.config = FakeConfig()
        self.states: list[tuple[str, object]] = []
        self.commands: list[tuple[str, dict]] = []
        self.subscriptions: list[str] = []
        self.raw_subscriptions: list[str] = []

    async def publish_state(self, topic, payload, qos=1, retain=True):
        self.states.append((topic, payload))
        return True

    async def publish_audio_command(self, action, payload):
        self.commands.append((action, payload))

    async def subscribe(self, topic, handler=None, qos=1):
        self.subscriptions.append(topic)

    async def subscribe_raw(self, topic, handler, qos=1):
        self.raw_subscriptions.append(topic)

    def last_state(self, topic: str):
        for candidate, payload in reversed(self.states):
            if candidate == topic:
                return payload
        return None


class FakeButtonHandler:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def _handle_play_pause(self) -> None:
        self.calls.append("play_pause")

    async def _handle_next(self) -> None:
        self.calls.append("next")

    async def _handle_prev(self) -> None:
        self.calls.append("previous")


class FakeWebSocketManager:
    """Holds the enriched status, the way the real manager does."""

    def __init__(self) -> None:
        self._payload: dict | None = None

    def set_last_audio_status_payload(self, payload: dict) -> None:
        self._payload = payload

    def get_last_audio_status_payload(self) -> dict | None:
        return self._payload


class FakeHandlers:
    def __init__(self, status: dict | None = None) -> None:
        self.last_audio_status = status if status is not None else {}
        self.websocket_manager = FakeWebSocketManager()
        self.button_handler = FakeButtonHandler()
        self.playback_intent_active = False
        self.deliberate_stops = 0

    def mark_deliberate_stop(self) -> None:
        self.deliberate_stops += 1


@pytest.fixture
def settings_file(tmp_path, monkeypatch):
    """Point the settings reader at a throwaway file and start it empty."""
    monkeypatch.setenv("DATA_PATH", str(tmp_path))
    general_settings.invalidate()

    def write(**values):
        path = tmp_path / "general_settings.json"
        path.write_text(json.dumps(values), encoding="utf-8")
        general_settings.invalidate()

    write()
    return write


@pytest.fixture
def bridge(settings_file):
    client = FakeMQTTClient()
    handlers = FakeHandlers()
    return HomeAssistantBridge(client, handlers), client, handlers


# ----------------------------------------------------------------------
# Naming and the prefix
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("homeassistant", "homeassistant"),
        ("  ha/  ", "ha"),
        ("/hass/", "hass"),
        ("", DEFAULT_DISCOVERY_PREFIX),
        ("with space", DEFAULT_DISCOVERY_PREFIX),
        ("wild+card", DEFAULT_DISCOVERY_PREFIX),
        ("hash#", DEFAULT_DISCOVERY_PREFIX),
        (None, DEFAULT_DISCOVERY_PREFIX),
        (42, DEFAULT_DISCOVERY_PREFIX),
    ],
)
def test_prefix_falls_back_instead_of_producing_a_broken_topic(raw, expected):
    assert clamp_discovery_prefix(raw) == expected


def test_object_id_keeps_only_what_home_assistant_allows():
    assert sanitize_object_id("wohnzimmer.box 1") == "wohnzimmer_box_1"
    assert sanitize_object_id("   ") == "minabox"


def test_device_name_does_not_repeat_itself():
    assert device_display_name("minabox") == "Minabox"
    assert device_display_name("kinderzimmer") == "Minabox kinderzimmer"


# ----------------------------------------------------------------------
# The discovery payload
# ----------------------------------------------------------------------


def test_discovery_payload_has_the_three_mandatory_keys(bridge):
    ha, _, _ = bridge
    payload = ha.build_discovery_payload()

    assert set(payload) >= {"dev", "o", "cmps"}
    assert payload["dev"]["ids"] == ["minabox_testbox"]
    assert payload["availability_topic"] == "minabox/testbox/ha/availability"


def test_every_component_names_its_platform_and_a_unique_id(bridge):
    ha, _, _ = bridge
    components = ha.build_discovery_payload()["cmps"]

    assert components, "the device would be empty"
    unique_ids = set()
    for key, component in components.items():
        assert component.get("p"), f"{key} has no platform"
        unique_id = component.get("unique_id")
        assert unique_id, f"{key} has no unique_id"
        assert unique_id not in unique_ids, f"{unique_id} used twice"
        unique_ids.add(unique_id)


def test_enum_sensor_lists_every_state_the_audio_service_can_report(bridge):
    """Home Assistant refuses a value that is not in `options`."""
    from audio_service.infrastructure.audio_backend import PlaybackState

    ha, _, _ = bridge
    options = ha.build_discovery_payload()["cmps"]["state"]["options"]
    assert {state.value for state in PlaybackState} == set(options)


@pytest.mark.asyncio
async def test_discovery_is_published_as_text_so_no_timestamp_is_added(bridge, settings_file):
    """The backend stamps a time into its own dict payloads.

    Home Assistant validates the discovery payload and rejects an unknown root
    key, so the whole device would fail to appear.
    """
    ha, client, _ = bridge
    settings_file(homeassistant_discovery_enabled=True)

    await ha.tick()

    payload = client.last_state("homeassistant/device/minabox_testbox/config")
    assert isinstance(payload, str)
    assert "timestamp" not in json.loads(payload)


@pytest.mark.asyncio
async def test_nothing_is_published_while_the_setting_is_off(bridge):
    ha, client, _ = bridge
    await ha.tick()
    assert client.states == []


@pytest.mark.asyncio
async def test_a_second_tick_does_not_reannounce_an_unchanged_device(
    bridge, settings_file
):
    ha, client, _ = bridge
    settings_file(homeassistant_discovery_enabled=True)

    await ha.tick()
    topic = "homeassistant/device/minabox_testbox/config"
    assert sum(1 for t, _ in client.states if t == topic) == 1

    await ha.tick()
    assert sum(1 for t, _ in client.states if t == topic) == 1


@pytest.mark.asyncio
async def test_switching_the_setting_off_retracts_the_device(bridge, settings_file):
    ha, client, _ = bridge
    settings_file(homeassistant_discovery_enabled=True)
    await ha.tick()

    settings_file(homeassistant_discovery_enabled=False)
    await ha.tick()

    topic = "homeassistant/device/minabox_testbox/config"
    assert client.last_state(topic) == "", "an empty payload is what removes the device"
    assert client.last_state("minabox/testbox/ha/availability") == "offline"


@pytest.mark.asyncio
async def test_a_changed_prefix_clears_the_old_topic(bridge, settings_file):
    """Otherwise Home Assistant keeps a second, stale copy of the same box."""
    ha, client, _ = bridge
    settings_file(homeassistant_discovery_enabled=True)
    await ha.tick()

    settings_file(homeassistant_discovery_enabled=True, homeassistant_discovery_prefix="hass")
    await ha.tick()

    assert client.last_state("homeassistant/device/minabox_testbox/config") == ""
    assert client.last_state("hass/device/minabox_testbox/config") != ""


@pytest.mark.asyncio
async def test_changed_volume_bounds_re_announce_the_slider(bridge, settings_file):
    ha, client, _ = bridge
    settings_file(homeassistant_discovery_enabled=True)
    await ha.tick()

    await ha._on_audio_status(
        "minabox/testbox/audio/status",
        {"state": "playing", "min_volume": 10, "max_volume": 70, "volume_step": 5},
    )
    await ha.tick()

    payload = json.loads(client.last_state("homeassistant/device/minabox_testbox/config"))
    assert payload["cmps"]["volume"]["max"] == 70
    assert payload["cmps"]["volume"]["min"] == 10


# ----------------------------------------------------------------------
# State
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_player_state_uses_empty_strings_rather_than_null(bridge, settings_file):
    """A null renders as the literal "None" in a Home Assistant template."""
    ha, client, handlers = bridge
    settings_file(homeassistant_discovery_enabled=True)
    await ha.tick()

    handlers.last_audio_status.update({"state": "playing", "track_title": None, "volume": 42})
    await ha.publish_player_state()

    state = client.last_state("minabox/testbox/ha/player")
    assert state["title"] == ""
    assert state["artist"] == ""
    assert state["volume"] == 42
    assert state["muted"] == "OFF"


@pytest.mark.asyncio
async def test_title_and_artist_come_from_the_enriched_status(bridge, settings_file):
    """The raw `audio/status` carries a track id, not a title.

    The lookup happens in the backend's own handler on the way to the web
    socket; reading the raw status here left both text sensors empty.
    """
    ha, client, handlers = bridge
    settings_file(homeassistant_discovery_enabled=True)
    await ha.tick()

    handlers.last_audio_status.update({"state": "playing", "track_id": "7"})
    handlers.websocket_manager.set_last_audio_status_payload(
        {
            "state": "playing",
            "track_id": "7",
            "track_title": "Der Grueffelo",
            "track_artist": "Julia Donaldson",
            "volume": 30,
        }
    )
    await ha.publish_player_state()

    state = client.last_state("minabox/testbox/ha/player")
    assert state["title"] == "Der Grueffelo"
    assert state["artist"] == "Julia Donaldson"


@pytest.mark.asyncio
async def test_an_unknown_playback_state_is_reported_as_stopped(bridge, settings_file):
    ha, client, handlers = bridge
    settings_file(homeassistant_discovery_enabled=True)
    await ha.tick()

    handlers.last_audio_status.update({"state": "buffering"})
    await ha.publish_player_state()

    assert client.last_state("minabox/testbox/ha/player")["state"] == "stopped"


@pytest.mark.asyncio
async def test_the_two_switches_follow_the_settings_file(bridge, settings_file):
    ha, client, _ = bridge
    settings_file(
        homeassistant_discovery_enabled=True,
        daily_limit_enabled=True,
        usage_times_enabled=False,
    )
    await ha.tick()

    limits = client.last_state("minabox/testbox/ha/limits")
    assert limits["daily_limit"] == "ON"
    assert limits["usage_times"] == "OFF"


# ----------------------------------------------------------------------
# Commands
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_commands_are_ignored_while_the_setting_is_off(bridge):
    ha, client, handlers = bridge
    await ha._on_command("minabox/testbox/ha/cmd/transport", "next")
    assert handlers.button_handler.calls == []
    assert client.commands == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "expected"),
    [("play_pause", "play_pause"), ("next", "next"), ("previous", "previous")],
)
async def test_transport_reaches_the_same_handler_as_a_physical_button(
    bridge, settings_file, payload, expected
):
    ha, _, handlers = bridge
    settings_file(homeassistant_discovery_enabled=True)
    await ha.tick()

    await ha._on_command("minabox/testbox/ha/cmd/transport", payload)

    assert handlers.button_handler.calls == [expected]
    assert handlers.playback_intent_active is True


@pytest.mark.asyncio
async def test_stop_marks_the_stop_deliberate(bridge, settings_file):
    """Without it the box treats the stop as the end of a track and advances."""
    ha, client, handlers = bridge
    settings_file(homeassistant_discovery_enabled=True)
    await ha.tick()

    await ha._on_command("minabox/testbox/ha/cmd/transport", "stop")

    assert handlers.deliberate_stops == 1
    assert handlers.playback_intent_active is False
    assert ("stop", {}) in client.commands


@pytest.mark.asyncio
async def test_an_unknown_transport_payload_does_nothing(bridge, settings_file):
    ha, client, handlers = bridge
    settings_file(homeassistant_discovery_enabled=True)
    await ha.tick()

    await ha._on_command("minabox/testbox/ha/cmd/transport", "play_playlist_7")

    assert handlers.button_handler.calls == []
    assert client.commands == []


@pytest.mark.asyncio
async def test_volume_is_clamped_to_the_configured_bounds(bridge, settings_file):
    ha, client, _ = bridge
    settings_file(homeassistant_discovery_enabled=True)
    await ha.tick()
    await ha._on_audio_status(
        "minabox/testbox/audio/status",
        {"state": "playing", "min_volume": 10, "max_volume": 70, "volume_step": 5},
    )

    await ha._on_command("minabox/testbox/ha/cmd/volume", "95")

    assert ("set-volume", {"volume": 70}) in client.commands


@pytest.mark.asyncio
async def test_a_volume_that_is_not_a_number_is_dropped(bridge, settings_file):
    ha, client, _ = bridge
    settings_file(homeassistant_discovery_enabled=True)
    await ha.tick()

    await ha._on_command("minabox/testbox/ha/cmd/volume", "loud")

    assert client.commands == []


@pytest.mark.asyncio
async def test_muting_an_already_muted_box_sends_no_toggle(bridge, settings_file):
    """The audio service only offers a toggle, so a redundant ON would unmute."""
    ha, client, handlers = bridge
    settings_file(homeassistant_discovery_enabled=True)
    await ha.tick()
    handlers.websocket_manager.set_last_audio_status_payload(
        {"state": "playing", "muted": True}
    )

    await ha._on_command("minabox/testbox/ha/cmd/mute", "ON")
    assert client.commands == []

    await ha._on_command("minabox/testbox/ha/cmd/mute", "OFF")
    assert ("mute-toggle", {}) in client.commands


@pytest.mark.asyncio
async def test_a_switch_writes_the_setting_and_reports_it_back(bridge, settings_file):
    ha, client, _ = bridge
    settings_file(homeassistant_discovery_enabled=True, daily_limit_minutes=45)
    await ha.tick()

    await ha._on_command("minabox/testbox/ha/cmd/daily-limit", "ON")

    assert general_settings.read_general_settings()["daily_limit_enabled"] is True
    # The other keys in the file belong to other screens and must survive.
    assert general_settings.read_general_settings()["daily_limit_minutes"] == 45
    assert client.last_state("minabox/testbox/ha/limits")["daily_limit"] == "ON"


@pytest.mark.asyncio
async def test_a_failing_command_does_not_take_the_bridge_down(
    bridge, settings_file, monkeypatch
):
    ha, _, _ = bridge
    settings_file(homeassistant_discovery_enabled=True)
    await ha.tick()

    def boom(*_args, **_kwargs):
        raise OSError("read-only file system")

    monkeypatch.setattr(homeassistant, "update_general_settings", boom)

    # Must not raise: the subscription is shared with every other topic.
    await ha._on_command("minabox/testbox/ha/cmd/usage-times", "ON")


@pytest.mark.asyncio
async def test_setup_subscribes_to_status_and_to_the_command_topics(bridge):
    ha, client, _ = bridge
    await ha.setup()

    assert "minabox/testbox/audio/status" in client.subscriptions
    assert "minabox/testbox/ha/cmd/+" in client.raw_subscriptions
