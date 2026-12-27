"""End-to-end edits use only the procedural scene and a temporary workspace."""

import shutil
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.application import create_app
from app.config import Settings
from app.models import RankedClip, StudioEdit, Word
from app.services import studio
from app.services.library import resolve_clip
from app.services.render import render_clips
from app.utils.ffmpeg import probe_duration, probe_video_dimensions, resolve_ffmpeg


def payload(**parts):
    return StudioEdit.model_validate(dict({"revision": "test", "start": 1, "end": 4, "cues": []}, **parts))


class EditRules(unittest.TestCase):
    def test_retime_truncated_cues(self):
        rows = [dict(start=i, end=i+2, text=str(i)) for i in (0, 2, 4)]
        cues = studio.trimmed_cues(payload(cues=rows), 6)
        self.assertEqual([(c.start, c.end, c.text) for c in cues], [(0, 1, "0"), (1, 3, "2")])

    def test_invalid_edits(self):
        for args in [dict(start=3.9), dict(end=7), dict(cues=[dict(start=2, end=1, text="a")]),
                     dict(cues=[dict(start=0, end=2, text="a"), dict(start=1, end=3, text="b")]),
                     dict(cues=[dict(start=1, end=2, text=" ")])]:
            with self.assertRaises(ValueError):
                studio.trimmed_cues(payload(**args), 6)
        for args in [dict(start=float("nan")), dict(style=dict(color="unsupported")),
                     dict(style=dict(size=200))]:
            with self.assertRaises(ValidationError):
                payload(**args)


@unittest.skipUnless(all(shutil.which(tool) for tool in ("node", "ffprobe", "ffmpeg")), "Requires Node and FFmpeg")
class StudioApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name)
        cls.settings = Settings(root=root, base_url="", jobs_dir=root / "jobs", cache_dir=root / "cache",
                                secrets_dir=root / "secrets", video_encoder="libx264",
                                ffmpeg_path=resolve_ffmpeg(require_libass=True))

    def test_sample_export_download_reopen_and_identity(self):
        with TestClient(create_app(self.settings)) as client:
            path = "/studio/sample/eclipse.mp4"
            before = client.get("/studio/sample/video.mp4").content
            info = client.get(path).json()
            edit = payload(revision=info["revision"], start=1, end=2.5,
                           cues=[dict(start=0, end=2, text="New line.")]).model_dump()
            for invalid in [dict(revision="expired"), dict(clean=True), dict(end=7)]:
                self.assertEqual(client.post(path+"/export", json={**edit, **invalid}).status_code, 400)
            result = client.post(path+"/export", json=edit)
            self.assertEqual(result.status_code, 200, result.text)
            item = result.json()
            clip = resolve_clip(self.settings, item["job_id"], item["filename"])
            self.assertEqual(probe_video_dimensions(clip.path), (1080, 1920))
            self.assertAlmostEqual(probe_duration(clip.path), 1.5, delta=0.1)
            self.assertEqual(clip.meta["transcript"], "New line.")
            self.assertEqual(client.get(item["file_url"]).content, clip.path.read_bytes())
            saved = "/studio/" + item["job_id"] + "/" + item["filename"]
            state = client.get(saved).json()
            self.assertEqual(state["cues"], [dict(start=0, end=1, text="New line.")])
            preview = saved + "/preview?revision="
            self.assertEqual(client.get(preview+"old").status_code, 404)
            self.assertEqual(client.get(preview+state["revision"]).status_code, 200)
            self.assertEqual(before, client.get("/studio/sample/video.mp4").content)
            self.assertEqual(client.get("/studio/sample/input.mp4").status_code, 400)

    def test_caption_replacement_requires_original(self):
        root = self.settings.jobs_dir / "test"
        source = root / "source/input.mp4"
        source.parent.mkdir(parents=True)
        shutil.copyfile(studio.sample(self.settings).path, source)
        render_clips(source, [RankedClip(0, "Test", 0, 6, 0, "")], root, "test", self.settings,
                     words=[Word(0, 2, "Moon")], framing="center", captions_enabled=True)
        clip = resolve_clip(self.settings, "test", "clip1.mp4")
        self.assertTrue(studio.describe(clip)["needs_preview"])
        info = studio.prepare(self.settings, clip)
        self.assertTrue(info["clean"])
        self.assertEqual(info["cues"][0]["text"], "Moon")
        studio.layer(clip).unlink()
        source.unlink()
        with self.assertRaisesRegex(ValueError, "missing or changed"):
            studio.prepare(self.settings, clip)
