"""Local 9:16 smart framing: 2 FPS face tracking, smoothing, scene cuts, and blur fallback."""
from __future__ import annotations

import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from app.config import Settings
from app.services.pauses import audio_levels
from app.services.speaker import SpeakerTracker
from app.utils.ffmpeg import _read_tail, ffmpeg_lock, probe_video_dimensions

SAMPLE_TIMEOUT = 120.0
OUT_W = 1080
OUT_H = 1920
TARGET_ASPECT = 9.0 / 16.0

DETECT_WIDTH = 640
MIN_FACE_CONF = 0.60
MIN_FACE_WIDTH_RATIO = 0.03
MIN_FACE_HEIGHT_RATIO = 0.05
CONTINUITY_BONUS = 1.25
CONTINUITY_MAX_DIST_RATIO = 0.25

SCENE_HIST_CORR_THRESHOLD = 0.55
SCENE_MAD_THRESHOLD = 22.0
SCENE_HARD_MAD_THRESHOLD = 48.0

DEADZONE_RATIO = 0.04
SMOOTH_ALPHA = 0.22
MAX_PAN_SPEED_RATIO = 0.35  # fraction of crop_w per second
SIMPLIFY_TOLERANCE_PX = 4.0

MIN_SHOT_FACE_PRESENCE = 0.35
TOP_EDGE_CLIP_RATIO = 0.025     # face bbox top within 2.5% of source height -> head cut off in source
BOTTOM_EDGE_CLIP_RATIO = 0.985
MIN_SUBSHOT_BLUR_FRAMES = 2     # >= 1.0s at 2 FPS of no-face/edge-clipped -> switch to blur fallback
CUT_JUMP_X_RATIO = 0.20         # large horizontal jump + scale change signals hidden camera cut
CUT_AREA_CHANGE_RATIO = 1.9


@dataclass(frozen=True)
class FrameSample:
    index: int
    time_s: float
    center_x: float | None  # in source pixels
    confidence: float
    scene_cut: bool
    face_y_norm: float | None = None
    face_h_norm: float | None = None
    face_area_norm: float | None = None
    edge_clipped: bool = False

    @property
    def reliable_for_crop(self) -> bool:
        return self.center_x is not None and not self.edge_clipped


@dataclass(frozen=True)
class ShotPlan:
    mode: str  # "crop" or "blur"
    start_s: float
    end_s: float
    keyframes: list[tuple[float, float]]  # (time_s, crop_x) for "crop" shots


@dataclass(frozen=True)
class FramingPlan:
    src_w: int
    src_h: int
    crop_w: int
    crop_h: int
    duration: float
    shots: list[ShotPlan]
    sample_count: int
    scene_cuts: int
    face_frames: int

    def summary(self) -> dict:
        return {
            "source": f"{self.src_w}x{self.src_h}",
            "crop": f"{self.crop_w}x{self.crop_h}",
            "samples": self.sample_count,
            "face_frames": self.face_frames,
            "scene_cuts": self.scene_cuts,
            "shots": [
                {
                    "mode": s.mode,
                    "start_s": round(s.start_s, 3),
                    "end_s": round(s.end_s, 3),
                    "keyframes": len(s.keyframes),
                    "crop_x_range": (
                        [round(min(x for _, x in s.keyframes), 1), round(max(x for _, x in s.keyframes), 1)]
                        if s.keyframes else None
                    ),
                }
                for s in self.shots
            ],
        }


def _even_dim(value: float, maximum: int) -> int:
    rounded = max(2, int(round(value)))
    if rounded % 2:
        rounded -= 1
    return min(maximum if maximum % 2 == 0 else maximum - 1, max(2, rounded))


def _clamp(val: float, low: float, high: float) -> float:
    return max(low, min(high, val))


