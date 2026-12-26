"""Read-only library listing of generated clip folders in jobs/."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from app.config import Settings
from app.models import LibraryClip, LibraryJob


def _humanize_filename(filename: str) -> str:
    stem = Path(filename).stem
    stem = re.sub(r"[_-]+", " ", stem).strip()
    return stem.title() if stem else filename


def _read_candidates(folder: Path) -> list[dict]:
    path = folder / "candidates.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    selected = data.get("selected")
    return selected if isinstance(selected, list) else []


def list_library_jobs(settings: Settings, limit: int = 20) -> list[LibraryJob]:
    """List recent job folders containing MP4 clips, newest first."""
    if not settings.jobs_dir.is_dir():
        return []

    entries: list[tuple[float, LibraryJob]] = []
    for folder in settings.jobs_dir.iterdir():
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        mp4s = sorted(
            p for p in folder.iterdir()
            if p.is_file() and p.suffix.lower() == ".mp4"
        )
        if not mp4s:
            continue

        selected = _read_candidates(folder)
        selected_by_name: dict[str, dict] = {}
        for idx, item in enumerate(selected, start=1):
            if isinstance(item, dict):
                selected_by_name[f"clip{idx}.mp4"] = item

        latest_mtime = max(p.stat().st_mtime for p in mp4s)
        clips: list[LibraryClip] = []
        for mp4 in mp4s:
            meta = selected_by_name.get(mp4.name, {})
            start = meta.get("start")
            end = meta.get("end")
            clips.append(
                LibraryClip(
                    filename=mp4.name,
                    title=str(meta.get("title") or _humanize_filename(mp4.name)),
                    start=float(start) if isinstance(start, (int, float)) else None,
                    end=float(end) if isinstance(end, (int, float)) else None,
                    score=float(meta.get("score") or 0.0),
                    reason=str(meta.get("reason") or ""),
                    size_bytes=mp4.stat().st_size,
                    file_url=f"{settings.base_url}/files/{folder.name}/{mp4.name}",
                )
            )

        updated_at = datetime.fromtimestamp(latest_mtime, tz=timezone.utc).isoformat()
        entries.append((latest_mtime, LibraryJob(job_id=folder.name, updated_at=updated_at, clips=clips)))

    entries.sort(key=lambda pair: pair[0], reverse=True)
    return [job for _, job in entries[:limit]]
