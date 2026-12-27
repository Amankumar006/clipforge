"""Sequential vertical 1080x1920 clip rendering via FFmpeg with smart framing and ASS captions."""
from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from app.config import Settings
from app.models import RankedClip, Word
from app.services.captions import generate_ass_file, refine_clip_end
from app.services.framing import (
    analyze_clip_framing,
    blur_branch_filter,
    build_framing_filter,
)
from app.services.library import clip_url, identity, stage_export
from app.utils.ffmpeg import encode_video, resolve_ffmpeg

VERTICAL_FILTER = (
    "crop='min(iw,ih*9/16)':ih,"
    "scale=1080:1920:force_original_aspect_ratio=decrease,"
    "pad=1080:1920:(ow-iw)/2:(oh-ih)/2"
)


def render_clips(
    source_path: Path,
    picks: list[RankedClip],
    output_dir: Path,
    job_id: str,
    settings: Settings,
    *,
    framing: str | None = None,
    video_id: str | None = None,
    words: list[Word] | None = None,
    captions_enabled: bool | None = None,
    smart_framing_enabled: bool | None = None,
    caption_corrections: dict[str, str] | None = None,
    source_duration: float | None = None,
    on_stage: Callable[[str], None] | None = None,
    on_clip: Callable[[dict], None] | None = None,
    clip_timings: list[dict] | None = None,
) -> list[dict]:
    """Render selected clips strictly one at a time using the configured encoder."""
    use_captions = settings.captions_enabled if captions_enabled is None else captions_enabled
    use_smart_framing = settings.smart_framing if smart_framing_enabled is None else smart_framing_enabled
    mode = framing or ('smart' if use_smart_framing else 'center')
    ffmpeg_bin = resolve_ffmpeg(preferred_path=settings.ffmpeg_path, require_libass=use_captions)
    output_dir.mkdir(parents=True, exist_ok=True)
    rendered: list[dict] = []
    total = len(picks)
    abs_source = source_path.resolve()

    for idx, clip in enumerate(picks, 1):
        name = f"clip{idx}.mp4"
        if (output_dir / name).exists():
            raise FileExistsError(f"Clip already exists: {name}")
        clip_start = clip.start
        clip_end, max_word_idx = refine_clip_end(
            words, clip_start, clip.end, video_duration=source_duration,
            max_drift=min(2.0, settings.max_snap_drift_seconds),
        )
        if not 5 <= clip_end - clip_start <= 90:
            raise ValueError("Final clip duration must be between 5 and 90 seconds")
        ass_name: str | None = None
        run_cwd: Path | None = None
        if use_captions and words:
            ass_path = generate_ass_file(
                words,
                clip_start,
                clip_end,
                output_dir / f"clip{idx}.ass",
                settings,
                max_word_index=max_word_idx,
                corrections=caption_corrections,
            )
            if ass_path is not None:
                # Run with cwd=output_dir and bare filename so special chars in parent paths never break libass parsing.
                ass_name = ass_path.name
                run_cwd = output_dir

        is_complex = False
        analyze_s = 0.0
        plan_summary: dict | None = None
        if mode == "full":
            is_complex = True
            filter_spec = blur_branch_filter("0:v", "base" if ass_name else "v")
            if ass_name:
                filter_spec += f";[base]ass={ass_name}[v]"
        elif mode in {"smart", "speaker"}:
            if on_stage is not None:
                on_stage(f"Analyzing framing for clip {idx}/{total}")
            t_analyze = time.perf_counter()
            plan = analyze_clip_framing(abs_source, clip_start, clip_end, settings, ffmpeg_bin,
                                        follow_speaker=mode == "speaker")
            analyze_s = time.perf_counter() - t_analyze
            plan_summary = plan.summary()
            filter_spec, is_complex = build_framing_filter(plan, ass_filename=ass_name)
            print(
                f"[{job_id}] Clip {idx}/{total} framing analyzed in {analyze_s:.2f}s: "
                f"{len(plan.shots)} shot(s), {plan.face_frames}/{plan.sample_count} face frames, "
                f"{plan.scene_cuts} cut(s)",
                flush=True,
            )
        else:
            filter_spec = f"{VERTICAL_FILTER},ass={ass_name}" if ass_name else VERTICAL_FILTER

        if on_stage is not None:
            on_stage(f"Rendering clip {idx}/{total} with FFmpeg")

        cmd = [
            ffmpeg_bin,
            "-y",
            "-ss",
            str(clip_start),
            "-i",
            str(abs_source),
            "-t",
            str(round(clip_end - clip_start, 3)),
        ]
        if is_complex:
            cmd.extend(["-filter_complex", filter_spec, "-map", "[v]", "-map", "0:a?"])
        else:
            cmd.extend(["-vf", filter_spec])
        cmd.extend(["-c:a", "aac"])
        t_encode = time.perf_counter()
        item = {
            "title": clip.title, "start": clip_start, "end": clip_end,
            "score": clip.score, "reason": clip.reason, "job_id": job_id, "filename": name,
            "file_url": clip_url(settings, job_id, name),
        }
        if clip.score_parts:
            item["score_parts"] = clip.score_parts
        meta = {**item, "origin": name, "video_id": video_id, "framing": mode,
                "source_identity": identity(abs_source.stat()), "captions": ass_name}
        if words and not ass_name:
            # Keep actual cut context even when the user disables burned-in captions.
            spoken = [w for i, w in enumerate(words) if clip_start <= w.start < clip_end
                      and (max_word_idx is None or i <= max_word_idx)]
            meta["transcript"] = " ".join(w.word for w in spoken)
            meta["opening"] = " ".join(w.word for w in spoken if w.start < clip_start + 3)
        with stage_export(output_dir / name, meta) as staged:
            encode_video(cmd, staged, settings, cwd=run_cwd)
        encode_s = time.perf_counter() - t_encode
        if clip_timings is not None:
            clip_timings.append({
                "clip": name,
                "start": clip_start,
                "end": clip_end,
                "analyze_s": round(analyze_s, 3),
                "encode_s": round(encode_s, 3),
                "total_s": round(analyze_s + encode_s, 3),
                "framing": plan_summary,
            })
        rendered.append(item)
        if on_clip is not None:
            on_clip(item)

    return rendered
