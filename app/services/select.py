"""Clip selection: overlapping transcript chunks, sentence snapping, dedup, and single ranked call."""
from __future__ import annotations

import json
import math
from collections.abc import Callable
from pathlib import Path

from app.config import Settings
from app.models import ClipCandidate, RankedClip, Segment, Sentence, TranscriptChunk
from app.utils.cache import write_json_atomic
from app.utils.groq_client import GroqAPIError, GroqClient, StatusCallback
from app.utils.text import sentence_end as segment_ends_sentence


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) / 3.0) if text else 0


def single_line(text: object, fallback: str = "") -> str:
    cleaned = " ".join(str(text or "").split())
    return cleaned or fallback


def build_sentences(segments: list[Segment]) -> list[Sentence]:
    sentences: list[Sentence] = []
    cur_start: float | None = None
    cur_end = 0.0
    cur_parts: list[str] = []

    for i, seg in enumerate(segments):
        text = seg.text.strip()
        if not text:
            continue
        if cur_start is None:
            cur_start = seg.start
        cur_end = seg.end
        cur_parts.append(text)

        next_gap = (segments[i + 1].start - seg.end) if i + 1 < len(segments) else float("inf")
        if segment_ends_sentence(text) or next_gap >= 1.5 or i + 1 == len(segments):
            sentences.append(Sentence(start=cur_start, end=cur_end, text=" ".join(cur_parts)))
            cur_start = None
            cur_parts = []
    return sentences


def _snap_bounds(
    raw_start: float,
    raw_end: float,
    boundaries: list[Sentence] | list[Segment],
    video_duration: float,
    max_drift: float,
) -> tuple[float, float, bool, bool] | None:
    if not boundaries:
        return None
    start_candidates = [b.start for b in boundaries if b.start < raw_end]
    best_start = min(start_candidates, key=lambda t: abs(t - raw_start), default=None)
    start_hit = best_start is not None and abs(best_start - raw_start) <= max_drift
    snapped_start = best_start if start_hit else raw_start

    end_candidates = [b.end for b in boundaries if b.end > snapped_start]
    best_end = min(end_candidates, key=lambda t: abs(t - raw_end), default=None)
    end_hit = best_end is not None and abs(best_end - raw_end) <= max_drift
    snapped_end = best_end if end_hit else raw_end

    snapped_start = max(0.0, min(video_duration, snapped_start))
    snapped_end = max(0.0, min(video_duration, snapped_end))
    if snapped_end <= snapped_start:
        return None
    return round(snapped_start, 3), round(snapped_end, 3), start_hit, end_hit


def snap_to_sentence_boundaries(
    raw_start: float,
    raw_end: float,
    sentences: list[Sentence],
    segments: list[Segment],
    video_duration: float,
    max_drift: float = 15.0,
) -> tuple[float, float, str]:
    snapped = _snap_bounds(raw_start, raw_end, sentences, video_duration, max_drift)
    if snapped:
        s_start, s_end, start_hit, end_hit = snapped
        if start_hit and end_hit and 5.0 <= s_end - s_start <= 90.0:
            return s_start, s_end, "sentence"
        seg_fallback = _snap_bounds(
            s_start if start_hit else raw_start,
            s_end if end_hit else raw_end,
            segments,
            video_duration,
            10.0,
        )
        if seg_fallback:
            f_start = s_start if start_hit else seg_fallback[0]
            f_end = s_end if end_hit else seg_fallback[1]
            if 5.0 <= f_end - f_start <= 90.0 and (start_hit or end_hit or seg_fallback[2] or seg_fallback[3]):
                mode = "sentence+segment" if (start_hit or end_hit) else "segment_fallback"
                return f_start, f_end, mode

    seg_snapped = _snap_bounds(raw_start, raw_end, segments, video_duration, 10.0)
    if seg_snapped and 5.0 <= seg_snapped[1] - seg_snapped[0] <= 90.0 and (seg_snapped[2] or seg_snapped[3]):
        return seg_snapped[0], seg_snapped[1], "segment_fallback"

    return (
        round(max(0.0, min(video_duration, raw_start)), 3),
        round(max(0.0, min(video_duration, raw_end)), 3),
        "unmatched",
    )


