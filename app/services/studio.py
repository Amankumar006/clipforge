"""Local non-destructive edits of ready exports and the generated sample."""
from __future__ import annotations

import hashlib
import math
import os
import tempfile
import threading
import uuid
from dataclasses import replace
from pathlib import Path

from app.config import Settings
from app.models import CaptionCue, CaptionStyle, RankedClip, StudioEdit
from app.services.captions import (
    ass_header,
    escape_ass_text,
    format_ass_timestamp,
    parse_ass_lines,
)
from app.services.library import (
    ReadyClip,
    clip_url,
    identity,
    number,
    resolve_clip,
    stage_export,
)
from app.services.pauses import (
    audio_levels,
    cut_filters,
    detect_pauses,
    output_time,
    selected_cuts,
)
from app.services.render import render_clips
from app.services.tracks import compose, placements
from app.utils.cache import CacheStore
from app.utils.ffmpeg import encode_video, probe_duration, resolve_ffmpeg
from examples.demo import make_source

COLORS = {"white": "FFFFFF", "gold": "60DAFF", "mint": "C6FF86"}  # ASS uses BGR
_preview_lock = threading.Lock()


def sample(settings: Settings) -> ReadyClip:
    path = settings.cache_dir / ".studio" / "eclipse.mp4"
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Invalid sample folder")
    with _preview_lock:
        if not path.is_file():
            path.parent.mkdir(exist_ok=True, parents=True)
            with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
                target = Path(tmp) / path.name
                make_source(resolve_ffmpeg(preferred_path=settings.ffmpeg_path), target, portrait=True)
                os.replace(target, path)
    return ReadyClip(path, {"title": "Solar eclipse", "start": 0, "sample": True}, identity(path.stat()))


def selected(settings: Settings, job: str, filename: str) -> ReadyClip:
    if (job, filename) == ("sample", "eclipse.mp4"):
        return sample(settings)
    return resolve_clip(settings, job, filename)


def revision(clip: ReadyClip) -> str:
    return hashlib.sha256(str(clip.identity).encode()).hexdigest()[:24]


def layer(clip: ReadyClip) -> Path:
    folder = clip.path.parent / ".editor"
    path = folder / f"{revision(clip)}.mp4"
    if folder.is_symlink() or path.is_symlink():
        raise ValueError("Invalid preview path")
    return path


def duration(clip: ReadyClip) -> float:
    return number(clip.meta.get("duration")) or probe_duration(clip.path)


def original_captions(clip: ReadyClip) -> Path | None:
    meta = clip.meta
    if meta.get("parent") or not meta.get("source_identity") or not meta.get("captions"):
        return None
    path = clip.path.with_suffix(".ass")
    if path.name != meta["captions"] or path.is_symlink() or not path.is_file():
        return None
    return path


def describe(clip: ReadyClip) -> dict:
    sidecar = original_captions(clip)
    clean = layer(clip).is_file()
    cues = []
    if sidecar:
        cues = [dict(start=a, end=b, text=text) for a, b, text in parse_ass_lines(sidecar)]
    elif clean:
        cues = clip.meta.get("studio_cues", [])
    return dict(
        revision=revision(clip), duration=duration(clip), cues=cues, clean=clean,
        needs_preview=bool(sidecar and not clean),
        flattened=not clean and not sidecar and bool(
            clip.meta.get("parent") or clip.meta.get("captions") or not clip.meta.get("identity")
        ),
        style=clip.meta.get("studio_style", CaptionStyle().model_dump()),
    )


def prepare(settings: Settings, clip: ReadyClip) -> dict:
    """Reconstruct the original framing without burned captions, once per file."""
    target = layer(clip)
    with _preview_lock:
        if target.is_file():
            return describe(clip)
        if not original_captions(clip):
            raise ValueError("No editable caption track")
        meta = clip.meta
        video_id = meta.get("video_id")
        source = (CacheStore(settings).source_path(video_id) if video_id
                  else clip.path.parent / "source/input.mp4")
        if not source.is_file() or list(identity(source.stat())) != meta["source_identity"]:
            raise ValueError("Original video missing or changed. You can still trim the existing MP4.")
        target.parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as temp:
            pick = RankedClip(0, "Clean preview", meta["start"], meta["end"], 0, "")
            render_clips(source, [pick], Path(temp), "preview", settings,
                         framing=meta["framing"], captions_enabled=False)
            if list(identity(source.stat())) != meta["source_identity"]:
                raise ValueError("Original video changed while preparing the preview")
            os.replace(Path(temp) / "clip1.mp4", target)
        return describe(clip)


def find_pauses(settings: Settings, clip: ReadyClip) -> dict:
    length = duration(clip)
    if not 0 < length <= 121:
        raise ValueError("Scan a clip up to two minutes long")
    levels = audio_levels(resolve_ffmpeg(preferred_path=settings.ffmpeg_path), clip.path, 0, length)
    if identity(clip.path.stat()) != clip.identity:
        raise ValueError("Clip changed during analysis")
    return {"revision": revision(clip), "cuts": detect_pauses(levels)}


