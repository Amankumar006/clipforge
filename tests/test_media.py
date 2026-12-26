"""Offline integration checks with small, generated, silent source videos."""

import base64
import hashlib
import io
import shutil
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

from app.config import Settings
from app.models import BrandingConfig, RankedClip, Word
from app.services.branding import BrandingService
from app.services.library import list_library_jobs, resolve_clip
from app.services.render import render_clips
from app.utils.ffmpeg import CommandError, probe_duration, resolve_ffmpeg, run_ffmpeg


@unittest.skipUnless(shutil.which("ffprobe") and shutil.which("ffmpeg"), "Requires FFmpeg")
class MediaTests(unittest.TestCase):
    def test_captioned_cut_software_encoder(self):
        try:
            binary = resolve_ffmpeg(require_libass=True)
        except CommandError:
            self.skipTest("requires libass")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            folder = root / "jobs" / "demo"
            source = folder / "source" / "input.mp4"
            source.parent.mkdir(parents=True)
            settings = Settings(
                root=root,
                jobs_dir=folder.parent,
                cache_dir=root / "cache",
                base_url="",
                video_encoder="libx264",
                ffmpeg_path=binary,
            )
            run_ffmpeg(
                [
                    binary,
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=s=320x180:r=4:d=8",
                    "-f",
                    "lavfi",
                    "-i",
                    "anullsrc=d=8",
                    "-c:v",
                    "libx264",
                    "-c:a",
                    "aac",
                    str(source),
                ]
            )
            words = [
                Word(i, i + 0.7, word) for i, word in enumerate("A long test. Final cut ends.".split(), 1)
            ]
            clips = render_clips(
                source,
                [RankedClip(0, "Test", 1, 7.8, 90, "")],
                folder,
                "demo",
                settings,
                words=words,
                framing="full",
                captions_enabled=True,
            )
            self.assertEqual(clips[0]["end"], 7)
            self.assertAlmostEqual(probe_duration(folder / "clip1.mp4"), 6, delta=0.25)
            self.assertIn("A long test.", (folder / "clip1.ass").read_text())
            self.assertEqual(list_library_jobs(settings)[0].clips[0].end, 7)
            preview = BrandingService(settings).render_preview(
                "demo", "clip1.mp4", BrandingConfig(mode="cinema_frame"), 1
            )
            self.assertEqual(preview["frame_height"], 608)

    def test_full_frame_preview_and_immutable_derivatives(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            settings = Settings(root=root, jobs_dir=root / "jobs", cache_dir=root / "cache", base_url="")
            folder = settings.jobs_dir / "sample"
            source = folder / "source" / "input.mp4"
            source.parent.mkdir(parents=True)
            ffmpeg = resolve_ffmpeg()
            run_ffmpeg(
                [
                    ffmpeg,
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=s=320x180:r=4:d=7",
                    "-c:v",
                    "libx264",
                    str(source),
                ]
            )
            items = render_clips(
                source,
                [RankedClip(1, "Sample", 1, 6, 90, "Reason")],
                folder,
                "sample",
                settings,
                framing="full",
                captions_enabled=False,
                words=[Word(1.0, 1.3, "Early.")],
            )
            self.assertEqual(items[0]["end"], 6)
            self.assertEqual(resolve_clip(settings, "sample", "clip1.mp4").meta["transcript"], "Early.")
            service = BrandingService(settings)
            self.addCleanup(service.close)
            cinema = BrandingConfig(mode="cinema_frame", title="TEST")
            preview = service.render_preview("sample", "clip1.mp4", cinema, 0)
            self.assertEqual(preview["frame_height"], 608)
            files = {"clip1.mp4": hashlib.sha256((folder / "clip1.mp4").read_bytes()).digest()}
            parent = "clip1.mp4"
            for i, config in enumerate([cinema, cinema, BrandingConfig(handle="@test")]):
                job = service.enqueue_apply("sample", parent, config)
                service._queue.join()
                result = service.get_job(job["render_id"])
                self.assertEqual(result["status"], "completed", result.get("error"))
                name = result["output_filename"]
                self.assertNotIn(name, files)
                clip = resolve_clip(settings, "sample", name)
                self.assertEqual(clip.meta["parent"], parent)
                self.assertEqual(clip.meta["origin"], "clip1.mp4")
                self.assertEqual(clip.meta["start"], 1)
                self.assertEqual(clip.meta["end"], 6)
                if i == 0:
                    frame = root / "frame.png"
                    run_ffmpeg([ffmpeg, "-i", str(clip.path), "-frames:v", "1", str(frame)])
                    with Image.open(frame) as image:
                        actual = image.convert("RGB").resize((540, 960), Image.Resampling.LANCZOS)
                    expected = Image.open(
                        io.BytesIO(base64.b64decode(preview["image_data_url"].split(",")[1]))
                    )
                    self.assertLess(max(ImageStat.Stat(ImageChops.difference(actual, expected)).mean), 8)
                if i == 1:
                    parent = name
                files[name] = hashlib.sha256(clip.path.read_bytes()).digest()
            self.assertEqual(len(list_library_jobs(settings)[0].clips), 4)
            for name, digest in files.items():
                self.assertEqual(hashlib.sha256((folder / name).read_bytes()).digest(), digest)