def _frame_signature(bgr_frame: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    small = cv2.resize(bgr_frame, (64, 36), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [16, 16], [0, 180, 0, 256])
    cv2.normalize(hist, hist, 0.0, 1.0, cv2.NORM_MINMAX)
    return gray, hist


def is_scene_cut(
    prev_sig: tuple[np.ndarray, np.ndarray],
    curr_sig: tuple[np.ndarray, np.ndarray],
) -> bool:
    prev_gray, prev_hist = prev_sig
    curr_gray, curr_hist = curr_sig
    mad = float(np.mean(np.abs(curr_gray.astype(np.float32) - prev_gray.astype(np.float32))))
    if mad >= SCENE_HARD_MAD_THRESHOLD:
        return True
    corr = float(cv2.compareHist(prev_hist, curr_hist, cv2.HISTCMP_CORREL))
    return corr < SCENE_HIST_CORR_THRESHOLD and mad >= SCENE_MAD_THRESHOLD


def _pick_main_face(
    detections: np.ndarray | None,
    frame_w: int,
    frame_h: int,
    prev_center_x_norm: float | None,
) -> tuple[float | None, float, float | None, float | None, float | None, bool]:
    if detections is None or len(detections) == 0:
        return None, 0.0, None, None, None, False
    best_score = -1.0
    best_cx_norm: float | None = None
    best_conf = 0.0
    best_y_norm: float | None = None
    best_h_norm: float | None = None
    best_area_norm: float | None = None
    best_clipped = False

    for row in detections:
        x, y, w, h = float(row[0]), float(row[1]), float(row[2]), float(row[3])
        conf = float(row[14])
        if conf < MIN_FACE_CONF:
            continue
        if w < frame_w * MIN_FACE_WIDTH_RATIO or h < frame_h * MIN_FACE_HEIGHT_RATIO:
            continue
        cx_norm = _clamp((x + w * 0.5) / frame_w, 0.0, 1.0)
        y_norm = y / frame_h
        h_norm = h / frame_h
        area_norm = (w * h) / max(1.0, float(frame_w * frame_h))
        clipped = y_norm <= TOP_EDGE_CLIP_RATIO or (y + h) / frame_h >= BOTTOM_EDGE_CLIP_RATIO
        score = (w * h) * (conf * conf)
        if prev_center_x_norm is not None and abs(cx_norm - prev_center_x_norm) <= CONTINUITY_MAX_DIST_RATIO:
            score *= CONTINUITY_BONUS
        if score > best_score:
            best_score = score
            best_cx_norm = cx_norm
            best_conf = conf
            best_y_norm = y_norm
            best_h_norm = h_norm
            best_area_norm = area_norm
            best_clipped = clipped
    return best_cx_norm, best_conf, best_y_norm, best_h_norm, best_area_norm, best_clipped


def _sample_and_detect(
    source_path: Path,
    start: float,
    duration: float,
    src_w: int,
    src_h: int,
    sample_fps: float,
    model_path: Path,
    ffmpeg_bin: str,
    speaker: SpeakerTracker | None = None,
) -> list[FrameSample]:
    detect_w = _even_dim(min(DETECT_WIDTH, src_w), src_w)
    detect_h = _even_dim(detect_w * (src_h / src_w), src_h)
    frame_bytes = detect_w * detect_h * 3

    detector = cv2.FaceDetectorYN.create(
        str(model_path), "", (detect_w, detect_h), MIN_FACE_CONF, 0.3, 20
    )

    cmd = [
        ffmpeg_bin,
        "-v",
        "error",
        "-ss",
        str(start),
        "-i",
        str(source_path),
        "-t",
        str(round(duration, 3)),
        "-vf",
        f"fps={sample_fps:g},scale={detect_w}:{detect_h}",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "pipe:1",
    ]

    samples: list[FrameSample] = []
    prev_sig: tuple[np.ndarray, np.ndarray] | None = None
    prev_cx_norm: float | None = None
    prev_area_norm: float | None = None
    buf = bytearray(frame_bytes)
    mv = memoryview(buf)

    with ffmpeg_lock, tempfile.TemporaryFile() as stderr_file:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            bufsize=0,
            stderr=stderr_file,
        )
        timed_out = threading.Event()

        def expire():
            timed_out.set()
            proc.kill()

        watchdog = threading.Timer(SAMPLE_TIMEOUT, expire)
        watchdog.start()
        assert proc.stdout is not None
        try:
            idx = 0
            while True:
                read_total = 0
                while read_total < frame_bytes:
                    n = proc.stdout.readinto(mv[read_total:])
                    if not n:
                        break
                    read_total += n
                if read_total < frame_bytes:
                    break
                frame = np.frombuffer(buf, dtype=np.uint8).reshape((detect_h, detect_w, 3))
                sig = _frame_signature(frame)
                cut = is_scene_cut(prev_sig, sig) if prev_sig is not None else False
                if cut:
                    prev_cx_norm = None
                    prev_area_norm = None
                prev_sig = sig

                _, detections = detector.detect(frame)
                cx_norm, conf, y_norm, h_norm, area_norm, clipped = _pick_main_face(
                    detections, detect_w, detect_h, prev_cx_norm
                )
                if speaker is not None:
                    if cut:
                        speaker.reset()
                    selected, switched = speaker.choose(
                        frame, detections, idx / sample_fps, cx_norm * detect_w if cx_norm is not None else None
                    )
                    if selected is not detections:
                        cx_norm, conf, y_norm, h_norm, area_norm, clipped = _pick_main_face(
                            selected, detect_w, detect_h, None
                        )
                    # Cut to a new speaker instead of slowly panning across the gap.
                    cut = cut or switched
                # Catch camera cuts on matching backgrounds (e.g., close-up -> wide blue-sky shot).
                if (
                    not cut
                    and prev_cx_norm is not None
                    and prev_area_norm is not None
                    and cx_norm is not None
                    and area_norm is not None
                ):
                    area_ratio = max(prev_area_norm, area_norm) / max(1e-6, min(prev_area_norm, area_norm))
                    if abs(cx_norm - prev_cx_norm) > CUT_JUMP_X_RATIO and area_ratio >= CUT_AREA_CHANGE_RATIO:
                        cut = True
                if cx_norm is not None:
                    prev_cx_norm = cx_norm
                    prev_area_norm = area_norm
                samples.append(
                    FrameSample(
                        index=idx,
                        time_s=idx / sample_fps,
                        center_x=(cx_norm * src_w) if cx_norm is not None else None,
                        confidence=conf,
                        scene_cut=cut,
                        face_y_norm=y_norm,
                        face_h_norm=h_norm,
                        face_area_norm=area_norm,
                        edge_clipped=clipped,
                    )
                )
                idx += 1
            proc.stdout.close()
            rc = proc.wait()
            if timed_out.is_set():
                raise TimeoutError("FFmpeg frame sampling timed out")
            if rc != 0:
                tail = _read_tail(stderr_file)
                raise RuntimeError(tail or f"ffmpeg frame sampling failed with exit code {rc}")
        except BaseException:
            proc.kill()
            proc.wait()
            raise
        finally:
            watchdog.cancel()
            watchdog.join()
            proc.stdout.close()

    return samples


