"""Sequential vertical 1080x1920 clip rendering via VideoToolbox with optional ASS burn-in."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from app.config import Settings
from app.models import RankedClip, Word
from app.services.captions import generate_ass_file
from app.utils.ffmpeg import resolve_ffmpeg, run_ffmpeg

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
    words: list[Word] | None = None,
    captions_enabled: bool | None = None,
    on_stage: Callable[[str], None] | None = None,
    on_clip: Callable[[dict], None] | None = None,
) -> list[dict]:
    """Render selected clips strictly one at a time using h264_videotoolbox."""
    use_captions = settings.captions_enabled if captions_enabled is None else captions_enabled
    ffmpeg_bin = resolve_ffmpeg(preferred_path=settings.ffmpeg_path, require_libass=use_captions)
    output_dir.mkdir(parents=True, exist_ok=True)
    rendered: list[dict] = []
    total = len(picks)

    for idx, clip in enumerate(picks, 1):
        name = f"clip{idx}.mp4"
        if on_stage is not None:
            on_stage(f"Rendering clip {idx}/{total} with FFmpeg")

        vf = VERTICAL_FILTER
        run_cwd: Path | None = None
        if use_captions and words:
            ass_path = generate_ass_file(words, clip.start, clip.end, output_dir / f"clip{idx}.ass", settings)
            if ass_path is not None:
                # Run with cwd=output_dir and bare filename so special chars in parent paths never break libass parsing.
                vf = f"{VERTICAL_FILTER},ass={ass_path.name}"
                run_cwd = output_dir

        run_ffmpeg(
            [
                ffmpeg_bin,
                "-y",
                "-ss",
                str(clip.start),
                "-i",
                str(source_path.resolve()),
                "-t",
                str(round(clip.end - clip.start, 3)),
                "-vf",
                vf,
                "-c:v",
                "h264_videotoolbox",
                "-b:v",
                "6M",
                "-c:a",
                "aac",
                str((output_dir / name).resolve()),
            ],
            timeout=settings.ffmpeg_render_timeout_seconds,
            cwd=run_cwd,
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
