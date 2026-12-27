"""Find bounded, distinct highlights from local speech timings without a remote ranker."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from app.models import RankedClip, Transcript, Word
from app.utils.cache import write_json_atomic
from app.utils.text import sentence_end, text_key

# The timing and diversity signals also work for speech outside these vocabularies.
HOOKS = {"why", "how", "what", "when", "imagine", "secret", "mistake", "never",
         "क्या", "कैसे", "क्यों", "कभी", "गलती", "सोचिए"}
EVIDENCE = {"example", "because", "instead", "but", "result", "first", "therefore",
            "क्योंकि", "लेकिन", "उदाहरण", "इसलिए", "पहले", "नतीजा"}
FILLERS = {"um", "uh", "erm", "hmm", "umm", "अं", "उम"}


@dataclass(frozen=True)
class Phrase:
    start: float
    end: float
    text: str
    spoken: float


def phrases(words: list[Word]) -> list[Phrase]:
    """Use Whisper word boundaries even when a segment spans multiple sentences."""
    result = []
    group = []
    spoken = 0.0
    for i, word in enumerate(words):
        spoken += max(0.0, word.end - max(word.start, group[-1].end if group else word.start))
        group.append(word)
        if (sentence_end(word.word) or i + 1 == len(words) or words[i + 1].start - word.end >= 1.0
                or word.end - group[0].start >= 12 or len(group) >= 60):
            result.append(Phrase(group[0].start, word.end, " ".join(w.word for w in group), spoken))
            group, spoken = [], 0.0
    return result


def _score(group: list[Phrase], length: float) -> tuple[dict[str, int], str, set[str]] | None:
    tokens = text_key(" ".join(row.text for row in group)).split()
    if not tokens:
        return None
    distinct = set(tokens) - FILLERS
    diversity = len(distinct) / len(tokens)
    coverage = min(1.0, sum(row.spoken for row in group) / length)
    if len(distinct) < 3 or diversity < 0.18 or coverage < 0.35:
        return None
    question = bool(re.search(r"[?？]", group[0].text))
    hook = bool(HOOKS.intersection(tokens[:6]))
    example = bool(EVIDENCE.intersection(distinct))
    numeric = any(any(c.isdigit() for c in token) for token in distinct)
    complete = sentence_end(group[-1].text)
    pace = len(tokens) / length
    # Each signal is worth at most 25. A short but complete answer can still score well.
    parts = {
        "Opening": 8 + (12 if question else 8 if hook else 0) + 5 * (group[0].end - group[0].start <= 6),
        "Detail": round(12 * min(1, diversity / 0.75)) + 7 * example + 6 * numeric,
        "Pacing": round(15 * coverage + 10 * max(0, 1 - abs(pace - 2.7) / 2.7)),
        "Finish": 11 * complete + 7 * (len(group) > 1) + round(7 * min(1, length / 14, 40 / length)),
    }
    reasons = []
    if question:
        reasons.append("Question opening")
    elif hook:
        reasons.append("Direct opening")
    if example or numeric:
        reasons.append("Specific detail")
    if complete:
        reasons.append("Complete ending")
    reasons.append(f"{round(coverage * 100)}% speech coverage")
    return parts, " · ".join(reasons), distinct


def local_highlights(transcript: Transcript, duration: float, debug_path: Path, limit: int) -> list[RankedClip]:
    rows = phrases(transcript.words)
    candidates = []
    for i, first in enumerate(rows):
        start = max(0.0, first.start - 0.08)
        for j in range(i, min(i + 20, len(rows))):
            last = rows[j]
            if j > i and last.start - rows[j - 1].end > 2.0:
                break
            next_start = rows[j + 1].start if j + 1 < len(rows) else duration
            end = min(duration, last.end + 0.25, max(last.end, next_start - 0.08))
            length = end - start
            if length > 60:
                break
            if length < 5:
                continue
            scored = _score(rows[i:j + 1], length)
            if scored is None:
                continue
            parts, reason, distinct = scored
            title = first.text if len(first.text) <= 78 else first.text[:75].rsplit(" ", 1)[0] + "…"
            pick = RankedClip(len(candidates), title, round(start, 3), round(end, 3),
                              sum(parts.values()), reason, "local", parts)
            candidates.append((pick, distinct))
    candidates.sort(key=lambda item: (-item[0].score, item[0].start, item[0].end))
    chosen: list[tuple[RankedClip, set[str]]] = []
    for pick, tokens in candidates:
        if len(chosen) >= limit:
            break
        if any(
            (pick.start < prev.end and prev.start < pick.end)
            or len(tokens & seen) / len(tokens | seen) >= 0.72
            for prev, seen in chosen
        ):
            continue
        chosen.append((pick, tokens))
    output = [pick for pick, _ in chosen]
    write_json_atomic(debug_path, {
        "mode": "local", "candidate_count": len(candidates),
        "selected": [{**pick.to_dict(), "excerpt": " ".join(
            row.text for row in rows if row.start >= pick.start and row.end <= pick.end + 0.05
        )} for pick in output],
    })
    return output
