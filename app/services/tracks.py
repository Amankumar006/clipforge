"""Local Studio media cache and time-aligned video and audio composition."""
from __future__ import annotations

import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from app.config import Settings
from app.models import MediaLayer, Pause, StudioEdit
from app.services.pauses import output_time
from app.utils.ffmpeg import (
    CommandError,
    encode_video,
    probe_duration,
    resolve_ffmpeg,
    run_ffmpeg,
    run_json_command,
)

EXTENSIONS = {"video": "mp4", "music": "m4a"}
MAX_ASSET_BYTES = 256 * 1024**2


def media_dir(settings: Settings) -> Path:
    parent = settings.cache_dir / ".studio"
    folder = parent / "media"
    if parent.is_symlink() or folder.is_symlink():
        raise ValueError("Invalid Studio media folder")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


def media_path(settings: Settings, kind: str, key: str) -> Path:
    if kind not in EXTENSIONS or not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError("Invalid media reference")
    path = media_dir(settings) / f"{key}.{EXTENSIONS[kind]}"
    if path.is_symlink() or not path.is_file():
        raise ValueError("Studio media missing. Import the file again.")
    return path


def prepare_media(settings: Settings, source: Path, kind: str) -> dict:
    """Decode only supported local containers, strip metadata and normalize for browser preview."""
    binary = resolve_ffmpeg(preferred_path=settings.ffmpeg_path)
    key = uuid.uuid4().hex
    name = f"{key}.{EXTENSIONS[kind]}"
    staged = source.parent / name
    cmd = [binary, "-v", "error", "-protocol_whitelist", "file",
           "-format_whitelist", "mov,mp3,wav", "-i", str(source),
           "-t", "120", "-map_metadata", "-1", "-map_chapters", "-1"]
    if kind == "video":
        cmd += ["-map", "0:V:0", "-an", "-vf",
                "scale=1920:1920:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                "setsar=1,fps=30", "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
                "-pix_fmt", "yuv420p"]
    else:
        cmd += ["-map", "0:a:0", "-vn", "-ac", "2", "-ar", "48000", "-c:a", "aac", "-b:a", "192k"]
    try:
        run_ffmpeg([*cmd, "-movflags", "+faststart", str(staged)], timeout=settings.ffmpeg_render_timeout_seconds)
        duration = round(min(120.0, probe_duration(staged)), 3)
    except CommandError as exc:
        raise ValueError("Cannot decode this track. Use MP4 or MOV video, or MP3, WAV or M4A audio.") from exc
    if duration < 0.2:
        raise ValueError("Choose media at least 0.2 seconds long.")
    os.replace(staged, media_dir(settings) / name)
    return {"id": key, "kind": kind, "duration": duration}


@dataclass(frozen=True)
class Placement:
    layer: MediaLayer
    path: Path
    start: float
    end: float
    offset: float


def placements(settings: Settings, edit: StudioEdit, duration: float, cuts: list[Pause]) -> list[Placement]:
    """Positions use the source timeline. Playback advances only while the main cut is playing."""
    previous = {}
    result = []
    for layer in sorted(edit.layers, key=lambda x: x.start):
        if layer.end - layer.start < 0.1999 or layer.end > duration + 0.005:
            raise ValueError("Keep each layer inside the original timeline for at least 0.2 seconds.")
        if layer.start < previous.get(layer.kind, 0):
            raise ValueError("Separate overlapping items in the same track.")
        previous[layer.kind] = layer.end
        start = output_time(max(layer.start, edit.start), edit.start, cuts)
        end = output_time(min(layer.end, edit.end), edit.start, cuts)
        if end - start < 0.01:
            continue
        path = media_path(settings, layer.kind, layer.id)
        offset = round(layer.offset + max(0, edit.start - layer.start), 3)
        if offset + end - start > probe_duration(path) + 0.005:
            raise ValueError("The selected range exceeds the imported media.")
        result.append(Placement(layer, path, start, end, offset))
    return result


def _overlay(index: int, item: Placement, base: str) -> list[str]:
    if item.layer.layout == "cover":
        size, location = "1080:1920", "0:0"
    else:
        size = "432:432"
        location = "54:96" if item.layer.layout == "left" else "594:96"
    return [
        f"[{index}:v]scale={size}:force_original_aspect_ratio=increase,crop={size},"
        f"setsar=1,setpts=PTS-STARTPTS+{item.start}/TB[card{index}]",
        f"[{base}][card{index}]overlay={location}:enable='gte(t,{item.start})*lt(t,{item.end})'[v{index}]",
    ]


def _music(index: int, item: Placement, edit: StudioEdit) -> str:
    length = round(item.end - item.start, 3)
    fade = min(edit.mix.fade, length / 2)
    effects = (f"afade=t=in:d={fade},afade=t=out:st={length-fade:.4f}:d={fade}," if fade else "")
    return (f"[{index}:a]asetpts=PTS-STARTPTS,volume={edit.mix.music/100},"
            f"{effects}adelay={round(item.start*1000)}:all=1[m{index}]")


def compose(cmd: list[str], source: Path, target: Path, settings: Settings, edit: StudioEdit,
            items: list[Placement], length: float, geometry: str, audio_filter: str, captions: bool):
    """Build one filter graph for the visible export and its optional editable caption base."""
    info = run_json_command(["ffprobe", "-v", "error", "-select_streams", "a:0",
                             "-show_entries", "stream=index", "-of", "json", str(source)], timeout=15)
    graph = [f"[0:v]{geometry}[picture]"]
    base = "picture"
    audio = []
    if info.get("streams"):
        timing = audio_filter + "," if audio_filter else ""
        graph.append(f"[0:a:0]{timing}aresample=48000,volume={edit.mix.source/100}[speech]")
        audio.append("[speech]")
    for i, item in enumerate(items, 1):
        cmd += ["-ss", str(item.offset), "-t", str(round(item.end - item.start, 3)), "-i", str(item.path)]
        if item.layer.kind == "video":
            graph.extend(_overlay(i, item, base))
            base = f"v{i}"
        else:
            graph.append(_music(i, item, edit))
            audio.append(f"[m{i}]")
    if audio:
        graph.append("".join(audio) + f"amix=inputs={len(audio)}:normalize=0:duration=longest,"
                     f"alimiter=limit=0.97:level=0:latency=1,apad=whole_dur={length}[mix]")
    if captions:
        graph += [f"[{base}]split[plain][sub]", "[sub]ass=track.ass[captioned]"]
        base = "captioned"
        if audio:
            graph.append("[mix]asplit[copyaudio][finalaudio]")
    cmd += ["-filter_complex", ";".join(graph)]

    def output(video: str, sound: str) -> list[str]:
        opts = ["-t", str(length), "-map", f"[{video}]", "-fps_mode:v", "cfr"]
        if audio:
            opts += ["-map", f"[{sound}]", "-c:a", "aac", "-b:a", "192k"]
        return opts

    if captions:
        cmd += [*output("plain", "copyaudio"), "-c:v", "libx264", "-preset", "veryfast",
                "-pix_fmt", "yuv420p", "-crf", "18", "clean.mp4"]
    encode_video([*cmd, *output(base, "finalaudio" if captions else "mix")], target, settings, cwd=target.parent)
