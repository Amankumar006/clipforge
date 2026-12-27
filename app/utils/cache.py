"""Cache helper keyed by video ID and settings fingerprint, with atomic streaming JSON I/O."""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any

from app.config import Settings
from app.models import VideoGlossary
from app.utils.transcript import parse_transcript

SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def write_json_atomic(path: Path, data: Any) -> None:
    """Stream JSON to a sibling .tmp file and atomically replace target."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as fh:
        tmp = Path(fh.name)
        try:
            json.dump(data, fh, ensure_ascii=False, allow_nan=False)
            fh.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


# Bound the number of locks even for a long-running server with many job folders.
_file_locks = [threading.Lock() for _ in range(64)]


def merge_json(path: Path, entries: dict) -> None:
    with _file_locks[hash(path.resolve()) % len(_file_locks)]:
        current = read_json(path)
        if current is None and path.exists():
            raise ValueError(f"Cannot read {path.name}")
        if current is not None and not isinstance(current, dict):
            raise ValueError(f"Invalid {path.name}")
        write_json_atomic(path, {**(current or {}), **entries})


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

    def glossary_path(self, video_id: str) -> Path:
        filename = "glossary.local.json" if self.settings.whisper_model.startswith("local/") else "glossary.json"
        return self.video_dir(video_id) / filename

    def load_glossary(self, video_id: str | None) -> VideoGlossary:
        if not video_id:
            return VideoGlossary()
        data = read_json(self.glossary_path(video_id))
        if not isinstance(data, dict):
            return VideoGlossary()
        raw_names = data.get("names")
        names = [str(n).strip() for n in raw_names if str(n).strip()] if isinstance(raw_names, list) else []
        raw_corr = data.get("corrections")
        corrections = (
            {str(k).strip(): str(v).strip() for k, v in raw_corr.items() if str(k).strip()}
            if isinstance(raw_corr, dict)
            else {}
        )
        return VideoGlossary(names=names, corrections=corrections)

    def save_glossary(self, video_id: str, glossary: VideoGlossary) -> None:
        write_json_atomic(
            self.glossary_path(video_id),
            {"names": glossary.names, "corrections": glossary.corrections},
        )

    def load_transcript(
        self,
        work_dir: Path,
        chunk_stem: str,
        *,
        require_words: bool = False,
        expected_prompt: str = "",
    ) -> dict | None:
        data = read_json(self.transcript_path(work_dir, chunk_stem))
        if not (isinstance(data, dict) and ("segments" in data or "text" in data)):
            return None
        try:
            parse_transcript(data, 0, 1, require_words=require_words)
        except ValueError:
            return None
        if str(data.get("_clipforge_prompt", "")).strip() != expected_prompt.strip():
            return None
        return data

    def save_transcript(self, work_dir: Path, chunk_stem: str, payload: dict, *, prompt: str = "") -> None:
        if prompt.strip():
            payload = {**payload, "_clipforge_prompt": prompt.strip()}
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
