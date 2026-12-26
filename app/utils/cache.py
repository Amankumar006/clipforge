"""Cache helper keyed by video ID and settings fingerprint, with atomic streaming JSON I/O."""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from typing import Any

from app.config import Settings

SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def write_json_atomic(path: Path, data: Any) -> None:
    """Stream JSON to a sibling .tmp file and atomically replace target."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    os.replace(tmp, path)


def read_json(path: Path) -> Any | None:
    """Stream-read JSON from path, returning None on missing or corrupt files."""
    if not path.is_file():
        return None
    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def remove_path(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    elif path.exists() or path.is_symlink():
        path.unlink(missing_ok=True)


class CacheStore:
    """Single cache helper keyed by YouTube video ID and transcription settings."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.root = settings.cache_dir.resolve()
        self.settings_key = settings.cache_settings_key

    def video_dir(self, video_id: str) -> Path:
        if not SAFE_ID_RE.fullmatch(video_id):
            raise ValueError(f"Unsafe video ID for cache: {video_id}")
        path = (self.root / video_id).resolve()
        if self.root not in path.parents:
            raise ValueError(f"Cache path escapes cache directory: {path}")
        return path

    def source_path(self, video_id: str) -> Path:
        """Shared downloaded MP4 path for a video ID (independent of Whisper settings)."""
        return self.video_dir(video_id) / "input.mp4"

    def settings_dir(self, video_id: str) -> Path:
        """Settings-scoped cache directory for audio chunks and transcripts."""
        return self.video_dir(video_id) / self.settings_key

    def chunks_dir(self, work_dir: Path) -> Path:
        return work_dir / "chunks"

    def transcripts_dir(self, work_dir: Path) -> Path:
        return work_dir / "transcripts"

    def transcript_path(self, work_dir: Path, chunk_stem: str) -> Path:
        return self.transcripts_dir(work_dir) / f"{chunk_stem}.json"

    @staticmethod
    def has_word_timestamps(payload: dict) -> bool:
        words = payload.get("words")
        if not isinstance(words, list):
            return False
        if not words:
            # Empty words list is only valid if there is no spoken segment text either.
            segments = payload.get("segments")
            if isinstance(segments, list) and any(
                isinstance(s, dict) and str(s.get("text", "")).strip() for s in segments
            ):
                return False
            if str(payload.get("text", "")).strip():
                return False
        return True

    def load_transcript(self, work_dir: Path, chunk_stem: str, *, require_words: bool = False) -> dict | None:
        data = read_json(self.transcript_path(work_dir, chunk_stem))
        if not (isinstance(data, dict) and ("segments" in data or "text" in data)):
            return None
        if require_words and not self.has_word_timestamps(data):
            return None
        return data

    def save_transcript(self, work_dir: Path, chunk_stem: str, payload: dict) -> None:
        write_json_atomic(self.transcript_path(work_dir, chunk_stem), payload)

    def cleanup_temp(self, directory: Path) -> None:
        """Delete transient download/extraction temp artifacts in directory."""
        if not directory.is_dir():
            return
        for pattern in ("chunks_tmp", "input.tmp.*", "*.tmp", "*.part", "*.ytdl"):
            for match in directory.glob(pattern):
                remove_path(match)

    def cleanup_chunks(self, work_dir: Path) -> None:
        """Delete extracted MP3 audio chunks after transcription finishes to save disk."""
        remove_path(self.chunks_dir(work_dir))
        remove_path(work_dir / "chunks_tmp")
