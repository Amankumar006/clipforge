"""Test actual Studio imports and inspect the pixels and sound of exported layers."""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.application import create_app
from app.config import Settings
from app.models import MediaLayer, StudioEdit
from app.services import tracks
from app.services.pauses import audio_levels
from app.utils.ffmpeg import probe_duration, resolve_ffmpeg, run_ffmpeg


class LayerRules(unittest.TestCase):
    def test_boundaries(self):
        row = dict(id="a" * 32, kind="video", start=1, end=3)
        for override in [dict(id="../bad"), dict(offset=-1), dict(layout="edit"), dict(end=float("inf"))]:
            with self.assertRaises(ValidationError):
                MediaLayer(**{**row, **override})
        edit = dict(revision="test", start=0, end=3, cues=[])
        for override in [dict(mix={"music": 101}), dict(mix={"fade": -1}), dict(layers=[row] * 9)]:
            with self.assertRaises(ValidationError):
                StudioEdit(**edit, **override)


@unittest.skipUnless(shutil.which("ffprobe") and shutil.which("ffmpeg"), "Requires FFmpeg")
class TracksApi(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ff = resolve_ffmpeg(require_libass=True)
        self.settings = Settings(root=self.root, jobs_dir=self.root/"jobs", secrets_dir=self.root/"secrets",
                                 base_url="", cache_dir=self.root/"cache", ffmpeg_path=self.ff, video_encoder="libx264")
        self.client = TestClient(create_app(self.settings))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def upload(self, kind, data):
        return self.client.post("/studio/media/"+kind, content=data, headers={"Content-Type": "application/octet-stream"})

    def fixture(self, name, spec):
        path = self.root/name
        run_ffmpeg([self.ff, "-v", "error", "-f", "lavfi", "-i", spec, str(path)])
        return path.read_bytes()

    def test_reject_invalid_media_and_clean_staging(self):
        self.assertEqual(self.client.get("/studio/media/music/bad").status_code, 400)
        self.assertEqual(self.client.post("/studio/media/music", content=b"hello").status_code, 415)
        self.assertEqual(self.upload("video", b"").status_code, 400)
        self.assertEqual(self.upload("music", b"not audio").status_code, 400)
        with patch.object(tracks, "MAX_ASSET_BYTES", 2):
            self.assertEqual(self.upload("music", b"abc").status_code, 413)
        self.assertEqual(list(tracks.media_dir(self.settings).iterdir()), [])

    def test_mix_retime_and_reopen(self):
        folder = self.settings.jobs_dir/"demo"
        folder.mkdir(parents=True)
        source = folder/"clip1.mp4"
        run_ffmpeg([self.ff, "-v", "error", "-f", "lavfi", "-i", "color=blue:s=180x320:r=24:d=4",
                    "-f", "lavfi", "-i", "sine=f=220:d=4", "-c:v", "libx264", "-c:a", "aac", str(source)])
        video = self.upload("video", self.fixture("insert.mp4", "color=red:s=160x160:r=30:d=3")).json()
        sound = self.upload("music", self.fixture("test.wav", "sine=d=4:f=440")).json()
        self.assertEqual(self.client.get("/studio/media/music/"+sound["id"]).status_code, 200)
        self.assertEqual(self.client.get("/studio/media/video/"+sound["id"]).status_code, 400)
        path = "/studio/demo/clip1.mp4"
        revision = self.client.get(path).json()["revision"]
        inset = dict(**video, start=0.5, end=3, layout="right", offset=0.2)
        music = dict(**sound, start=1, end=3.75)
        edit = dict(revision=revision, start=0.25, end=4, layers=[music, inset], cuts=[dict(start=1.5, end=2)],
                    mix=dict(source=0, music=50, fade=0.4), cues=[dict(start=1, end=3, text="Overlay")])
        for items in [[inset, inset], [{**inset, "offset": 2.5}], [{**inset, "end": 4.3}],
                      [{**inset, "id": "1"*32}]]:
            self.assertEqual(self.client.post(path+"/export", json={**edit, "layers": items}).status_code, 400)
        output = self.client.post(path+"/export", json=edit)
        self.assertEqual(output.status_code, 200, output.text)
        filename = output.json()["filename"]
        saved = folder/filename
        self.assertAlmostEqual(probe_duration(saved), 3.25, delta=0.08)
        state = self.client.get("/studio/demo/"+filename).json()
        self.assertTrue(state["clean"])
        self.assertEqual(state["cues"], [dict(start=0.75, end=2.25, text="Overlay")])
        levels = audio_levels(self.ff, saved, 0, 4)
        self.assertLess(max(levels[:60]), 0.001)
        self.assertGreater(levels[140], 0.02)
        self.assertLess(levels[90], levels[140])
        self.assertLess(levels[292], levels[140])
        self.assertLess(max(levels[310:]), 0.001)
        capture = cv2.VideoCapture(str(saved))
        self.addCleanup(capture.release)
        for time, red in [(0.1, False), (0.75, True), (2.0, True), (2.6, False)]:
            capture.set(cv2.CAP_PROP_POS_MSEC, time * 1000)
            ok, frame = capture.read()
            self.assertTrue(ok)
            self.assertEqual(frame[250, 800, 2] > 200, red)
            self.assertGreater(frame[250, 200, 0], 200)
        self.assertAlmostEqual(probe_duration(source), 4, delta=0.05)
