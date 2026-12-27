"""Serve only completed clip selections and their private clean previews."""

import subprocess
from contextlib import contextmanager

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.config import Settings
from app.models import StudioEdit
from app.services import studio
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
