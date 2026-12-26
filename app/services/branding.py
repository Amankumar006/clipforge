"""Reusable channel watermarking and cinematic 9:16 framing overlays (2x supersampled Pillow).

Supports two non-destructive modes applied to any MP4 clip inside `jobs/`:
- `watermark`: corner logo + optional @handle pill safely clear of YouTube Shorts UI.
- `cinema_frame`: preserves full uncropped source aspect (16:9, 2.34:1, etc.) over
  darkened ambient blur with obsidian vignette, logo lockup, tapered rules, kicker,
  metallic headline, italic subtitle, and channel footer.
"""
from __future__ import annotations

import base64
import io
import logging
import os
import queue
import re
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app.config import Settings
from app.models import BrandingConfig, BrandingProfileEntry
from app.services.library import clip_url, identity, number, resolve_clip, stage_export
from app.utils.cache import CacheStore, merge_json, read_json
from app.utils.ffmpeg import (
    encode_video,
    probe_duration,
    probe_video_dimensions,
    resolve_ffmpeg,
    run_ffmpeg,
)
from app.utils.history import restore_history, save_history

SAFE_KEY_RE = re.compile(r"^[a-z0-9_-]{1,40}$")
HEX_COLOR_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")
MAX_LOGO_BYTES = 5 * 1024 * 1024
MAX_LOGO_DIM = 1024

OUT_W, OUT_H = 1080, 1920
S = 2  # 2x supersampling for crisp OpenType rendering
SW, SH = OUT_W * S, OUT_H * S