def _fill_missing(values: list[float | None]) -> list[float]:
    filled: list[float | None] = list(values)
    last: float | None = None
    for i, v in enumerate(filled):
        if v is not None:
            last = v
        elif last is not None:
            filled[i] = last
    nxt: float | None = None
    for i in range(len(filled) - 1, -1, -1):
        v = filled[i]
        if v is not None:
            nxt = v
        elif nxt is not None:
            filled[i] = nxt
    return [v for v in filled if v is not None]


def _median_filter_3(values: list[float]) -> list[float]:
    if len(values) < 3:
        return list(values)
    out = [values[0]]
    for i in range(1, len(values) - 1):
        out.append(float(np.median(values[i - 1:i + 2])))
    out.append(values[-1])
    return out


def smooth_crop_track(
    times: list[float],
    targets: list[float],
    crop_w: int,
    max_x: float,
) -> list[tuple[float, float]]:
    """Apply median filter + deadzone + EMA + speed cap to avoid jitter and whipsaw."""
    if not times or not targets:
        return [(0.0, round(max_x * 0.5, 1))]
    filtered = _median_filter_3([_clamp(t, 0.0, max_x) for t in targets])
    deadzone = DEADZONE_RATIO * crop_w
    max_speed = MAX_PAN_SPEED_RATIO * crop_w

    current = filtered[0]
    track: list[tuple[float, float]] = [(times[0], round(current, 1))]
    for i in range(1, len(filtered)):
        dt = max(0.05, times[i] - times[i - 1])
        target = filtered[i]
        delta = target - current
        if abs(delta) >= deadzone:
            step = delta * SMOOTH_ALPHA
            max_step = max_speed * dt
            step = _clamp(step, -max_step, max_step)
            current = _clamp(current + step, 0.0, max_x)
        track.append((times[i], round(current, 1)))
    return track


def simplify_keyframes(
    points: list[tuple[float, float]],
    tolerance: float = SIMPLIFY_TOLERANCE_PX,
) -> list[tuple[float, float]]:
    """Drop intermediate points that stay within tolerance px of the linear segment."""
    if len(points) <= 2:
        return points
    kept = [points[0]]
    start_idx = 0
    for i in range(2, len(points)):
        t0, x0 = points[start_idx]
        t2, x2 = points[i]
        span = t2 - t0
        ok = True
        if span > 0:
            for j in range(start_idx + 1, i):
                tj, xj = points[j]
                interp = x0 + (x2 - x0) * ((tj - t0) / span)
                if abs(xj - interp) > tolerance:
                    ok = False
                    break
        if not ok:
            kept.append(points[i - 1])
            start_idx = i - 1
    kept.append(points[-1])
    return kept


