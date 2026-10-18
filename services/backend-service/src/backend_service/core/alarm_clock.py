"""Gentle morning music alarm with fade-in and sleep-trainer settings (#6, #7, #13)."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from typing import Any

import structlog

from backend_service.core.ambient_sounds import AMBIENT_SOUNDS, ensure_ambient_wav
from backend_service.core.general_settings import read_general_settings
from backend_service.core.session_manager import SessionTrack, session_manager
from backend_service.models.database import PlaybackEvent, Track

logger = structlog.get_logger(__name__)


def _clamp_hhmm(value: Any, default: str = "07:00") -> str:
    text = str(value or "").strip()
    parts = text.split(":")
    if len(parts) == 2:
        try:
            h, m = int(parts[0]), int(parts[1])
            if 0 <= h <= 23 and 0 <= m <= 59:
                return f"{h:02d}:{m:02d}"
        except ValueError:
            pass
    return default


def read_creative_settings() -> dict[str, Any]:
    """Read alarm, sleep-trainer, ambient post-sleep, birthday and normalization settings."""
    data = read_general_settings()
    sound = str(data.get("alarm_sound") or "birds")
    if sound not in ("birds", "rain", "waves", "white_noise", "track"):
        sound = "birds"
    after_sleep = str(data.get("ambient_after_sleep_sound") or "none")
    if after_sleep not in ("none", "rain", "waves", "white_noise"):
        after_sleep = "none"
    try:
        alarm_track_id = int(data["alarm_track_id"]) if data.get("alarm_track_id") else None
    except (TypeError, ValueError):
        alarm_track_id = None
    try:
        alarm_volume = max(5, min(100, int(data.get("alarm_volume", 30))))
    except (TypeError, ValueError):
        alarm_volume = 30
    try:
        alarm_fade_min = max(1, min(30, int(data.get("alarm_fade_in_minutes", 3))))
    except (TypeError, ValueError):
        alarm_fade_min = 3
    try:
        after_sleep_min = max(5, min(120, int(data.get("ambient_after_sleep_minutes", 15))))
    except (TypeError, ValueError):
        after_sleep_min = 15

    birthday = str(data.get("child_birthday") or "").strip()[:10]

    return {
        "child_birthday": birthday,
        "sleep_trainer_enabled": bool(data.get("sleep_trainer_enabled", False)),
        "sleep_trainer_wake_time": _clamp_hhmm(data.get("sleep_trainer_wake_time"), "07:00"),
        "alarm_enabled": bool(data.get("alarm_enabled", False)),
        "alarm_time": _clamp_hhmm(data.get("alarm_time"), "07:00"),
        "alarm_sound": sound,
        "alarm_track_id": alarm_track_id,
        "alarm_volume": alarm_volume,
        "alarm_fade_in_minutes": alarm_fade_min,
        "ambient_after_sleep_sound": after_sleep,
        "ambient_after_sleep_minutes": after_sleep_min,
        "normalize_audio_uploads": bool(data.get("normalize_audio_uploads", True)),
    }


async def start_ambient_playback(
    mqtt_client: Any,
    mqtt_handlers: Any | None,
    sound_id: str,
    duration_minutes: int | None = None,
) -> dict[str, Any]:
    """Start looping an ambient soundscape, optionally with a sleep timer."""
    wav_path = ensure_ambient_wav(sound_id)
    info = AMBIENT_SOUNDS[sound_id]
    synth_track = SessionTrack(
        id=0,
        title=info["title_de"],
        artist="Minabox Klangteppich",
        album="Einschlafklaenge",
        duration_ms=8000,
        source_type="file",
        source_uri=str(wav_path),
        cover_art_url=None,
    )
    sess = session_manager.create_session(tracks=[synth_track])
    sess.repeat_mode = "all"
    if mqtt_handlers is not None:
        mqtt_handlers.playback_intent_active = True
    await mqtt_client.publish_audio_command(
        "play",
        {
            "track_id": f"ambient-{sound_id}",
            "source_type": "file",
            "source_uri": str(wav_path),
            "start_position_ms": 0,
        },
    )
    if duration_minutes and duration_minutes > 0 and mqtt_handlers is not None:
        await mqtt_handlers.start_sleep_timer(duration_minutes)
    logger.info("ambient_playback_started", sound_id=sound_id, duration_minutes=duration_minutes)
    return {"sound": sound_id, "title": info["title_de"], "duration_minutes": duration_minutes}


async def _fade_in_volume(
    mqtt_client: Any,
    mqtt_handlers: Any,
    start_vol: int,
    target_vol: int,
    fade_minutes: int,
) -> None:
    steps = max(1, min(30, fade_minutes * 4))
    interval_sec = max(2.0, (fade_minutes * 60.0) / steps)
    delta = max(0, target_vol - start_vol)
    for step_idx in range(1, steps + 1):
        await asyncio.sleep(interval_sec)
        if not mqtt_handlers.playback_intent_active:
            return
        cur = round(start_vol + (delta * step_idx / steps))
        await mqtt_client.publish_audio_command("set-volume", {"volume": cur})


async def trigger_morning_alarm(
    db_manager: Any,
    mqtt_client: Any,
    mqtt_handlers: Any,
    cfg: dict[str, Any],
) -> None:
    """Start the gentle morning alarm at 5 % volume and fade up to target."""
    start_vol = min(5, cfg["alarm_volume"])
    await mqtt_client.publish_audio_command("set-volume", {"volume": start_vol})

    played = False
    if cfg["alarm_sound"] == "track" and cfg["alarm_track_id"] and db_manager:
        session = db_manager.get_session()
        try:
            track = session.query(Track).filter(Track.id == cfg["alarm_track_id"]).first()
            if track:
                session_manager.create_session(tracks=[track])
                mqtt_handlers.playback_intent_active = True
                session.add(
                    PlaybackEvent(
                        started_at=datetime.now(UTC),
                        content_type="track",
                        track_id=track.id,
                    )
                )
                session.commit()
                await mqtt_client.publish_audio_command(
                    "play",
                    {
                        "track_id": str(track.id),
                        "source_type": track.source_type,
                        "source_uri": track.source_uri,
                        "start_position_ms": 0,
                    },
                )
                played = True
        finally:
            session.close()

    if not played:
        sound_id = cfg["alarm_sound"] if cfg["alarm_sound"] in AMBIENT_SOUNDS else "birds"
        await start_ambient_playback(mqtt_client, mqtt_handlers, sound_id, duration_minutes=20)

    logger.info(
        "morning_alarm_triggered",
        alarm_time=cfg["alarm_time"],
        target_volume=cfg["alarm_volume"],
        fade_minutes=cfg["alarm_fade_in_minutes"],
    )
    asyncio.create_task(
        _fade_in_volume(
            mqtt_client,
            mqtt_handlers,
            start_vol,
            cfg["alarm_volume"],
            cfg["alarm_fade_in_minutes"],
        )
    )


async def run_alarm_loop(
    db_manager: Any,
    mqtt_client: Any,
    mqtt_handlers: Any,
) -> None:
    """Background loop checking once every 20 seconds whether the morning alarm is due."""
    last_fired_date: date | None = None
    while True:
        try:
            await asyncio.sleep(20)
            cfg = read_creative_settings()
            if not cfg["alarm_enabled"]:
                continue
            now = datetime.now()
            if last_fired_date == now.date():
                continue
            if now.strftime("%H:%M") == cfg["alarm_time"]:
                last_fired_date = now.date()
                await trigger_morning_alarm(db_manager, mqtt_client, mqtt_handlers, cfg)
        except asyncio.CancelledError:
            break
        except Exception as exc:  # noqa: BLE001
            logger.warning("alarm_loop_error", error=str(exc))