# macOS fonts (with Linux fallbacks so the service degrades gracefully off macOS)
OPTIMA_CANDIDATES = (
    "/System/Library/Fonts/Optima.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
)
AVENIR_CANDIDATES = (
    "/System/Library/Fonts/Avenir Next.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)
BASKERVILLE_CANDIDATES = (
    "/System/Library/Fonts/Supplemental/Baskerville.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
)


class BrandingError(RuntimeError):
    """Readable error returned for invalid branding inputs or missing files."""


def _safe_key(raw: str, label: str = "key") -> str:
    key = raw.strip().lower()
    if not key or not SAFE_KEY_RE.fullmatch(key):
        raise BrandingError(f"Invalid {label}. Use lowercase letters, numbers, '-' or '_'.")
    return key


def _hex_to_rgb(value: str, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    match = HEX_COLOR_RE.fullmatch(value.strip())
    if not match:
        return fallback
    h = match.group(1)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _load_font(candidates: tuple[str, ...], size: int, preferred_style: str) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in candidates:
        if not Path(path).is_file():
            continue
        for idx in range(12):
            try:
                font = ImageFont.truetype(path, size, index=idx)
                _, style = font.getname()
                if style.lower() == preferred_style.lower():
                    return font
            except OSError:
                break
        try:
            return ImageFont.truetype(path, size, index=0)
        except OSError:
            continue
    return ImageFont.load_default()


def _measure_tracked(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    tracking: float,
) -> float:
    total = 0.0
    for i, ch in enumerate(text):
        total += draw.textlength(ch, font=font) + (tracking if i < len(text) - 1 else 0.0)
    return total


def _draw_tracked_centered(
    draw: ImageDraw.ImageDraw,
    center_x: float,
    y_baseline: float,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fill: tuple[int, int, int, int],
    tracking: float = 0.0,
) -> float:
    total_w = _measure_tracked(draw, text, font, tracking)
    x = center_x - total_w * 0.5
    for i, ch in enumerate(text):
        draw.text((x, y_baseline), ch, font=font, fill=fill, anchor="ls")
        x += draw.textlength(ch, font=font) + (tracking if i < len(text) - 1 else 0.0)
    return total_w


def _draw_gradient_text(
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    center_x: float,
    y_baseline: float,
    tracking: float,
    top_rgb: tuple[int, int, int],
    bot_rgb: tuple[int, int, int],
    glow_rgb: tuple[int, int, int],
    glow_alpha: int = 80,
) -> Image.Image:
    mask = Image.new("L", (SW, SH), 0)
    _draw_tracked_centered(ImageDraw.Draw(mask), center_x, y_baseline, text, font, 255, tracking=tracking)
    bbox = mask.getbbox()
    out = Image.new("RGBA", (SW, SH), (0, 0, 0, 0))
    if not bbox:
        return out

    shadow_mask = mask.filter(ImageFilter.GaussianBlur(radius=14 * S))
    shadow_rgba = np.zeros((SH, SW, 4), dtype=np.uint8)
    shadow_rgba[:, :, 3] = np.clip(np.array(shadow_mask, dtype=np.float32) * 0.85, 0, 255).astype(np.uint8)
    out.alpha_composite(Image.fromarray(shadow_rgba, "RGBA"), (0, 4 * S))

    glow_mask = mask.filter(ImageFilter.GaussianBlur(radius=18 * S))
    glow_rgba = np.zeros((SH, SW, 4), dtype=np.uint8)
    for c in range(3):
        glow_rgba[:, :, c] = glow_rgb[c]
    glow_rgba[:, :, 3] = np.clip(
        np.array(glow_mask, dtype=np.float32) * (glow_alpha / 255.0), 0, 255
    ).astype(np.uint8)
    out.alpha_composite(Image.fromarray(glow_rgba, "RGBA"))

    y0, y1 = bbox[1], bbox[3]
    grad = np.zeros((SH, SW, 4), dtype=np.uint8)
    if y1 > y0:
        t = np.clip((np.arange(SH, dtype=np.float32) - y0) / max(1, y1 - y0), 0.0, 1.0)[:, None]
        for c in range(3):
            grad[:, :, c] = np.clip(top_rgb[c] * (1.0 - t) + bot_rgb[c] * t, 0, 255).astype(np.uint8)
    else:
        grad[:, :, :3] = top_rgb
    grad[:, :, 3] = np.array(mask, dtype=np.uint8)
    out.alpha_composite(Image.fromarray(grad, "RGBA"))
    return out


def _draw_tapered_rule(
    layer: Image.Image,
    y: int,
    half_width: int,
    thickness: int,
    color_rgb: tuple[int, int, int],
    max_alpha: int = 210,
    with_diamond: bool = False,
) -> None:
    arr = np.array(layer, dtype=np.uint8)
    cx = SW // 2
    x0 = max(0, cx - half_width)
    x1 = min(SW, cx + half_width)
    xs = np.arange(x0, x1, dtype=np.float32)
    norm = np.abs(xs - cx) / max(1.0, float(half_width))
    profile = np.clip((1.0 - norm) ** 1.35, 0.0, 1.0)
    if with_diamond:
        profile *= np.clip((np.abs(xs - cx) - 14 * S) / (10 * S), 0.0, 1.0)
    a_line = (profile * max_alpha).astype(np.uint8)
    y0 = max(0, y - thickness // 2)
    y1 = min(SH, y0 + thickness)
    src_rgb = np.array(color_rgb, dtype=np.float32)[None, :]
    for yy in range(y0, y1):
        dst_a = arr[yy, x0:x1, 3:4].astype(np.float32) / 255.0
        src_a = a_line[:, None].astype(np.float32) / 255.0
        out_a = src_a + dst_a * (1.0 - src_a)
        dst_rgb = arr[yy, x0:x1, :3].astype(np.float32)
        out_rgb = np.where(
            out_a > 0,
            (src_rgb * src_a + dst_rgb * dst_a * (1.0 - src_a)) / np.maximum(out_a, 1e-6),
            0,
        )
        arr[yy, x0:x1, :3] = np.clip(out_rgb, 0, 255).astype(np.uint8)
        arr[yy, x0:x1, 3] = np.clip(out_a[:, 0] * 255.0, 0, 255).astype(np.uint8)
    layer.paste(Image.fromarray(arr, "RGBA"))
    if with_diamond:
        r = 5 * S
        ImageDraw.Draw(layer).polygon(
            [(cx, y - r), (cx + r, y), (cx, y + r), (cx - r, y)],
            fill=(*color_rgb, min(255, max_alpha + 30)),
        )


def _prepare_logo(logo_path: Path, target_px: int, *, remove_dark_bg: bool) -> Image.Image:
    raw = Image.open(logo_path).convert("RGBA")
    if remove_dark_bg:
        arr = np.array(raw, dtype=np.float32)
        h, w, _ = arr.shape
        cx, cy = w * 0.50, h * 0.50
        radius = min(w, h) * 0.40
        yy, xx = np.ogrid[:h, :w]
        dist = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
        circle_mask = np.clip((radius - dist) / max(4.0, radius * 0.08), 0.0, 1.0)
        lum = np.max(arr[:, :, :3], axis=2)
        bg_alpha = np.clip((lum - 40.0) / 58.0, 0.0, 1.0) ** 1.25
        existing_a = arr[:, :, 3] / 255.0
        arr[:, :, 3] = np.clip(bg_alpha * circle_mask * existing_a * 255.0, 0, 255)
        raw = Image.fromarray(arr.astype(np.uint8), "RGBA")
    bbox = raw.getbbox()
    if bbox:
        raw = raw.crop(bbox)
    raw.thumbnail((max(16, target_px), max(16, target_px)), Image.Resampling.LANCZOS)
    return raw


def compute_frame_geometry(src_w: int, src_h: int) -> tuple[int, int, int]:
    """Return (fg_w, fg_h, fg_y) preserving exact source aspect inside 1080x1920."""
    if src_w <= 0 or src_h <= 0:
        return 1080, 608, 656
    aspect = src_w / src_h
    if aspect <= OUT_W / OUT_H:
        fg_h = OUT_H
        fg_w = max(2, int(round(fg_h * aspect)))
        fg_w -= fg_w % 2
        return fg_w, fg_h, 0
    fg_w = OUT_W
    fg_h = max(2, min(OUT_H, int(round(fg_w / aspect))))
    if fg_h % 2:
        fg_h += 1 if fg_h < OUT_H else -1
    fg_y = (OUT_H - fg_h) // 2
    return fg_w, fg_h, fg_y


def _apply_opacity(img: Image.Image, opacity_pct: int) -> Image.Image:
    pct = max(10, min(100, opacity_pct)) / 100.0
    if pct >= 0.999:
        return img
    arr = np.array(img, dtype=np.uint8)
    arr[:, :, 3] = np.clip(arr[:, :, 3].astype(np.float32) * pct, 0, 255).astype(np.uint8)
    return Image.fromarray(arr, "RGBA")


def build_watermark_overlay(
    config: BrandingConfig,
    logo_path: Path | None,
) -> Image.Image:
    """Render a clean corner watermark overlay PNG (1080x1920 RGBA)."""
    canvas = Image.new("RGBA", (SW, SH), (0, 0, 0, 0))
    scale_pct = max(6, min(30, config.scale_pct))
    target_px = int(SW * (scale_pct / 100.0))
    logo_img = (
        _prepare_logo(logo_path, target_px, remove_dark_bg=config.remove_dark_bg)
        if logo_path and logo_path.is_file()
        else None
    )
    handle = config.handle.strip()
    if logo_img is None and not handle:
        return canvas.resize((OUT_W, OUT_H), Image.Resampling.LANCZOS)

    font = _load_font(AVENIR_CANDIDATES, 24 * S, "Demi Bold")
    draw = ImageDraw.Draw(canvas)
    text_w = int(_measure_tracked(draw, handle, font, 1.5 * S)) if handle else 0
    gap = 12 * S if (logo_img and handle) else 0
    pad_x = 18 * S
    pad_y = 11 * S
    content_h = max(logo_img.height if logo_img else 0, 28 * S if handle else 0)
    pill_w = (logo_img.width if logo_img else 0) + gap + text_w + pad_x * 2
    pill_h = content_h + pad_y * 2

    margin_x = 46 * S
    margin_top = 116 * S
    margin_bottom = 330 * S  # stay safely above YouTube Shorts bottom title/handle overlay

    is_left = config.position.endswith("left")
    is_top = config.position.startswith("top")
    x0 = margin_x if is_left else (SW - margin_x - pill_w)
    y0 = margin_top if is_top else (SH - margin_bottom - pill_h)

    pill = Image.new("RGBA", (SW, SH), (0, 0, 0, 0))
    accent = _hex_to_rgb(config.accent_hex, (146, 224, 245))
    ImageDraw.Draw(pill).rounded_rectangle(
        [x0, y0, x0 + pill_w, y0 + pill_h],
        radius=pill_h // 2,
        fill=(7, 10, 18, 165),
        outline=(*accent, 110),
        width=2 * S,
    )
    cur_x = x0 + pad_x
    center_y = y0 + pill_h * 0.5
    if logo_img is not None:
        pill.alpha_composite(logo_img, (int(cur_x), int(center_y - logo_img.height * 0.5)))
        cur_x += logo_img.width + gap
    if handle:
        _draw_tracked_centered(
            ImageDraw.Draw(pill),
            cur_x + text_w * 0.5,
            center_y + 8 * S,
            handle,
            font,
            (244, 247, 252, 240),
            tracking=1.5 * S,
        )

    pill = _apply_opacity(pill, config.opacity_pct)
    canvas.alpha_composite(pill)
    return canvas.resize((OUT_W, OUT_H), Image.Resampling.LANCZOS)


def build_cinema_overlay(
    config: BrandingConfig,
    logo_path: Path | None,
    fg_h: int,
    fg_y: int,
) -> Image.Image:
    """Render a 9:16 cinema overlay (1080x1920 RGBA)."""
    canvas = Image.new("RGBA", (SW, SH), (0, 0, 0, 0))
    vid_y = fg_y * S
    vid_h = fg_h * S

    # Rich obsidian vignette framing top & bottom (plus soft top/bottom scrim for full-height 9:16 clips)
    yy = np.arange(SH, dtype=np.float32) / SH
    alpha = np.zeros(SH, dtype=np.float32)
    top_end = vid_y / SH if vid_y > 0 else 0.30
    bot_start = (vid_y + vid_h) / SH if (vid_y + vid_h) < SH else 0.68
    top_max = 0.58 if vid_y > 0 else 0.68
    top_base = 0.26 if vid_y > 0 else 0.0
    bot_max = 0.62 if (vid_y + vid_h) < SH else 0.72
    bot_base = 0.28 if (vid_y + vid_h) < SH else 0.0

    top_mask = yy < top_end
    alpha[top_mask] = top_base + top_max * np.clip((top_end - yy[top_mask]) / max(0.01, top_end), 0.0, 1.0) ** 0.9
    bot_mask = yy > bot_start
    alpha[bot_mask] = bot_base + bot_max * np.clip((yy[bot_mask] - bot_start) / max(0.01, 1.0 - bot_start), 0.0, 1.0) ** 0.85
    vig = np.zeros((SH, SW, 4), dtype=np.uint8)
    vig[:, :, 0], vig[:, :, 1], vig[:, :, 2] = 7, 10, 18
    vig[:, :, 3] = np.clip(alpha[:, None] * 255.0, 0, 255).astype(np.uint8)
    canvas.alpha_composite(Image.fromarray(vig, "RGBA"))

    accent = _hex_to_rgb(config.accent_hex, (146, 224, 245))
    glow = _hex_to_rgb(config.glow_hex, (70, 180, 220))

    f_brand = _load_font(AVENIR_CANDIDATES, 29 * S, "Demi Bold")
    f_kicker = _load_font(AVENIR_CANDIDATES, 21 * S, "Medium")
    f_title = _load_font(OPTIMA_CANDIDATES, 66 * S, "Bold")
    f_sub = _load_font(BASKERVILLE_CANDIDATES, 33 * S, "Italic")
    f_handle = _load_font(AVENIR_CANDIDATES, 26 * S, "Medium")
    f_meta = _load_font(AVENIR_CANDIDATES, 19 * S, "Regular")

    # Anchor top & bottom blocks cleanly around the video window regardless of aspect ratio
    gap_below_top_text = 58 * S
    sub_y = max(480 * S, vid_y - gap_below_top_text)
    title_y = sub_y - 62 * S
    kicker_y = title_y - 84 * S
    rule_y = kicker_y - 48 * S
    lock_center_y = max(145 * S, rule_y - 108 * S)

    logo_img = (
        _prepare_logo(logo_path, 64 * S, remove_dark_bg=config.remove_dark_bg)
        if logo_path and logo_path.is_file()
        else None
    )
    wordmark = config.wordmark.strip().upper()
    if logo_img is not None or wordmark:
        tmp_d = ImageDraw.Draw(canvas)
        brand_w = _measure_tracked(tmp_d, wordmark, f_brand, 11 * S) if wordmark else 0.0
        l_gap = 16 * S if (logo_img and wordmark) else 0.0
        total_w = (logo_img.width if logo_img else 0) + l_gap + brand_w
        lock_x = (SW - total_w) * 0.5
        if logo_img is not None:
            pad = 24 * S
            padded = Image.new("RGBA", (logo_img.width + pad * 2, logo_img.height + pad * 2), (0, 0, 0, 0))
            padded.paste(logo_img, (pad, pad))
            lg = Image.fromarray(np.array(padded)[:, :, 3], "L").filter(ImageFilter.GaussianBlur(10 * S))
            g_rgba = np.zeros((padded.height, padded.width, 4), dtype=np.uint8)
            g_rgba[:, :, 0], g_rgba[:, :, 1], g_rgba[:, :, 2] = 160, 218, 250
            g_rgba[:, :, 3] = np.clip(np.array(lg, dtype=np.float32) * 0.45, 0, 255).astype(np.uint8)
            lx = int(lock_x)
            ly = int(lock_center_y - logo_img.height * 0.5)
            canvas.alpha_composite(Image.fromarray(g_rgba, "RGBA"), (lx - pad, ly - pad))
            canvas.alpha_composite(logo_img, (lx, ly))
            lock_x += logo_img.width + l_gap
        if wordmark:
            canvas.alpha_composite(
                _draw_gradient_text(
                    wordmark, f_brand, lock_x + brand_w * 0.5, lock_center_y + 10 * S, 11 * S,
                    top_rgb=(242, 247, 252), bot_rgb=(176, 192, 212),
                    glow_rgb=(140, 212, 245), glow_alpha=70,
                )
            )

    if config.kicker.strip() or config.title.strip():
        _draw_tapered_rule(canvas, rule_y, 210 * S, 2 * S, accent, max_alpha=185, with_diamond=True)

    if config.kicker.strip():
        kl = Image.new("RGBA", (SW, SH), (0, 0, 0, 0))
        _draw_tracked_centered(
            ImageDraw.Draw(kl), SW * 0.5, kicker_y, config.kicker.strip().upper(), f_kicker,
            (214, 222, 235, 220), tracking=5.2 * S,
        )
        canvas.alpha_composite(kl)

    if config.title.strip():
        t_text = config.title.strip().upper()
        title_font = f_title
        if hasattr(title_font, "size"):
            tw = _measure_tracked(ImageDraw.Draw(canvas), t_text, title_font, 3.6 * S)
            if tw > 940 * S:
                scale = (940 * S) / tw
                title_font = _load_font(OPTIMA_CANDIDATES, max(42 * S, int(66 * S * scale)), "Bold")
        canvas.alpha_composite(
            _draw_gradient_text(
                t_text, title_font, SW * 0.5, title_y, 3.6 * S,
                top_rgb=(252, 252, 250), bot_rgb=(220, 214, 200),
                glow_rgb=glow, glow_alpha=80,
            )
        )

    if config.subtitle.strip():
        sl = Image.new("RGBA", (SW, SH), (0, 0, 0, 0))
        _draw_tracked_centered(
            ImageDraw.Draw(sl), SW * 0.5, sub_y, config.subtitle.strip(), f_sub,
            (*accent, 238), tracking=1.4 * S,
        )
        sh = sl.filter(ImageFilter.GaussianBlur(8 * S))
        sh_arr = np.array(sh)
        sh_arr[:, :, :3] = 0
        sh_arr[:, :, 3] = (sh_arr[:, :, 3].astype(np.float32) * 0.75).astype(np.uint8)
        canvas.alpha_composite(Image.fromarray(sh_arr, "RGBA"), (0, 2 * S))
        canvas.alpha_composite(sl)

    if vid_y > 0:
        _draw_tapered_rule(canvas, vid_y - 1 * S, 540 * S, 3 * S, accent, max_alpha=215)
        _draw_tapered_rule(canvas, vid_y + vid_h + 1 * S, 540 * S, 3 * S, accent, max_alpha=215)

    handle_y = min(1450 * S, vid_y + vid_h + 106 * S)
    hl = Image.new("RGBA", (SW, SH), (0, 0, 0, 0))
    hd = ImageDraw.Draw(hl)
    if config.handle.strip():
        _draw_tracked_centered(hd, SW * 0.5, handle_y, config.handle.strip(), f_handle, (232, 238, 248, 225), tracking=3.2 * S)
    if config.tagline.strip():
        _draw_tracked_centered(
            hd, SW * 0.5, handle_y + 42 * S, config.tagline.strip().upper(), f_meta,
            (*accent, 175), tracking=3.8 * S,
        )
    canvas.alpha_composite(hl)
    if config.handle.strip() or config.tagline.strip():
        _draw_tapered_rule(canvas, handle_y + 78 * S, 150 * S, 2 * S, (200, 214, 232), max_alpha=110)

    return canvas.resize((OUT_W, OUT_H), Image.Resampling.LANCZOS)


def composition_filter(config: BrandingConfig, fg_w: int, fg_h: int, fg_y: int) -> str:
    if config.mode == "cinema_frame":
        return (
            "[0:v]split=2[bg_src][fg_src];"
            "[bg_src]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,"
            "boxblur=16:3,eq=brightness=-0.20:saturation=1.30,scale=1080:1920,setsar=1[bg];"
            f"[fg_src]scale={fg_w}:{fg_h}:flags=lanczos,setsar=1[fg];"
            f"[bg][fg]overlay={(OUT_W - fg_w) // 2}:{fg_y}[base];"
            "[base][1:v]overlay=0:0[v]"
        )
    else:
        return (
            f"[0:v]scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=decrease,"
            f"pad={OUT_W}:{OUT_H}:(ow-iw)/2:(oh-ih)/2,setsar=1[base];"
            "[base][1:v]overlay=0:0[v]"
        )


class BrandingService:
    """Manages local branding profiles, logo PNGs, live previews, and serialized renders."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._lock = threading.Lock()
        self._history = settings.jobs_dir / ".branding.json"
        self._jobs = restore_history(self._history)
        self._queue: queue.Queue[tuple[str, Path, Path, BrandingConfig, int, int, int] | None] = queue.Queue()
        self._worker: threading.Thread | None = None

    def close(self) -> None:
        t = self._worker
        if t is None or not t.is_alive():
            return
        self._queue.put(None)
        t.join(timeout=2.0)

    def list_jobs(self):
        with self._lock:
            return [dict(job) for job in self._jobs.values()]

    def _ensure_worker(self) -> None:
        with self._lock:
            self._start_locked()

    def _start_locked(self):
        if self._worker is not None and self._worker.is_alive():
            return
        self._worker = threading.Thread(target=self._run_worker, name="clipforge-branding", daemon=True)
        self._worker.start()

    # ── Profiles & logos ───────────────────────────────────────────────────

    def list_profiles(self) -> tuple[bool, list[BrandingProfileEntry]]:
        entries: dict[str, BrandingProfileEntry] = {}
        example = read_json(self._settings.example_branding_path)
        if isinstance(example, dict):
            for k, v in example.items():
                if isinstance(v, dict):
                    entries[str(k)] = BrandingProfileEntry.model_validate({**v, "key": str(k), "source": "example"})

        has_local = self._settings.branding_profiles_path.is_file()
        if has_local:
            local = read_json(self._settings.branding_profiles_path)
            if isinstance(local, dict):
                for k, v in local.items():
                    if isinstance(v, dict):
                        entries[str(k)] = BrandingProfileEntry.model_validate({**v, "key": str(k), "source": "local"})

        ordered = sorted(entries.values(), key=lambda p: (0 if p.key == "default" else 1, p.label.lower()))
        return has_local, ordered

    def save_profile(self, key_raw: str, config: BrandingConfig) -> BrandingProfileEntry:
        key = _safe_key(key_raw, "profile key")
        clean = {k: v for k, v in config.model_dump().items() if k != "key"}
        try:
            merge_json(self._settings.branding_profiles_path, {key: clean})
        except (OSError, ValueError) as exc:
            raise BrandingError("Could not update branding profiles. Check the local file.") from exc
        return BrandingProfileEntry.model_validate({**clean, "key": key, "source": "local"})

    def save_logo(self, logo_key_raw: str, data_url: str) -> Path:
        _safe_key(logo_key_raw, "logo key")
        key = uuid.uuid4().hex
        raw_b64 = data_url.strip()
        if "," in raw_b64 and raw_b64.startswith("data:image/"):
            raw_b64 = raw_b64.split(",", 1)[1]
        try:
            blob = base64.b64decode(raw_b64, validate=True)
        except ValueError as exc:
            raise BrandingError("Invalid base64 image data.") from exc
        if len(blob) > MAX_LOGO_BYTES:
            raise BrandingError("Logo image must be 5 MB or smaller.")
        try:
            img = Image.open(io.BytesIO(blob))
            img.load()
        except Exception as exc:
            raise BrandingError("Uploaded file is not a valid image (use PNG, JPG, or WEBP).") from exc
        rgba = img.convert("RGBA")
        rgba.thumbnail((MAX_LOGO_DIM, MAX_LOGO_DIM), Image.Resampling.LANCZOS)

        logos_dir = self._settings.branding_logos_dir
        logos_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(logos_dir, 0o700)
        except OSError:
            pass
        out_path = (logos_dir / f"{key}.png").resolve()
        if logos_dir.resolve() not in out_path.parents:
            raise BrandingError("Invalid logo path.")
        rgba.save(out_path, format="PNG")
        try:
            os.chmod(out_path, 0o600)
        except OSError:
            pass
        return out_path

    def logo_path(self, logo_key: str) -> Path | None:
        if not logo_key.strip():
            return None
        key = _safe_key(logo_key, "logo key")
        path = (self._settings.branding_logos_dir / f"{key}.png").resolve()
        if self._settings.branding_logos_dir.resolve() not in path.parents or not path.is_file():
            return None
        return path

    # ── Clip resolution & overlay builder ──────────────────────────────────

    def _input(self, job_id: str, filename: str, config: BrandingConfig):
        try:
            clip = resolve_clip(self._settings, job_id, filename)
            meta = clip.meta
            if config.mode == "cinema_frame" and meta.get("source_identity"):
                video_id = meta.get("video_id")
                source = (CacheStore(self._settings).source_path(video_id) if video_id
                          else clip.path.parent / "source" / "input.mp4")
                if list(identity(source.stat())) != meta["source_identity"]:
                    raise BrandingError("Original source changed. Recreate this clip before framing.")
                return clip, source, meta["start"], meta["end"] - meta["start"]
            return clip, clip.path, 0.0, probe_duration(clip.path)
        except (OSError, ValueError, RuntimeError) as exc:
            raise BrandingError(f"Cannot open clip or original source. {exc}") from exc

    def _command(self, clip, source, start, config, geometry, overlay, preview_offset=0.0):
        captions = clip.meta.get("captions") if source != clip.path else None
        ff = resolve_ffmpeg(preferred_path=self._settings.ffmpeg_path, require_libass=bool(captions))
        self._build_overlay(config, *geometry[1:]).save(overlay, format="PNG")
        graph = composition_filter(config, *geometry)
        if captions:
            if not re.fullmatch(r"clip[0-9]+\.ass", captions):
                raise BrandingError("Invalid caption file")
            graph = graph.removesuffix("[v]") + f",setpts=PTS+{preview_offset}/TB,ass={captions},setpts=PTS-STARTPTS[v]"
        return [ff, "-y", "-v", "error", "-ss", str(start), "-i", str(source),
                "-i", str(overlay), "-filter_complex", graph, "-map", "[v]"]

    def _build_overlay(self, config: BrandingConfig, fg_h: int, fg_y: int) -> Image.Image:
        l_path = self.logo_path(config.logo_key)
        if config.mode == "cinema_frame":
            return build_cinema_overlay(config, l_path, fg_h, fg_y)
        return build_watermark_overlay(config, l_path)

    # ── Live PNG preview (in-memory, fast) ─────────────────────────────────

    def render_preview(
        self,
        job_id: str,
        filename: str,
        config: BrandingConfig,
        preview_time_s: float = 2.0,
    ) -> dict[str, Any]:
        clip, source, start, duration = self._input(job_id, filename, config)
        src_w, src_h = probe_video_dimensions(source, timeout=self._settings.ffprobe_timeout_seconds)
        t = max(0.0, min(max(0.0, duration - 0.1), preview_time_s))
        geometry = compute_frame_geometry(src_w, src_h)
        fg_w, fg_h, _ = geometry
        with tempfile.TemporaryDirectory() as tmp:
            raw_frame = Path(tmp) / "frame.png"
            cmd = self._command(clip, source, start, config, geometry, Path(tmp) / "overlay.png", t)
            try:
                run_ffmpeg([*cmd, "-frames:v", "1", str(raw_frame)], cwd=clip.path.parent, timeout=30)
                base_img = Image.open(raw_frame).convert("RGB")
            except (OSError, RuntimeError) as exc:
                raise BrandingError(f"Preview unavailable. {exc}") from exc
        thumb = base_img.convert("RGB").resize((540, 960), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        thumb.save(buf, format="PNG", optimize=True)
        encoded = base64.b64encode(buf.getvalue()).decode("ascii")
        return {
            "image_data_url": f"data:image/png;base64,{encoded}",
            "source_width": src_w,
            "source_height": src_h,
            "frame_width": fg_w,
            "frame_height": fg_h,
        }

    # ── Non-destructive FFmpeg render queue ────────────────────────────────

    def enqueue_apply(self, job_id: str, filename: str, config: BrandingConfig) -> dict[str, Any]:
        clip, source, _, _ = self._input(job_id, filename, config)
        clip_path = clip.path
        fg_w, fg_h, fg_y = compute_frame_geometry(*probe_video_dimensions(source))
        suffix = "framed" if config.mode == "cinema_frame" else "wm"
        render_id = uuid.uuid4().hex[:12]
        out_name = f"{Path(clip.meta.get('origin', filename)).stem[:40]}_{suffix}_{render_id}.mp4"
        out_path = clip_path.parent / out_name
        rec: dict[str, Any] = {
            "render_id": render_id,
            "status": "queued",
            "job_id": job_id,
            "source_filename": filename,
            "output_filename": out_name,
            "file_url": clip_url(self._settings, job_id, out_name),
            "mode": config.mode,
            "error": None,
        }
        with self._lock:
            self._jobs[render_id] = rec
            save_history(self._history, self._jobs)
        self._ensure_worker()
        self._queue.put((render_id, clip_path, out_path, config, fg_w, fg_h, fg_y))
        return dict(rec)

    def get_job(self, render_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self._jobs.get(render_id)
            return dict(rec) if rec is not None else None

    def _run_worker(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is None:
                    return
                render_id, clip_path, out_path, config, fg_w, fg_h, fg_y = item
                with self._lock:
                    self._jobs[render_id]["status"] = "rendering"
                self._perform_render(render_id, clip_path, out_path, config, fg_w, fg_h, fg_y)
            except Exception:
                logging.exception("Could not persist render state")
            finally:
                self._queue.task_done()

    def _perform_render(
        self,
        render_id: str,
        clip_path: Path,
        out_path: Path,
        config: BrandingConfig,
        fg_w: int,
        fg_h: int,
        fg_y: int,
    ) -> None:
        try:
            clip, source, start, duration = self._input(clip_path.parent.name, clip_path.name, config)
            meta = {**clip.meta, "parent": clip_path.name, "origin": clip.meta.get("origin", clip_path.name),
                    "start": number(clip.meta.get("start")), "end": number(clip.meta.get("end")),
                    "filename": out_path.name}
            meta.pop("file_url", None)
            if "source_identity" not in meta:
                # Imported selections may have pre-trim timing. Preserve the start, measure the cut.
                if meta["start"] is not None:
                    meta["end"] = meta["start"] + duration
            with stage_export(out_path, meta) as staged:
                cmd = self._command(clip, source, start, config, (fg_w, fg_h, fg_y), staged.with_suffix(".png"))
                cmd.extend(["-map", "0:a?", "-t", str(duration), "-c:a", "aac", "-b:a", "192k"])
                encode_video(cmd, staged, self._settings, bitrate="8M", cwd=clip_path.parent)
            with self._lock:
                self._jobs[render_id]["status"] = "completed"
        except Exception as exc:
            with self._lock:
                self._jobs[render_id].update(status="failed", error=str(exc))
        finally:
            with self._lock:
                save_history(self._history, self._jobs)
