"""Create an isolated ClipForge application for each configured workspace."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import __version__
from app.config import Settings
from app.jobs import JobQueue, JobStore
from app.pipeline import run_pipeline
from app.routes import branding as branding_routes
from app.routes import jobs as job_routes
from app.routes import studio as studio_routes
from app.routes import youtube as youtube_routes
from app.services.branding import BrandingError, BrandingService
from app.services.youtube import YouTubeError, YouTubeService
from app.utils.cache import CacheStore
from app.utils.groq_client import GroqClient


def create_app(settings: Settings) -> FastAPI:
    store = JobStore(settings.jobs_dir / ".jobs.json")
    cache = CacheStore(settings)
    groq = GroqClient(settings)
    youtube = YouTubeService(settings)
    branding = BrandingService(settings)
    job_queue = JobQueue(
        lambda job_id, url, captions, prompt_names, caption_corrections, framing, processing: run_pipeline(
            job_id,
            url,
            settings=settings,
            store=store,
            cache=cache,
            groq=groq,
            captions_enabled=captions,
            framing=framing,
            processing=processing,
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

    app = FastAPI(title="ClipForge", version=__version__, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_methods=["*"],
        allow_headers=["*"],
    )

    async def invalid_request(_, exc: Exception):
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    app.add_exception_handler(BrandingError, invalid_request)
    app.add_exception_handler(YouTubeError, invalid_request)
    app.include_router(job_routes.router(settings, store, job_queue, groq))
    app.include_router(branding_routes.router(settings, branding))
    app.include_router(studio_routes.router(settings))
    app.include_router(youtube_routes.router(settings, youtube))
    return app
