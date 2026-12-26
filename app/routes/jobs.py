"""HTTP endpoints for jobs."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from app.config import Settings
from app.jobs import JobQueue, JobStore
from app.models import (
    ChannelProfilesResponse,
    ClipMetadataRequest,
    ClipMetadataResponse,
    JobCreateResponse,
    JobRequest,
    JobResponse,
    LibraryJob,
)
from app.services.library import list_library_jobs, resolve_clip
from app.services.metadata import (
    MetadataError,
    generate_clip_metadata,
    load_channel_profiles,
)
from app.utils.groq_client import DailyLimitError, GroqAPIError, GroqClient


def router(settings: Settings, store: JobStore, job_queue: JobQueue, groq: GroqClient) -> APIRouter:
    routes = APIRouter()

    @routes.post("/jobs", response_model=JobCreateResponse)
    def create_job(req: JobRequest) -> JobCreateResponse:
        if not req.url.startswith(("https://", "http://")):
            raise HTTPException(400, "Enter a full http(s) URL")
        job_id = store.create()
        job_queue.submit(
            job_id, req.url, req.captions, req.prompt_names, req.caption_corrections, req.framing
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
