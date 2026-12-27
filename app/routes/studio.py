"""Serve only completed clip selections and their private clean previews."""

import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from app.config import Settings
from app.models import StudioEdit
from app.services import studio, tracks
from app.utils.ffmpeg import CommandError


@contextmanager
def studio_errors():
    try:
        yield
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except (OSError, RuntimeError, CommandError, subprocess.SubprocessError) as exc:
        raise HTTPException(500, "Could not process video. Check Node, FFmpeg and disk space.") from exc


def router(settings: Settings) -> APIRouter:
    routes = APIRouter(prefix="/studio")

    @routes.post("/media/{kind}")
    async def import_media(kind: Literal["music", "video"], request: Request):
        if request.headers.get("content-type") != "application/octet-stream":
            raise HTTPException(415, "Send raw media bytes.")
        with studio_errors(), tempfile.TemporaryDirectory(dir=tracks.media_dir(settings)) as temp:
            source = Path(temp) / "input"
            size = 0
            with source.open("xb") as out:
                async for part in request.stream():
                    size += len(part)
                    if size > tracks.MAX_ASSET_BYTES:
                        raise HTTPException(413, "Choose a file up to 256 MiB.")
                    if part:
                        await run_in_threadpool(out.write, part)
            if not size:
                raise ValueError("The selected file is empty.")
            return await run_in_threadpool(tracks.prepare_media, settings, source, kind)

    @routes.get("/media/{kind}/{key}")
    def media(kind: Literal["music", "video"], key: str):
        with studio_errors():
            return FileResponse(tracks.media_path(settings, kind, key),
                                media_type="audio/mp4" if kind == "music" else "video/mp4")

    @routes.get("/sample/video.mp4")
    def sample():
        with studio_errors():
            return FileResponse(studio.sample(settings).path, media_type="video/mp4")

    @routes.get("/{job}/{filename}")
    def state(job: str, filename: str):
        with studio_errors():
            return studio.describe(studio.selected(settings, job, filename))

    @routes.post("/{job}/{filename}/preview")
    def prepare(job: str, filename: str):
        with studio_errors():
            return studio.prepare(settings, studio.selected(settings, job, filename))

    @routes.get("/{job}/{filename}/preview")
    def preview(job: str, filename: str, revision: str):
        with studio_errors():
            clip = studio.selected(settings, job, filename)
            path = studio.layer(clip)
            if not path.is_file() or revision != studio.revision(clip):
                raise HTTPException(404, "Preview unavailable")
            return FileResponse(path, media_type="video/mp4")

    @routes.post("/{job}/{filename}/pauses")
    def pauses(job: str, filename: str):
        with studio_errors():
            return studio.find_pauses(settings, studio.selected(settings, job, filename))

    @routes.post("/{job}/{filename}/export")
    def export(job: str, filename: str, edit: StudioEdit):
        with studio_errors():
            return studio.export(settings, job, studio.selected(settings, job, filename), edit)

    return routes
