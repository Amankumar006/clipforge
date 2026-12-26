"""Unit tests for persistent YouTube upload queue, retry/reschedule, and schedule lookup."""
from __future__ import annotations

import json
import os
import stat
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx

from app.config import Settings
from app.models import YouTubeUploadPatchRequest, YouTubeUploadRequest
from app.services.resumable import UnconfirmedUpload, upload_stream
from app.services.schedule import _suggest_next_slot, build_schedule
from app.services.youtube import YouTubeError, YouTubeService


class FakeYouTubeTransport(httpx.BaseTransport):
    def __init__(
        self,
        *,
        fail_init_with_limit: bool = False,
        scheduled_items: list[dict[str, Any]] | None = None,
    ) -> None:
        self.fail_init_with_limit = fail_init_with_limit
        self.scheduled_items = scheduled_items or []
        self.upload_counter = 0

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.method == "POST" and "/upload/youtube/v3/videos" in url:
            if self.fail_init_with_limit:
                return httpx.Response(
                    400,
                    json={
                        "error": {
                            "message": "The user has exceeded the number of videos they may upload.",
                            "errors": [{"reason": "uploadLimitExceeded"}],
                        }
                    },
                )
            return httpx.Response(
                200,
                headers={"Location": "https://www.googleapis.com/upload/mock-session"},
            )
        if request.method == "PUT" and "mock-session" in url:
            self.upload_counter += 1
            return httpx.Response(200, json={"id": f"MOCK_VID_{self.upload_counter}"})
        if request.method == "GET" and "/youtube/v3/channels" in url:
            return httpx.Response(
                200,
                json={"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU_TEST"}}}]},
            )
        if request.method == "GET" and "/youtube/v3/playlistItems" in url:
            return httpx.Response(
                200,
                json={"items": [{"contentDetails": {"videoId": it["id"]}} for it in self.scheduled_items]},
            )
        if request.method == "GET" and "/youtube/v3/videos" in url:
            return httpx.Response(200, json={"items": self.scheduled_items})
        return httpx.Response(404, json={"error": {"message": f"Unhandled {request.method} {url}"}})


def _make_settings(root: Path) -> Settings:
    jobs = root / "jobs"
    secrets = root / ".secrets"
    jobs.mkdir(parents=True, exist_ok=True)
    secrets.mkdir(parents=True, exist_ok=True)
    (jobs / "j1").mkdir()
    (jobs / "j1" / "clip1.mp4").write_bytes(b"0" * 1024)
    tokens = {
        "UC_TEST": {
            "id": "UC_TEST",
            "title": "Test Channel",
            "custom_url": "@test",
            "thumbnail_url": "",
            "client_key": "default",
            "access_token": "tok-valid",
            "refresh_token": "ref-valid",
            "expires_at": time.time() + 3600,
            "connected_at": datetime.now(timezone.utc).isoformat(),
        }
    }
    (secrets / "youtube_tokens.json").write_text(json.dumps(tokens), encoding="utf-8")
    return Settings(
        root=root,
        base_url="http://localhost:8000",
        jobs_dir=jobs,
        cache_dir=root / "cache",
        secrets_dir=secrets,
    )


def _wait_terminal(svc: YouTubeService, upload_id: str) -> dict[str, Any]:
    for _ in range(50):
        rec = svc.get_upload(upload_id)
        if rec and rec["status"] in ("completed", "failed"):
            return rec
        time.sleep(0.05)
    raise AssertionError("Upload worker did not finish in time")


