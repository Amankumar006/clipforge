"""Validate fresh and cached transcription responses identically."""

import math

from app.models import Segment, Transcript, Word


def parse_transcript(payload: dict, offset: float, end: float, *, require_words: bool) -> Transcript:
    if not isinstance(payload, dict) or not ("segments" in payload or "text" in payload):
        raise ValueError("Missing transcript")
    if not math.isfinite(offset) or not math.isfinite(end) or end <= offset:
        raise ValueError("Invalid transcript interval")

    def rows(key, field, model):
        items = payload.get(key, [])
        if not isinstance(items, list):
            raise ValueError(f"Invalid {key}")
        result = []
        for row in items:
            if not isinstance(row, dict) or not isinstance(row.get(field), str):
                raise ValueError(f"Malformed {field}")
            text = row[field].strip()
            if not text and key == "segments":
                continue
            start, stop = row.get("start"), row.get("end")
            if (
                not text
                or any(type(t) not in (float, int) or not 0 <= t < 1e10 for t in (start, stop))
                or stop <= start
                or (result and round(offset + start, 3) < result[-1].start)
            ):
                raise ValueError(f"Invalid {field} timestamps")
            result.append(model(round(offset + start, 3), round(offset + stop, 3), text))
        return result

    segments = rows("segments", "text", Segment)
    words = rows("words", "word", Word)
    text = payload.get("text", "")
    if not isinstance(text, str):
        raise ValueError("Invalid transcript text")
    if not segments and text.strip():
        segments.append(Segment(offset, end, text.strip()))
    if require_words and segments and not words:
        raise ValueError("Speech detected without word timestamps required for captions")
    return Transcript(segments, words)
