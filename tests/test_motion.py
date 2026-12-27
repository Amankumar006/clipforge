"""Synthetic media only. Test real audio cuts, speaker decisions and editable exports."""

import shutil
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.application import create_app
from app.config import Settings
from app.models import CaptionCue, CaptionStyle, JobOptions, StudioEdit
from app.services.pauses import audio_levels, detect_pauses
from app.services.speaker import SpeakerTracker
from app.services.studio import motion_tags, trimmed_cues
from app.utils.ffmpeg import (
    probe_duration,
    resolve_ffmpeg,
    run_ffmpeg,
    run_json_command,
)


class SpeakerTests(unittest.TestCase):
    def follow(self, audible, both=False):
        track = SpeakerTracker(np.full(200, 0.1 if audible else 0), 6)
        boxes = np.zeros((2, 15), np.float32)
        for row, x in zip(boxes, (60, 240)):
            row[:4] = [x - 40, 30, 80, 120]
            row[10:14] = [x - 15, 112, x + 15, 112]
            row[14] = 0.9
        changes = []
        for i in range(8):
            frame = np.full((180, 320, 3), 170, np.uint8)
            for x in (60, 240):
                opening = 7 if i % 2 and (both or x == 240) else 1
                cv2.ellipse(frame, (x, 112), (14, opening), 0, 0, 360, (0, 0, 0), -1)
            chosen, changed = track.choose(frame, boxes if i % 2 else boxes[::-1], i/6, 60)
            if changed:
                changes.append(i)
        return changes, chosen[0][0]

    def test_turn_requires_evidence_and_audio(self):
        self.assertEqual(JobOptions(framing="speaker").framing, "speaker")
        self.assertEqual(self.follow(True), ([2], 200))
        self.assertEqual(self.follow(False), ([], 20))
        self.assertEqual(self.follow(True, both=True), ([], 20))


class CutTests(unittest.TestCase):
    def test_only_internal_long_pauses(self):
        for values in [[], [0] * 400, [0.2] + [0] * 69 + [0.2]]:
            self.assertEqual(detect_pauses(np.array(values)), [])
        gaps = detect_pauses(np.array([0] * 80 + [0.2] * 20 + [0] * 70 + [0.2] + [0] * 72))
        self.assertEqual([(p.start, p.end) for p in gaps], [(1.15, 1.55)])

    def test_cuts_intersect_trim_drop_hidden_cues_and_shorten_crossing_lines(self):
        edit = StudioEdit(revision="x", start=1, end=6, cuts=[dict(start=0.5, end=2), dict(start=3, end=4)],
                          cues=[dict(start=i, end=j, text=str(i)) for i, j in [(1, 1.5), (2, 3.5), (4, 7)]])
        self.assertEqual([(c.start, c.end, c.text) for c in trimmed_cues(edit, 7)],
                         [(0, 1, "2"), (1, 3, "4")])
        for pairs in [[(1, 5.8)], [(3, 4), (2, 3)], [(3, 4), (3.8, 6)], [(4, 8)], [(2, 2)]]:
            bad = StudioEdit(revision="x", start=1, end=6, cuts=[dict(start=a, end=b) for a, b in pairs], cues=[])
            with self.assertRaises(ValueError):
                trimmed_cues(bad, 7)

    def test_motion_is_bounded_and_opt_in(self):
        cue = CaptionCue(start=0, end=0.09, text="Example")
        self.assertEqual(motion_tags(cue, CaptionStyle()), "")
        self.assertEqual(motion_tags(cue, CaptionStyle(motion="fade")), r"{\fad(30,30)}")
        self.assertIn(r"\t(30,60,", motion_tags(cue, CaptionStyle(motion="pop")))
        with self.assertRaises(ValidationError):
            CaptionStyle(motion="custom")


@unittest.skipUnless(shutil.which("ffprobe") and shutil.which("ffmpeg"), "Requires FFmpeg")
class ExportTests(unittest.TestCase):
    def test_scan_render_reopen_with_synchronized_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ff = resolve_ffmpeg(require_libass=True)
            settings = Settings(root=root, base_url="", jobs_dir=root/"jobs", cache_dir=root/"cache",
                                secrets_dir=root/"secrets", video_encoder="libx264", ffmpeg_path=ff)
            path = root/"jobs"/"gap"/"clip1.mp4"
            path.parent.mkdir(parents=True)
            run_ffmpeg([ff, "-loglevel", "error", "-f", "lavfi", "-i", "color=black:s=180x320:r=20:d=6",
                        "-f", "lavfi", "-i", "sine=f=440:d=6", "-af",
                        "volume=0:enable='between(t,1,2.5)+between(t,3.5,5)'",
                        "-c:v", "libx264", "-c:a", "aac", str(path)])
            original = path.read_bytes()
            with TestClient(create_app(settings)) as client:
                url = "/studio/gap/clip1.mp4"
                edit = client.post(url+"/pauses").json()
                self.assertEqual(len(edit["cuts"]), 2)
                edit.update(start=0.2, end=5.8, style={"motion": "pop"},
                            cues=[dict(start=0.25, end=1, text="One"), dict(start=2.6, end=3.5, text="Two"),
                                  dict(start=5, end=5.8, text="Three")])
                saved = client.post(url+"/export", json=edit)
                self.assertEqual(saved.status_code, 200, saved.text)
                output = path.parent/saved.json()["filename"]
                state = client.get("/studio/gap/"+output.name).json()
                self.assertTrue(state["clean"])
                self.assertEqual(state["style"]["motion"], "pop")
                self.assertEqual([c["text"] for c in state["cues"]], ["One", "Two", "Three"])
                expected = 5.6 - sum(p["end"] - p["start"] for p in edit["cuts"])
                self.assertAlmostEqual(state["cues"][-1]["end"], expected, places=3)
                self.assertAlmostEqual(probe_duration(output), expected, delta=0.08)
                video = run_json_command(["ffprobe", "-v", "error", "-select_streams", "v:0",
                                          "-show_entries", "frame=pts_time", "-of", "json", str(output)],
                                         timeout=15)
                times = [float(f["pts_time"]) for f in video["frames"]]
                self.assertTrue(all(a < b for a, b in zip(times, times[1:])))
                self.assertAlmostEqual(times[-1], expected, delta=0.09)
                levels = audio_levels(ff, output, 0, 6)
                self.assertAlmostEqual(len(levels) / 100, expected, delta=0.06)
                self.assertEqual(detect_pauses(levels), [])
                for cue in state["cues"]:
                    mid = round(50 * (cue["start"] + cue["end"]))
                    self.assertGreater(levels[mid], 0.02)
                self.assertEqual(path.read_bytes(), original)
