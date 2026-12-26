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
    JobCreateResponse,
    JobRequest,
    JobResponse,
    LibraryJob,
    YouTubeConnectRequest,
    YouTubeConnectResponse,
    YouTubeStatusResponse,
    YouTubeUploadRequest,
    YouTubeUploadResponse,
)
from app.pipeline import run_pipeline
from app.services.library import list_library_jobs
from app.services.youtube import YouTubeError, YouTubeService
from app.utils.cache import CacheStore
from app.utils.groq_client import GroqClient

settings = Settings.from_env()
store = JobStore()
cache = CacheStore(settings)
groq = GroqClient(settings)
youtube = YouTubeService(settings)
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
