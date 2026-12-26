"""FastAPI routes only (wires settings, job queue, cache, and shared Groq client)."""
from __future__ import annotations

from contextlib import asynccontextmanager
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse

from app.config import Settings
from app.jobs import JobQueue, JobStore
from app.models import (
    BrandingApplyRequest,
    BrandingJobResponse,
    BrandingLogoUploadRequest,
    BrandingLogoUploadResponse,
    BrandingPreviewRequest,
    BrandingPreviewResponse,
    BrandingProfileEntry,
    BrandingProfileSaveRequest,
    BrandingProfilesResponse,
    ChannelProfilesResponse,
    ClipMetadataRequest,
    ClipMetadataResponse,
    JobCreateResponse,
    JobRequest,
    JobResponse,
    LibraryJob,
    YouTubeChannelScheduleResponse,
    YouTubeConnectRequest,
    YouTubeConnectResponse,
    YouTubeStatusResponse,
    YouTubeUploadPatchRequest,
    YouTubeUploadRequest,
    YouTubeUploadResponse,
    YouTubeUploadRetryRequest,
)
from app.pipeline import run_pipeline
from app.services.branding import BrandingError, BrandingService
from app.services.library import list_library_jobs
from app.services.metadata import MetadataError, generate_clip_metadata, load_channel_profiles
from app.services.youtube import YouTubeError, YouTubeService
from app.utils.cache import CacheStore
from app.utils.groq_client import DailyLimitError, GroqAPIError, GroqClient