def _format_segment_line(seg: Segment) -> str:
    return f"[{seg.start:.1f}-{seg.end:.1f}] {seg.text}\n"


def chunk_transcript_with_overlap(
    segments: list[Segment],
    chunk_seconds: float,
    overlap_seconds: float,
    max_chunk_tokens: int,
) -> list[TranscriptChunk]:
    if not segments:
        return []
    prompt_overhead = 200
    text_budget = max_chunk_tokens - prompt_overhead
    parts = []
    for seg in segments:
        size = text_budget * 3 - len(_format_segment_line(Segment(seg.end, seg.end, "")))
        if size < 1:
            raise ValueError("Chunk budget is too small for timestamps")
        if len(seg.text) <= size:
            parts.append(seg)
            continue
        step = (seg.end - seg.start) / len(seg.text)
        for start in range(0, len(seg.text), size):
            stop = min(start + size, len(seg.text))
            parts.append(Segment(seg.start + start * step, seg.start + stop * step, seg.text[start:stop]))
    segments = parts

    chunks: list[TranscriptChunk] = []
    window_start = segments[0].start
    last_video_end = segments[-1].end
    first_idx = 0
    n = len(segments)

    while first_idx < n:
        if segments[first_idx].end <= window_start:
            first_idx += 1
            continue
        if segments[first_idx].start > window_start:
            window_start = segments[first_idx].start

        window_end = window_start + chunk_seconds
        selected: list[Segment] = []
        tokens = 0
        last_idx = first_idx

        for idx in range(first_idx, n):
            seg = segments[idx]
            if seg.start >= window_end and selected:
                break
            if seg.end <= window_start:
                continue
            line_tokens = estimate_tokens(_format_segment_line(seg))
            if selected and tokens + line_tokens > text_budget:
                break
            selected.append(seg)
            tokens += line_tokens
            last_idx = idx

        if not selected:
            break

        actual_start = selected[0].start
        actual_end = selected[-1].end
        text = "".join(_format_segment_line(seg) for seg in selected)
        chunks.append(
            TranscriptChunk(
                index=len(chunks) + 1,
                start=round(actual_start, 3),
                end=round(actual_end, 3),
                estimated_tokens=estimate_tokens(text) + prompt_overhead,
                text=text,
            )
        )

        if last_idx >= n - 1 or actual_end >= last_video_end:
            break

        next_start = min(actual_end, max(actual_start + 1.0, actual_end - overlap_seconds))
        next_idx = first_idx + 1
        while next_idx < n and segments[next_idx].end <= next_start:
            next_idx += 1
        first_idx = next_idx if next_idx > first_idx else first_idx + 1
        window_start = next_start

    return chunks


def extract_excerpt(segments: list[Segment], start: float, end: float) -> str:
    return " ".join(seg.text for seg in segments if seg.end > start and seg.start < end).strip()


def truncate_head_tail(text: str, max_chars: int) -> str:
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    if max_chars < 20:
        return text[:max_chars].rstrip()
    head_len = int((max_chars - 5) * 0.6)
    tail_len = max(0, max_chars - 5 - head_len)
    return f"{text[:head_len].rstrip()} ... {text[-tail_len:].lstrip()}"


def overlap_ratio(a: ClipCandidate, b: ClipCandidate) -> float:
    a_s, a_e = a.start if a.start is not None else a.raw_start, a.end if a.end is not None else a.raw_end
    b_s, b_e = b.start if b.start is not None else b.raw_start, b.end if b.end is not None else b.raw_end
    overlap = min(a_e, b_e) - max(a_s, b_s)
    if overlap <= 0:
        return 0.0
    shorter = min(a_e - a_s, b_e - b_s)
    return (overlap / shorter) if shorter > 0 else 0.0


