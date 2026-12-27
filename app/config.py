"""Application settings loaded from .env and environment variables."""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path) -> None:
    """Minimal .env loader (never overrides existing environment variables or logs values)."""
    if not path.is_file():
        return
    with path.open("r", encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            if key:
                os.environ.setdefault(key, value)


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    root: Path
    base_url: str
    jobs_dir: Path
    cache_dir: Path
    groq_api_key: str = field(default="", repr=False)
    groq_model: str = "openai/gpt-oss-120b"
    whisper_model: str = "whisper-large-v3-turbo"
    local_whisper_model: str = "base"
    captions_enabled: bool = True
    ffmpeg_path: str = ""
    video_encoder: str = "auto"
    caption_font: str = "Helvetica Neue"
    caption_font_size: int = 76
    caption_outline: int = 6
    caption_margin_v: int = 360
    caption_min_words: int = 3
    caption_max_words: int = 5
    smart_framing: bool = True
    face_sample_fps: float = 2.0
    face_model_path: Path = field(default_factory=lambda: ROOT / "app" / "assets" / "face_detection_yunet_2023mar.onnx")
    segment_seconds: int = 600
    min_chunk_seconds: float = 0.5
    clip_chunk_seconds: float = 600.0
    clip_chunk_overlap_seconds: float = 60.0
    candidates_per_chunk: int = 3
    top_clips: int = 5
    max_snap_drift_seconds: float = 15.0
    groq_tpm_limit: int = 8000
    chunk_completion_reserve: int = 1200
    rank_completion_reserve: int = 1500
    max_minutes: float = 60.0
    duration_tolerance_seconds: float = 1.0
    metadata_timeout_seconds: float = 90.0
    download_timeout_seconds: float = 1800.0
    ffmpeg_audio_timeout_seconds: float = 600.0
    ffmpeg_render_timeout_seconds: float = 300.0
    ffprobe_timeout_seconds: float = 30.0
    groq_timeout_seconds: float = 180.0
    max_rate_limit_retries: int = 5
    max_retry_wait_seconds: float = 1800.0
    cors_origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")
    secrets_dir: Path = field(default_factory=lambda: (ROOT / ".secrets").resolve())
    youtube_client_id: str = field(default="", repr=False)
    youtube_client_secret: str = field(default="", repr=False)
    youtube_client_secrets_file: Path = field(
        default_factory=lambda: (ROOT / ".secrets" / "google_client_secret.json").resolve()
    )
    youtube_redirect_uri: str = "http://localhost:8000/youtube/callback"
    frontend_url: str = "http://localhost:5173"
    channel_profiles_path: Path = field(
        default_factory=lambda: (ROOT / ".secrets" / "channel_profiles.json").resolve()
    )
    example_profiles_path: Path = field(
        default_factory=lambda: (ROOT / "profiles.example.json").resolve()
    )
    branding_profiles_path: Path = field(
        default_factory=lambda: (ROOT / ".secrets" / "branding_profiles.json").resolve()
    )
    example_branding_path: Path = field(
        default_factory=lambda: (ROOT / "branding.example.json").resolve()
    )
    branding_logos_dir: Path = field(
        default_factory=lambda: (ROOT / ".secrets" / "branding" / "logos").resolve()
    )

    def __post_init__(self) -> None:
        if self.max_minutes <= 0:
            raise ValueError("MAX_MINUTES must be greater than 0")
        if self.segment_seconds <= 0:
            raise ValueError("segment_seconds must be greater than 0")
        if self.groq_tpm_limit <= self.rank_completion_reserve + 500:
            raise ValueError("GROQ_TPM_LIMIT is too low for ranking calls")

    @property
    def max_duration_seconds(self) -> float:
        return self.max_minutes * 60.0

    @property
    def max_minutes_label(self) -> str:
        return f"{self.max_minutes:g}"

    @property
    def max_chunk_prompt_tokens(self) -> int:
        return self.groq_tpm_limit - self.chunk_completion_reserve

    @property
    def max_rank_prompt_tokens(self) -> int:
        return self.groq_tpm_limit - self.rank_completion_reserve

    @property
    def cache_settings_key(self) -> str:
        """Short fingerprint of transcription/chunking settings for cache namespacing."""
        spec = f"whisper={self.whisper_model}|seg={self.segment_seconds}|min={self.min_chunk_seconds}"
        return hashlib.sha256(spec.encode("utf-8")).hexdigest()[:12]

    @classmethod
    def from_env(cls, env_path: Path | None = None) -> Settings:
        load_dotenv(env_path if env_path is not None else ROOT / ".env")
        secrets_dir = (ROOT / ".secrets").resolve()
        secrets_file_raw = os.getenv("YOUTUBE_CLIENT_SECRETS_FILE", "").strip()
        secrets_file = (
            Path(secrets_file_raw).expanduser().resolve()
            if secrets_file_raw
            else (secrets_dir / "google_client_secret.json").resolve()
        )
        base_url = os.getenv("BASE_URL", "http://localhost:8000").rstrip("/")
        return cls(
            root=ROOT,
            base_url=base_url,
            jobs_dir=(ROOT / "jobs").resolve(),
            cache_dir=(ROOT / "cache").resolve(),
            groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
            groq_model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip(),
            whisper_model=os.getenv("GROQ_WHISPER_MODEL", "whisper-large-v3-turbo").strip(),
            local_whisper_model=os.getenv("LOCAL_WHISPER_MODEL", "base").strip() or "base",
            captions_enabled=_parse_bool(os.getenv("CAPTIONS_ENABLED"), True),
            video_encoder=os.getenv("VIDEO_ENCODER", "auto").strip(),
            ffmpeg_path=os.getenv("FFMPEG_PATH", "").strip(),
            caption_font=os.getenv("CAPTION_FONT", "Helvetica Neue").strip() or "Helvetica Neue",
            smart_framing=_parse_bool(os.getenv("SMART_FRAMING"), True),
            groq_tpm_limit=int(os.getenv("GROQ_TPM_LIMIT", "8000")),
            max_minutes=float(os.getenv("MAX_MINUTES", "60")),
            secrets_dir=secrets_dir,
            youtube_client_id=os.getenv("YOUTUBE_CLIENT_ID", "").strip(),
            youtube_client_secret=os.getenv("YOUTUBE_CLIENT_SECRET", "").strip(),
            youtube_client_secrets_file=secrets_file,
            youtube_redirect_uri=os.getenv(
                "YOUTUBE_REDIRECT_URI", f"{base_url}/youtube/callback"
            ).strip(),
            frontend_url=os.getenv("FRONTEND_URL", "http://localhost:5173").rstrip("/"),
            channel_profiles_path=(
                Path(os.getenv("CHANNEL_PROFILES_PATH", "").strip()).expanduser().resolve()
                if os.getenv("CHANNEL_PROFILES_PATH", "").strip()
                else (secrets_dir / "channel_profiles.json").resolve()
            ),
            example_profiles_path=(ROOT / "profiles.example.json").resolve(),
            branding_profiles_path=(secrets_dir / "branding_profiles.json").resolve(),
            example_branding_path=(ROOT / "branding.example.json").resolve(),
            branding_logos_dir=(secrets_dir / "branding" / "logos").resolve(),
        )
