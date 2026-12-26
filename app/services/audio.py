"""Audio extraction into 10-minute mono 16kHz 32kbps MP3 chunks with real start offsets."""
from __future__ import annotations

import csv
import math
import os
import re
from pathlib import Path

from app.config import Settings
from app.models import AudioChunk
from app.utils.cache import CacheStore, remove_path
from app.utils.ffmpeg import probe_duration, resolve_ffmpeg, run_ffmpeg

CHUNK_NAME_RE = re.compile(r"^chunk_\d+\.mp3$")


def load_cached_chunks(chunks_dir: Path) -> list[AudioChunk] | None:
    segments_csv = chunks_dir / "segments.csv"
    if not segments_csv.is_file():
        return None
    chunks: list[AudioChunk] = []
    try:
        with segments_csv.open("r", encoding="utf-8", newline="") as fh:
            for row in csv.reader(fh):
                if not row:
                    continue
                if len(row) < 3:
                    return None
                name, start_s, end_s = row[0].strip(), row[1].strip(), row[2].strip()
                if not CHUNK_NAME_RE.fullmatch(name):
                    return None
                path = chunks_dir / name
                if not path.is_file() or path.stat().st_size == 0:
                    return None
                start, end = float(start_s), float(end_s)
                if not (0 <= start < end and math.isfinite(end)):
                    return None
                if chunks and start < chunks[-1].end - 0.001:
                    return None
                chunks.append(AudioChunk(path=path, start=start, end=end))
    except (OSError, ValueError):
        return None
    return chunks or None


def extract_audio_chunks(source: Path, work_dir: Path, settings: Settings, cache: CacheStore) -> list[AudioChunk]:
    """Extract segmented MP3 chunks and return their real start/end offsets."""
    chunks_dir = cache.chunks_dir(work_dir)
    cached = load_cached_chunks(chunks_dir)
    if cached:
        return cached

    tmp_dir = work_dir / "chunks_tmp"
    remove_path(tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    segments_csv = tmp_dir / "segments.csv"

    try:
        ffmpeg_bin = resolve_ffmpeg(preferred_path=settings.ffmpeg_path)
        run_ffmpeg(
            [
                ffmpeg_bin,
                "-y",
                "-i",
                str(source),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-b:a",
                "32k",
                "-f",
                "segment",
                "-segment_time",
                str(settings.segment_seconds),
                "-reset_timestamps",
                "1",
                "-segment_list",
                str(segments_csv),
                "-segment_list_type",
                "csv",
                str(tmp_dir / "chunk_%03d.mp3"),
            ],
            timeout=settings.ffmpeg_audio_timeout_seconds,
            error_context="ffmpeg audio extraction",
        )

        chunks = load_cached_chunks(tmp_dir)
        if not chunks:
            files = sorted(p for p in tmp_dir.glob("chunk_*.mp3") if p.is_file() and p.stat().st_size > 0)
            if not files:
                raise RuntimeError("Audio extraction produced no chunks (does the video have an audio track?)")
            offset = 0.0
            rows: list[tuple[str, float, float]] = []
            for path in files:
                dur = probe_duration(path, timeout=settings.ffprobe_timeout_seconds)
                if not math.isfinite(dur) or dur <= 0:
                    raise RuntimeError(f"Invalid duration for {path.name}")
                rows.append((path.name, offset, offset + dur))
                offset += dur
            with segments_csv.open("w", encoding="utf-8", newline="") as fh:
                writer = csv.writer(fh)
                for name, start, end in rows:
                    writer.writerow([name, f"{start:.6f}", f"{end:.6f}"])

        remove_path(chunks_dir)
        os.replace(tmp_dir, chunks_dir)
    finally:
        remove_path(tmp_dir)

    final_chunks = load_cached_chunks(chunks_dir)
    if not final_chunks:
        raise RuntimeError("Audio chunks were extracted, but segments manifest could not be loaded.")
    return final_chunks
