"""HTTP endpoints for jobs."""

from __future__ import annotations

import os
import tempfile
import uuid
from pathlib import Path
from urllib.parse import unquote

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from app.config import Settings
from app.jobs import JobQueue, JobStore
from app.models import (
    ChannelProfilesResponse,
    ClipMetadataRequest,
    ClipMetadataResponse,
    JobCreateResponse,
    JobOptions,
    JobRequest,
    JobResponse,
    LibraryJob,
)
from app.services.library import list_library_jobs, resolve_clip
from app.services.local_whisper import model_path
from app.services.metadata import (
    MetadataError,
    generate_clip_metadata,
    load_channel_profiles,
)
from app.utils.groq_client import DailyLimitError, GroqAPIError, GroqClient

MAX_UPLOAD_BYTES = 2 * 1024 ** 3


def _require_local(settings: Settings) -> None:
    try:
        model_path(settings.local_whisper_model)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(409, str(exc)) from exc


async def _stage_upload(request: Request, settings: Settings) -> tuple[str, JobOptions]:
    if request.headers.get("content-type") != "application/octet-stream":
        raise HTTPException(415, "Send a video file as application/octet-stream.")
    options = request.headers.get("x-clipforge-options", "{}")
    if len(options) > 8192:
        raise HTTPException(400, "Shorten the caption glossary.")
    try:
        parsed = JobOptions.model_validate_json(unquote(options))
    except ValueError as exc:
        raise HTTPException(400, "Invalid clip options.") from exc
    settings.jobs_dir.mkdir(parents=True, exist_ok=True)
    job = uuid.uuid4().hex[:12]
    with tempfile.TemporaryDirectory(dir=settings.jobs_dir, prefix=".upload-") as tmp:
        path = Path(tmp) / "input.mp4"
        size = 0
        header = b""
        with path.open("xb") as stream:
            async for part in request.stream():
                size += len(part)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "Choose a video smaller than 2 GiB.")
                if len(header) < 12:
                    header += part[:12 - len(header)]
                    if len(header) == 12 and header[4:8] != b"ftyp":
                        raise HTTPException(415, "Choose an MP4 or MOV video.")
                if part:
                    await run_in_threadpool(stream.write, part)
        if size < 12:
            raise HTTPException(400, "Empty or incomplete video.")
        folder = settings.jobs_dir / job
        folder.mkdir(mode=0o700)
        (folder / "source").mkdir()
        os.replace(path, folder / "source/input.mp4")
    return job, parsed


def router(settings: Settings, store: JobStore, job_queue: JobQueue, groq: GroqClient) -> APIRouter:
    routes = APIRouter()

    @routes.get("/processing")
    def processing_modes():
        try:
            model_path(settings.local_whisper_model)
            message = ""
        except (ValueError, RuntimeError) as exc:
            message = str(exc)
        return {"local_ready": not message, "model": settings.local_whisper_model,
                "message": message, "groq_ready": bool(settings.groq_api_key.strip())}

    @routes.post("/jobs/file", response_model=JobCreateResponse)
    async def create_file_job(request: Request):
        await run_in_threadpool(_require_local, settings)
        job_id, req = await _stage_upload(request, settings)
        store.create_with_id(job_id)
        job_queue.submit(job_id, "", req.captions, req.prompt_names, req.caption_corrections, req.framing, "local")
        return JobCreateResponse(job_id=job_id)

    @routes.post("/jobs", response_model=JobCreateResponse)
    def create_job(req: JobRequest) -> JobCreateResponse:
        if not req.url.startswith(("https://", "http://")):
            raise HTTPException(400, "Enter a full http(s) URL")
        if req.processing == "local":
            _require_local(settings)
        job_id = store.create()
        job_queue.submit(
            job_id, req.url, req.captions, req.prompt_names, req.caption_corrections, req.framing, req.processing
        )
        return JobCreateResponse(job_id=job_id)

    @routes.get("/jobs/{job_id}", response_model=JobResponse)
    def get_job(job_id: str) -> dict:
        snapshot = store.get(job_id)
        if snapshot is None:
            raise HTTPException(404, "Unknown job")
        return snapshot

    @routes.get("/files/{job_id}/{name}")
    def get_file(job_id: str, name: str) -> FileResponse:
        try:
            path = resolve_clip(settings, job_id, name).path
        except ValueError as exc:
            raise HTTPException(404, "Not found") from exc
        return FileResponse(path, media_type="video/mp4", filename=name)

    @routes.get("/library/jobs", response_model=list[LibraryJob])
    def get_library_jobs(
        limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)
    ) -> list[LibraryJob]:
        return list_library_jobs(settings, limit, offset)

    @routes.get("/jobs", response_model=dict[str, JobResponse])
    def recent_jobs():
        return store.list_jobs()

    @routes.get("/jobs/defaults/config")
    def job_defaults():
        return {
            "captions": settings.captions_enabled,
            "framing": "smart" if settings.smart_framing else "center",
        }

    @routes.get("/metadata/profiles", response_model=ChannelProfilesResponse)
    def get_metadata_profiles() -> ChannelProfilesResponse:
        has_local, profiles = load_channel_profiles(settings)
        items = [p.to_info() for p in profiles.values()]
        items.sort(key=lambda p: (0 if p.key == "default" else 1, p.label.lower()))
        return ChannelProfilesResponse(
            has_local_file=has_local,
            local_file_path=str(settings.channel_profiles_path),
            profiles=items,
        )

    @routes.post("/clips/metadata", response_model=ClipMetadataResponse)
    def create_clip_metadata(req: ClipMetadataRequest) -> ClipMetadataResponse:
        try:
            return generate_clip_metadata(req, settings, groq)
        except MetadataError as exc:
            raise HTTPException(400, str(exc)) from exc
        except DailyLimitError as exc:
            raise HTTPException(429, str(exc)) from exc
        except GroqAPIError as exc:
            raise HTTPException(502, str(exc)) from exc

    return routes
