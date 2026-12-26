"""Sequential vertical 1080x1920 clip rendering via VideoToolbox."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from app.config import Settings
from app.models import RankedClip
from app.utils.ffmpeg import run_ffmpeg

VERTICAL_FILTER = (
    "crop='min(iw,ih*9/16)':ih,"
    "scale=1080:1920:force_original_aspect_ratio=decrease,"
    "pad=1080:1920:(ow-iw)/2:(oh-ih)/2"
)


def render_clips(
    source_path: Path,
    picks: list[RankedClip],
    output_dir: Path,
    job_id: str,
    settings: Settings,
    *,
    on_stage: Callable[[str], None] | None = None,
    on_clip: Callable[[dict], None] | None = None,
) -> list[dict]:
    """Render selected clips strictly one at a time using h264_videotoolbox."""
    output_dir.mkdir(parents=True, exist_ok=True)
    rendered: list[dict] = []
    total = len(picks)

    for idx, clip in enumerate(picks, 1):
        name = f"clip{idx}.mp4"
        if on_stage is not None:
            on_stage(f"Rendering clip {idx}/{total} with FFmpeg")
        run_ffmpeg(
            [
                "ffmpeg",
                "-y",
                "-ss",
                str(clip.start),
                "-i",
                str(source_path),
                "-t",
                str(round(clip.end - clip.start, 3)),
                "-vf",
                VERTICAL_FILTER,
                "-c:v",
                "h264_videotoolbox",
                "-b:v",
                "6M",
                "-c:a",
                "aac",
                str(output_dir / name),
            ],
            timeout=settings.ffmpeg_render_timeout_seconds,
            error_context=f"ffmpeg render {name}",
        )
        item = {
            "title": clip.title,
            "start": clip.start,
            "end": clip.end,
            "score": clip.score,
            "reason": clip.reason,
            "file_url": f"{settings.base_url}/files/{job_id}/{name}",
        }
        rendered.append(item)
        if on_clip is not None:
            on_clip(item)

    return rendered
