"""Pure scheduling calculations shared by local reservations and remote uploads."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

PREFERRED_LOCAL_SLOTS: tuple[tuple[int, int], ...] = ((13, 30), (17, 30), (21, 0))


def build_schedule(
    channel_id: str,
    videos: list[dict],
    local_entries: list[dict],
    *,
    now_utc: datetime,
    tz_offset_minutes: int,
    max_per_day: int,
    min_gap_hours: float,
    candidate_publish_at: str | None,
    partial: bool,
) -> dict[str, Any]:
    tz = timezone(timedelta(minutes=max(-720, min(840, tz_offset_minutes))))
    today_local = now_utc.astimezone(tz).date()
    scheduled_slots = []
    published_today = []
    for video in videos:
        vid = str(video.get("id") or "")
        snippet = video.get("snippet") or {}
        status = video.get("status") or {}
        privacy = str(status.get("privacyStatus") or "private")
        public = privacy == "public"
        timestamp = snippet.get("publishedAt") if public else status.get("publishAt")
        dt = _parse_iso_any(str(timestamp or ""))
        if dt is None or privacy not in ("public", "private"):
            continue
        if public and dt.astimezone(tz).date() != today_local:
            continue
        if not public and dt <= now_utc:
            continue
        target = published_today if public else scheduled_slots
        target.append(
            {
                "id": vid,
                "title": str(snippet.get("title") or vid),
                "publish_at": dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "privacy_status": privacy,
                "source": "youtube",
                "status": "published" if public else str(status.get("uploadStatus") or "processed"),
                "video_url": f"https://www.youtube.com/shorts/{vid}",
            }
        )

    for rec in local_entries:
        if rec.get("status") == "completed" or not rec.get("publish_at"):
            continue
        dt = _parse_iso_any(str(rec["publish_at"]))
        if dt and dt > now_utc:
            scheduled_slots.append(
                {
                    "id": str(rec["upload_id"]),
                    "title": str(rec.get("title") or rec.get("filename") or ""),
                    "publish_at": dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "privacy_status": str(rec.get("privacy_status") or "private"),
                    "source": "local_queue",
                    "status": str(rec.get("status") or "queued"),
                    "video_url": rec.get("video_url"),
                }
            )

    scheduled_slots.sort(key=lambda s: s["publish_at"])
    published_today.sort(key=lambda s: s["publish_at"])

    occupied_dts: list[datetime] = []
    daily_counts: dict[str, int] = {}
    for slot in published_today + scheduled_slots:
        dt = _parse_iso_any(slot["publish_at"])
        if not dt:
            continue
        occupied_dts.append(dt)
        day_key = dt.astimezone(tz).date().isoformat()
        daily_counts[day_key] = daily_counts.get(day_key, 0) + 1

    occupied_dts.sort()
    warnings = _compute_spacing_warnings(
        occupied_dts,
        daily_counts,
        tz=tz,
        max_per_day=max_per_day,
        min_gap_hours=min_gap_hours,
    )
    if partial:
        warnings.append(
            "Partial schedule. Checked at most 25 recent remote uploads. Verify in YouTube Studio."
        )
    if any(slot["status"] == "failed" for slot in scheduled_slots):
        warnings.append("Failed local uploads reserve time here but are not confirmed on YouTube.")
    if candidate_publish_at and candidate_publish_at.strip():
        cand_dt = _parse_iso_any(candidate_publish_at)
        if cand_dt is None:
            warnings.append("Invalid candidate_publish_at timestamp.")
        else:
            cand_local = cand_dt.astimezone(tz)
            cand_day = cand_local.date().isoformat()
            if cand_dt <= now_utc:
                warnings.append("Proposed publish time is in the past.")
            if daily_counts.get(cand_day, 0) >= max_per_day:
                warnings.append(
                    f"{cand_day} already has {daily_counts[cand_day]} upload(s) (limit {max_per_day}/day)."
                )
            for ex_dt in occupied_dts:
                gap_h = abs((cand_dt - ex_dt).total_seconds()) / 3600.0
                if gap_h < min_gap_hours:
                    warnings.append(
                        f"Only {gap_h:.1f}h from another slot at {ex_dt.astimezone(tz).strftime('%b %d %H:%M')} (recommended >= {min_gap_hours:.1f}h)."
                    )
                    break

    suggested = _suggest_next_slot(
        now_utc=now_utc,
        occupied_dts=occupied_dts,
        daily_counts=daily_counts,
        tz=tz,
        max_per_day=max_per_day,
        min_gap_hours=min_gap_hours,
    )
    if not suggested:
        warnings.append("No preferred slot meets your limits within 15 days.")
    return {
        "channel_id": channel_id,
        "tz_offset_minutes": tz_offset_minutes,
        "max_per_day": max_per_day,
        "min_gap_hours": min_gap_hours,
        "scheduled": scheduled_slots,
        "published_today": published_today,
        "daily_counts": dict(sorted(daily_counts.items())),
        "warnings": list(dict.fromkeys(warnings)),
        "suggested_publish_at": suggested,
    }


def _parse_iso_any(value: str) -> datetime | None:
    raw = value.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _compute_spacing_warnings(
    occupied_dts: list[datetime],
    daily_counts: dict[str, int],
    *,
    tz: timezone,
    max_per_day: int,
    min_gap_hours: float,
) -> list[str]:
    warnings: list[str] = []
    for day_key, count in sorted(daily_counts.items()):
        if count > max_per_day:
            warnings.append(
                f"{day_key} has {count} uploads scheduled/published (recommended max {max_per_day}/day)."
            )
    for i in range(1, len(occupied_dts)):
        prev_dt, cur_dt = occupied_dts[i - 1], occupied_dts[i]
        gap_h = (cur_dt - prev_dt).total_seconds() / 3600.0
        if gap_h < min_gap_hours:
            warnings.append(
                f"Slots at {prev_dt.astimezone(tz).strftime('%b %d %H:%M')} and "
                f"{cur_dt.astimezone(tz).strftime('%b %d %H:%M')} are only {gap_h:.1f}h apart "
                f"(recommended >= {min_gap_hours:.1f}h)."
            )
    return warnings


def _suggest_next_slot(
    *,
    now_utc: datetime,
    occupied_dts: list[datetime],
    daily_counts: dict[str, int],
    tz: timezone,
    max_per_day: int,
    min_gap_hours: float,
) -> str:
    min_start = now_utc + timedelta(minutes=30)
    today_local = now_utc.astimezone(tz).date()
    for day_offset in range(15):
        day = today_local + timedelta(days=day_offset)
        if daily_counts.get(day.isoformat(), 0) >= max_per_day:
            continue
        for hour, minute in PREFERRED_LOCAL_SLOTS:
            cand_local = datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)
            cand_utc = cand_local.astimezone(timezone.utc)
            if cand_utc <= min_start:
                continue
            if all(abs((cand_utc - ex).total_seconds()) / 3600.0 >= min_gap_hours for ex in occupied_dts):
                return cand_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    return ""
