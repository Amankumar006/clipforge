"""ASS subtitle generation for vertical short clips (3-5 bold outlined words, lower third)."""
from __future__ import annotations

import os
import re
from pathlib import Path

from app.config import Settings
from app.models import Word

SENTENCE_END_RE = re.compile(r'[.!?]["\'”’)\]]*$')
CLAUSE_PAUSE_SECONDS = 0.6
MIN_LINE_DURATION_SECONDS = 0.25


def escape_ass_text(text: str) -> str:
    return (
        text.replace("\\", r"\\")
        .replace("{", r"\{")
        .replace("}", r"\}")
        .replace("\r", " ")
        .replace("\n", " ")
    )


def format_ass_timestamp(seconds: float) -> str:
    total_cs = max(0, round(seconds * 100))
    hours, rem = divmod(total_cs, 360000)
    minutes, rem = divmod(rem, 6000)
    secs, cs = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def relative_clip_words(words: list[Word], clip_start: float, clip_end: float) -> list[Word]:
    clip_dur = max(0.0, clip_end - clip_start)
    rel: list[Word] = []
    for w in words:
        if w.end <= clip_start or w.start >= clip_end:
            continue
        text = w.word.strip()
        if not text:
            continue
        start = max(0.0, w.start - clip_start)
        end = min(clip_dur, w.end - clip_start)
        if end <= start:
            end = min(clip_dur, start + 0.08)
        if end > start:
            rel.append(Word(start=start, end=end, word=text))
    return rel


def group_words_into_lines(
    words: list[Word],
    min_words: int = 3,
    max_words: int = 5,
) -> list[list[Word]]:
    """Group clip-relative words into punchy 3-5 word caption lines."""
    if not words:
        return []
    lines: list[list[Word]] = []
    cur: list[Word] = []
    n = len(words)

    for idx, word in enumerate(words):
        cur.append(word)
        next_gap = (words[idx + 1].start - word.end) if idx + 1 < n else float("inf")
        remaining = n - (idx + 1)

        should_break = False
        if idx + 1 == n:
            should_break = True
        elif len(cur) >= max_words:
            should_break = True
        elif len(cur) >= min_words and (SENTENCE_END_RE.search(word.word) or next_gap >= CLAUSE_PAUSE_SECONDS):
            should_break = True
        elif next_gap >= 1.2:
            should_break = True
        elif len(cur) == min_words and remaining == 3:
            # Keep 6-word runs balanced (3 + 3) instead of 5 + 1.
            should_break = True

        if should_break:
            lines.append(cur)
            cur = []

    if cur:
        lines.append(cur)

    # Avoid a stray 1-word final orphan by pulling 1 word from the previous line when >= 4 words.
    if len(lines) >= 2 and len(lines[-1]) == 1 and len(lines[-2]) >= min_words + 1:
        moved = lines[-2].pop()
        lines[-1].insert(0, moved)

    return lines


def generate_ass_file(
    words: list[Word],
    clip_start: float,
    clip_end: float,
    output_path: Path,
    settings: Settings,
) -> Path | None:
    """Write an ASS caption file for a single clip with clip-relative timestamps.

    Returns output_path, or None if the clip has no word timestamps.
    """
    clip_dur = max(0.0, clip_end - clip_start)
    rel_words = relative_clip_words(words, clip_start, clip_end)
    lines = group_words_into_lines(rel_words, settings.caption_min_words, settings.caption_max_words)
    if not lines:
        return None

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1080\n"
        "PlayResY: 1920\n"
        "WrapStyle: 0\n"
        "ScaledBorderAndShadow: yes\n"
        "\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{settings.caption_font},{settings.caption_font_size},"
        "&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,"
        f"-1,0,0,0,100,100,0,0,1,{settings.caption_outline},2,2,80,80,{settings.caption_margin_v},1\n"
        "\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    dialogue_lines: list[str] = []
    for idx, line_words in enumerate(lines):
        start = line_words[0].start
        raw_end = max(line_words[-1].end, start + MIN_LINE_DURATION_SECONDS)
        next_start = lines[idx + 1][0].start if idx + 1 < len(lines) else clip_dur
        end = min(clip_dur, raw_end, next_start) if next_start > start else min(clip_dur, raw_end)
        if end <= start:
            continue
        text = escape_ass_text(" ".join(w.word for w in line_words))
        dialogue_lines.append(
            f"Dialogue: 0,{format_ass_timestamp(start)},{format_ass_timestamp(end)},Default,,0,0,0,,{text}"
        )

    if not dialogue_lines:
        return None

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = output_path.with_suffix(output_path.suffix + ".tmp")
    tmp.write_text(header + "\n".join(dialogue_lines) + "\n", encoding="utf-8")
    os.replace(tmp, output_path)
    return output_path
