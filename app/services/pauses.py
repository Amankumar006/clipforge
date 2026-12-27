"""Shared audio activity measurements and a source-time cut list for Studio."""
from __future__ import annotations

import tempfile
from pathlib import Path

import numpy as np

from app.models import Pause, StudioEdit
from app.utils.ffmpeg import ffmpeg_lock, run_command, run_json_command

RATE = 16000
BLOCK = RATE // 100  # 10 ms
QUIET_RMS = 0.01  # -40 dBFS


def audio_levels(binary: str, path: Path, start: float, length: float) -> np.ndarray:
    """Measure the louder channel so a quiet channel or phase cancellation cannot hide speech."""
    info = run_json_command(["ffprobe", "-v", "error", "-select_streams", "a:0",
                             "-show_entries", "stream=index", "-of", "json", str(path)], timeout=15)
    if not info.get("streams"):
        return np.empty(0)
    cmd = [binary, "-v", "error", "-ss", str(start), "-i", str(path), "-t", str(length),
           "-map", "0:a:0", "-ac", "2", "-ar", str(RATE), "-f", "f32le", "pipe:1"]
    with tempfile.TemporaryFile() as data:
        with ffmpeg_lock:
            run_command(cmd, timeout=60, capture_stdout_file=data, error_context="Read clip audio")
        data.seek(0)
        samples = np.fromfile(data, dtype="<f4", count=int(length * RATE) * 2)
    blocks = samples[:samples.size // (2 * BLOCK) * (2 * BLOCK)].reshape(-1, BLOCK, 2)
    return np.sqrt(np.mean(blocks ** 2, axis=1)).max(axis=1)


def detect_pauses(levels: np.ndarray) -> list[Pause]:
    """Only shorten internal quiet runs. Keep 150 ms of breathing room on both sides."""
    active = np.flatnonzero(levels >= QUIET_RMS)
    gaps = np.flatnonzero(np.diff(active) >= 71)
    return [Pause(start=(active[i] + 16) / 100, end=(active[i + 1] - 15) / 100) for i in gaps[:180]]


def selected_cuts(edit: StudioEdit, duration: float) -> list[Pause]:
    previous = 0.0
    cuts = []
    for gap in edit.cuts:
        if gap.start < previous or gap.end <= gap.start or gap.end > duration + 0.005:
            raise ValueError("Pause cuts must be ordered and within the clip")
        previous = gap.end
        start = max(edit.start, gap.start)
        end = min(edit.end, gap.end)
        if end > start:
            cuts.append(Pause(start=start, end=end))
    if output_time(edit.end, edit.start, cuts) < 0.5:
        raise ValueError("Keep at least half a second after removing pauses")
    return cuts


def output_time(time: float, start: float, cuts: list[Pause]) -> float:
    removed = sum(max(0, min(time, gap.end) - gap.start) for gap in cuts)
    return round(max(0, time - start - removed), 3)


def cut_filters(start: float, cuts: list[Pause]) -> tuple[str, str]:
    """Drop the same half-open intervals in both streams. Retain source timing between cuts."""
    if not cuts:
        return "", ""
    keep = "*".join(f"not(gte(t,{g.start-start:.3f})*lt(t,{g.end-start:.3f}))" for g in cuts)
    shift = "+".join(f"gte(T,{g.end-start:.3f})*{g.end-g.start:.3f}" for g in cuts)
    # Frame-adjacent cuts can land closer together than one source frame.
    # Shift on a fine clock before sampling the output at a steady frame rate.
    video = f"settb=AVTB,select='{keep}',setpts='PTS-({shift})/TB',"
    # Count audio blocks rather than comparing floating timestamps at each cut.
    # Rounding the cumulative removed time keeps total audio drift below one block.
    drops = []
    removed = 0.0
    for gap in cuts:
        first = round((gap.start - start) * 100)
        count = round((removed + gap.end - gap.start) * 100) - round(removed * 100)
        removed += gap.end - gap.start
        drops.append(f"not(gte(n,{first})*lt(n,{first + count}))")
    audio = f"aresample=48000,asetnsamples=n=480:p=0,aselect='{'*'.join(drops)}',asetpts=N/SR/TB"
    return video, audio
