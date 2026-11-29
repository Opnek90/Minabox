"""Synthesised ambient soundscapes (white noise, rain, waves, morning birds)
and the intercom chime, plus audio upload normalisation (#7, #17, #18).

All clips are generated deterministically as 16-bit PCM WAV files inside the
shared audio volume (`/mnt/audio/tracks/_ambient`) on first use, so the box
needs neither external MP3 assets nor an internet connection.
"""

from __future__ import annotations

import array
import math
import os
import random
import wave
from pathlib import Path
from typing import Any

import httpx
import structlog

from backend_service.core.general_settings import read_general_settings

logger = structlog.get_logger(__name__)

SAMPLE_RATE = 22050
AMBIENT_SOUNDS: dict[str, dict[str, str]] = {
    "rain": {"id": "rain", "title_de": "Sanfter Regen", "title_en": "Gentle Rain"},
    "waves": {"id": "waves", "title_de": "Meeresrauschen", "title_en": "Ocean Waves"},
    "white_noise": {
        "id": "white_noise",
        "title_de": "Schlummer-Rauschen",
        "title_en": "Slumber Noise",
    },
    "birds": {
        "id": "birds",
        "title_de": "Morgen-Glockenspiel",
        "title_en": "Morning Chimes",
    },
}

MEDIA_DOWNLOADER_URL = os.environ.get(
    "MEDIA_DOWNLOADER_URL", "http://media-downloader:8007"
)


