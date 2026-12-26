"""Exercise production routes with temporary state, without loading user settings."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.application import create_app
from app.config import Settings


class ApiTests(unittest.TestCase):
    def test_jobs_and_clip_boundaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            settings = Settings(
                root=root,
                jobs_dir=root / "jobs",
                secrets_dir=root / "secrets",
                cache_dir=root / "cache",
                base_url="",
                captions_enabled=False,
            )
            job = settings.jobs_dir / "saved"
            job.mkdir(parents=True)
            (job / "input.mp4").write_bytes(b"private input")
            (job / "custom.mp4").write_bytes(b"export")
            with (
                TestClient(create_app(settings)) as client,
                patch("app.services.library._probe", return_value=6),
            ):
                self.assertEqual(
                    client.get("/jobs/defaults/config").json(), {"framing": "smart", "captions": False}
                )
                self.assertEqual(client.get("/branding/jobs").json(), [])
                self.assertEqual(client.get("/files/saved/input.mp4").status_code, 404)
                self.assertEqual(client.get("/files/saved/custom.mp4").content, b"export")
                rows = client.get("/library/jobs").json()
                self.assertEqual([c["filename"] for c in rows[0]["clips"]], ["custom.mp4"])
                self.assertEqual(client.get("/library/jobs?offset=1").json(), [])
                for name in ("input.mp4", "../saved/custom.mp4"):
                    payload = {"job_id": "saved", "filename": name}
                    for path, extra in [
                        ("/branding/apply", {"config": {}}),
                        ("/branding/preview", {"config": {}}),
                        ("/clips/metadata", {}),
                        ("/youtube/upload", {"title": "x", "channel_id": "test"}),
                    ]:
                        self.assertEqual(client.post(path, json={**payload, **extra}).status_code, 400)
                self.assertFalse((job / "metadata.json").exists())
                self.assertEqual(client.get("/youtube/uploads").json(), [])
                with patch("app.application.run_pipeline") as run:
                    ids = [
                        client.post(
                            "/jobs", json={"url": "https://example.invalid/", "framing": "full"}
                        ).json()["job_id"]
                        for _ in range(2)
                    ]
                    self.assertEqual(set(client.get("/jobs").json()), set(ids))
            self.assertEqual(run.call_count, 2)
            self.assertEqual(run.call_args.kwargs["framing"], "full")
            with TestClient(create_app(settings)) as restarted:
                rows = restarted.get("/jobs").json()
                self.assertTrue(all("restart" in rows[key]["error"] for key in ids))
