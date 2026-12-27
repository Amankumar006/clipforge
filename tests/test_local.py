"""Exercise local selection and privacy without a model download or external service."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import quote

from fastapi.testclient import TestClient

from app.application import create_app
from app.config import Settings
from app.jobs import JobStore
from app.models import AudioChunk, SourceMedia, Transcript, Word
from app.pipeline import run_pipeline
from app.services.highlights import local_highlights
from app.services.local_whisper import model_path
from app.utils.cache import CacheStore

HOOK = "How do you save time? First cut the 3 long pauses and listen again."
ANSWER = "A hummingbird can hover because its wings move in both directions at great speed."


def timed(text, start=0.0):
    return [Word(start + i * 0.5, start + i * 0.5 + 0.46, word)
            for i, word in enumerate(text.split())]


class LocalTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.settings = Settings(root=self.root, base_url="", jobs_dir=self.root/"jobs",
                                 cache_dir=self.root/"cache", secrets_dir=self.root/"secrets")

    def rank(self, words, duration=70, cap=5):
        return local_highlights(Transcript([], words), duration, self.root/"candidates.json", cap)

    def test_diverse_non_overlapping_selection_and_explanation(self):
        words = timed(HOOK) + timed(HOOK, 12) + timed(ANSWER, 30)
        clips = self.rank(words)
        self.assertEqual(len(clips), 2)
        self.assertEqual(self.rank(words, cap=1), clips[:1])
        self.assertEqual(clips[0].start, 0)
        self.assertLessEqual(clips[0].end, clips[1].start)
        self.assertIn("Question", clips[0].reason)
        self.assertGreater(clips[0].score, clips[1].score)
        for clip in clips:
            self.assertTrue(5 <= clip.end - clip.start <= 60)
            self.assertEqual(sum(clip.score_parts.values()), clip.score)
            self.assertTrue(all(0 <= x <= 25 for x in clip.score_parts.values()))

    def test_no_speech_filler_and_short_clips(self):
        for words in [[], timed("um " * 40), timed("okay " * 25), timed("just a short sentence.")]:
            self.assertEqual(self.rank(words), [])
        self.assertEqual(self.rank(timed(HOOK), duration=4), [])

    def test_hindi_and_long_unpunctuated_transcript(self):
        text = "क्या आप जानते हैं कि बादल कैसे बनते हैं? पानी भाप बनकर ऊपर जाता है।"
        pick = self.rank(timed(text), duration=7.5)[0]
        self.assertIn("क्या", pick.title)
        self.assertLessEqual(pick.end, 7.5)
        long = self.rank(timed(" ".join(f"word{i}" for i in range(400))), duration=200)
        self.assertGreater(len(long), 1)
        for i, a in enumerate(long):
            for b in long[i + 1:]:
                self.assertTrue(a.end <= b.start or b.end <= a.start)

    def test_missing_model_fails_closed(self):
        with self.assertRaises(ValueError):
            model_path("../../invalid")
        with (TestClient(create_app(self.settings)) as client,
              patch("app.routes.jobs.model_path", side_effect=RuntimeError("Missing model")),
              patch("app.application.run_pipeline") as run):
            self.assertFalse(client.get("/processing").json()["local_ready"])
            self.assertEqual(client.post("/jobs/file", content=b"test").status_code, 409)
            data = {"processing": "local", "url": "https://example.invalid/"}
            self.assertEqual(client.post("/jobs", json=data).status_code, 409)
            self.assertEqual(client.post("/jobs", json={**data, "processing": "bad"}).status_code, 422)
            self.assertEqual(client.get("/jobs").json(), {})
        run.assert_not_called()

    def test_file_constraints_and_upload_options(self):
        raw = b"\0\0\0\x18ftypisom" + b"stub"
        headers = {"Content-Type": "application/octet-stream"}
        with (patch("app.routes.jobs.model_path", return_value=self.root),
              patch("app.application.run_pipeline") as run, TestClient(create_app(self.settings)) as client):
            post = lambda body: client.post("/jobs/file", headers=headers, content=body)
            self.assertEqual(post(b"").status_code, 400)
            self.assertEqual(post(b"not video content").status_code, 415)
            with patch("app.routes.jobs.MAX_UPLOAD_BYTES", 10):
                self.assertEqual(post(raw).status_code, 413)
            self.assertFalse(list(self.settings.jobs_dir.glob(".upload-*")))
            self.assertEqual(client.get("/jobs").json(), {})
            headers["X-ClipForge-Options"] = quote(json.dumps({"framing": "center", "prompt_names": ["मीरा"]}))
            job = post(raw).json()["job_id"]
            self.assertEqual((self.settings.jobs_dir/job/"source/input.mp4").read_bytes(), raw)
        run.assert_called_once()
        self.assertEqual(run.call_args.args, (job, ""))
        self.assertEqual(run.call_args.kwargs["processing"], "local")
        self.assertEqual(run.call_args.kwargs["prompt_names"], ["मीरा"])

    def test_local_pipeline_reuses_transcript_without_cloud_calls(self):
        store = JobStore()
        groq = Mock()
        seen = []
        video = self.root / "input.mp4"

        def prepare(url, folder, settings, cache, **kwargs):
            work = cache.settings_dir("test")
            seen.append(work)
            return SourceMedia(video, work, 8, "test", True)

        words = timed(HOOK)
        response = {"segments": [{"start": 0, "end": 7, "text": HOOK}],
                    "words": [vars(w) for w in words]}
        with (patch("app.pipeline.model_path", return_value=self.root/"revision"),
              patch("app.pipeline.resolve_ffmpeg"), patch("app.pipeline.prepare_source", side_effect=prepare),
              patch("app.pipeline.extract_audio_chunks", return_value=[AudioChunk(self.root/"chunk.mp3", 0, 8)]) as audio,
              patch("app.pipeline.LocalWhisper.transcribe_chunk", return_value=response) as decode,
              patch("app.pipeline.render_clips") as render):
            for _ in range(2):
                key = store.create()
                run_pipeline(key, "https://example.invalid/", settings=self.settings, store=store,
                             cache=CacheStore(self.settings), groq=groq, processing="local", captions_enabled=False,
                             prompt_names=["Meera"])
                self.assertEqual(store.get(key)["status"], "completed")
        self.assertEqual(groq.mock_calls, [])
        self.assertEqual(render.call_count, 2)
        self.assertEqual(render.call_args.args[1][0].rank_source, "local")
        audio.assert_called_once()
        decode.assert_called_once()
        self.assertEqual(decode.call_args.kwargs["prompt"], "Meera")
        self.assertEqual(CacheStore(self.settings).load_glossary("test").names, [])
        self.assertEqual(seen[0], seen[1])
        self.assertNotEqual(seen[0], CacheStore(self.settings).settings_dir("test"))