def build_ranking_prompt(
    survivors: list[ClipCandidate],
    top_clips: int,
    max_prompt_tokens: int,
) -> tuple[str, int, int]:
    """Build ONE ranking prompt containing all survivors within max_prompt_tokens."""
    target_count = min(top_clips, len(survivors))
    header = (
        "Below are candidate short-clip moments extracted from a single video.\n"
        f"Rank all candidates and pick the top {target_count} strongest, most self-contained clips overall.\n"
        "Return each chosen clip's exact integer id, a punchy title, a score from 0-100, and a single concise one-line reason.\n"
        'Reply with JSON only: {"clips":[{"id":int,"title":str,"score":0-100,"reason":str}]}\n\n'
    )

    def render(items: list[dict]) -> str:
        return header + json.dumps(items, ensure_ascii=False, separators=(",", ":"))

    full_items = [
        {
            "id": s.id,
            "title": s.title,
            "start": s.start,
            "end": s.end,
            "duration": round(s.duration, 1),
            "chunk_score": s.score,
            "reason": s.reason,
            "excerpt": s.excerpt,
        }
        for s in survivors
    ]
    prompt = render(full_items)
    tokens = estimate_tokens(prompt)
    if tokens <= max_prompt_tokens:
        return prompt, 0, tokens

    base_items = [
        {
            "id": s.id,
            "title": s.title,
            "start": s.start,
            "end": s.end,
            "duration": round(s.duration, 1),
            "score": s.score,
            "excerpt": "",
        }
        for s in survivors
    ]
    max_chars = int(max_prompt_tokens * 3.0)
    per_excerpt = (max_chars - len(render(base_items))) // max(1, len(survivors))
    if per_excerpt >= 24:
        compacted = [
            {**item, "excerpt": truncate_head_tail(s.excerpt, per_excerpt)}
            for item, s in zip(base_items, survivors)
        ]
        prompt = render(compacted)
        tokens = estimate_tokens(prompt)
        if tokens <= max_prompt_tokens:
            return prompt, 1, tokens

    compact_items = [
        {
            "id": s.id,
            "title": s.title[:80],
            "start": s.start,
            "end": s.end,
            "score": s.score,
            "reason": single_line(s.reason)[:120],
        }
        for s in survivors
    ]
    prompt = render(compact_items)
    tokens = estimate_tokens(prompt)
    if tokens <= max_prompt_tokens:
        return prompt, 2, tokens

    minimal_items = [
        {"id": s.id, "t": s.title[:40], "s": s.start, "e": s.end, "k": s.score}
        for s in survivors
    ]
    prompt = render(minimal_items)
    if estimate_tokens(prompt) > max_prompt_tokens:
        for width in (20, 8, 0):
            for item in minimal_items:
                item["t"] = item["t"][:width]
            prompt = render(minimal_items)
            if estimate_tokens(prompt) <= max_prompt_tokens:
                break
        else:
            raise GroqAPIError("Ranking budget too small for all candidates")
    return prompt, 3, estimate_tokens(prompt)