def _split_unreliable_subshots(group: list[FrameSample], min_frames: int = MIN_SUBSHOT_BLUR_FRAMES) -> list[tuple[bool, list[FrameSample]]]:
    """Within a shot, split out sustained (>=1s) no-face or edge-clipped runs into blur fallback."""
    n = len(group)
    is_bad = [not s.reliable_for_crop for s in group]
    # Mark contiguous bad runs of length >= MIN_SUBSHOT_BLUR_FRAMES (or any clipped edge adjacent to bad frames).
    blur_mask = [False] * n
    i = 0
    while i < n:
        if not is_bad[i]:
            i += 1
            continue
        j = i
        while j < n and is_bad[j]:
            j += 1
        if (j - i) >= min_frames or any(group[k].edge_clipped for k in range(i, j)):
            for k in range(i, j):
                blur_mask[k] = True
        i = j

    subshots: list[tuple[bool, list[FrameSample]]] = []
    for sample, force_blur in zip(group, blur_mask):
        if subshots and subshots[-1][0] == force_blur:
            subshots[-1][1].append(sample)
        else:
            subshots.append((force_blur, [sample]))
    return subshots


def _append_blur_shot(shots: list[ShotPlan], start_s: float, end_s: float) -> None:
    if end_s <= start_s:
        return
    if shots and shots[-1].mode == "blur":
        prev = shots[-1]
        shots[-1] = ShotPlan(mode="blur", start_s=prev.start_s, end_s=end_s, keyframes=[])
    else:
        shots.append(ShotPlan(mode="blur", start_s=start_s, end_s=end_s, keyframes=[]))


def plan_shots_from_samples(
    samples: list[FrameSample],
    src_w: int,
    src_h: int,
    duration: float,
    sample_fps: float,
) -> FramingPlan:
    crop_w = _even_dim(min(src_w, src_h * TARGET_ASPECT), src_w)
    crop_h = _even_dim(src_h, src_h)
    max_x = max(0.0, float(src_w - crop_w))

    if not samples:
        return FramingPlan(
            src_w=src_w,
            src_h=src_h,
            crop_w=crop_w,
            crop_h=crop_h,
            duration=duration,
            shots=[ShotPlan(mode="blur", start_s=0.0, end_s=duration, keyframes=[])],
            sample_count=0,
            scene_cuts=0,
            face_frames=0,
        )

    # Split into contiguous shots on detected scene cuts.
    groups: list[list[FrameSample]] = [[]]
    for sample in samples:
        if sample.scene_cut and groups[-1]:
            groups.append([])
        groups[-1].append(sample)

    half_step = 0.5 / sample_fps
    shots: list[ShotPlan] = []
    for g_idx, group in enumerate(groups):
        group_start = 0.0 if g_idx == 0 else max(0.0, group[0].time_s - half_step)
        group_end = duration if g_idx == len(groups) - 1 else min(duration, group[-1].time_s + half_step)
        if group_end <= group_start:
            continue

        good_hits = [s for s in group if s.reliable_for_crop]
        presence = len(good_hits) / len(group)
        if len(group) <= 2:
            group_has_face = any(s.confidence >= 0.75 for s in good_hits)
        else:
            group_has_face = len(good_hits) >= 2 and presence >= MIN_SHOT_FACE_PRESENCE

        if not group_has_face:
            _append_blur_shot(shots, group_start, group_end)
            continue

        subshots = _split_unreliable_subshots(group, max(2, round(sample_fps)))
        for sub_idx, (force_blur, sub_group) in enumerate(subshots):
            sub_start = group_start if sub_idx == 0 else max(group_start, sub_group[0].time_s - half_step)
            sub_end = group_end if sub_idx == len(subshots) - 1 else min(group_end, sub_group[-1].time_s + half_step)
            if sub_end <= sub_start:
                continue
            if force_blur or not any(s.reliable_for_crop for s in sub_group):
                _append_blur_shot(shots, sub_start, sub_end)
                continue

            filled_cx = _fill_missing([s.center_x if s.reliable_for_crop else None for s in sub_group])
            times = [s.time_s for s in sub_group]
            targets = [_clamp(cx - crop_w * 0.5, 0.0, max_x) for cx in filled_cx]
            smoothed = smooth_crop_track(times, targets, crop_w, max_x)
            if smoothed[0][0] > sub_start:
                smoothed.insert(0, (round(sub_start, 3), smoothed[0][1]))
            else:
                smoothed[0] = (round(sub_start, 3), smoothed[0][1])
            if smoothed[-1][0] < sub_end:
                smoothed.append((round(sub_end, 3), smoothed[-1][1]))
            else:
                smoothed[-1] = (round(sub_end, 3), smoothed[-1][1])
            keyframes = simplify_keyframes(smoothed)
            shots.append(ShotPlan(mode="crop", start_s=sub_start, end_s=sub_end, keyframes=keyframes))

    return FramingPlan(
        src_w=src_w,
        src_h=src_h,
        crop_w=crop_w,
        crop_h=crop_h,
        duration=duration,
        shots=shots,
        sample_count=len(samples),
        scene_cuts=max(0, len(groups) - 1),
        face_frames=sum(1 for s in samples if s.reliable_for_crop),
    )


