"""Shared typed models for API payloads and pipeline stages."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

JobStatus = Literal["queued", "processing", "completed", "failed"]


class JobOptions(BaseModel):
    framing: Literal["smart", "speaker", "center", "full"] | None = None
    captions: bool | None = None
    prompt_names: list[str] | None = None
    caption_corrections: dict[str, str] | None = None


class JobRequest(JobOptions):
    url: str
    processing: Literal["local", "groq"] = "groq"


class ClipOutput(BaseModel):
    job_id: str
    filename: str
    title: str
    start: float
    end: float
    file_url: str
    score: float = 0.0
    reason: str = ""
    score_parts: dict[str, int] | None = None


class JobCreateResponse(BaseModel):
    job_id: str


class JobResponse(BaseModel):
    status: JobStatus
    stage: str
    clips: list[ClipOutput] = []
    error: str | None = None


class LibraryClip(BaseModel):
    filename: str
    title: str
    start: float | None = None
    end: float | None = None
    score: float = 0.0
    reason: str = ""
    score_parts: dict[str, int] | None = None
    size_bytes: int
    file_url: str


class LibraryJob(BaseModel):
    job_id: str
    updated_at: str
    clips: list[LibraryClip]


class YouTubeOAuthClientInfo(BaseModel):
    key: str
    label: str
    redirect_uri: str


class YouTubeChannelInfo(BaseModel):
    id: str
    title: str
    custom_url: str = ""
    thumbnail_url: str = ""
    connected_at: str
    client_key: str = ""


class YouTubeStatusResponse(BaseModel):
    configured: bool
    redirect_uri: str
    secrets_file_path: str
    clients: list[YouTubeOAuthClientInfo] = []
    channels: list[YouTubeChannelInfo] = []


class YouTubeConnectRequest(BaseModel):
    client_key: str | None = None


class YouTubeConnectResponse(BaseModel):
    auth_url: str
    client_key: str


YouTubePrivacy = Literal["public", "unlisted", "private"]
YouTubeUploadStatus = Literal["queued", "uploading", "completed", "failed"]


class YouTubeUploadRequest(BaseModel):
    job_id: str
    filename: str
    channel_id: str
    title: str
    description: str = ""
    tags: list[str] = []
    category_id: str = "24"
    privacy_status: YouTubePrivacy = "private"
    publish_at: str | None = None
    made_for_kids: bool = False
    notify_subscribers: bool = True
    default_language: str = "en"
    default_audio_language: str | None = None


class YouTubeUploadResponse(BaseModel):
    upload_id: str
    status: YouTubeUploadStatus
    progress: int = 0
    channel_id: str
    channel_title: str = ""
    title: str
    filename: str
    job_id: str
    privacy_status: YouTubePrivacy
    publish_at: str | None = None
    video_id: str | None = None
    video_url: str | None = None
    error: str | None = None
    created_at: str = ""
    updated_at: str = ""
    attempts: int = 1
    needs_verification: bool = False


class YouTubeUploadRetryRequest(BaseModel):
    publish_at: str | None = None


class YouTubeUploadPatchRequest(BaseModel):
    publish_at: str | None = None
    title: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    privacy_status: YouTubePrivacy | None = None


class YouTubeScheduledSlot(BaseModel):
    id: str
    title: str
    publish_at: str
    privacy_status: str = "private"
    source: Literal["youtube", "local_queue"] = "youtube"
    status: str = ""
    video_url: str | None = None


class YouTubeChannelScheduleResponse(BaseModel):
    channel_id: str
    tz_offset_minutes: int = 330
    max_per_day: int = 3
    min_gap_hours: float = 3.5
    scheduled: list[YouTubeScheduledSlot] = []
    published_today: list[YouTubeScheduledSlot] = []
    daily_counts: dict[str, int] = {}
    warnings: list[str] = []
    suggested_publish_at: str = ""


class ChannelProfileInfo(BaseModel):
    key: str
    label: str
    niche: str = ""
    tone: str = ""
    channel_id: str = ""
    default_category_id: str = "24"
    default_language: str = "en"
    default_audio_language: str = "en"
    example_count: int = 0
    source: Literal["local", "example"] = "example"


class ChannelProfilesResponse(BaseModel):
    has_local_file: bool
    local_file_path: str
    profiles: list[ChannelProfileInfo] = []


class TitleCandidateOutput(BaseModel):
    text: str
    angle: str = "general"
    char_count: int = 0
    mobile_preview: str = ""
    truncated_on_mobile: bool = False
    reason: str = ""
    rank: int = 0
    score: float = 0.0
    warnings: list[str] = []


class ClipMetadataRequest(BaseModel):
    job_id: str
    filename: str
    profile_key: str | None = None
    channel_id: str | None = None
    source_title: str = ""
    creator_credit: str = ""
    context: str = ""
    force_refresh: bool = False


class ClipMetadataResponse(BaseModel):
    job_id: str
    filename: str
    profile_key: str
    profile_label: str
    cached: bool = False
    transcript_source: Literal["ass", "timed_words", "candidates_excerpt", "user_context"] = "ass"
    opening_excerpt: str = ""
    top_titles: list[TitleCandidateOutput] = []
    all_titles: list[TitleCandidateOutput] = []
    description: str = ""
    hashtags: list[str] = []
    tags: list[str] = []
    tags_char_count: int = 0
    pinned_comment: str = ""
    target_queries: list[str] = []
    warnings: list[str] = []
    default_category_id: str = "24"
    default_language: str = "en"
    default_audio_language: str = "en"
    ranking_mode: Literal["llm", "heuristic_fallback"] = "llm"
    generated_at: str = ""


BrandingMode = Literal["watermark", "cinema_frame"]
WatermarkPosition = Literal["top-left", "top-right", "bottom-left", "bottom-right"]
BrandingJobStatus = Literal["queued", "rendering", "completed", "failed"]


class BrandingConfig(BaseModel):
    label: str = "Default Watermark"
    mode: BrandingMode = "watermark"
    logo_key: str = ""
    remove_dark_bg: bool = False
    position: WatermarkPosition = "top-right"
    scale_pct: int = 14
    opacity_pct: int = 85
    wordmark: str = ""
    handle: str = ""
    tagline: str = ""
    kicker: str = ""
    title: str = ""
    subtitle: str = ""
    accent_hex: str = "#92E0F5"
    glow_hex: str = "#46B4DC"


class BrandingProfileEntry(BrandingConfig):
    key: str
    source: Literal["local", "example"] = "local"


class BrandingProfilesResponse(BaseModel):
    has_local_file: bool
    profiles: list[BrandingProfileEntry] = []


class BrandingProfileSaveRequest(BrandingConfig):
    key: str


class BrandingLogoUploadRequest(BaseModel):
    logo_key: str
    data_url: str


class BrandingLogoUploadResponse(BaseModel):
    logo_key: str
    logo_url: str


class BrandingPreviewRequest(BaseModel):
    job_id: str
    filename: str
    preview_time_s: float = 2.0
    config: BrandingConfig


class BrandingPreviewResponse(BaseModel):
    image_data_url: str
    source_width: int
    source_height: int
    frame_width: int
    frame_height: int


class BrandingApplyRequest(BaseModel):
    job_id: str
    filename: str
    config: BrandingConfig


class BrandingJobResponse(BaseModel):
    render_id: str
    status: BrandingJobStatus
    job_id: str
    source_filename: str
    output_filename: str | None = None
    file_url: str | None = None
    mode: BrandingMode
    error: str | None = None


@dataclass(frozen=True)
class SourceMedia:
    path: Path
    work_dir: Path
    duration: float
    video_id: str | None
    from_cache: bool


@dataclass(frozen=True)
class AudioChunk:
    path: Path
    start: float
    end: float

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


@dataclass(frozen=True)
class Segment:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class Word:
    start: float
    end: float
    word: str


@dataclass(frozen=True)
class Transcript:
    segments: list[Segment]
    words: list[Word]


@dataclass(frozen=True)
class VideoGlossary:
    names: list[str] = field(default_factory=list)
    corrections: dict[str, str] = field(default_factory=dict)

    @property
    def whisper_prompt(self) -> str:
        cleaned = [n.strip() for n in self.names if str(n).strip()]
        return ", ".join(cleaned)[:800]

    def merged_with(
        self,
        *,
        names: list[str] | None = None,
        corrections: dict[str, str] | None = None,
    ) -> VideoGlossary:
        merged_names = list(self.names)
        seen = {n.strip().lower() for n in merged_names}
        for name in names or []:
            s = str(name).strip()
            if s and s.lower() not in seen:
                merged_names.append(s)
                seen.add(s.lower())
        merged_corr = dict(self.corrections)
        for src, dst in (corrections or {}).items():
            if str(src).strip():
                merged_corr[str(src).strip()] = str(dst).strip()
        return VideoGlossary(names=merged_names, corrections=merged_corr)


@dataclass(frozen=True)
class Sentence:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class TranscriptChunk:
    index: int
    start: float
    end: float
    estimated_tokens: int
    text: str


@dataclass
class ClipCandidate:
    chunk_index: int
    title: str
    raw_start: float
    raw_end: float
    score: float
    reason: str
    start: float | None = None
    end: float | None = None
    snap_mode: str = ""
    excerpt: str = ""
    id: int | None = None

    @property
    def duration(self) -> float:
        if self.start is None or self.end is None:
            return max(0.0, self.raw_end - self.raw_start)
        return max(0.0, self.end - self.start)

    def to_dict(self) -> dict:
        data: dict = {
            "chunk_index": self.chunk_index,
            "title": self.title,
            "raw_start": self.raw_start,
            "raw_end": self.raw_end,
            "score": self.score,
            "reason": self.reason,
        }
        if self.id is not None:
            data["id"] = self.id
        if self.start is not None and self.end is not None:
            data["start"] = self.start
            data["end"] = self.end
            data["duration"] = round(self.duration, 3)
            data["snap_mode"] = self.snap_mode
        if self.excerpt:
            data["excerpt"] = self.excerpt
        return data


@dataclass(frozen=True)
class RankedClip:
    id: int
    title: str
    start: float
    end: float
    score: float
    reason: str
    rank_source: str = "llm"
    score_parts: dict[str, int] | None = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "start": self.start,
            "end": self.end,
            "score": self.score,
            "reason": self.reason,
            "rank_source": self.rank_source,
            **({"score_parts": self.score_parts} if self.score_parts else {}),
        }


@dataclass
class JobRecord:
    status: JobStatus = "queued"
    active_stage: str = "Queued"
    status_note: str = ""
    clips: list[dict] = field(default_factory=list)
    error: str | None = None

    @property
    def display_stage(self) -> str:
        if self.status_note:
            return f"{self.active_stage} — {self.status_note}"
        return self.active_stage

    def snapshot(self) -> dict:
        data: dict = {
            "status": self.status,
            "stage": self.display_stage,
            "clips": list(self.clips),
        }
        if self.error is not None:
            data["error"] = self.error
        return data


class CaptionCue(BaseModel):
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)
    text: str = Field(min_length=1, max_length=240)


class Pause(BaseModel):
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)


class CaptionStyle(BaseModel):
    motion: Literal["still", "fade", "pop"] = "still"
    size: int = Field(default=80, ge=48, le=110)
    bottom: int = Field(default=19, ge=5, le=75)
    color: Literal["white", "gold", "mint"] = "white"


class MediaLayer(BaseModel):
    id: str = Field(pattern=r"^[a-f0-9]{32}$")
    kind: Literal["video", "music"]
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)
    offset: float = Field(default=0, ge=0, le=120, allow_inf_nan=False)
    layout: Literal["cover", "left", "right"] = "cover"


class AudioMix(BaseModel):
    source: int = Field(default=100, ge=0, le=100)
    music: int = Field(default=20, ge=0, le=100)
    fade: float = Field(default=0.5, ge=0, le=5, allow_inf_nan=False)


class StudioEdit(BaseModel):
    layers: list[MediaLayer] = Field(default_factory=list, max_length=8)
    mix: AudioMix = Field(default_factory=AudioMix)
    cuts: list[Pause] = Field(default_factory=list, max_length=180)
    revision: str = Field(min_length=1, max_length=64)
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)
    cues: list[CaptionCue] = Field(max_length=500)
    style: CaptionStyle = Field(default_factory=CaptionStyle)
    clean: bool = False