def _rank_survivors(
    survivors: list[ClipCandidate],
    settings: Settings,
    groq: GroqClient,
    *,
    on_stage: Callable[[str], None] | None,
    on_status: StatusCallback | None,
) -> tuple[list[RankedClip], dict]:
    if not survivors:
        return [], {"skipped": True, "reason": "no_survivors"}

    if on_stage is not None:
        on_stage(f"Ranking {len(survivors)} candidate clip(s) with Groq")
    prompt, compaction_level, est_tokens = build_ranking_prompt(
        survivors, settings.top_clips, settings.max_rank_prompt_tokens
    )
    raw_response = groq.chat_json(
        prompt,
        max_completion_tokens=settings.rank_completion_reserve,
        on_status=on_status,
    )
    ranked_raw = raw_response.get("clips", [])
    if not isinstance(ranked_raw, list):
        raise GroqAPIError("Groq ranking call returned a non-list 'clips' field.")

    by_id = {s.id: s for s in survivors if s.id is not None}
    seen_ids: set[int] = set()
    selected: list[RankedClip] = []
    target_count = min(settings.top_clips, len(survivors))

    for entry in ranked_raw:
        if not isinstance(entry, dict):
            continue
        try:
            cid = int(entry["id"])
        except (KeyError, TypeError, ValueError):
            continue
        if cid not in by_id or cid in seen_ids:
            continue
        seen_ids.add(cid)
        base = by_id[cid]
        assert base.start is not None and base.end is not None
        try:
            score = float(entry.get("score", base.score))
        except (TypeError, ValueError):
            score = base.score
        selected.append(
            RankedClip(
                id=cid,
                title=single_line(entry.get("title"), base.title),
                start=base.start,
                end=base.end,
                score=score,
                reason=single_line(entry.get("reason"), base.reason or f"Strong standalone moment ({base.title})"),
                rank_source="llm",
            )
        )
        if len(selected) == target_count:
            break

    if len(selected) < target_count:
        for base in survivors:
            if base.id is None or base.id in seen_ids:
                continue
            assert base.start is not None and base.end is not None
            selected.append(
                RankedClip(
                    id=base.id,
                    title=base.title,
                    start=base.start,
                    end=base.end,
                    score=base.score,
                    reason=single_line(base.reason, f"High-scoring candidate ({base.title})"),
                    rank_source="fallback",
                )
            )
            seen_ids.add(base.id)
            if len(selected) == target_count:
                break

    meta = {
        "compaction_level": compaction_level,
        "estimated_prompt_tokens": est_tokens,
        "token_limit": settings.max_rank_prompt_tokens,
        "num_survivors": len(survivors),
        "raw_response": raw_response,
    }
    return selected, meta


