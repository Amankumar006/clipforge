"""Chunked Groq Whisper transcription with real chunk offsets and settings-scoped caching."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from app.config import Settings
from app.models import AudioChunk, Segment
from app.utils.cache import CacheStore, read_json, write_json_atomic
from app.utils.groq_client import GroqClient, StatusCallback

MANIFEST_NAME = "segments.json"


def _manifest_path(work_dir: Path, cache: CacheStore) -> Path:
    return cache.transcripts_dir(work_dir) / MANIFEST_NAME


def _save_manifest(work_dir: Path, valid_chunks: list[AudioChunk], cache: CacheStore) -> None:
    entries = [
        {"stem": c.path.stem, "start": round(c.start, 6), "end": round(c.end, 6)}
        for c in valid_chunks
    ]
    write_json_atomic(_manifest_path(work_dir, cache), entries)


def segments_from_payload(payload: dict, offset: float, end_time: float) -> list[Segment]:
    segments: list[Segment] = []
    raw_segments = payload.get("segments")
    if isinstance(raw_segments, list) and raw_segments:
        for seg in raw_segments:
            if not isinstance(seg, dict):
                continue
            text = str(seg.get("text", "")).strip()
            if not text:
                continue
            start = round(offset + float(seg["start"]), 3)
            end = round(offset + float(seg["end"]), 3)
            if end > start:
                segments.append(Segment(start=start, end=end, text=text))
    else:
        text = str(payload.get("text", "")).strip()
        if text and end_time > offset:
            segments.append(Segment(start=round(offset, 3), end=round(end_time, 3), text=text))
    return segments


def load_full_cached_segments(work_dir: Path, cache: CacheStore) -> list[Segment] | None:
    """Return full transcript from cache without touching audio chunks, if complete."""
    manifest = read_json(_manifest_path(work_dir, cache))
    if not isinstance(manifest, list) or not manifest:
        return None
    segments: list[Segment] = []
    for entry in manifest:
        if not isinstance(entry, dict):
            return None
        stem = str(entry.get("stem", ""))
        if not stem:
            return None
        payload = cache.load_transcript(work_dir, stem)
        if payload is None:
            return None
        try:
            offset = float(entry["start"])
            end_time = float(entry["end"])
        except (KeyError, TypeError, ValueError):
            return None
        segments.extend(segments_from_payload(payload, offset, end_time))
    return segments


def transcribe_chunks(
    chunks: list[AudioChunk],
    work_dir: Path,
    settings: Settings,
    cache: CacheStore,
    groq: GroqClient,
    *,
    on_stage: Callable[[str], None] | None = None,
    on_status: StatusCallback | None = None,
) -> list[Segment]:
    """Transcribe each non-trivial MP3 chunk on Groq and apply real start offsets."""
    valid_chunks: list[AudioChunk] = []
    for chunk in chunks:
        if chunk.duration < settings.min_chunk_seconds:
            print(f"[transcribe] Skipping tiny trailing chunk ({chunk.path.name}, {chunk.duration:.3f}s)", flush=True)
            continue
        valid_chunks.append(chunk)

    _save_manifest(work_dir, valid_chunks, cache)
    total = len(valid_chunks)
    segments: list[Segment] = []

    for idx, chunk in enumerate(valid_chunks, 1):
        base_stage = f"Transcribing chunk {idx}/{total}"
        payload = cache.load_transcript(work_dir, chunk.path.stem)
        if payload is not None:
            if on_stage is not None:
                on_stage(f"{base_stage} (cached)")
        else:
            if on_stage is not None:
                on_stage(base_stage)
            payload = groq.transcribe_chunk(chunk.path, on_status=on_status)
            cache.save_transcript(work_dir, chunk.path.stem, payload)
        segments.extend(segments_from_payload(payload, chunk.start, chunk.end))

    return segments