def _ambient_dir() -> Path:
    base = Path(os.environ.get("AUDIO_STORAGE_PATH", "/mnt/audio/tracks"))
    d = base / "_ambient"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _write_wav(path: Path, samples: array.array[int]) -> None:
    tmp = path.with_suffix(".tmp.wav")
    with wave.open(str(tmp), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(samples.tobytes())
    tmp.replace(path)


def _crossfade_loop(raw: list[float], fade_samples: int) -> array.array[int]:
    """Crossfade the tail of *raw* into its head so looping is click-free."""
    n = len(raw) - fade_samples
    out = array.array("h", [0] * n)
    for i in range(n):
        val = raw[i]
        if i < fade_samples:
            alpha = i / fade_samples
            val = raw[i] * alpha + raw[n + i] * (1.0 - alpha)
        clamped = max(-32767, min(32767, int(val)))
        out[i] = clamped
    return out


def ensure_ambient_wav(sound_id: str) -> Path:
    """Return the path to the WAV file for *sound_id*, generating it if missing."""
    if sound_id not in AMBIENT_SOUNDS:
        raise ValueError(f"Unknown ambient sound: {sound_id}")
    path = _ambient_dir() / f"{sound_id}.wav"
    if path.is_file() and path.stat().st_size > 1024:
        return path

    rng = random.Random(42)
    duration_sec = 8.0
    fade_sec = 0.5
    total = int((duration_sec + fade_sec) * SAMPLE_RATE)
    fade_samples = int(fade_sec * SAMPLE_RATE)
    raw = [0.0] * total

    if sound_id == "white_noise":
        # Warm brown/pink-filtered slumber noise
        prev = 0.0
        for i in range(total):
            white = rng.uniform(-1.0, 1.0)
            prev = 0.94 * prev + 0.06 * white
            raw[i] = prev * 14000.0
    elif sound_id == "rain":
        # Gentle rain: pink-filtered noise with tiny soft droplet envelopes
        b0 = b1 = b2 = 0.0
        drop_env = 0.0
        for i in range(total):
            white = rng.uniform(-1.0, 1.0)
            b0 = 0.99 * b0 + white * 0.05
            b1 = 0.95 * b1 + white * 0.12
            b2 = 0.80 * b2 + white * 0.25
            if rng.random() < 0.0025:
                drop_env = 1.0
            drop = math.sin(2.0 * math.pi * 1100.0 * (i / SAMPLE_RATE)) * drop_env * 0.15
            drop_env *= 0.985
            raw[i] = (b0 + b1 + b2 + drop) * 5500.0
    elif sound_id == "waves":
        # Ocean waves: slow 4-second breathing swell over warm filtered surf
        prev = 0.0
        period = 4.0 * SAMPLE_RATE
        for i in range(total):
            white = rng.uniform(-1.0, 1.0)
            prev = 0.90 * prev + 0.10 * white
            swell = 0.25 + 0.75 * (0.5 * (1.0 + math.sin(2.0 * math.pi * i / period)))
            raw[i] = prev * swell * 13000.0
    elif sound_id == "birds":
        # Gentle morning pentatonic harp/chime notes (C5-D5-E5-G5-A5)
        freqs = (523.25, 587.33, 659.25, 783.99, 880.0, 659.25, 783.99, 523.25)
        note_len = SAMPLE_RATE  # 1 note per second
        for i in range(total):
            idx = (i // note_len) % len(freqs)
            pos = i % note_len
            t = pos / SAMPLE_RATE
            env = math.exp(-3.5 * t) * min(1.0, pos / 150.0)
            f = freqs[idx]
            tone = (
                0.7 * math.sin(2.0 * math.pi * f * t)
                + 0.2 * math.sin(2.0 * math.pi * f * 2.0 * t)
                + 0.1 * math.sin(2.0 * math.pi * f * 3.0 * t)
            )
            raw[i] = tone * env * 12000.0

    samples = _crossfade_loop(raw, fade_samples)
    _write_wav(path, samples)
    logger.info("ambient_wav_generated", sound_id=sound_id, path=str(path))
    return path


def ensure_intercom_chime_wav() -> Path:
    """Generate a warm two-tone ding-dong chime (G5 -> E5) for intercom announcements."""
    path = _ambient_dir() / "chime.wav"
    if path.is_file() and path.stat().st_size > 1024:
        return path

    duration_sec = 1.1
    total = int(duration_sec * SAMPLE_RATE)
    out = array.array("h", [0] * total)
    split = int(0.42 * SAMPLE_RATE)
    for i in range(total):
        if i < split:
            t = i / SAMPLE_RATE
            freq = 783.99  # G5
            env = math.exp(-4.5 * t) * min(1.0, i / 120.0)
        else:
            t = (i - split) / SAMPLE_RATE
            freq = 659.25  # E5
            env = math.exp(-3.2 * t) * min(1.0, (i - split) / 120.0)
        val = (
            0.75 * math.sin(2.0 * math.pi * freq * t)
            + 0.20 * math.sin(2.0 * math.pi * freq * 2.0 * t)
            + 0.05 * math.sin(2.0 * math.pi * freq * 3.0 * t)
        )
        out[i] = max(-32767, min(32767, int(val * env * 18000.0)))

    _write_wav(path, out)
    logger.info("intercom_chime_generated", path=str(path))
    return path


def normalize_wav_in_place(file_path: Path, target_rms: float = 5200.0) -> bool:
    """Pure-Python 16-bit PCM WAV normaliser (used when ffmpeg is not local)."""
    try:
        with wave.open(str(file_path), "rb") as wf:
            if wf.getsampwidth() != 2 or wf.getcomptype() != "NONE":
                return False
            nchannels = wf.getnchannels()
            framerate = wf.getframerate()
            frames = wf.readframes(wf.getnframes())
        samples = array.array("h")
        samples.frombytes(frames)
        if not samples:
            return False
        sum_sq = sum(float(s) * float(s) for s in samples)
        rms = math.sqrt(sum_sq / len(samples))
        if rms < 10.0:
            return False
        gain = min(6.0, max(0.25, target_rms / rms))
        if 0.92 <= gain <= 1.08:
            return True
        for i in range(len(samples)):
            samples[i] = max(-32000, min(32000, int(samples[i] * gain)))
        tmp = file_path.with_suffix(".norm.wav")
        with wave.open(str(tmp), "wb") as wf:
            wf.setnchannels(nchannels)
            wf.setsampwidth(2)
            wf.setframerate(framerate)
            wf.writeframes(samples.tobytes())
        tmp.replace(file_path)
        logger.info("wav_normalized_in_place", path=str(file_path), gain=round(gain, 2))
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("wav_normalize_skipped", path=str(file_path), error=str(exc))
        return False


async def normalize_uploaded_audio(file_path: Path) -> bool:
    """Normalize an uploaded track or voice recording (#17).

    Uses pure-Python normalisation for uncompressed WAVs and delegates compressed
    formats (.mp3, .webm, .m4a, .ogg) to media-downloader's ffmpeg EBU R128
    endpoint when available.
    """
    if not bool(read_general_settings().get("normalize_audio_uploads", True)):
        return False
    if not file_path.is_file():
        return False
    if file_path.suffix.lower() == ".wav":
        normalize_wav_in_place(file_path)
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                f"{MEDIA_DOWNLOADER_URL}/normalize",
                json={"file_path": str(file_path)},
            )
            if resp.status_code == 200 and resp.json().get("normalized"):
                return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("remote_normalize_unavailable", path=str(file_path), error=str(exc))
    return False