def analyze_clip_framing(
    source_path: Path,
    clip_start: float,
    clip_end: float,
    settings: Settings,
    ffmpeg_bin: str,
    *, follow_speaker: bool = False,
) -> FramingPlan:
    duration = max(0.01, clip_end - clip_start)
    src_w, src_h = probe_video_dimensions(source_path, timeout=settings.ffprobe_timeout_seconds)

    # Already vertical (or narrower than 9:16): skip detection overhead.
    if (src_w / max(1, src_h)) <= TARGET_ASPECT + 0.02:
        return FramingPlan(
            src_w=src_w,
            src_h=src_h,
            crop_w=_even_dim(src_w, src_w),
            crop_h=_even_dim(src_h, src_h),
            duration=duration,
            shots=[ShotPlan(mode="crop", start_s=0.0, end_s=duration, keyframes=[(0.0, 0.0), (duration, 0.0)])],
            sample_count=0,
            scene_cuts=0,
            face_frames=0,
        )

    if not settings.face_model_path.is_file():
        raise RuntimeError(f"Face detection model not found: {settings.face_model_path}")

    fps = settings.face_sample_fps
    tracker = None
    if follow_speaker:
        levels = audio_levels(ffmpeg_bin, source_path, clip_start, duration)
        if levels.size:
            fps = max(6.0, fps)
            tracker = SpeakerTracker(levels, fps)
    samples = _sample_and_detect(
        source_path,
        clip_start,
        duration,
        src_w,
        src_h,
        fps,
        settings.face_model_path,
        ffmpeg_bin,
        tracker,
    )
    return plan_shots_from_samples(samples, src_w, src_h, duration, fps)


def _balanced_if_tree(segments: list[tuple[float, str]], default_expr: str) -> str:
    """Build a balanced binary if(lt(t,end),expr,rest) tree so nesting depth stays O(log N)."""
    if not segments:
        return default_expr
    if len(segments) == 1:
        return segments[0][1]
    mid = len(segments) // 2
    split_t = segments[mid - 1][0]
    left = _balanced_if_tree(segments[:mid], default_expr)
    right = _balanced_if_tree(segments[mid:], default_expr)
    return f"if(lt(t,{split_t:.3f}),{left},{right})"


def _keyframes_to_expr(keyframes: list[tuple[float, float]]) -> str:
    if not keyframes:
        return "0"
    if len(keyframes) == 1:
        return f"{keyframes[0][1]:.1f}"
    # If all keyframes have identical x, avoid unnecessary branching.
    xs = [x for _, x in keyframes]
    if max(xs) - min(xs) < 0.5:
        return f"{xs[0]:.1f}"
    segs: list[tuple[float, str]] = []
    for (t0, x0), (t1, x1) in zip(keyframes, keyframes[1:]):
        dt = t1 - t0
        if dt <= 0 or abs(x1 - x0) < 0.5:
            expr = f"{x0:.1f}"
        else:
            slope = (x1 - x0) / dt
            expr = f"({x0:.1f}+({slope:.4f})*(t-{t0:.3f}))"
        segs.append((t1, expr))
    return _balanced_if_tree(segs, f"{keyframes[-1][1]:.1f}")


def build_crop_x_expression(plan: FramingPlan) -> str:
    default_x = f"{max(0.0, (plan.src_w - plan.crop_w) * 0.5):.1f}"
    crop_shots = [s for s in plan.shots if s.mode == "crop"]
    return _crop_expr_for_shots(crop_shots, default_x)


