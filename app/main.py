"""FastAPI routes only (wires settings, job queue, cache, and shared Groq client)."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app.config import Settings
from app.jobs import JobQueue, JobStore
from app.models import JobCreateResponse, JobRequest, JobResponse
from app.pipeline import run_pipeline
from app.utils.cache import CacheStore
from app.utils.groq_client import GroqClient

settings = Settings.from_env()
store = JobStore()
cache = CacheStore(settings)
groq = GroqClient(settings)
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
