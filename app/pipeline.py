"""Pipeline orchestration: runs stages in order and guarantees temp/chunk cleanup."""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import replace
from typing import TypeVar

from app.config import Settings
from app.jobs import JobStore
from app.models import SourceMedia
from app.services.audio import extract_audio_chunks
from app.services.download import prepare_source, uploaded_source
from app.services.highlights import local_highlights
from app.services.local_whisper import LocalWhisper, model_path
from app.services.render import render_clips
from app.services.select import pick_clips
from app.services.transcribe import load_full_cached_transcript, transcribe_chunks
from app.utils.cache import CacheStore
from app.utils.ffmpeg import resolve_ffmpeg
from app.utils.groq_client import GroqClient

T = TypeVar("T")


def _timed_stage(
    job_id: str,
    name: str,
    store: JobStore,
    timings: dict[str, float] | None,
    action: Callable[[], T],
) -> T:
    store.set_stage(job_id, name)
    started = time.perf_counter()
    print(f"[{job_id}] {name} started", flush=True)
    try:
        return action()
    finally:
        elapsed = time.perf_counter() - started
        if timings is not None:
            timings[name] = elapsed
        print(f"[{job_id}] {name} took {elapsed:.1f}s", flush=True)


def run_pipeline(
    job_id: str,
    url: str,
    *,
    settings: Settings,
    store: JobStore,
    cache: CacheStore,
    groq: GroqClient,
    processing: str = "groq",
    framing: str | None = None,
    captions_enabled: bool | None = None,
    prompt_names: list[str] | None = None,
    caption_corrections: dict[str, str] | None = None,
    stage_timings: dict[str, float] | None = None,
) -> None:
    """Execute download -> audio -> transcribe -> select -> render with cleanup."""
    use_captions = settings.captions_enabled if captions_enabled is None else captions_enabled
    job_folder = settings.jobs_dir / job_id
    source: SourceMedia | None = None
    transcription_done = False

    def on_stage(stage: str) -> None:
        store.set_stage(job_id, stage)

    def on_status(note: str) -> None:
        store.set_status_note(job_id, note)

    try:
        store.set_processing(job_id)
        local = processing == "local"
        if local:
            folder = model_path(settings.local_whisper_model)
            # Separate prompt and transcript caches by provider, model and exact snapshot.
            settings = replace(settings, whisper_model=f"local/{settings.local_whisper_model}/{folder.name}")
            cache = CacheStore(settings)
            engine = LocalWhisper(folder)
        elif processing == "groq" and url:
            groq.require_api_key()
            engine = groq
        else:
            raise ValueError("Choose a valid processing mode and source.")
        need_words = local or use_captions
        # Fail fast if captions are enabled and FFmpeg lacks libass support.
        resolve_ffmpeg(preferred_path=settings.ffmpeg_path, require_libass=use_captions)
        job_folder.mkdir(parents=True, exist_ok=True)

        source = _timed_stage(
            job_id,
            "Downloading video" if url else "Reading local video",
            store,
            stage_timings,
            lambda: (prepare_source(url, job_folder, settings, cache, on_stage=on_stage)
                     if url else uploaded_source(job_folder, settings)),
        )

        # Load per-video glossary (Whisper prompt names + caption phrase corrections).
        glossary = cache.load_glossary(source.video_id).merged_with(
            names=prompt_names,
            corrections=caption_corrections,
        )
        if source.video_id and (prompt_names or caption_corrections):
            cache.save_glossary(source.video_id, glossary)
        whisper_prompt = glossary.whisper_prompt

        # Skip FFmpeg audio extraction altogether when all transcripts are already cached
        # (with word timestamps if captions enabled, and matching any Whisper prompt).
        cached_transcript = load_full_cached_transcript(
            source.work_dir,
            cache,
            require_words=need_words,
            expected_prompt=whisper_prompt,
        )
        if cached_transcript is not None:
            transcript = cached_transcript
            transcription_done = True
            if stage_timings is not None:
                stage_timings["Extracting audio chunks"] = 0.0
                stage_timings["Transcribing audio chunks"] = 0.0
            print(f"[{job_id}] Full transcript cache hit; skipping audio extraction and Whisper", flush=True)
        else:
            chunks = _timed_stage(
                job_id,
                "Extracting audio chunks",
                store,
                stage_timings,
                lambda: extract_audio_chunks(source.path, source.work_dir, settings, cache),
            )
            transcript = _timed_stage(
                job_id,
                "Transcribing audio chunks",
                store,
                stage_timings,
                lambda: transcribe_chunks(
                    chunks,
                    source.work_dir,
                    settings,
                    cache,
                    engine,
                    require_words=need_words,
                    whisper_prompt=whisper_prompt,
                    on_stage=on_stage,
                    on_status=on_status,
                ),
            )
            transcription_done = True

        if not transcript.segments:
            raise RuntimeError("No speech found in the transcript.")

        picks = _timed_stage(
            job_id,
            "Scoring local highlights" if local else "Finding clips with Groq",
            store,
            stage_timings,
            lambda: local_highlights(
                transcript, source.duration, job_folder / "candidates.json", settings.top_clips,
            ) if local else pick_clips(
                job_id,
                transcript.segments,
                source.duration,
                job_folder / "candidates.json",
                settings,
                groq,
                on_stage=on_stage,
                on_status=on_status,
            ),
        )
        if not picks:
            raise RuntimeError("No usable clips found (is there speech?)")

        _timed_stage(
            job_id,
            "Rendering clips with FFmpeg",
            store,
            stage_timings,
            lambda: render_clips(
                source.path,
                picks,
                job_folder,
                job_id,
                settings,
                words=transcript.words,
                framing=framing,
                video_id=source.video_id,
                captions_enabled=use_captions,
                caption_corrections=glossary.corrections,
                source_duration=source.duration,
                on_stage=on_stage,
                on_clip=lambda clip: store.append_clip(job_id, clip),
            ),
        )
        store.complete(job_id)
    except Exception as exc:
        print(f"[{job_id}] Failed: {exc}", flush=True)
        store.fail(job_id, str(exc))
    finally:
        cleanup = [(cache.cleanup_temp, job_folder)]
        if source is not None:
            cleanup.append((cache.cleanup_temp, source.work_dir))
            if transcription_done or source.video_id is None:
                cleanup.append((cache.cleanup_chunks, source.work_dir))
        for action, directory in cleanup:
            try:
                action(directory)
            except OSError:
                logging.exception("Cleanup failed for job %s", job_id)