def trimmed_cues(edit: StudioEdit, length: float) -> list[CaptionCue]:
    if not math.isfinite(length) or edit.end > length + 0.005 or not 0.5 <= edit.end - edit.start <= 120:
        raise ValueError("Select between 0.5 and 120 seconds inside the clip")
    cuts = selected_cuts(edit, length)
    result = []
    previous = 0.0
    for row in edit.cues:
        text = " ".join(row.text.split())
        if (not text or "\x00" in text or row.start < previous or row.end <= row.start
                or row.end > length + 0.005):
            raise ValueError("Captions need text and ordered, non-overlapping times within the clip")
        previous = row.end
        start = output_time(row.start, edit.start, cuts)
        end = output_time(min(edit.end, row.end), edit.start, cuts)
        if end - start >= 0.01:
            result.append(CaptionCue(start=start, end=end, text=text))
    return result


def motion_tags(row: CaptionCue, style: CaptionStyle) -> str:
    ms = round((row.end - row.start) * 1000)
    if style.motion == "fade":
        fade = min(140, ms // 3)
        return rf"{{\fad({fade},{fade})}}"
    if style.motion == "pop":
        peak, settle = min(110, ms // 3), min(190, ms * 2 // 3)
        return (rf"{{\fscx84\fscy84\t(0,{peak},\fscx105\fscy105)"
                rf"\t({peak},{settle},\fscx100\fscy100)}}")
    return ""


def subtitles(rows: list[CaptionCue], style: CaptionStyle, settings: Settings) -> str:
    config = replace(settings, caption_font_size=style.size,
                     caption_margin_v=round(1920 * style.bottom / 100))
    return ass_header(config, COLORS[style.color]) + "".join(
        f"Dialogue: 0,{format_ass_timestamp(row.start)},{format_ass_timestamp(row.end)},"
        f"Default,,0,0,0,,{motion_tags(row, style)}{escape_ass_text(row.text)}\n" for row in rows
    )


def export(settings: Settings, job: str, clip: ReadyClip, edit: StudioEdit) -> dict:
    if edit.revision != revision(clip):
        raise ValueError("The selected video changed. Reopen it before exporting.")
    original_length = duration(clip)
    rows = trimmed_cues(edit, original_length)
    cuts = selected_cuts(edit, original_length)
    items = placements(settings, edit, original_length, cuts)
    video_filter, audio_filter = cut_filters(edit.start, cuts)
    source = layer(clip) if edit.clean else clip.path
    if not source.is_file() or (edit.clean and clip.meta.get("sample")):
        raise ValueError("Clean preview unavailable. Reopen this clip.")
    if edit.cues and not edit.clean and (original_captions(clip) or layer(clip).is_file()):
        raise ValueError("Prepare the clean preview before replacing burned captions")
    binary = resolve_ffmpeg(preferred_path=settings.ffmpeg_path, require_libass=bool(rows))
    job = "studio-samples" if clip.meta.get("sample") else job
    folder = settings.jobs_dir.resolve() / job
    if folder.is_symlink():
        raise ValueError("Invalid job folder")
    name = f"edit_{uuid.uuid4().hex[:12]}.mp4"
    target = folder / name
    length = output_time(edit.end, edit.start, cuts)
    start = round((number(clip.meta.get("start")) or 0) + edit.start, 3)
    title = (clip.meta.get("title") or clip.path.stem).removesuffix(" · Edit") + " · Edit"
    item = dict(title=title, job_id=job, filename=name, start=start, end=round(start + length, 3),
                score=0, reason="", file_url=clip_url(settings, job, name))
    meta = dict(**item, parent=clip.path.name, origin=name, studio_style=edit.style.model_dump(),
                source_cuts=[cut.model_dump() for cut in cuts],
                studio_cues=[row.model_dump() for row in rows],
                transcript=" ".join(row.text for row in rows),
                opening=" ".join(row.text for row in rows if row.start < 3))
    clean_target = None
    try:
        with stage_export(target, meta) as staged:
            cmd = [binary, "-y", "-v", "error", "-ss", str(edit.start), "-i", str(source)]
            geometry = video_filter + ("scale=1080:1920:force_original_aspect_ratio=decrease,"
                        "pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1")
            if rows:
                (staged.parent / "track.ass").write_text(subtitles(rows, edit.style, settings), encoding="utf-8")
            if items or edit.mix.source != 100:
                compose(cmd, source, staged, settings, edit, items, length, geometry, audio_filter, bool(rows))
            else:
                opts = ["-t", str(length), "-map", "0:v:0", "-map", "0:a:0?", "-c:a", "aac"]
                if audio_filter:
                    opts.extend(["-af", audio_filter, "-fps_mode:v", "cfr"])
                if rows:
                    cmd.extend([*opts, "-vf", geometry, "-c:v", "libx264", "-preset", "veryfast",
                                "-pix_fmt", "yuv420p", "-crf", "18", "clean.mp4"])
                    geometry += ",ass=track.ass"
                encode_video([*cmd, *opts, "-vf", geometry], staged, settings, cwd=staged.parent)
            if identity(clip.path.stat()) != clip.identity:
                raise ValueError("Video changed during export")
            if rows:
                clean_target = layer(ReadyClip(target, {}, identity(staged.stat())))
                clean_target.parent.mkdir(exist_ok=True)
                os.replace(staged.parent / "clean.mp4", clean_target)
    except BaseException:
        if clean_target:
            clean_target.unlink(missing_ok=True)
        raise
    return {**item, "size_bytes": target.stat().st_size}
