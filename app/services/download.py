"""YouTube/URL metadata check and cached media download service."""
from __future__ import annotations

import math
import os
import re
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from app.config import Settings
from app.models import SourceMedia
from app.utils.cache import SAFE_ID_RE, CacheStore
from app.utils.ffmpeg import (
    probe_duration,
    probe_video_dimensions,
    resolve_ffmpeg,
    run_command,
    run_ffmpeg,
    run_json_command,
)

YT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
JS_RUNTIMES = ("deno", "node", "bun", "quickjs")


def _yt_dlp_base_args() -> list[str]:
    """Pass an available JS runtime so yt-dlp can solve YouTube player challenges."""
    args = [sys.executable, "-m", "yt_dlp", "--no-playlist"]
    for runtime in JS_RUNTIMES:
        path = shutil.which(runtime)
        if path:
            args.extend(["--js-runtimes", f"{runtime}:{path}"])
            break
    else:
        for fallback in ("/opt/homebrew/bin/node", "/usr/local/bin/node"):
            if os.path.isfile(fallback) and os.access(fallback, os.X_OK):
                args.extend(["--js-runtimes", f"node:{fallback}"])
                break
    return args


def extract_youtube_id(url: str) -> str | None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    for prefix in ("www.", "m."):
        if host.startswith(prefix):
            host = host[len(prefix):]
    candidate = None
    if host == "youtu.be":
        parts = [p for p in parsed.path.split("/") if p]
        candidate = parts[0] if parts else None
    elif host in ("youtube.com", "youtube-nocookie.com"):
        qs = parse_qs(parsed.query)
        if qs.get("v"):
            candidate = qs["v"][0]
        else:
            parts = [p for p in parsed.path.split("/") if p]
            if len(parts) >= 2 and parts[0] in ("shorts", "live", "embed", "v"):
                candidate = parts[1]
    if candidate and YT_ID_RE.fullmatch(candidate):
        return candidate
    return None


def check_duration_limit(duration: float, settings: Settings) -> None:
    if duration > settings.max_duration_seconds + settings.duration_tolerance_seconds:
        limit = settings.max_minutes_label
        raise RuntimeError(
            f"This video is longer than {limit} minutes ({duration / 60:.1f} min). "
            f"Choose a video that is {limit} minutes or shorter."
        )


def _find_downloaded_file(directory: Path, prefix: str) -> Path:
    preferred = directory / f"{prefix}.mp4"
    if preferred.is_file() and preferred.stat().st_size > 0:
        return preferred
    candidates = [
        p for p in sorted(directory.glob(f"{prefix}.*"))
        if p.is_file() and p.suffix not in (".part", ".ytdl") and p.stat().st_size > 0
    ]
    if not candidates:
        raise RuntimeError("Download finished, but no output media file was found.")
    return candidates[0]


def _try_cached_source(
    video_id: str,
    settings: Settings,
    cache: CacheStore,
    on_stage: Callable[[str], None] | None,
) -> SourceMedia | None:
    cached_mp4 = cache.source_path(video_id)
    if not (cached_mp4.is_file() and cached_mp4.stat().st_size > 0):
        return None
    try:
        duration = probe_duration(cached_mp4, timeout=settings.ffprobe_timeout_seconds)
    except Exception:
        cached_mp4.unlink(missing_ok=True)
        return None
    check_duration_limit(duration, settings)
    if on_stage is not None:
        on_stage(f"Using cached video ({video_id})")
    return SourceMedia(
        path=cached_mp4,
        work_dir=cache.settings_dir(video_id),
        duration=duration,
        video_id=video_id,
        from_cache=True,
    )


def prepare_source(
    url: str,
    job_folder: Path,
    settings: Settings,
    cache: CacheStore,
    *,
    on_stage: Callable[[str], None] | None = None,
) -> SourceMedia:
    """Resolve and download media, reusing cached downloads keyed by YouTube video ID."""
    video_id = extract_youtube_id(url)
    if video_id:
        cached = _try_cached_source(video_id, settings, cache, on_stage)
        if cached is not None:
            return cached

    base_args = _yt_dlp_base_args()
    details = run_json_command(
        [*base_args, "--dump-single-json", "--skip-download", "--", url],
        timeout=settings.metadata_timeout_seconds,
        error_context="yt-dlp metadata",
    )
    raw_duration = details.get("duration")
    if raw_duration is None:
        raise RuntimeError(
            f"Could not determine this video's duration, so it cannot be checked against the "
            f"{settings.max_minutes_label}-minute limit. Try a video URL that provides duration information."
        )
    check_duration_limit(float(raw_duration), settings)

    if not video_id:
        extractor = str(details.get("extractor_key") or details.get("extractor") or "").lower()
        meta_id = str(details.get("id") or "")
        if "youtube" in extractor and SAFE_ID_RE.fullmatch(meta_id):
            video_id = meta_id
            cached = _try_cached_source(video_id, settings, cache, on_stage)
            if cached is not None:
                return cached

    if video_id:
        download_dir = cache.video_dir(video_id)
        work_dir = cache.settings_dir(video_id)
        target_mp4 = cache.source_path(video_id)
    else:
        download_dir = job_folder / "source"
        work_dir = download_dir
        target_mp4 = download_dir / "input.mp4"

    download_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    prefix = "input.tmp"
    cache.cleanup_temp(download_dir)
    try:
        run_command(
            [
                *base_args,
                "-S",
                "res:1080,vcodec:h264,acodec:aac",
                "--merge-output-format",
                "mp4",
                "--remux-video",
                "mp4",
                "-o",
                str(download_dir / f"{prefix}.%(ext)s"),
                "--",
                url,
            ],
            timeout=settings.download_timeout_seconds,
            error_context="yt-dlp download",
        )
        downloaded = _find_downloaded_file(download_dir, prefix)
        if downloaded.suffix.lower() != ".mp4":
            remuxed = download_dir / f"{prefix}.remux.mp4"
            ffmpeg_bin = resolve_ffmpeg(preferred_path=settings.ffmpeg_path)
            run_ffmpeg(
                [ffmpeg_bin, "-y", "-i", str(downloaded), "-c", "copy", str(remuxed)],
                timeout=settings.ffmpeg_audio_timeout_seconds,
                error_context="ffmpeg remux",
            )
            downloaded.unlink(missing_ok=True)
            downloaded = remuxed
        os.replace(downloaded, target_mp4)
    finally:
        cache.cleanup_temp(download_dir)

    duration = probe_duration(target_mp4, timeout=settings.ffprobe_timeout_seconds)
    check_duration_limit(duration, settings)
    return SourceMedia(
        path=target_mp4,
        work_dir=work_dir,
        duration=duration,
        video_id=video_id,
        from_cache=False,
    )

def uploaded_source(job_folder: Path, settings: Settings) -> SourceMedia:
    """Resolve only the file staged for this job. Never accept client filesystem paths."""
    path = job_folder / "source" / "input.mp4"
    duration = probe_duration(path, timeout=settings.ffprobe_timeout_seconds)
    if not math.isfinite(duration) or duration < 5:
        raise RuntimeError("Choose a video with at least five seconds of speech.")
    check_duration_limit(duration, settings)
    probe_video_dimensions(path, timeout=settings.ffprobe_timeout_seconds)
    return SourceMedia(path, path.parent, duration, None, False)
