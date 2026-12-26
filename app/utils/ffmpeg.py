"""Single subprocess and FFmpeg runner with streaming temp output, timeouts, and serialization."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

# Strictly one FFmpeg process at a time across the entire application.
ffmpeg_lock = threading.Lock()
_libass_cache: dict[str, bool] = {}

HOMEBREW_FFMPEG_FULL_PATHS = (
    Path("/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg"),
    Path("/usr/local/opt/ffmpeg-full/bin/ffmpeg"),
)

ERROR_TAIL_BYTES = 1200


class CommandError(RuntimeError):
    """Raised when a subprocess times out or exits with a non-zero status."""


def has_libass(ffmpeg_bin: str) -> bool:
    """Return True if the given ffmpeg binary supports the libass 'ass' filter."""
    cached = _libass_cache.get(ffmpeg_bin)
    if cached is not None:
        return cached
    try:
        res = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-filters"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15.0,
        )
        ok = res.returncode == 0 and any(
            len(parts) >= 2 and parts[1] == "ass"
            for line in res.stdout.splitlines()
            if (parts := line.split())
        )
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    _libass_cache[ffmpeg_bin] = ok
    return ok


def resolve_ffmpeg(*, preferred_path: str = "", require_libass: bool = False) -> str:
    """Locate ffmpeg-full (preferred for libass) or a capable ffmpeg binary.

    Raises CommandError with actionable instructions if missing or lacking libass.
    """
    candidates: list[str] = []
    if preferred_path:
        candidates.append(preferred_path)
    else:
        for name in ("ffmpeg-full",):
            found = shutil.which(name)
            if found:
                candidates.append(found)
        for p in HOMEBREW_FFMPEG_FULL_PATHS:
            if p.is_file() and os.access(p, os.X_OK):
                candidates.append(str(p))
        default_ffmpeg = shutil.which("ffmpeg")
        if default_ffmpeg:
            candidates.append(default_ffmpeg)

    # Deduplicate preserving order.
    deduped = list(dict.fromkeys(candidates))
    if not deduped:
        if preferred_path:
            raise CommandError(f"Configured FFMPEG_PATH not found or not executable: {preferred_path}")
        raise CommandError(
            "FFmpeg not found. Install ffmpeg-full (e.g. 'brew install ffmpeg-full') "
            "or set FFMPEG_PATH in .env."
        )

    if not require_libass:
        for candidate in deduped:
            if Path(candidate).is_file() and os.access(candidate, os.X_OK):
                return candidate
        raise CommandError(f"FFmpeg binary is not executable: {deduped[0]}")

    checked: list[str] = []
    for candidate in deduped:
        if not (Path(candidate).is_file() and os.access(candidate, os.X_OK)):
            checked.append(f"{candidate} (missing/not executable)")
            continue
        if has_libass(candidate):
            return candidate
        checked.append(f"{candidate} (no libass 'ass' filter)")

    raise CommandError(
        "Burned-in captions require FFmpeg with libass support ('ass' filter). "
        "Install ffmpeg-full (e.g. 'brew install ffmpeg-full') or set FFMPEG_PATH in .env "
        f"to a libass-enabled ffmpeg binary. Checked: {', '.join(checked)}"
    )


def _read_tail(file_obj, max_bytes: int = ERROR_TAIL_BYTES) -> str:
    file_obj.seek(0, os.SEEK_END)
    size = file_obj.tell()
    file_obj.seek(max(0, size - max_bytes))
    return file_obj.read().decode("utf-8", errors="replace").strip()


def run_command(
    cmd: list[str],
    *,
    timeout: float,
    cwd: Path | None = None,
    capture_stdout_file: Any | None = None,
    error_context: str | None = None,
) -> None:
    """Run a subprocess without buffering stdout/stderr in memory.

    Stdout is discarded unless capture_stdout_file is supplied.
    Stderr is streamed to a temporary file; only the trailing ERROR_TAIL_BYTES
    are read if the command fails.
    """
    label = error_context or cmd[0]
    with tempfile.TemporaryFile() as stderr_file:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd) if cwd is not None else None,
            stdin=subprocess.DEVNULL,
            stdout=capture_stdout_file if capture_stdout_file is not None else subprocess.DEVNULL,
            stderr=stderr_file,
        )
        try:
            returncode = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            proc.kill()
            proc.wait()
            tail = _read_tail(stderr_file)
            msg = f"{label} timed out after {timeout:g}s"
            if tail:
                msg = f"{msg}: {tail}"
            raise CommandError(msg) from exc

        if returncode != 0:
            tail = _read_tail(stderr_file)
            raise CommandError(tail or f"{label} failed with exit code {returncode}")


def run_json_command(cmd: list[str], *, timeout: float, error_context: str | None = None) -> dict[str, Any]:
    """Run a subprocess whose stdout is JSON, streaming through a temp file."""
    with tempfile.TemporaryFile() as stdout_file:
        run_command(cmd, timeout=timeout, capture_stdout_file=stdout_file, error_context=error_context)
        stdout_file.seek(0)
        try:
            data = json.load(stdout_file)
        except ValueError as exc:
            raise CommandError(f"{error_context or cmd[0]} returned invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise CommandError(f"{error_context or cmd[0]} returned a non-object JSON payload")
    return data


def run_ffmpeg(
    cmd: list[str],
    *,
    timeout: float = 600.0,
    cwd: Path | None = None,
    error_context: str = "ffmpeg",
) -> None:
    """Serialize FFmpeg execution so only one FFmpeg process runs at a time."""
    with ffmpeg_lock:
        run_command(cmd, timeout=timeout, cwd=cwd, error_context=error_context)


def probe_duration(path: Path, *, timeout: float = 30.0) -> float:
    """Return media container duration in seconds via ffprobe."""
    with tempfile.TemporaryFile() as stdout_file:
        run_command(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            timeout=timeout,
            capture_stdout_file=stdout_file,
            error_context=f"ffprobe ({path.name})",
        )
        stdout_file.seek(0)
        raw = stdout_file.read().decode("utf-8", errors="replace").strip()
    try:
        return float(raw)
    except ValueError as exc:
        raise CommandError(f"Could not parse duration for {path.name}: {raw!r}") from exc


def probe_video_dimensions(path: Path, *, timeout: float = 30.0) -> tuple[int, int]:
    """Return display-adjusted (width, height) of the primary video stream via ffprobe."""
    data = run_json_command(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height:stream_side_data=rotation",
            "-of",
            "json",
            str(path),
        ],
        timeout=timeout,
        error_context=f"ffprobe dimensions ({path.name})",
    )
    streams = data.get("streams") or []
    if not streams:
        raise CommandError(f"No video stream found in {path.name}")
    stream = streams[0]
    width = int(stream["width"])
    height = int(stream["height"])
    rotation = 0
    for side in stream.get("side_data_list") or []:
        if "rotation" in side:
            try:
                rotation = int(abs(float(side["rotation"])))
            except (TypeError, ValueError):
                pass
    if rotation in (90, 270):
        width, height = height, width
    return width, height


@lru_cache(maxsize=16)
def choose_encoder(binary: str, preferred: str) -> str:
    options = ("h264_videotoolbox", "libx264") if preferred == "auto" else (preferred,)
    for encoder in options:
        try:
            run_ffmpeg([binary, "-v", "error", "-f", "lavfi", "-i", "color=s=320x180",
                        "-frames:v", "1", "-c:v", encoder, "-f", "null", "-"], timeout=15)
            return encoder
        except CommandError:
            if encoder == options[-1]:
                raise
    raise CommandError("No supported encoder")


def encode_video(cmd: list[str], output: Path, settings, *, bitrate="6M", cwd=None) -> None:
    """Run the same video options for clips and branding, retry only VT initialization."""
    def run(encoder: str):
        options = ["-c:v", encoder, "-pix_fmt", "yuv420p", "-b:v", bitrate]
        if encoder == "libx264":
            options.extend(["-preset", "veryfast"])
        run_ffmpeg([*cmd, *options, "-movflags", "+faststart", str(output)],
                   timeout=settings.ffmpeg_render_timeout_seconds, cwd=cwd,
                   error_context="Video export")

    chosen = choose_encoder(cmd[0], settings.video_encoder)
    try:
        run(chosen)
    except CommandError as exc:
        if chosen != "h264_videotoolbox" or not re.search(
            r"(cannot create compression session|VTCompressionSession|failed to create .*session|"
            r"-12903|hardware encoder is not available|cannot init encoder)", str(exc), re.I
        ):
            raise
        run(choose_encoder(cmd[0], "libx264"))
