"""Single-process job snapshots. Call save under the owning service lock."""

from pathlib import Path

from app.utils.cache import read_json, write_json_atomic


def save_history(path: Path, records: dict, limit: int = 100) -> None:
    terminal = [k for k, v in records.items() if v["status"] in ("completed", "failed")]
    for key in terminal[:-limit]:
        del records[key]
    write_json_atomic(path, records)


def restore_history(path: Path) -> dict:
    records = read_json(path)
    if not isinstance(records, dict):
        return {}
    dirty = False
    for record in records.values():
        if record["status"] in ("queued", "processing", "rendering"):
            record.update(status="failed", error="Interrupted by server restart. Start again manually.")
            if "stage" in record:
                record["stage"] = "Interrupted"
            dirty = True
    if dirty:
        save_history(path, records)
    return records
