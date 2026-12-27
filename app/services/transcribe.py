"""Chunked Whisper transcription with word timestamps, real offsets, and caching."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from app.config import Settings
from app.models import AudioChunk, Segment, Transcript, Word
from app.utils.cache import CacheStore, read_json, write_json_atomic
from app.utils.groq_client import StatusCallback
from app.utils.transcript import parse_transcript

MANIFEST_NAME = "segments.json"


class Transcriber(Protocol):
    def transcribe_chunk(
        self, path: Path, *, include_words: bool, prompt: str, on_status: StatusCallback | None,
    ) -> dict: ...


def _manifest_path(work_dir: Path, cache: CacheStore) -> Path:
    return cache.transcripts_dir(work_dir) / MANIFEST_NAME


def _save_manifest(work_dir: Path, valid_chunks: list[AudioChunk], cache: CacheStore) -> None:
    entries = [
        {"stem": c.path.stem, "start": round(c.start, 6), "end": round(c.end, 6)}
        for c in valid_chunks
    ]
    write_json_atomic(_manifest_path(work_dir, cache), entries)


def load_full_cached_transcript(
    work_dir: Path,
    cache: CacheStore,
    *,
    require_words: bool = False,
    expected_prompt: str = "",
) -> Transcript | None:
    """Return cached transcript without touching audio chunks if all chunks satisfy requirements."""
    manifest = read_json(_manifest_path(work_dir, cache))
    if not isinstance(manifest, list) or not manifest:
        return None
    segments: list[Segment] = []
    words: list[Word] = []
    for entry in manifest:
        if not isinstance(entry, dict):
            return None
        stem = str(entry.get("stem", ""))
        if not stem:
            return None
        payload = cache.load_transcript(
            work_dir, stem, require_words=require_words, expected_prompt=expected_prompt
        )
        if payload is None:
            return None
        try:
            offset = float(entry["start"])
            end_time = float(entry["end"])
            parsed = parse_transcript(payload, offset, end_time, require_words=require_words)
        except (KeyError, TypeError, ValueError):
            return None
        segments.extend(parsed.segments)
        words.extend(parsed.words)
    return Transcript(segments=segments, words=words)


def transcribe_chunks(
    chunks: list[AudioChunk],
    work_dir: Path,
    settings: Settings,
    cache: CacheStore,
    engine: Transcriber,
    *,
    require_words: bool = True,
    whisper_prompt: str = "",
    on_stage: Callable[[str], None] | None = None,
    on_status: StatusCallback | None = None,
) -> Transcript:
    """Transcribe each chunk with the selected engine (with word timestamps) and apply real start offsets.

    Automatically re-transcribes any cached chunk lacking word timestamps (when
    require_words=True) or transcribed without the requested whisper_prompt.
    """
    valid_chunks: list[AudioChunk] = []
    for chunk in chunks:
        if chunk.duration < settings.min_chunk_seconds:
            print(f"[transcribe] Skipping tiny trailing chunk ({chunk.path.name}, {chunk.duration:.3f}s)", flush=True)
            continue
        valid_chunks.append(chunk)

    _save_manifest(work_dir, valid_chunks, cache)
    total = len(valid_chunks)
    segments: list[Segment] = []
    words: list[Word] = []

    for idx, chunk in enumerate(valid_chunks, 1):
        base_stage = f"Transcribing chunk {idx}/{total}"
        payload = cache.load_transcript(
            work_dir, chunk.path.stem, require_words=require_words, expected_prompt=whisper_prompt
        )
        fresh = payload is None
        if payload is not None:
            if on_stage is not None:
                on_stage(f"{base_stage} (cached)")
        else:
            existing_basic = cache.load_transcript(work_dir, chunk.path.stem, require_words=False) is not None
            if whisper_prompt.strip() and existing_basic:
                label = f"{base_stage} (updating with prompt)"
            elif require_words and existing_basic:
                label = f"{base_stage} (adding word timestamps)"
            else:
                label = base_stage
            if on_stage is not None:
                on_stage(label)
            payload = engine.transcribe_chunk(
                chunk.path,
                include_words=True,
                prompt=whisper_prompt,
                on_status=on_status,
            )
        parsed = parse_transcript(payload, chunk.start, chunk.end, require_words=require_words)
        if fresh:
            cache.save_transcript(work_dir, chunk.path.stem, payload, prompt=whisper_prompt)
        segments.extend(parsed.segments)
        words.extend(parsed.words)

    return Transcript(segments=segments, words=words)
