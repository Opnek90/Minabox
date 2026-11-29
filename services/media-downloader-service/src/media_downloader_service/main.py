"""FastAPI application entry point for the Media Downloader Service."""

import asyncio
import logging
import os
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import structlog
import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse

from media_downloader_service.config import load_config
from media_downloader_service.downloader import (
    DownloadError,
    MediaDownloader,
    ProgressUpdate,
    normalize_audio_file,
)
from media_downloader_service.models import (
    DownloadRequest,
    DownloadResponse,
    NormalizeRequest,
    ProgressResponse,
    VideoInfoResponse,
)

config = load_config()

def setup_structlog() -> None:
    """Logging einrichten - bewusst als Funktion, nicht beim Import.

    DEBUG -> lesbare Konsolenausgabe; INFO und hoeher -> strukturiertes JSON,
    das Format, das die Log-Auswertung der uebrigen Dienste erwartet. Spiegelt
    shared_lib.logging.setup_structlog(); hier ausgeschrieben statt importiert,
    damit dieser Dienst ohne shared-lib auskommt (siehe README.md).

    Warum keine Modulebene: structlog.configure() wirkt global auf den ganzen
    Prozess. Als Import-Nebenwirkung setzte es im gemeinsamen pytest-Lauf einen
    make_filtering_bound_logger(INFO) fuer alle Dienste - und
    structlog.testing.capture_logs() sieht damit keine debug-Ereignisse mehr.
    Der Test test_a_disabled_led_never_claims_its_pin im led-service fiel
    dadurch nur im Gesamtlauf, allein aber nie.
    """
    log_level = getattr(logging, config.log_level.upper(), logging.INFO)
    renderer = (
        structlog.dev.ConsoleRenderer()
        if config.log_level.upper() == "DEBUG"
        else structlog.processors.JSONRenderer()
    )
    structlog.configure(
        processors=[
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.stdlib.add_log_level,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(log_level),
    )


logger = structlog.get_logger("media_downloader_service")

_start_time = time.monotonic()

# Only one conversion at a time: ffmpeg is CPU-heavy and this runs on a
# Raspberry Pi. Without this, moving the blocking yt-dlp/ffmpeg call off the
# event loop (below) would let concurrent /download requests fight each
# other for the same cores instead of the previous, accidental
# serialization.
_download_semaphore = asyncio.Semaphore(1)

# In-memory progress for a download in flight, keyed by the caller's job_id
# (the backend uses str(track_id)). Only one download runs at a time (see the
# semaphore above), so this never holds more than one entry; it is removed as
# soon as that download finishes, successfully or not.
_progress: dict[str, ProgressUpdate] = {}


def _resolve_output_dir(output_dir: str | None) -> Path:
    """Resolve the caller-supplied output_dir, or the configured default.

    Raises DownloadError if the path would land outside the shared audio
    volume - the API has no authentication, so nothing else stops a caller
    from pointing a download anywhere the container user can write to.
    """
    path = Path(output_dir) if output_dir else config.audio_tracks_dir
    base = config.audio_base_dir.resolve()
    resolved = path.resolve()
    try:
        resolved.relative_to(base)
    except ValueError as exc:
        raise DownloadError(f"output_dir must be inside {base}") from exc
    return resolved


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    setup_structlog()
    logger.info(
        "service_startup",
        audio_tracks_dir=str(config.audio_tracks_dir),
        audio_quality=config.audio_quality,
    )
    config.audio_tracks_dir.mkdir(parents=True, exist_ok=True)
    yield
    logger.info("service_shutdown")


app = FastAPI(
    title="Media Downloader Service",
    description=(
        "Minabox microservice for local media import. Reads a media URL supplied by "
        "the backend and stores its audio track in the local library as MP3. It "
        "offers no options for credentials, cookies, sessions or decryption keys and "
        "is not intended to access restricted content – see README.md."
    ),
    version=os.environ.get("APP_VERSION", "0.0.0-dev"),
    lifespan=lifespan,
)


@app.get("/health")
async def health_check() -> JSONResponse:
    return JSONResponse(
        {
            "status": "healthy",
            "service": "media-downloader-service",
            # This service does not depend on shared-lib; the Dockerfile sets
            # this variable from its build arg.
            "version": os.environ.get("APP_VERSION", "0.0.0-dev"),
            "uptime_seconds": round(time.monotonic() - _start_time, 1),
        }
    )


@app.post("/download", response_model=DownloadResponse, status_code=201)
async def download_video(request: DownloadRequest) -> DownloadResponse:
    """Import the audio of a media URL into the local library as MP3.

    If *output_dir* is provided the MP3 is placed there; otherwise the
    service default (AUDIO_TRACKS_DIR) is used.

    The request carries a URL and nothing else – no credentials, cookies or
    keys are accepted, so only sources that are readable without them can be
    imported.
    """
    job_id = request.job_id

    def on_progress(update: ProgressUpdate) -> None:
        # Called from the worker thread running download_video (below), via
        # yt-dlp's own hooks - a plain dict item assignment is safe to make
        # from another thread under the GIL.
        if job_id is not None:
            _progress[job_id] = update

    try:
        output_dir = _resolve_output_dir(request.output_dir)
        downloader = MediaDownloader(
            audio_quality=config.audio_quality, max_filesize_mb=config.max_filesize_mb
        )
        async with _download_semaphore:
            try:
                result = await asyncio.to_thread(
                    downloader.download_video, request.url, output_dir, on_progress
                )
            finally:
                if job_id is not None:
                    _progress.pop(job_id, None)
    except DownloadError as exc:
        logger.warning("download_request_failed", url=request.url, error=str(exc))
        raise HTTPException(
            status_code=422,
            detail={
                "error": {
                    "code": "DOWNLOAD_FAILED",
                    "message": str(exc),
                    "details": {"url": request.url},
                }
            },
        ) from exc

    return DownloadResponse(**result)


@app.get("/download/progress/{job_id}", response_model=ProgressResponse)
async def get_download_progress(job_id: str) -> ProgressResponse:
    """Poll the stage of a download started with a matching job_id.

    Returns "done" for any job_id not currently tracked - either it finished
    already, or a caller never set job_id on the /download request.
    """
    update = _progress.get(job_id, ProgressUpdate(stage="done"))
    return ProgressResponse(
        stage=update.stage,
        percent=update.percent,
        speed_bytes_per_sec=update.speed_bytes_per_sec,
        eta_seconds=update.eta_seconds,
    )


@app.get("/info", response_model=VideoInfoResponse)
async def get_video_info(url: str = Query(..., description="Media URL")) -> VideoInfoResponse:
    """Return the media metadata without importing anything."""
    try:
        downloader = MediaDownloader()
        info = await asyncio.to_thread(downloader.get_video_info, url)
    except DownloadError as exc:
        logger.warning("info_request_failed", url=url, error=str(exc))
        raise HTTPException(
            status_code=422,
            detail={
                "error": {
                    "code": "INFO_FAILED",
                    "message": str(exc),
                    "details": {"url": url},
                }
            },
        ) from exc

    return VideoInfoResponse(
        title=info["title"],
        artist=info["artist"],
        duration_ms=info["duration_ms"],
        thumbnail=info["thumbnail"],
        video_id=info["video_id"],
    )



@app.post("/normalize")
async def normalize_endpoint(request: NormalizeRequest) -> JSONResponse:
    """Normalize an existing audio file inside the shared audio volume."""
    target = Path(request.file_path)
    try:
        parent = _resolve_output_dir(str(target.parent))
    except DownloadError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    resolved_file = parent / target.name
    async with _download_semaphore:
        ok = await asyncio.to_thread(normalize_audio_file, resolved_file)
    return JSONResponse({"normalized": ok, "file_path": str(resolved_file)})


def run() -> None:
    # log_config=None: without it, uvicorn installs its own plain-text
    # formatter for "uvicorn"/"uvicorn.access" and every request (including
    # health checks every 30s) prints a line in a different format from our
    # structlog JSON. With no config, those loggers fall through to the
    # interpreter's default (silent below WARNING, so routine access logs
    # disappear; an actual error still reaches stderr) - the same pattern
    # host-helper-service uses.
    uvicorn.run(app, host="0.0.0.0", port=8007, log_config=None)


if __name__ == "__main__":
    run()