settings = Settings.from_env()
store = JobStore()
cache = CacheStore(settings)
groq = GroqClient(settings)
youtube = YouTubeService(settings)
branding = BrandingService(settings)
job_queue = JobQueue(
    lambda job_id, url, captions, prompt_names, caption_corrections: run_pipeline(
        job_id,
        url,
        settings=settings,
        store=store,
        cache=cache,
        groq=groq,
        captions_enabled=captions,
        prompt_names=prompt_names,
        caption_corrections=caption_corrections,
    )
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    job_queue.start()
    try:
        yield
    finally:
        job_queue.stop()
        branding.close()
        youtube.close()
        groq.close()


app = FastAPI(lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.post("/jobs", response_model=JobCreateResponse)
def create_job(req: JobRequest) -> JobCreateResponse:
    if not req.url.startswith(("https://", "http://")):
        raise HTTPException(400, "Enter a full http(s) URL")
    job_id = store.create()
    job_queue.submit(job_id, req.url, req.captions, req.prompt_names, req.caption_corrections)
    return JobCreateResponse(job_id=job_id)


@app.get("/jobs/{job_id}", response_model=JobResponse)
def get_job(job_id: str) -> dict:
    snapshot = store.get(job_id)
    if snapshot is None:
        raise HTTPException(404, "Unknown job")
    return snapshot


@app.get("/files/{job_id}/{name}")
def get_file(job_id: str, name: str) -> FileResponse:
    path = (settings.jobs_dir / job_id / name).resolve()
    if settings.jobs_dir not in path.parents or not path.is_file():
        raise HTTPException(404, "Not found")
    return FileResponse(path, media_type="video/mp4", filename=name)


@app.get("/library/jobs", response_model=list[LibraryJob])
def get_library_jobs() -> list[LibraryJob]:
    return list_library_jobs(settings)


@app.get("/metadata/profiles", response_model=ChannelProfilesResponse)
def get_metadata_profiles() -> ChannelProfilesResponse:
    has_local, profiles = load_channel_profiles(settings)
    items = [p.to_info() for p in profiles.values()]
    items.sort(key=lambda p: (0 if p.key == "default" else 1, p.label.lower()))
    return ChannelProfilesResponse(
        has_local_file=has_local,
        local_file_path=str(settings.channel_profiles_path),
        profiles=items,
    )


@app.post("/clips/metadata", response_model=ClipMetadataResponse)
def create_clip_metadata(req: ClipMetadataRequest) -> ClipMetadataResponse:
    try:
        return generate_clip_metadata(req, settings, groq)
    except MetadataError as exc:
        raise HTTPException(400, str(exc)) from exc
    except DailyLimitError as exc:
        raise HTTPException(429, str(exc)) from exc
    except GroqAPIError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.get("/branding/profiles", response_model=BrandingProfilesResponse)
def get_branding_profiles() -> BrandingProfilesResponse:
    has_local, profiles = branding.list_profiles()
    return BrandingProfilesResponse(has_local_file=has_local, profiles=profiles)


@app.post("/branding/profiles", response_model=BrandingProfileEntry)
def save_branding_profile(req: BrandingProfileSaveRequest) -> BrandingProfileEntry:
    try:
        return branding.save_profile(req.key, req)
    except BrandingError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/branding/logos", response_model=BrandingLogoUploadResponse)
def upload_branding_logo(req: BrandingLogoUploadRequest) -> BrandingLogoUploadResponse:
    try:
        path = branding.save_logo(req.logo_key, req.data_url)
    except BrandingError as exc:
        raise HTTPException(400, str(exc)) from exc
    key = path.stem
    return BrandingLogoUploadResponse(
        logo_key=key,
        logo_url=f"{settings.base_url}/branding/logos/{key}",
    )


@app.get("/branding/logos/{logo_key}")
def get_branding_logo(logo_key: str) -> FileResponse:
    try:
        path = branding.logo_path(logo_key)
    except BrandingError as exc:
        raise HTTPException(400, str(exc)) from exc
    if path is None:
        raise HTTPException(404, "Logo not found")
    return FileResponse(path, media_type="image/png", filename=path.name)


@app.post("/branding/preview", response_model=BrandingPreviewResponse)
def preview_branding(req: BrandingPreviewRequest) -> dict:
    try:
        return branding.render_preview(req.job_id, req.filename, req.config, req.preview_time_s)
    except BrandingError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/branding/apply", response_model=BrandingJobResponse)
def apply_branding(req: BrandingApplyRequest) -> dict:
    try:
        return branding.enqueue_apply(req.job_id, req.filename, req.config)
    except BrandingError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/branding/jobs/{render_id}", response_model=BrandingJobResponse)
def get_branding_job(render_id: str) -> dict:
    rec = branding.get_job(render_id)
    if rec is None:
        raise HTTPException(404, "Unknown render job")
    return rec


@app.get("/youtube/status", response_model=YouTubeStatusResponse)
def get_youtube_status() -> dict:
    return youtube.status()


@app.post("/youtube/connect", response_model=YouTubeConnectResponse)
def connect_youtube(req: YouTubeConnectRequest | None = None) -> YouTubeConnectResponse:
    try:
        auth_url, client_key = youtube.start_auth(req.client_key if req else None)
        return YouTubeConnectResponse(auth_url=auth_url, client_key=client_key)
    except YouTubeError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/youtube/callback")
def youtube_callback(
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
) -> RedirectResponse:
    if error:
        qs = urlencode({"youtube": "error", "message": f"Google sign-in cancelled: {error}"})
        return RedirectResponse(f"{settings.frontend_url}/?{qs}")
    if not code or not state:
        qs = urlencode({"youtube": "error", "message": "Missing OAuth code or state."})
        return RedirectResponse(f"{settings.frontend_url}/?{qs}")
    try:
        channel = youtube.handle_callback(code, state)
    except YouTubeError as exc:
        qs = urlencode({"youtube": "error", "message": str(exc)})
        return RedirectResponse(f"{settings.frontend_url}/?{qs}")
    qs = urlencode({"youtube": "connected", "channel": channel["title"]})
    return RedirectResponse(f"{settings.frontend_url}/?{qs}")


@app.delete("/youtube/channels/{channel_id}")
def disconnect_youtube_channel(channel_id: str) -> dict:
    if not youtube.disconnect(channel_id):
        raise HTTPException(404, "Channel not connected")
    return {"disconnected": channel_id}


@app.post("/youtube/upload", response_model=YouTubeUploadResponse)
def upload_to_youtube(req: YouTubeUploadRequest) -> dict:
    try:
        return youtube.enqueue_upload(req)
    except YouTubeError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/youtube/uploads", response_model=list[YouTubeUploadResponse])
def list_youtube_uploads() -> list[dict]:
    return youtube.list_uploads()


@app.get("/youtube/uploads/{upload_id}", response_model=YouTubeUploadResponse)
def get_youtube_upload(upload_id: str) -> dict:
    record = youtube.get_upload(upload_id)
    if record is None:
        raise HTTPException(404, "Unknown upload")
    return record


@app.post("/youtube/uploads/{upload_id}/retry", response_model=YouTubeUploadResponse)
def retry_youtube_upload(
    upload_id: str,
    req: YouTubeUploadRetryRequest | None = None,
) -> dict:
    try:
        return youtube.retry_upload(upload_id, publish_at=req.publish_at if req else None)
    except YouTubeError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.patch("/youtube/uploads/{upload_id}", response_model=YouTubeUploadResponse)
def patch_youtube_upload(upload_id: str, req: YouTubeUploadPatchRequest) -> dict:
    try:
        return youtube.update_upload_entry(upload_id, req)
    except YouTubeError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/youtube/channels/{channel_id}/scheduled", response_model=YouTubeChannelScheduleResponse)
def get_youtube_channel_schedule(
    channel_id: str,
    tz_offset_minutes: int = Query(default=330, ge=-720, le=840),
    max_per_day: int = Query(default=3, ge=1, le=10),
    min_gap_hours: float = Query(default=3.5, ge=0.5, le=24.0),
    candidate_publish_at: str | None = Query(default=None),
) -> dict:
    try:
        return youtube.get_channel_schedule(
            channel_id,
            tz_offset_minutes=tz_offset_minutes,
            max_per_day=max_per_day,
            min_gap_hours=min_gap_hours,
            candidate_publish_at=candidate_publish_at,
        )
    except YouTubeError as exc:
        raise HTTPException(400, str(exc)) from exc