class TestYouTubeQueueAndSchedule(unittest.TestCase):
    def setUp(self):
        probe = patch("app.services.library._probe", return_value=1.0)
        probe.start()
        self.addCleanup(probe.stop)

    def test_claim_uses_last_edit_and_pins_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp).resolve())
            blocked, release = threading.Event(), threading.Event()
            posts = []
            transport = FakeYouTubeTransport()

            def handle(req):
                if req.method == "POST":
                    posts.append(json.loads(req.content))
                    if len(posts) == 1:
                        blocked.set()
                        release.wait(5)
                return transport.handle_request(req)

            with httpx.Client(transport=httpx.MockTransport(handle)) as client:
                svc = YouTubeService(settings, http_client=client)
                try:
                    req = YouTubeUploadRequest(job_id="j1", filename="clip1.mp4", title="First",
                                               privacy_status="public", channel_id="UC_TEST")
                    svc.enqueue_upload(req)
                    self.assertTrue(blocked.wait(3))
                    uid = svc.enqueue_upload(req)["upload_id"]
                    future = "2099-01-01T12:00:00Z"
                    svc.update_upload_entry(uid, YouTubeUploadPatchRequest(title="New", publish_at=future))
                    other = settings.jobs_dir / "j1" / "other.mp4"
                    other.write_bytes(b"old")
                    replaced = svc.enqueue_upload(req.model_copy(update={"filename": other.name}))
                    other.write_bytes(b"changed")
                    release.set()
                    svc._upload_queue.join()
                    self.assertEqual(len(posts), 2)
                    self.assertEqual(posts[1]["snippet"]["title"], "New")
                    self.assertEqual(posts[1]["status"]["privacyStatus"], "private")
                    self.assertEqual(posts[1]["status"]["publishAt"], future)
                    self.assertEqual(svc.get_upload(replaced["upload_id"])["status"], "failed")
                finally:
                    release.set()
                    svc.close()

    def test_probe_acknowledges_final_chunk_once(self):
        for code in (200, 201):
            calls = []

            def handle(req):
                calls.append(req.headers["Content-Range"])
                if len(calls) == 1:
                    return httpx.Response(308, headers={"Range": "bytes=0-3"})
                if len(calls) == 2:
                    raise httpx.ReadTimeout("lost response")
                return httpx.Response(code, json={"id": "done"})

            with httpx.Client(transport=httpx.MockTransport(handle)) as client:
                completed = upload_stream(client, "https://test.invalid", "", BytesIO(b"abcdefgh"), 8, 4, lambda p: None)
            self.assertEqual(completed, "done")
            self.assertEqual(calls, ["bytes 0-3/8", "bytes 4-7/8", "bytes */8"])

    def test_stalled_or_missing_ranges_are_bounded(self):
        for headers in ({}, {"Range": "bytes=0-2"}):
            calls = []

            def handle(req):
                calls.append(req.headers["Content-Range"])
                return httpx.Response(308, headers=headers)

            with httpx.Client(transport=httpx.MockTransport(handle)) as client:
                with self.assertRaises(RuntimeError if headers else UnconfirmedUpload):
                    upload_stream(client, "https://test.invalid", "", BytesIO(b"abcdefgh"), 8, 8, lambda p: None)
            self.assertLessEqual(len(calls), 5)
            if not headers:
                self.assertEqual(calls[1:], ["bytes */8"] * 3)

    def test_unknown_final_status_blocks_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp).resolve())
            transport = FakeYouTubeTransport()

            def handle(req):
                if req.method == "PUT":
                    if req.content:
                        raise httpx.ReadTimeout("lost")
                    return httpx.Response(404)
                return transport.handle_request(req)

            with httpx.Client(transport=httpx.MockTransport(handle)) as client:
                svc = YouTubeService(settings, http_client=client)
                try:
                    uid = svc.enqueue_upload(YouTubeUploadRequest(
                        job_id="j1", filename="clip1.mp4", title="First", channel_id="UC_TEST"))["upload_id"]
                    self.assertTrue(_wait_terminal(svc, uid)["needs_verification"])
                    with self.assertRaises(YouTubeError):
                        svc.retry_upload(uid)
                finally:
                    svc.close()

    def test_history_keeps_active_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            svc = YouTubeService(_make_settings(Path(tmp).resolve()))
            try:
                svc._uploads = {"active": {"status": "uploading"}, "retried": {"status": "queued"}}
                svc._uploads.update({str(i): {"status": "completed"} for i in range(205)})
                svc._persist_uploads_locked()
                self.assertIn("active", svc._uploads)
                self.assertIn("retried", svc._uploads)
                self.assertNotIn("0", svc._uploads)
            finally:
                svc.close()

    def test_partial_history_is_visible(self):
        result = build_schedule("test", [], [], now_utc=datetime(2027, 1, 1, tzinfo=timezone.utc),
                                tz_offset_minutes=330, max_per_day=3, min_gap_hours=3.5,
                                candidate_publish_at=None, partial=True)
        self.assertIn("Partial schedule", result["warnings"][0])

    def test_slots_with_fixed_clock_and_no_capacity(self):
        tz = timezone(timedelta(minutes=330))
        for hour, expected in [(8, "01T12:00"), (16, "02T08:00"), (19, "02T08:00")]:
            now = datetime(2027, 1, 1, hour, tzinfo=timezone.utc)
            args = dict(now_utc=now, occupied_dts=[], tz=tz, max_per_day=3, min_gap_hours=3.5)
            self.assertIn(expected, _suggest_next_slot(**args, daily_counts={}))
            full = {(now.astimezone(tz).date() + timedelta(days=i)).isoformat(): 3 for i in range(15)}
            self.assertEqual(_suggest_next_slot(**args, daily_counts=full), "")

    def test_persistence_restart_recovery_patch_and_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp).resolve())
            future_1 = (datetime.now(timezone.utc) + timedelta(days=2)).strftime("%Y-%m-%dT12:00:00Z")
            future_2 = (datetime.now(timezone.utc) + timedelta(days=3)).strftime("%Y-%m-%dT13:00:00Z")

            transport = FakeYouTubeTransport(fail_init_with_limit=True)
            client = httpx.Client(transport=transport)
            svc = YouTubeService(settings, http_client=client)
            try:
                enq = svc.enqueue_upload(
                    YouTubeUploadRequest(
                        job_id="j1",
                        filename="clip1.mp4",
                        channel_id="UC_TEST",
                        title="Initial Title",
                        description="Initial desc",
                        tags=["alpha", "beta"],
                        privacy_status="public",
                        publish_at=future_1,
                    )
                )
                self.assertNotIn("request", enq)
                self.assertEqual(enq["privacy_status"], "private")  # forced by publish_at
                failed = _wait_terminal(svc, enq["upload_id"])
                self.assertEqual(failed["status"], "failed")
                self.assertIn("daily upload limit", failed["error"])

                # Queue persisted with 0600 permissions
                qpath = settings.secrets_dir / "upload_queue.json"
                self.assertTrue(qpath.is_file())
                mode = stat.S_IMODE(os.stat(qpath).st_mode)
                self.assertEqual(mode, 0o600)

                # Simulate an abrupt server crash entry still marked 'uploading'
                raw = json.loads(qpath.read_text(encoding="utf-8"))
                raw["crashed1"] = {**raw[enq["upload_id"]], "upload_id": "crashed1", "status": "uploading"}
                qpath.write_text(json.dumps(raw), encoding="utf-8")
            finally:
                svc.close()

            # Restart service with upload now succeeding
            transport2 = FakeYouTubeTransport(fail_init_with_limit=False)
            client2 = httpx.Client(transport=transport2)
            svc2 = YouTubeService(settings, http_client=client2)
            try:
                crashed = svc2.get_upload("crashed1")
                self.assertIsNotNone(crashed)
                assert crashed is not None
                self.assertEqual(crashed["status"], "failed")
                self.assertIn("server restart", crashed["error"])
                self.assertNotIn("request", crashed)

                # Patch metadata & schedule before retry
                patched = svc2.update_upload_entry(
                    enq["upload_id"],
                    YouTubeUploadPatchRequest(title="Updated Title", publish_at=future_2),
                )
                self.assertEqual(patched["title"], "Updated Title")
                self.assertEqual(patched["publish_at"], future_2)
                self.assertEqual(patched["privacy_status"], "private")

                # Retry succeeds and increments attempts
                retried = svc2.retry_upload(enq["upload_id"])
                self.assertEqual(retried["attempts"], 2)
                done = _wait_terminal(svc2, enq["upload_id"])
                self.assertEqual(done["status"], "completed")
                self.assertEqual(done["video_id"], "MOCK_VID_1")

                # Completed uploads cannot be retried or patched locally
                with self.assertRaises(YouTubeError):
                    svc2.retry_upload(enq["upload_id"])
                with self.assertRaises(YouTubeError):
                    svc2.update_upload_entry(enq["upload_id"], YouTubeUploadPatchRequest(title="Nope"))
            finally:
                svc2.close()

    def test_retry_rejects_past_schedule_without_new_time(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp).resolve())
            qpath = settings.secrets_dir / "upload_queue.json"
            past = (datetime.now(timezone.utc) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
            qpath.write_text(
                json.dumps({
                    "old1": {
                        "upload_id": "old1",
                        "status": "failed",
                        "progress": 0,
                        "channel_id": "UC_TEST",
                        "channel_title": "Test Channel",
                        "title": "Old",
                        "filename": "clip1.mp4",
                        "job_id": "j1",
                        "privacy_status": "private",
                        "publish_at": past,
                        "attempts": 1,
                        "request": {
                            "job_id": "j1",
                            "filename": "clip1.mp4",
                            "channel_id": "UC_TEST",
                            "title": "Old",
                            "privacy_status": "private",
                            "publish_at": past,
                        },
                    }
                }),
                encoding="utf-8",
            )
            svc = YouTubeService(settings, http_client=httpx.Client(transport=FakeYouTubeTransport()))
            try:
                with self.assertRaises(YouTubeError) as ctx:
                    svc.retry_upload("old1")
                self.assertIn("in the past", str(ctx.exception))
            finally:
                svc.close()

    def test_channel_schedule_merges_local_queue_and_warns_spacing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp).resolve())
            now = datetime(2027, 1, 1, 16, tzinfo=timezone.utc)
            tomorrow = now.astimezone(timezone(timedelta(minutes=330))).date() + timedelta(days=1)
            slot_a = f"{tomorrow.isoformat()}T08:00:00Z"  # 13:30 IST
            slot_b = f"{tomorrow.isoformat()}T09:30:00Z"  # 15:00 IST (1.5h gap!)
            slot_c = f"{tomorrow.isoformat()}T12:00:00Z"  # 17:30 IST
            local_slot = f"{tomorrow.isoformat()}T15:30:00Z"  # 21:00 IST (4th slot!)

            transport = FakeYouTubeTransport(
                scheduled_items=[
                    {
                        "id": "yt1",
                        "snippet": {"title": "YT Slot 1", "publishedAt": slot_a},
                        "status": {"privacyStatus": "private", "publishAt": slot_a, "uploadStatus": "processed"},
                    },
                    {
                        "id": "yt2",
                        "snippet": {"title": "YT Slot 2", "publishedAt": slot_b},
                        "status": {"privacyStatus": "private", "publishAt": slot_b, "uploadStatus": "processed"},
                    },
                    {
                        "id": "yt3",
                        "snippet": {"title": "YT Slot 3", "publishedAt": slot_c},
                        "status": {"privacyStatus": "private", "publishAt": slot_c, "uploadStatus": "processed"},
                    },
                ]
            )
            qpath = settings.secrets_dir / "upload_queue.json"
            qpath.write_text(
                json.dumps({
                    "loc1": {
                        "upload_id": "loc1",
                        "status": "failed",
                        "progress": 0,
                        "channel_id": "UC_TEST",
                        "channel_title": "Test Channel",
                        "title": "Local Queued Short",
                        "filename": "clip1.mp4",
                        "job_id": "j1",
                        "privacy_status": "private",
                        "publish_at": local_slot,
                        "attempts": 1,
                    }
                }),
                encoding="utf-8",
            )
            svc = YouTubeService(settings, http_client=httpx.Client(transport=transport), clock=lambda: now)
            try:
                sched = svc.get_channel_schedule(
                    "UC_TEST",
                    tz_offset_minutes=330,
                    max_per_day=3,
                    min_gap_hours=3.5,
                    candidate_publish_at=f"{tomorrow.isoformat()}T08:30:00Z",
                )
                self.assertEqual(len(sched["scheduled"]), 4)
                sources = {s["source"] for s in sched["scheduled"]}
                self.assertEqual(sources, {"youtube", "local_queue"})
                self.assertEqual(sched["daily_counts"][tomorrow.isoformat()], 4)
                self.assertTrue(any("only 1.5h apart" in w for w in sched["warnings"]))
                self.assertTrue(any("4 uploads" in w for w in sched["warnings"]))
                self.assertTrue(any("already has 4" in w for w in sched["warnings"]))
                # Suggested slot skips full tomorrow and lands on day+2
                self.assertTrue(sched["suggested_publish_at"].startswith((tomorrow + timedelta(days=1)).isoformat()))
            finally:
                svc.close()


if __name__ == "__main__":
    unittest.main()