def pick_clips(
    job_id: str,
    segments: list[Segment],
    video_duration: float,
    debug_path: Path,
    settings: Settings,
    groq: GroqClient,
    *,
    on_stage: Callable[[str], None] | None = None,
    on_status: StatusCallback | None = None,
) -> list[RankedClip]:
    chunks = chunk_transcript_with_overlap(
        segments,
        settings.clip_chunk_seconds,
        settings.clip_chunk_overlap_seconds,
        settings.max_chunk_prompt_tokens,
    )
    sentences = build_sentences(segments)
    debug_data: dict = {
        "job_id": job_id,
        "model": settings.groq_model,
        "video_duration": round(video_duration, 3),
        "chunk_config": {
            "chunk_seconds": settings.clip_chunk_seconds,
            "overlap_seconds": settings.clip_chunk_overlap_seconds,
            "candidates_per_chunk": settings.candidates_per_chunk,
            "top_clips": settings.top_clips,
            "max_chunk_tokens": settings.max_chunk_prompt_tokens,
            "max_rank_prompt_tokens": settings.max_rank_prompt_tokens,
            "tpm_limit": settings.groq_tpm_limit,
            "num_chunks": len(chunks),
        },
        "chunks": [],
        "raw_candidates": [],
        "snapped_candidates": [],
        "dropped_candidates": [],
        "survivors": [],
        "ranking_call": None,
        "selected": [],
    }

    try:
        snapped_pool: list[ClipCandidate] = []
        total = len(chunks)
        for chunk in chunks:
            if on_stage is not None:
                on_stage(f"Finding clips with Groq (chunk {chunk.index}/{total})")
            prompt = (
                "Below is part of a video transcript. Each line is [start-end in seconds] text.\n"
                f"Pick up to {settings.candidates_per_chunk} self-contained moments, 20-60 seconds long, "
                "that would work as short clips.\n"
                "Start and end each clip cleanly on a complete thought.\n"
                'Reply with JSON only: {"clips":[{"title":str,"start":number,"end":number,"score":0-100,"reason":str}]}\n\n'
                + chunk.text
            )
            if estimate_tokens(prompt) > settings.max_chunk_prompt_tokens:
                raise GroqAPIError("Selection prompt exceeds the configured token budget")
            parsed = groq.chat_json(
                prompt,
                max_completion_tokens=settings.chunk_completion_reserve,
                on_status=on_status,
            )
            raw_clips = parsed.get("clips", [])
            if not isinstance(raw_clips, list):
                raise GroqAPIError("Groq clip selection returned a non-list 'clips' field.")

            chunk_valid: list[ClipCandidate] = []
            for raw in raw_clips:
                if not isinstance(raw, dict):
                    continue
                try:
                    raw_start = max(0.0, min(video_duration, float(raw["start"])))
                    raw_end = max(0.0, min(video_duration, float(raw["end"])))
                    score = float(raw.get("score", 0))
                except (KeyError, TypeError, ValueError):
                    continue
                if raw_end <= raw_start:
                    continue
                cand = ClipCandidate(
                    chunk_index=chunk.index,
                    title=single_line(raw.get("title"), "Untitled clip"),
                    raw_start=round(raw_start, 3),
                    raw_end=round(raw_end, 3),
                    score=score,
                    reason=single_line(raw.get("reason", "")),
                )
                debug_data["raw_candidates"].append(cand.to_dict())
                chunk_valid.append(cand)

            chunk_valid.sort(key=lambda c: c.score, reverse=True)
            for extra in chunk_valid[settings.candidates_per_chunk:]:
                debug_data["dropped_candidates"].append({**extra.to_dict(), "drop_reason": "chunk_cap"})
            kept = chunk_valid[:settings.candidates_per_chunk]

            debug_data["chunks"].append({
                "index": chunk.index,
                "start": chunk.start,
                "end": chunk.end,
                "estimated_tokens": chunk.estimated_tokens,
                "raw_returned": len(raw_clips),
                "candidates_kept": len(kept),
            })

            for cand in kept:
                s_start, s_end, snap_mode = snap_to_sentence_boundaries(
                    cand.raw_start, cand.raw_end, sentences, segments, video_duration, settings.max_snap_drift_seconds
                )
                cand.start = s_start
                cand.end = s_end
                cand.snap_mode = snap_mode
                if 5.0 <= cand.duration <= 90.0:
                    cand.excerpt = extract_excerpt(segments, s_start, s_end)
                    snapped_pool.append(cand)
                    debug_data["snapped_candidates"].append(cand.to_dict())
                else:
                    debug_data["dropped_candidates"].append({**cand.to_dict(), "drop_reason": "duration_out_of_range"})

        snapped_pool.sort(key=lambda c: c.score, reverse=True)
        survivors: list[ClipCandidate] = []
        for cand in snapped_pool:
            clash = next((kept for kept in survivors if overlap_ratio(cand, kept) > 0.5), None)
            if clash is not None:
                debug_data["dropped_candidates"].append({
                    **cand.to_dict(),
                    "drop_reason": "overlap_gt_50pct",
                    "overlap_ratio": round(overlap_ratio(cand, clash), 3),
                    "overlapped_with_id": clash.id,
                })
                continue
            cand.id = len(survivors)
            survivors.append(cand)
        debug_data["survivors"] = [s.to_dict() for s in survivors]

        selected, ranking_meta = _rank_survivors(
            survivors, settings, groq, on_stage=on_stage, on_status=on_status
        )
        debug_data["ranking_call"] = ranking_meta
        debug_data["selected"] = [c.to_dict() for c in selected]
        return selected
    finally:
        write_json_atomic(debug_path, debug_data)