def blur_branch_filter(input_label: str, output_label: str, suffix: str = "") -> str:
    # Blur at 1/4 resolution (270x480) then upscale for smooth bokeh at much lower CPU cost.
    return (
        f"[{input_label}]split=2[bgs{suffix}][fgs{suffix}];"
        f"[bgs{suffix}]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,"
        f"boxblur=8:2,eq=brightness=-0.12,scale=1080:1920,setsar=1[bgb{suffix}];"
        f"[fgs{suffix}]scale=1080:1920:force_original_aspect_ratio=decrease[fgf{suffix}];"
        f"[bgb{suffix}][fgf{suffix}]overlay=(W-w)/2:(H-h)/2,setsar=1[{output_label}]"
    )


def _group_mode_runs(shots: list[ShotPlan]) -> list[tuple[str, float, float, list[ShotPlan]]]:
    """Group consecutive shots sharing the same mode ('crop' or 'blur') into trim/concat runs."""
    runs: list[tuple[str, float, float, list[ShotPlan]]] = []
    for shot in shots:
        if runs and runs[-1][0] == shot.mode:
            mode, start_s, _, group = runs[-1]
            group.append(shot)
            runs[-1] = (mode, start_s, shot.end_s, group)
        else:
            runs.append((shot.mode, shot.start_s, shot.end_s, [shot]))
    return runs


def _crop_expr_for_shots(shots: list[ShotPlan], default_x: str) -> str:
    if not shots:
        return default_x
    if len(shots) == 1:
        return _keyframes_to_expr(shots[0].keyframes)
    segments = [(s.end_s, _keyframes_to_expr(s.keyframes)) for s in shots]
    return _balanced_if_tree(segments, default_x)


def build_framing_filter(plan: FramingPlan, *, ass_filename: str | None = None) -> tuple[str, bool]:
    """Return (filter_spec, is_filter_complex) for FFmpeg.

    For mixed crop+blur clips, uses trim+concat so the blur branch runs strictly
    on frames inside blur intervals rather than every frame of the clip.
    """
    modes = {s.mode for s in plan.shots}
    ass_suffix = f",ass={ass_filename}" if ass_filename else ""

    if modes == {"crop"}:
        x_expr = build_crop_x_expression(plan)
        if plan.src_w / max(1, plan.src_h) <= TARGET_ASPECT + 0.02:
            vf = (
                f"scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=decrease,"
                f"pad={OUT_W}:{OUT_H}:(ow-iw)/2:(oh-ih)/2{ass_suffix}"
            )
            return vf, False
        vf = f"crop={plan.crop_w}:{plan.crop_h}:'{x_expr}':0,scale={OUT_W}:{OUT_H},setsar=1{ass_suffix}"
        return vf, False

    if modes == {"blur"}:
        fc = f"{blur_branch_filter('0:v', 'framed')};[framed]null{ass_suffix}[v]"
        return fc, True

    # Mixed crop + blur runs: trim first so blur only executes on blur-interval frames.
    runs = _group_mode_runs(plan.shots)
    default_x = f"{max(0.0, (plan.src_w - plan.crop_w) * 0.5):.1f}"
    parts: list[str] = [f"[0:v]split={len(runs)}" + "".join(f"[in{i}]" for i in range(len(runs)))]
    seg_labels: list[str] = []

    for i, (mode, start_s, end_s, group) in enumerate(runs):
        trim_expr = f"trim=start={start_s:.3f}" if i == len(runs) - 1 else f"trim=start={start_s:.3f}:end={end_s:.3f}"
        trimmed_label = f"tr{i}"
        seg_label = f"seg{i}"
        seg_labels.append(f"[{seg_label}]")
        if mode == "crop":
            # Evaluate crop x BEFORE setpts resets t, so shot timestamps stay in clip time.
            x_expr = _crop_expr_for_shots(group, default_x)
            parts.append(
                f"[in{i}]{trim_expr},crop={plan.crop_w}:{plan.crop_h}:'{x_expr}':0,"
                f"scale={OUT_W}:{OUT_H},setsar=1,setpts=PTS-STARTPTS[{seg_label}]"
            )
        else:
            parts.append(f"[in{i}]{trim_expr},setpts=PTS-STARTPTS[{trimmed_label}]")
            parts.append(blur_branch_filter(trimmed_label, seg_label, suffix=f"_{i}"))

    parts.append(f"{''.join(seg_labels)}concat=n={len(runs)}:v=1:a=0[framed]")
    if ass_filename:
        parts.append(f"[framed]ass={ass_filename}[v]")
    else:
        parts.append("[framed]null[v]")
    return ";".join(parts), True
