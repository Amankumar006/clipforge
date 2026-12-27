"""Resolve a completed output and its lineage before accessing any job sidecars."""

from __future__ import annotations

import math
import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from app.config import Settings
from app.models import LibraryClip, LibraryJob
from app.utils.cache import read_json, write_json_atomic
from app.utils.ffmpeg import CommandError, probe_duration, probe_video_dimensions


@dataclass(frozen=True)
class ReadyClip:
    path: Path
    meta: dict
    identity: tuple[int, ...]


def identity(stat: os.stat_result) -> tuple[int, ...]:
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def clip_url(settings: Settings, job_id: str, name: str) -> str:
    return f"{settings.base_url}/files/{quote(job_id)}/{quote(name)}"


def _name_ok(name: str) -> bool:
    return bool(name and not name.startswith(".") and Path(name).name == name and "\\" not in name)


@lru_cache(maxsize=512)
def _probe(path: Path, fingerprint: tuple[int, ...]) -> float:
    if fingerprint[2] <= 0:
        raise ValueError("Empty clip")
    probe_video_dimensions(path)
    duration = probe_duration(path)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Invalid duration")
    return duration


def _legacy_meta(path: Path) -> dict:
    match = re.fullmatch(r"clip([1-9]\d{0,6})(?:_(?:wm|framed))?\.mp4", path.name)
    if not match:
        return {}
    data = read_json(path.parent / "candidates.json")
    selected = data.get("selected") if isinstance(data, dict) else None
    idx = int(match[1]) - 1
    if isinstance(selected, list) and idx < len(selected) and isinstance(selected[idx], dict):
        return {key: selected[idx].get(key) for key in ("title", "reason", "start", "end", "score")}
    return {}


def resolve_clip(settings: Settings, job_id: str, filename: str) -> ReadyClip:
    if not _name_ok(job_id) or not _name_ok(filename):
        raise ValueError("Invalid clip identity")
    path = settings.jobs_dir.resolve() / job_id / filename
    name = filename.lower()
    if (
        path.suffix.lower() != ".mp4"
        or name.startswith("input.")
        or re.search(r"[._-](tmp|part|partial|temp)([._-]|$)", name)
        or path.parent.is_symlink()
        or path.is_symlink()
        or not path.is_file()
    ):
        raise ValueError("Clip not found or unfinished")
    try:
        stamp = identity(path.stat())
        record = path.parent / ".ready" / (filename + ".json")
        if record.exists():
            meta = read_json(record)
            if not isinstance(meta, dict) or meta.get("identity") != list(stamp):
                raise ValueError("Export changed since rendering")
        else:
            # Custom-named legacy exports have no manifest. Only accept playable video.
            _probe(path, stamp)
            meta = _legacy_meta(path)
        if stamp != identity(path.stat()):
            raise ValueError("Clip changed while reading")
        return ReadyClip(path, meta, stamp)
    except (OSError, CommandError, TypeError, KeyError, OverflowError) as exc:
        raise ValueError("Clip unavailable") from exc


@contextmanager
def stage_export(target: Path, meta: dict):
    """Probe in isolation. A hard link publishes the complete file without clobbering."""
    staging = target.parent / ".staging"
    staging.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=staging) as tmp:
        staged = Path(tmp).resolve() / "export.mp4"
        yield staged
        stamp = identity(staged.stat())
        duration = _probe(staged, stamp)
        if meta.get("end") is not None and meta.get("start") is not None:
            if abs(duration - (meta["end"] - meta["start"])) > 0.5:
                raise ValueError("Rendered duration differs from approved cut")
        ready = target.parent / ".ready" / (target.name + ".json")
        ready.parent.mkdir(exist_ok=True)
        # Exclusively reserve this name, including against concurrent encodes.
        ready.touch(exist_ok=False)
        try:
            if target.exists():
                raise FileExistsError(target)
            write_json_atomic(ready, {**meta, "identity": stamp, "duration": duration})
            os.link(staged, target)
        except BaseException:
            ready.unlink(missing_ok=True)
            raise


def number(value) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value) < 1e100:
        return float(value)
    return None


def _library_entry(settings: Settings, folder: Path) -> tuple[float, LibraryJob] | None:
    if not _name_ok(folder.name) or folder.is_symlink() or not folder.is_dir():
        return None
    clips = []
    latest = 0.0
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() != ".mp4":
            continue
        try:
            clip = resolve_clip(settings, folder.name, path.name)
        except (OSError, ValueError):
            continue
        meta = clip.meta
        latest = max(latest, clip.identity[3] / 1e9)
        title = meta.get("title")
        clips.append(
            LibraryClip(
                filename=path.name,
                title=title if isinstance(title, str) and title else re.sub(r"[_-]+", " ", path.stem).title(),
                start=number(meta.get("start")),
                end=number(meta.get("end")),
                score=number(meta.get("score")) or 0,
                score_parts=meta.get("score_parts"),
                reason=meta.get("reason") if isinstance(meta.get("reason"), str) else "",
                size_bytes=clip.identity[2],
                file_url=clip_url(settings, folder.name, path.name),
            )
        )
    if not clips:
        return None
    updated = datetime.fromtimestamp(latest, tz=timezone.utc).isoformat()
    return latest, LibraryJob(job_id=folder.name, updated_at=updated, clips=clips)


def list_library_jobs(settings: Settings, limit: int = 20, offset: int = 0) -> list[LibraryJob]:
    if not settings.jobs_dir.is_dir():
        return []
    entries = []
    for folder in settings.jobs_dir.iterdir():
        try:
            entry = _library_entry(settings, folder)
            if entry:
                entries.append(entry)
        except OSError:
            continue
    entries.sort(key=lambda pair: (pair[0], pair[1].job_id), reverse=True)
    return [job for _, job in entries[offset : offset + limit]]
