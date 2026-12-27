"""ASS subtitle generation, sentence-end refinement, and per-video caption corrections."""
from __future__ import annotations

import os
import re
from pathlib import Path

from app.config import Settings
from app.models import Word
from app.utils.text import letters, sentence_end

TRAILING_PUNCT_RE = re.compile(r'^([^\w]*?)([\w\'-]+.*?)([.,!?。！？।॥…;:"\'”’)\]]*)$')
CLAUSE_PAUSE_SECONDS = 0.6
MIN_LINE_DURATION_SECONDS = 0.25
SENTENCE_END_PADDING_SECONDS = 0.3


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


def _norm_token(word: str) -> str:
    return letters(word.casefold(), "'")


def _trailing_punct(word: str) -> str:
    match = re.search(r'([.,!?。！？।॥…;:"\'”’)\]]+)$', word.strip())
    return match.group(1) if match else ""


def apply_caption_corrections(words: list[Word], corrections: dict[str, str] | None) -> list[Word]:
    """Apply case-insensitive phrase corrections while keeping word timestamps aligned."""
    if not words or not corrections:
        return list(words)

    rules: list[tuple[list[str], list[str]]] = []
    for src, dst in corrections.items():
        src_tokens = [_norm_token(tok) for tok in src.split()]
        src_tokens = [tok for tok in src_tokens if tok]
        dst_tokens = [tok for tok in dst.split() if tok.strip()]
        if src_tokens and dst_tokens:
            rules.append((src_tokens, dst_tokens))
    rules.sort(key=lambda r: len(r[0]), reverse=True)
    if not rules:
        return list(words)

    norm_words = [_norm_token(w.word) for w in words]
    out: list[Word] = []
    idx = 0
    n = len(words)

    while idx < n:
        matched_rule: tuple[list[str], list[str]] | None = None
        for src_tokens, dst_tokens in rules:
            length = len(src_tokens)
            if idx + length <= n and norm_words[idx:idx + length] == src_tokens:
                matched_rule = (src_tokens, dst_tokens)
                break
        if matched_rule is None:
            out.append(words[idx])
            idx += 1
            continue

        src_tokens, dst_tokens = matched_rule
        span_words = words[idx:idx + len(src_tokens)]
        start = span_words[0].start
        end = max(start + 0.01, span_words[-1].end)
        punct = _trailing_punct(span_words[-1].word)
        step = (end - start) / len(dst_tokens)
        for k, token in enumerate(dst_tokens):
            text = f"{token}{punct}" if (k == len(dst_tokens) - 1 and punct and not _trailing_punct(token)) else token
            out.append(Word(start=round(start + k * step, 3), end=round(start + (k + 1) * step, 3), word=text))
        idx += len(src_tokens)

    return out


def refine_clip_end(
    words: list[Word] | None,
    clip_start: float,
    clip_end: float,
    *,
    max_drift: float = 2.0,
    padding: float = SENTENCE_END_PADDING_SECONDS,
    video_duration: float | None = None,
) -> tuple[float, int | None]:
    """Snap clip_end to the last complete sentence using word timestamps.

    Adds up to `padding` seconds after the sentence-ending word without crossing
    into the next word (handles overlapping Whisper timestamps by stopping cleanly
    at the sentence-ending word's end). Returns (refined_end, last_word_index).
    """
    if video_duration is not None:
        clip_end = min(clip_end, video_duration)
    if not words:
        return clip_end, None

    last_sentence_idx: int | None = None
    for idx, w in enumerate(words):
        if w.start < clip_start:
            continue
        if w.start >= clip_end:
            break
        if sentence_end(w.word):
            last_sentence_idx = idx

    if last_sentence_idx is None:
        return clip_end, None

    sent_end = words[last_sentence_idx].end
    if last_sentence_idx + 1 < len(words):
        next_start = words[last_sentence_idx + 1].start
        if next_start > sent_end:
            refined_end = min(sent_end + padding, next_start - 0.02)
            refined_end = max(sent_end, refined_end)
        else:
            # Whisper overlapped the next word slightly; stop right at the end of the sentence word.
            refined_end = sent_end
    else:
        refined_end = sent_end + padding

    if video_duration is not None:
        refined_end = min(refined_end, video_duration)
    if abs(refined_end - clip_end) > max_drift or not 5 <= refined_end - clip_start <= 90:
        return clip_end, None
    return round(refined_end, 3), last_sentence_idx


def relative_clip_words(
    words: list[Word],
    clip_start: float,
    clip_end: float,
    *,
    max_word_index: int | None = None,
) -> list[Word]:
    clip_dur = max(0.0, clip_end - clip_start)
    limited = words[:max_word_index + 1] if max_word_index is not None else words
    rel: list[Word] = []
    for w in limited:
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
        elif len(cur) >= min_words and (sentence_end(word.word) or next_gap >= CLAUSE_PAUSE_SECONDS):
            should_break = True
        elif next_gap >= 1.2:
            should_break = True
        elif len(cur) == min_words and remaining == 3:
            should_break = True

        if should_break:
            lines.append(cur)
            cur = []

    if cur:
        lines.append(cur)

    if len(lines) >= 2 and len(lines[-1]) == 1 and len(lines[-2]) >= min_words + 1:
        moved = lines[-2].pop()
        lines[-1].insert(0, moved)

    return lines


def ass_header(settings: Settings, color: str = "FFFFFF") -> str:
    return (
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
        f"&H00{color},&H0000FFFF,&H00000000,&H80000000,"
        f"-1,0,0,0,100,100,0,0,1,{settings.caption_outline},2,2,80,80,{settings.caption_margin_v},1\n"
        "\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )


def generate_ass_file(
    words: list[Word],
    clip_start: float,
    clip_end: float,
    output_path: Path,
    settings: Settings,
    *,
    max_word_index: int | None = None,
    corrections: dict[str, str] | None = None,
) -> Path | None:
    """Write an ASS caption file for a single clip with clip-relative timestamps."""
    clip_dur = max(0.0, clip_end - clip_start)
    rel_words = relative_clip_words(words, clip_start, clip_end, max_word_index=max_word_index)
    rel_words = apply_caption_corrections(rel_words, corrections)
    lines = group_words_into_lines(rel_words, settings.caption_min_words, settings.caption_max_words)
    if not lines:
        return None

    header = ass_header(settings)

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


ASS_DIALOGUE_RE = re.compile(
    r"^Dialogue:\s*\d+,(\d+:\d+:\d+(?:\.\d+)?),(\d+:\d+:\d+(?:\.\d+)?),[^,]*,[^,]*,\d+,\d+,\d+,[^,]*,(.*)$"
)
ASS_OVERRIDE_RE = re.compile(r"\{[^}]*\}")


def _parse_ass_time(ts: str) -> float:
    parts = ts.split(":")
    if len(parts) != 3:
        return 0.0
    hours, minutes, secs = int(parts[0]), int(parts[1]), float(parts[2])
    return hours * 3600.0 + minutes * 60.0 + secs


def parse_ass_lines(ass_path: Path) -> list[tuple[float, float, str]]:
    rows: list[tuple[float, float, str]] = []
    try:
        content = ass_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return rows
    for raw in content.splitlines():
        match = ASS_DIALOGUE_RE.match(raw)
        if not match:
            continue
        start_s = _parse_ass_time(match.group(1))
        end_s = _parse_ass_time(match.group(2))
        text = match.group(3).replace(r"\N", " ").replace(r"\n", " ").replace(r"\h", " ")
        text = ASS_OVERRIDE_RE.sub("", text)
        text = " ".join(text.split())
        if text:
            rows.append((start_s, end_s, text))
    return rows
