"""Thread-safe job store and single-worker queue (runs strictly one job at a time)."""
from __future__ import annotations

import queue
import threading
import uuid
from collections.abc import Callable

from app.models import JobRecord


class JobStore:
    def __init__(self) -> None:
        self._jobs: dict[str, JobRecord] = {}
        self._lock = threading.Lock()

    def create(self) -> str:
        job_id = uuid.uuid4().hex[:12]
        self.create_with_id(job_id)
        return job_id

    def create_with_id(self, job_id: str) -> None:
        with self._lock:
            self._jobs[job_id] = JobRecord()

    def get(self, job_id: str) -> dict | None:
        with self._lock:
            record = self._jobs.get(job_id)
            return record.snapshot() if record is not None else None

    def set_processing(self, job_id: str) -> None:
        with self._lock:
            record = self._jobs[job_id]
            record.status = "processing"
            record.status_note = ""

    def set_stage(self, job_id: str, stage: str) -> None:
        with self._lock:
            record = self._jobs[job_id]
            record.active_stage = stage
            record.status_note = ""

    def set_status_note(self, job_id: str, note: str) -> None:
        with self._lock:
            self._jobs[job_id].status_note = note

    def append_clip(self, job_id: str, clip: dict) -> None:
        with self._lock:
            self._jobs[job_id].clips.append(clip)

    def complete(self, job_id: str) -> None:
        with self._lock:
            record = self._jobs[job_id]
            record.status = "completed"
            record.active_stage = "Completed"
            record.status_note = ""

    def fail(self, job_id: str, error: str) -> None:
        with self._lock:
            record = self._jobs[job_id]
            failed_stage = record.active_stage or "processing"
            record.status = "failed"
            record.active_stage = f"Failed during {failed_stage}"
            record.status_note = ""
            record.error = error


class JobQueue:
    """Single background worker thread executing submitted jobs sequentially."""

    def __init__(
        self,
        handler: Callable[[str, str, bool | None, list[str] | None, dict[str, str] | None], None],
    ) -> None:
        self._handler = handler
        self._queue: queue.Queue[
            tuple[str, str, bool | None, list[str] | None, dict[str, str] | None] | None
        ] = queue.Queue()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._worker, name="clipforge-worker", daemon=True)
        self._thread.start()

    def submit(
        self,
        job_id: str,
        url: str,
        captions: bool | None = None,
        prompt_names: list[str] | None = None,
        caption_corrections: dict[str, str] | None = None,
    ) -> None:
        self.start()
        self._queue.put((job_id, url, captions, prompt_names, caption_corrections))

    def stop(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            return
        self._queue.put(None)
        self._thread.join(timeout=2.0)

    def _worker(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is None:
                    return
                job_id, url, captions, prompt_names, caption_corrections = item
                self._handler(job_id, url, captions, prompt_names, caption_corrections)
            finally:
                self._queue.task_done()
