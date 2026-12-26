"""Offline failure, restart, timing and language checks."""

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from app.config import Settings
from app.jobs import JobQueue, JobStore
from app.models import (
    AudioChunk,
    BrandingConfig,
    ClipCandidate,
    ClipMetadataRequest,
    Segment,
    Word,
)
from app.pipeline import run_pipeline
from app.services import framing
from app.services.branding import BrandingService
from app.services.captions import apply_caption_corrections, refine_clip_end
from app.services.library import list_library_jobs, resolve_clip, stage_export
from app.services.metadata import (
    ChannelProfile,
    MetadataError,
    _select_top_distinct,
    clean_hashtags,
    generate_clip_metadata,
)
from app.services.select import build_ranking_prompt, chunk_transcript_with_overlap
from app.services.transcribe import transcribe_chunks
from app.utils.cache import CacheStore, merge_json, read_json, write_json_atomic
from app.utils.ffmpeg import CommandError, encode_video, ffmpeg_lock
from app.utils.text import sentence_end


class Reliability(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.settings = Settings(
            root=root,
            jobs_dir=root / "jobs",
            cache_dir=root / "cache",
            base_url="",
            branding_profiles_path=root / "profiles.json",
        )
        self.folder = self.settings.jobs_dir / "job"
        self.folder.mkdir(parents=True)

    def test_library_ready_identity_and_paging(self):
        for name in ("input.mp4", "input.tmp.mp4", ".hidden.mp4", "bad.tmp.mp4", "empty.mp4", "broken.mp4"):
            (self.folder / name).write_bytes(b"" if name == "empty.mp4" else b"bad")
        with self.assertRaises(RuntimeError):
            with stage_export(self.folder / "failed.mp4", {}) as temp:
                temp.write_bytes(b"partial")
                raise RuntimeError("encoder failed")
        self.assertEqual(list_library_jobs(self.settings), [])
        for bad in ("input.mp4", "../other/clip1.mp4", "empty.mp4", "broken.mp4"):
            with self.assertRaises(ValueError):
                resolve_clip(self.settings, "job", bad)
        with self.assertRaises(MetadataError):
            generate_clip_metadata(
                ClipMetadataRequest(job_id="../job", filename="test.mp4"), self.settings, Mock()
            )
        with (
            patch("app.services.library.probe_video_dimensions", return_value=(640, 360)),
            patch("app.services.library.probe_duration", return_value=9),
        ):
            (self.folder / "broken.mp4").unlink()
            (self.folder / "custom-name.mp4").write_bytes(b"legacy")
            write_json_atomic(self.folder / "candidates.json", [])
            for i in range(20):
                folder = self.folder.parent / str(i)
                folder.mkdir()
                (folder / "clip1.mp4").write_bytes(b"legacy")
                write_json_atomic(folder / "candidates.json", {"selected": [{"score": "invalid"}]})
            jobs = list_library_jobs(self.settings) + list_library_jobs(self.settings, offset=20)
            self.assertEqual(len({job.job_id for job in jobs}), 21)
            self.assertEqual(next(j for j in jobs if j.job_id == "job").clips[0].filename, "custom-name.mp4")
            target = self.folder / "new.mp4"
            with stage_export(target, {"start": 1, "end": 10}) as temp:
                temp.write_bytes(b"new")
                self.assertFalse(target.exists())
            with self.assertRaises(FileExistsError):
                with stage_export(target, {}) as temp:
                    temp.write_bytes(b"different")
            self.assertEqual(resolve_clip(self.settings, "job", target.name).meta["end"], 10)
            target.write_bytes(b"modified")
            with self.assertRaises(ValueError):
                resolve_clip(self.settings, "job", target.name)

    def test_trim_is_bounded(self):
        for words in ([], [Word(0, 0.5, "Early."), Word(29, 30, "late")], [Word(29, 30, "late")]):
            self.assertEqual(refine_clip_end(words, 0, 30), (30, None))
        self.assertEqual(refine_clip_end([Word(29, 30, "끝。")], 0, 30, video_duration=30), (30, 0))
        self.assertEqual(refine_clip_end([Word(28, 29, "끝."), Word(28.9, 31, "next")], 0, 30), (29, 0))
        self.assertEqual(refine_clip_end([Word(4, 4.5, "end.")], 0, 5), (5, None))

    def test_language_and_profile_keys(self):
        words = [Word(0, 1, "시험!"), Word(1, 2, "नमस्ते।")]
        corrected = apply_caption_corrections(words, {"시험": "시작", "नमस्ते": "हैलो"})
        self.assertEqual([w.word for w in corrected], ["시작!", "हैलो।"])
        self.assertTrue(sentence_end("好了。”"))
        self.assertFalse(sentence_end("ask Dr."))
        tags = clean_hashtags(["#नमस्ते#한국#中文"], default_hashtags=(), banned_phrases=())
        self.assertEqual(tags, ["नमस्ते", "한국", "中文"])
        values = ["처음", "세 번째", "처음!", "둘째"]
        self.assertEqual(len(_select_top_distinct([dict(text=t, angle="test") for t in values])), 3)
        prof = ChannelProfile("test", "Test")
        for key in ["default_language", "default_category_id", "label", "default_audio_language"]:
            self.assertNotEqual(prof.fingerprint(), replace(prof, **{key: "different"}).fingerprint())

    def test_concurrent_saves(self):
        path = self.folder / "metadata.json"
        service = BrandingService(self.settings)

        def save(i):
            merge_json(path, {str(i): i})
            service.save_profile(str(i), BrandingConfig(label=str(i)))

        with ThreadPoolExecutor(8) as pool:
            list(pool.map(save, range(24)))
        self.assertEqual(len(read_json(path)), 24)
        self.assertEqual(len(read_json(self.settings.branding_profiles_path)), 24)

    def test_fresh_and_cached_timing(self):
        cache = CacheStore(self.settings)
        chunk = AudioChunk(self.folder / "speech.mp3", 0, 10)
        groq = Mock()

        def run(data):
            groq.transcribe_chunk.return_value = data
            return transcribe_chunks([chunk], self.folder, self.settings, cache, groq)

        for bad in (
            {"text": "speech"},
            {"text": "speech", "words": [{}]},
            {"segments": [{"text": "speech", "end": 5}]},
        ):
            with self.assertRaises(ValueError):
                run(bad)
            self.assertFalse(cache.transcript_path(self.folder, "speech").exists())
        cache.save_transcript(self.folder, "speech", {"text": "speech", "words": [{}]})
        self.assertIsNone(cache.load_transcript(self.folder, "speech", require_words=True))
        self.assertEqual(run({"segments": [], "words": []}).words, [])
        self.assertEqual(cache.load_transcript(self.folder, "speech", require_words=True)["words"], [])

    def test_prompt_limits(self):
        segments = [Segment(0, 4, "a" * 20000)]
        chunks = chunk_transcript_with_overlap(segments, 600, 60, 1000)
        self.assertTrue(all(c.estimated_tokens <= 1000 for c in chunks))
        self.assertEqual(sum(c.text.count("a") for c in chunks), 20000)
        items = [ClipCandidate(i, "t" * 50, i, i + 30, 91, "reason", i, i + 30, id=i) for i in range(36)]
        prompt, _, estimate = build_ranking_prompt(items, 5, 1000)
        self.assertLessEqual(estimate, 1000)
        self.assertEqual(len(json.loads(prompt.split("\n\n")[-1])), 36)

    def test_worker_and_recovery(self):
        path = self.folder / "history.json"
        store = JobStore(path)
        first, second = store.create(), store.create()
        store.set_processing(first)
        restored = JobStore(path)
        self.assertTrue(all("restart" in r["error"] for r in restored.list_jobs().values()))
        cache = Mock()
        cache.cleanup_temp.side_effect = PermissionError("unlink")
        groq = Mock()
        groq.require_api_key.side_effect = RuntimeError("offline")
        finished = threading.Event()

        def handler(key, url, *_):
            run_pipeline(key, url, settings=self.settings, store=store, cache=cache, groq=groq)
            if key == first:
                raise RuntimeError("unexpected exception")
            finished.set()

        queue = JobQueue(handler)
        with self.assertLogs(level="ERROR") as logged:
            queue.submit(first, "offline")
            queue.submit(second, "offline")
            self.assertTrue(finished.wait(5))
            queue.stop()
        self.assertIn("Cleanup failed", str(logged.output))
        self.assertEqual(store.get(second)["status"], "failed")

    def test_partial_frame_timeout_reaps_child(self):
        spawn = subprocess.Popen
        children = []

        def launch(cmd, **kwargs):
            child = spawn(
                [sys.executable, "-c", "import time,os; os.write(1,b'x'); time.sleep(60)"], **kwargs
            )
            children.append(child)
            return child

        with patch.object(framing, "SAMPLE_TIMEOUT", 0.3), patch.object(subprocess, "Popen", launch):
            with self.assertRaises(TimeoutError):
                framing._sample_and_detect(
                    self.folder, 0, 5, 640, 360, 2, self.settings.face_model_path, "ffmpeg"
                )
        self.assertFalse(ffmpeg_lock.locked())
        self.assertIsNotNone(children[0].returncode)

    def test_encoder_fallback_only_for_hardware_failure(self):
        with (
            patch("app.utils.ffmpeg.choose_encoder", side_effect=["h264_videotoolbox", "libx264"]),
            patch("app.utils.ffmpeg.run_ffmpeg", side_effect=[CommandError("-12903"), None]) as run,
        ):
            encode_video(["ffmpeg", "-y"], self.folder / "test", self.settings)
            self.assertIn("libx264", run.call_args.args[0])
        with (
            patch("app.utils.ffmpeg.choose_encoder", return_value="h264_videotoolbox"),
            patch("app.utils.ffmpeg.run_ffmpeg", side_effect=CommandError("bad filter")) as run,
        ):
            with self.assertRaises(CommandError):
                encode_video(["ffmpeg"], self.folder / "test", self.settings)
            run.assert_called_once()
