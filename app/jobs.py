"""Thread-safe job store and single-worker queue (runs strictly one job at a time)."""
from __future__ import annotations

import logging
import queue
import threading
import uuid
from collections.abc import Callable
from pathlib import Path

from app.models import JobRecord
from app.utils.history import restore_history, save_history


class JobStore:
    def __init__(self, history: Path | None = None) -> None:
        self._path = history
        self._jobs = {}
        self._lock = threading.Lock()
        if history:
            for key, row in restore_history(history).items():
                self._jobs[key] = JobRecord(row["status"], row["stage"], clips=row["clips"], error=row.get("error"))

    def _save(self):
        if self._path:
            snapshots = {k: r.snapshot() for k, r in self._jobs.items()}
            save_history(self._path, snapshots)
            self._jobs = {k: self._jobs[k] for k in snapshots}

    def list_jobs(self) -> dict:
        with self._lock:
            return {key: job.snapshot() for key, job in self._jobs.items()}

    def create(self) -> str:
        job_id = uuid.uuid4().hex[:12]
        self.create_with_id(job_id)
        return job_id

    def create_with_id(self, job_id: str) -> None:
        with self._lock:
            self._jobs[job_id] = JobRecord()
            self._save()

    def get(self, job_id: str) -> dict | None:
        with self._lock:
            record = self._jobs.get(job_id)
            return record.snapshot() if record is not None else None

    def set_processing(self, job_id: str) -> None:
        with self._lock:
            record = self._jobs[job_id]
            record.status = "processing"
            record.status_note = ""
            self._save()

    def set_stage(self, job_id: str, stage: str) -> None:
        with self._lock:
            record = self._jobs[job_id]
            record.active_stage = stage
            record.status_note = ""
            self._save()

    def set_status_note(self, job_id: str, note: str) -> None:
        with self._lock:
            self._jobs[job_id].status_note = note

    def append_clip(self, job_id: str, clip: dict) -> None:
        with self._lock:
            self._jobs[job_id].clips.append(clip)
            self._save()

    def complete(self, job_id: str) -> None:
        with self._lock:
            record = self._jobs[job_id]
            record.status = "completed"
            record.active_stage = "Completed"
            record.status_note = ""
            self._save()

    def fail(self, job_id: str, error: str) -> None:
        with self._lock:
            record = self._jobs[job_id]
            failed_stage = record.active_stage or "processing"
            record.status = "failed"
            record.active_stage = f"Failed during {failed_stage}"
            record.status_note = ""
            record.error = error
            self._save()


class JobQueue:
    """Single background worker thread executing submitted jobs sequentially."""

    def __init__(
        self,
        handler: Callable[..., None],
    ) -> None:
        self._handler = handler
        self._queue: queue.Queue[tuple | None] = queue.Queue()
        self._start_lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        with self._start_lock:
            self._start_locked()

    def _start_locked(self):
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
        framing: str | None = None,
        processing: str = "groq",
    ) -> None:
        self.start()
        self._queue.put((job_id, url, captions, prompt_names, caption_corrections, framing, processing))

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
                self._handler(*item)
            except Exception:
                logging.exception("Job handler failed for %s", item[0])
            finally:
                self._queue.task_done()
