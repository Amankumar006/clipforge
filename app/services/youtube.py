"""Direct Google OAuth 2.0 (PKCE) and YouTube Data API v3 resumable uploader.

Zero external Google SDK dependencies — uses httpx directly and streams MP4 files
from disk in 4 MiB chunks so memory usage stays low. Tokens are stored locally at
`.secrets/youtube_tokens.json` with 0600 permissions and are never returned to the UI.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import queue
import secrets
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

from app.config import Settings
from app.models import (
    YouTubeChannelInfo,
    YouTubeOAuthClientInfo,
    YouTubeUploadPatchRequest,
    YouTubeUploadRequest,
)

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
YOUTUBE_CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"
YOUTUBE_PLAYLIST_ITEMS_URL = "https://www.googleapis.com/youtube/v3/playlistItems"
YOUTUBE_VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"
YOUTUBE_UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"

OAUTH_SCOPES = (
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
)
STATE_TTL_SECONDS = 600.0
UPLOAD_CHUNK_BYTES = 4 * 1024 * 1024  # 4 MiB (multiple of 256 KiB required by YouTube)
MAX_TAG_TOTAL_CHARS = 500
MAX_TITLE_CHARS = 100
MAX_DESCRIPTION_CHARS = 5000
MAX_UPLOAD_HISTORY = 200
PREFERRED_LOCAL_SLOTS: tuple[tuple[int, int], ...] = ((13, 30), (17, 30), (21, 0))


class YouTubeError(RuntimeError):
    """Readable error returned to API callers without leaking tokens or secrets."""


@dataclass(frozen=True)
class _OAuthClientConfig:
    key: str
    label: str
    client_id: str
    client_secret: str
    redirect_uri: str


@dataclass(frozen=True)
class _PendingAuth:
    client_key: str
    code_verifier: str
    created_at: float


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso_future(value: str) -> str:
    """Validate an ISO 8601 timestamp in the future and normalize to UTC 'Z'."""
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise YouTubeError("Invalid schedule date/time format.") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt_utc = dt.astimezone(timezone.utc)
    if dt_utc <= datetime.now(timezone.utc):
        raise YouTubeError("Scheduled publish time must be in the future.")
    return dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def _clean_tags(tags: list[str]) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    total = 0
    for raw in tags:
        tag = raw.strip().lstrip("#")
        if not tag:
            continue
        key = tag.lower()
        if key in seen:
            continue
        cost = len(tag) + (1 if cleaned else 0)
        if total + cost > MAX_TAG_TOTAL_CHARS:
            break
        cleaned.append(tag)
        seen.add(key)
        total += cost
    return cleaned


def _format_api_error(resp: httpx.Response, fallback: str) -> str:
    try:
        payload = resp.json()
    except ValueError:
        return f"{fallback} (HTTP {resp.status_code})"

    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            reasons = [
                e.get("reason", "")
                for e in (err.get("errors") or [])
                if isinstance(e, dict)
            ]
            msg = str(err.get("message") or fallback)
            if "uploadLimitExceeded" in reasons:
                return "YouTube daily upload limit reached for this channel. Try again in 24 hours."
            if "quotaExceeded" in reasons:
                return "YouTube API daily quota exceeded for this Google Cloud project."
            if "invalidPublishAt" in reasons:
                return "YouTube rejected the schedule time. Check that it is in the future."
            return f"{msg} (HTTP {resp.status_code})"
        if isinstance(err, str):
            if err == "invalid_grant":
                return "YouTube sign-in expired or was revoked. Reconnect this channel."
            desc = payload.get("error_description")
            return f"{desc or err} (HTTP {resp.status_code})"
    return f"{fallback} (HTTP {resp.status_code})"


class YouTubeService:
    """Manages OAuth2 multi-channel tokens and sequential resumable uploads."""

    def __init__(self, settings: Settings, http_client: httpx.Client | None = None) -> None:
        self._settings = settings
        self._http = http_client or httpx.Client(timeout=httpx.Timeout(120.0, connect=20.0))
        self._owns_client = http_client is None
        self._tokens_path = (settings.secrets_dir / "youtube_tokens.json").resolve()
        self._queue_path = (settings.secrets_dir / "upload_queue.json").resolve()
        self._lock = threading.Lock()
        self._pending_states: dict[str, _PendingAuth] = {}
        self._uploads: dict[str, dict[str, Any]] = self._load_uploads()
        self._upload_queue: queue.Queue[tuple[str, YouTubeUploadRequest, Path] | None] = queue.Queue()
        self._worker_thread: threading.Thread | None = None

    def close(self) -> None:
        self.stop_worker()
        if self._owns_client:
            self._http.close()

    def stop_worker(self) -> None:
        thread = self._worker_thread
        if thread is None or not thread.is_alive():
            return
        self._upload_queue.put(None)
        thread.join(timeout=2.0)

    def _ensure_worker(self) -> None:
        if self._worker_thread is not None and self._worker_thread.is_alive():
            return
        self._worker_thread = threading.Thread(
            target=self._upload_worker,
            name="clipforge-youtube-uploader",
            daemon=True,
        )
        self._worker_thread.start()

    # ── OAuth client configuration (supports multiple local clients) ───────

    def _read_client_labels(self) -> dict[str, str]:
        labels_path = (self._settings.secrets_dir / "oauth_labels.json").resolve()
        if not labels_path.is_file():
            return {}
        try:
            raw = json.loads(labels_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {str(k): str(v) for k, v in raw.items() if str(v).strip()} if isinstance(raw, dict) else {}

    def _load_client_file(
        self, path: Path, key: str, labels: dict[str, str]
    ) -> _OAuthClientConfig | None:
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        block = data.get("web") or data.get("installed")
        if not isinstance(block, dict):
            return None
        cid = str(block.get("client_id") or "").strip()
        csec = str(block.get("client_secret") or "").strip()
        if not cid or not csec:
            return None
        label = labels.get(key) or key.replace("_", " ").replace("-", " ").title()
        return _OAuthClientConfig(
            key=key,
            label=label,
            client_id=cid,
            client_secret=csec,
            redirect_uri=self._settings.youtube_redirect_uri,
        )

    def _discover_clients(self) -> dict[str, _OAuthClientConfig]:
        clients: dict[str, _OAuthClientConfig] = {}
        labels = self._read_client_labels()
        default_redirect = self._settings.youtube_redirect_uri

        if self._settings.youtube_client_id and self._settings.youtube_client_secret:
            clients["default"] = _OAuthClientConfig(
                key="default",
                label=labels.get("default", "Default"),
                client_id=self._settings.youtube_client_id,
                client_secret=self._settings.youtube_client_secret,
                redirect_uri=default_redirect,
            )
        else:
            default_cfg = self._load_client_file(
                self._settings.youtube_client_secrets_file, "default", labels
            )
            if default_cfg is not None:
                clients["default"] = default_cfg

        if self._settings.secrets_dir.is_dir():
            default_path = self._settings.youtube_client_secrets_file.resolve()
            for path in sorted(self._settings.secrets_dir.glob("*_client_secret.json")):
                if path.resolve() == default_path:
                    continue
                key = path.name[: -len("_client_secret.json")].strip().lower()
                if not key or key in clients:
                    continue
                cfg = self._load_client_file(path, key, labels)
                if cfg is not None:
                    clients[key] = cfg
        return clients

    def _load_client_config(self, client_key: str | None = None) -> _OAuthClientConfig | None:
        clients = self._discover_clients()
        if not clients:
            return None
        if client_key:
            return clients.get(client_key)
        return clients.get("default") or next(iter(clients.values()))

    # ── Token persistence (0600, atomic write) ─────────────────────────────

    def _read_tokens(self) -> dict[str, dict[str, Any]]:
        if not self._tokens_path.is_file():
            return {}
        try:
            raw = json.loads(self._tokens_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return raw if isinstance(raw, dict) else {}

    def _write_json_private(self, path: Path, payload: Any) -> None:
        self._settings.secrets_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self._settings.secrets_dir, 0o700)
        except OSError:
            pass
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)

    def _write_tokens(self, tokens: dict[str, dict[str, Any]]) -> None:
        self._write_json_private(self._tokens_path, tokens)

    # ── Persistent upload queue helpers (0600, atomic write) ───────────────

    def _load_uploads(self) -> dict[str, dict[str, Any]]:
        if not self._queue_path.is_file():
            return {}
        try:
            raw = json.loads(self._queue_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(raw, dict):
            return {}
        loaded: dict[str, dict[str, Any]] = {}
        dirty = False
        now = _utcnow_iso()
        for uid, rec in raw.items():
            if not isinstance(rec, dict):
                continue
            entry = dict(rec)
            # Never silently double-upload after an abrupt restart.
            if entry.get("status") in ("queued", "uploading"):
                entry["status"] = "failed"
                entry["progress"] = 0
                entry["error"] = "Interrupted by server restart. Retry to upload."
                entry["updated_at"] = now
                dirty = True
            loaded[str(uid)] = entry
        if dirty:
            try:
                self._write_json_private(self._queue_path, loaded)
            except OSError:
                pass
        return loaded

    def _persist_uploads_locked(self) -> None:
        if len(self._uploads) > MAX_UPLOAD_HISTORY:
            # Drop oldest entries first (dict preserves insertion order).
            excess = len(self._uploads) - MAX_UPLOAD_HISTORY
            for old_key in list(self._uploads.keys())[:excess]:
                self._uploads.pop(old_key, None)
        self._write_json_private(self._queue_path, self._uploads)

    @staticmethod
    def _public_upload_record(record: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in record.items() if k != "request"}

    # ── Status & OAuth flow ────────────────────────────────────────────────

    def status(self) -> dict[str, Any]:
        clients_map = self._discover_clients()
        with self._lock:
            tokens = self._read_tokens()
        clients = [
            YouTubeOAuthClientInfo(
                key=cfg.key,
                label=cfg.label,
                redirect_uri=cfg.redirect_uri,
            ).model_dump()
            for cfg in clients_map.values()
        ]
        channels = [
            YouTubeChannelInfo(
                id=ch_id,
                title=str(info.get("title") or ch_id),
                custom_url=str(info.get("custom_url") or ""),
                thumbnail_url=str(info.get("thumbnail_url") or ""),
                connected_at=str(info.get("connected_at") or ""),
                client_key=str(info.get("client_key") or ""),
            ).model_dump()
            for ch_id, info in tokens.items()
            if isinstance(info, dict)
        ]
        channels.sort(key=lambda c: c["title"].lower())
        return {
            "configured": bool(clients_map),
            "redirect_uri": self._settings.youtube_redirect_uri,
            "secrets_file_path": str(self._settings.youtube_client_secrets_file),
            "clients": clients,
            "channels": channels,
        }

    def start_auth(self, client_key: str | None = None) -> tuple[str, str]:
        cfg = self._load_client_config(client_key)
        if cfg is None:
            if client_key:
                raise YouTubeError(f"Unknown YouTube OAuth client: {client_key}")
            raise YouTubeError(
                "YouTube OAuth is not configured yet. Add YOUTUBE_CLIENT_ID and "
                "YOUTUBE_CLIENT_SECRET to .env, or save google_client_secret.json in .secrets/."
            )
        state = secrets.token_urlsafe(24)
        code_verifier = secrets.token_urlsafe(48)
        code_challenge = _b64url(hashlib.sha256(code_verifier.encode("ascii")).digest())
        now = time.monotonic()
        with self._lock:
            self._pending_states = {
                k: v for k, v in self._pending_states.items() if now - v.created_at < STATE_TTL_SECONDS
            }
            self._pending_states[state] = _PendingAuth(
                client_key=cfg.key,
                code_verifier=code_verifier,
                created_at=now,
            )
        params = {
            "client_id": cfg.client_id,
            "redirect_uri": cfg.redirect_uri,
            "response_type": "code",
            "scope": " ".join(OAUTH_SCOPES),
            "access_type": "offline",
            "prompt": "consent select_account",
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        return f"{GOOGLE_AUTH_URL}?{urlencode(params)}", cfg.key

    def handle_callback(self, code: str, state: str) -> dict[str, Any]:
        with self._lock:
            pending = self._pending_states.pop(state, None)
        if pending is None or (time.monotonic() - pending.created_at) >= STATE_TTL_SECONDS:
            raise YouTubeError("OAuth session expired or invalid. Please click Connect YouTube again.")
        cfg = self._load_client_config(pending.client_key)
        if cfg is None:
            raise YouTubeError("YouTube OAuth client credentials are missing.")

        token_resp = self._http.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": cfg.client_id,
                "client_secret": cfg.client_secret,
                "redirect_uri": cfg.redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": pending.code_verifier,
            },
        )
        if token_resp.status_code >= 400:
            raise YouTubeError(_format_api_error(token_resp, "Failed to exchange Google OAuth code"))
        token_data = token_resp.json()
        access_token = str(token_data.get("access_token") or "")
        refresh_token = str(token_data.get("refresh_token") or "")
        expires_in = int(token_data.get("expires_in") or 3600)
        if not access_token:
            raise YouTubeError("Google did not return an access token.")

        ch_resp = self._http.get(
            YOUTUBE_CHANNELS_URL,
            params={"part": "snippet", "mine": "true"},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if ch_resp.status_code >= 400:
            raise YouTubeError(_format_api_error(ch_resp, "Failed to fetch YouTube channel details"))
        items = (ch_resp.json() or {}).get("items") or []
        if not items:
            raise YouTubeError("No YouTube channel was found on that Google account.")
        channel = items[0]
        ch_id = str(channel["id"])
        snippet = channel.get("snippet") or {}
        thumbs = snippet.get("thumbnails") or {}
        thumb_url = str((thumbs.get("default") or thumbs.get("medium") or {}).get("url") or "")

        with self._lock:
            tokens = self._read_tokens()
            prev = tokens.get(ch_id) or {}
            tokens[ch_id] = {
                "id": ch_id,
                "title": str(snippet.get("title") or ch_id),
                "custom_url": str(snippet.get("customUrl") or ""),
                "thumbnail_url": thumb_url,
                "client_key": cfg.key,
                "access_token": access_token,
                "refresh_token": refresh_token or str(prev.get("refresh_token") or ""),
                "expires_at": time.time() + max(60, expires_in - 60),
                "connected_at": _utcnow_iso(),
            }
            self._write_tokens(tokens)
            saved = dict(tokens[ch_id])

        return {
            "id": saved["id"],
            "title": saved["title"],
            "custom_url": saved["custom_url"],
            "thumbnail_url": saved["thumbnail_url"],
            "client_key": saved["client_key"],
            "connected_at": saved["connected_at"],
        }

    def disconnect(self, channel_id: str) -> bool:
        token_to_revoke = ""
        with self._lock:
            tokens = self._read_tokens()
            record = tokens.pop(channel_id, None)
            if record is None:
                return False
            token_to_revoke = str(record.get("refresh_token") or record.get("access_token") or "")
            self._write_tokens(tokens)
        if token_to_revoke:
            try:
                self._http.post(GOOGLE_REVOKE_URL, data={"token": token_to_revoke}, timeout=10.0)
            except httpx.HTTPError:
                pass
        return True

    def _get_valid_access_token(self, channel_id: str) -> str:
        with self._lock:
            tokens = self._read_tokens()
            record = tokens.get(channel_id)
        if not record:
            raise YouTubeError("Selected YouTube channel is not connected.")
        access_token = str(record.get("access_token") or "")
        expires_at = float(record.get("expires_at") or 0.0)
        if access_token and time.time() < expires_at:
            return access_token

        refresh_token = str(record.get("refresh_token") or "")
        if not refresh_token:
            raise YouTubeError("Session expired with no refresh token. Reconnect this channel.")
        cfg = self._load_client_config(str(record.get("client_key") or "") or None)
        if cfg is None:
            raise YouTubeError("YouTube OAuth client credentials are missing for this channel.")

        resp = self._http.post(
            GOOGLE_TOKEN_URL,
            data={
                "client_id": cfg.client_id,
                "client_secret": cfg.client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
        if resp.status_code >= 400:
            raise YouTubeError(_format_api_error(resp, "Failed to refresh YouTube sign-in"))
        data = resp.json()
        new_token = str(data.get("access_token") or "")
        expires_in = int(data.get("expires_in") or 3600)
        if not new_token:
            raise YouTubeError("Google did not return a refreshed access token.")
        with self._lock:
            tokens = self._read_tokens()
            if channel_id in tokens:
                tokens[channel_id]["access_token"] = new_token
                tokens[channel_id]["expires_at"] = time.time() + max(60, expires_in - 60)
                self._write_tokens(tokens)
        return new_token

    # ── Upload queue & resumable streaming upload ──────────────────────────

    def enqueue_upload(self, req: YouTubeUploadRequest) -> dict[str, Any]:
        file_path = (self._settings.jobs_dir / req.job_id / req.filename).resolve()
        if self._settings.jobs_dir not in file_path.parents or not file_path.is_file():
            raise YouTubeError("Clip file not found.")
        if file_path.suffix.lower() != ".mp4":
            raise YouTubeError("Only MP4 files can be uploaded to YouTube.")

        title = req.title.strip()
        if not title:
            raise YouTubeError("Enter a video title.")
        if len(title) > MAX_TITLE_CHARS:
            raise YouTubeError(f"Title must be {MAX_TITLE_CHARS} characters or fewer.")
        if len(req.description) > MAX_DESCRIPTION_CHARS:
            raise YouTubeError(f"Description must be {MAX_DESCRIPTION_CHARS} characters or fewer.")

        publish_at: str | None = None
        privacy = req.privacy_status
        if req.publish_at and req.publish_at.strip():
            publish_at = _parse_iso_future(req.publish_at)
            privacy = "private"  # YouTube Data API requires private status when publishAt is set

        with self._lock:
            tokens = self._read_tokens()
            channel = tokens.get(req.channel_id)
        if not channel:
            raise YouTubeError("Selected YouTube channel is not connected.")

        normalized = req.model_copy(
            update={
                "title": title,
                "tags": _clean_tags(req.tags),
                "privacy_status": privacy,
                "publish_at": publish_at,
            }
        )
        now = _utcnow_iso()
        upload_id = uuid.uuid4().hex[:12]
        record: dict[str, Any] = {
            "upload_id": upload_id,
            "status": "queued",
            "progress": 0,
            "channel_id": normalized.channel_id,
            "channel_title": str(channel.get("title") or normalized.channel_id),
            "title": normalized.title,
            "filename": normalized.filename,
            "job_id": normalized.job_id,
            "privacy_status": normalized.privacy_status,
            "publish_at": normalized.publish_at,
            "video_id": None,
            "video_url": None,
            "error": None,
            "created_at": now,
            "updated_at": now,
            "attempts": 1,
            "request": normalized.model_dump(),
        }
        with self._lock:
            self._uploads[upload_id] = record
            self._persist_uploads_locked()
        self._ensure_worker()
        self._upload_queue.put((upload_id, normalized, file_path))
        return self._public_upload_record(record)

    def _resolve_clip_file(self, job_id: str, filename: str) -> Path:
        file_path = (self._settings.jobs_dir / job_id / filename).resolve()
        if self._settings.jobs_dir not in file_path.parents or not file_path.is_file():
            raise YouTubeError("Clip file not found.")
        if file_path.suffix.lower() != ".mp4":
            raise YouTubeError("Only MP4 files can be uploaded to YouTube.")
        return file_path

    def update_upload_entry(self, upload_id: str, patch: YouTubeUploadPatchRequest) -> dict[str, Any]:
        """Edit or reschedule a local queued/failed upload before it completes on YouTube."""
        with self._lock:
            record = self._uploads.get(upload_id)
            if record is None:
                raise YouTubeError("Unknown upload.")
            if record.get("status") == "completed":
                raise YouTubeError(
                    "This video is already uploaded to YouTube. Edit its schedule directly in YouTube Studio."
                )
            if record.get("status") == "uploading":
                raise YouTubeError("Cannot edit an upload while it is actively uploading.")
            raw_req = record.get("request")
            if not isinstance(raw_req, dict):
                raise YouTubeError("Upload payload is missing; re-enqueue this clip manually.")
            req = YouTubeUploadRequest.model_validate(raw_req)
            updates: dict[str, Any] = {}
            if patch.title is not None:
                title = patch.title.strip()
                if not title:
                    raise YouTubeError("Enter a video title.")
                if len(title) > MAX_TITLE_CHARS:
                    raise YouTubeError(f"Title must be {MAX_TITLE_CHARS} characters or fewer.")
                updates["title"] = title
            if patch.description is not None:
                if len(patch.description) > MAX_DESCRIPTION_CHARS:
                    raise YouTubeError(f"Description must be {MAX_DESCRIPTION_CHARS} characters or fewer.")
                updates["description"] = patch.description
            if patch.tags is not None:
                updates["tags"] = _clean_tags(patch.tags)
            if patch.publish_at is not None:
                if patch.publish_at.strip():
                    updates["publish_at"] = _parse_iso_future(patch.publish_at)
                    updates["privacy_status"] = "private"
                else:
                    updates["publish_at"] = None
                    if patch.privacy_status is not None:
                        updates["privacy_status"] = patch.privacy_status
            elif patch.privacy_status is not None:
                if req.publish_at:
                    updates["privacy_status"] = "private"
                else:
                    updates["privacy_status"] = patch.privacy_status

            new_req = req.model_copy(update=updates)
            record["title"] = new_req.title
            record["privacy_status"] = new_req.privacy_status
            record["publish_at"] = new_req.publish_at
            record["request"] = new_req.model_dump()
            record["updated_at"] = _utcnow_iso()
            self._persist_uploads_locked()
            return self._public_upload_record(record)

    def retry_upload(self, upload_id: str, *, publish_at: str | None = None) -> dict[str, Any]:
        """Re-enqueue a failed upload (optionally with a new future schedule time)."""
        with self._lock:
            record = self._uploads.get(upload_id)
            if record is None:
                raise YouTubeError("Unknown upload.")
            if record.get("status") != "failed":
                raise YouTubeError("Only failed uploads can be retried.")
            raw_req = record.get("request")
            if not isinstance(raw_req, dict):
                raise YouTubeError("Upload payload is missing; re-enqueue this clip manually.")
            req = YouTubeUploadRequest.model_validate(raw_req)
            file_path = self._resolve_clip_file(req.job_id, req.filename)
            if publish_at is not None and publish_at.strip():
                norm_pub = _parse_iso_future(publish_at)
                req = req.model_copy(update={"publish_at": norm_pub, "privacy_status": "private"})
            elif req.publish_at:
                try:
                    _parse_iso_future(req.publish_at)
                except YouTubeError as exc:
                    raise YouTubeError(
                        "Previous schedule time is in the past. Provide a new future publish_at time."
                    ) from exc
            tokens = self._read_tokens()
            channel = tokens.get(req.channel_id)
            if not channel:
                raise YouTubeError("Selected YouTube channel is not connected.")
            record["title"] = req.title
            record["channel_title"] = str(channel.get("title") or req.channel_id)
            record["privacy_status"] = req.privacy_status
            record["publish_at"] = req.publish_at
            record["status"] = "queued"
            record["progress"] = 0
            record["error"] = None
            record["attempts"] = int(record.get("attempts") or 1) + 1
            record["updated_at"] = _utcnow_iso()
            record["request"] = req.model_dump()
            self._persist_uploads_locked()
            public = self._public_upload_record(record)
        self._ensure_worker()
        self._upload_queue.put((upload_id, req, file_path))
        return public

    def get_channel_schedule(
        self,
        channel_id: str,
        *,
        tz_offset_minutes: int = 330,
        max_per_day: int = 3,
        min_gap_hours: float = 3.5,
        candidate_publish_at: str | None = None,
    ) -> dict[str, Any]:
        """Fetch real YouTube scheduled/today uploads and merge local queued/failed entries."""
        access_token = self._get_valid_access_token(channel_id)
        tz = timezone(timedelta(minutes=max(-720, min(840, tz_offset_minutes))))
        now_utc = datetime.now(timezone.utc)
        today_local = now_utc.astimezone(tz).date()

        ch_resp = self._http.get(
            YOUTUBE_CHANNELS_URL,
            params={"part": "contentDetails", "id": channel_id},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if ch_resp.status_code >= 400:
            raise YouTubeError(_format_api_error(ch_resp, "Failed to read YouTube channel uploads"))
        items = (ch_resp.json() or {}).get("items") or []
        if not items:
            raise YouTubeError("YouTube channel not found.")
        uploads_pid = str(
            ((items[0].get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads") or ""
        )

        scheduled_slots: list[dict[str, Any]] = []
        published_today: list[dict[str, Any]] = []
        if uploads_pid:
            pl_resp = self._http.get(
                YOUTUBE_PLAYLIST_ITEMS_URL,
                params={"part": "contentDetails", "maxResults": "25", "playlistId": uploads_pid},
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if pl_resp.status_code >= 400:
                raise YouTubeError(_format_api_error(pl_resp, "Failed to list channel uploads"))
            vid_ids = [
                str((it.get("contentDetails") or {}).get("videoId") or "")
                for it in ((pl_resp.json() or {}).get("items") or [])
                if (it.get("contentDetails") or {}).get("videoId")
            ]
            if vid_ids:
                v_resp = self._http.get(
                    YOUTUBE_VIDEOS_URL,
                    params={"part": "snippet,status", "id": ",".join(vid_ids[:25])},
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if v_resp.status_code >= 400:
                    raise YouTubeError(_format_api_error(v_resp, "Failed to read upload statuses"))
                for vit in ((v_resp.json() or {}).get("items") or []):
                    vid = str(vit.get("id") or "")
                    sn = vit.get("snippet") or {}
                    st = vit.get("status") or {}
                    privacy = str(st.get("privacyStatus") or "private")
                    pub_at_raw = str(st.get("publishAt") or "")
                    published_raw = str(sn.get("publishedAt") or "")
                    title = str(sn.get("title") or vid)
                    if privacy == "private" and pub_at_raw:
                        dt = _parse_iso_any(pub_at_raw)
                        if dt and dt > now_utc:
                            scheduled_slots.append({
                                "id": vid,
                                "title": title,
                                "publish_at": dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                "privacy_status": privacy,
                                "source": "youtube",
                                "status": str(st.get("uploadStatus") or "processed"),
                                "video_url": f"https://www.youtube.com/shorts/{vid}",
                            })
                    elif privacy == "public" and published_raw:
                        dt = _parse_iso_any(published_raw)
                        if dt and dt.astimezone(tz).date() == today_local:
                            published_today.append({
                                "id": vid,
                                "title": title,
                                "publish_at": dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                "privacy_status": privacy,
                                "source": "youtube",
                                "status": "published",
                                "video_url": f"https://www.youtube.com/shorts/{vid}",
                            })

        # Merge local queued/uploading/failed uploads targeting this channel.
        with self._lock:
            local_entries = [dict(r) for r in self._uploads.values() if r.get("channel_id") == channel_id]
        for rec in local_entries:
            if rec.get("status") == "completed" or not rec.get("publish_at"):
                continue
            dt = _parse_iso_any(str(rec["publish_at"]))
            if dt and dt > now_utc:
                scheduled_slots.append({
                    "id": str(rec["upload_id"]),
                    "title": str(rec.get("title") or rec.get("filename") or ""),
                    "publish_at": dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "privacy_status": str(rec.get("privacy_status") or "private"),
                    "source": "local_queue",
                    "status": str(rec.get("status") or "queued"),
                    "video_url": rec.get("video_url"),
                })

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

    def get_upload(self, upload_id: str) -> dict[str, Any] | None:
        with self._lock:
            record = self._uploads.get(upload_id)
            return self._public_upload_record(record) if record is not None else None

    def list_uploads(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._public_upload_record(r) for r in reversed(list(self._uploads.values()))]

    def _update_upload(self, upload_id: str, **fields: Any) -> None:
        with self._lock:
            record = self._uploads.get(upload_id)
            if record is not None:
                record.update(fields)
                record["updated_at"] = _utcnow_iso()
                self._persist_uploads_locked()

    def _upload_worker(self) -> None:
        while True:
            item = self._upload_queue.get()
            try:
                if item is None:
                    return
                upload_id, req, file_path = item
                self._perform_upload(upload_id, req, file_path)
            finally:
                self._upload_queue.task_done()

    def _perform_upload(self, upload_id: str, req: YouTubeUploadRequest, file_path: Path) -> None:
        self._update_upload(upload_id, status="uploading", progress=0)
        try:
            access_token = self._get_valid_access_token(req.channel_id)
            file_size = file_path.stat().st_size
            snippet: dict[str, Any] = {
                "title": req.title,
                "description": req.description,
                "categoryId": req.category_id or "24",
            }
            if req.tags:
                snippet["tags"] = req.tags
            if req.default_language:
                snippet["defaultLanguage"] = req.default_language
            if req.default_audio_language:
                snippet["defaultAudioLanguage"] = req.default_audio_language

            status_body: dict[str, Any] = {
                "privacyStatus": req.privacy_status,
                "selfDeclaredMadeForKids": req.made_for_kids,
            }
            if req.publish_at:
                status_body["publishAt"] = req.publish_at

            init_resp = self._http.post(
                YOUTUBE_UPLOAD_URL,
                params={
                    "uploadType": "resumable",
                    "part": "snippet,status",
                    "notifySubscribers": "true" if req.notify_subscribers else "false",
                },
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json; charset=UTF-8",
                    "X-Upload-Content-Length": str(file_size),
                    "X-Upload-Content-Type": "video/mp4",
                },
                json={"snippet": snippet, "status": status_body},
            )
            if init_resp.status_code >= 400:
                raise YouTubeError(_format_api_error(init_resp, "Failed to start YouTube upload"))
            upload_url = init_resp.headers.get("Location") or init_resp.headers.get("location")
            if not upload_url:
                raise YouTubeError("YouTube did not return a resumable upload URL.")

            offset = 0
            transient_retries = 0
            with file_path.open("rb") as fh:
                while offset < file_size:
                    fh.seek(offset)
                    chunk = fh.read(UPLOAD_CHUNK_BYTES)
                    if not chunk:
                        break
                    end = offset + len(chunk) - 1
                    try:
                        chunk_resp = self._http.put(
                            upload_url,
                            headers={
                                "Authorization": f"Bearer {access_token}",
                                "Content-Type": "video/mp4",
                                "Content-Length": str(len(chunk)),
                                "Content-Range": f"bytes {offset}-{end}/{file_size}",
                            },
                            content=chunk,
                        )
                    except httpx.HTTPError as exc:
                        transient_retries += 1
                        if transient_retries > 3:
                            raise YouTubeError(f"Network error during upload: {exc}") from exc
                        offset = self._query_resume_offset(upload_url, access_token, file_size, offset)
                        continue

                    if chunk_resp.status_code == 308:
                        offset = _parse_range_end(chunk_resp.headers.get("Range"), end + 1)
                        pct = min(99, int((offset / file_size) * 100)) if file_size else 99
                        self._update_upload(upload_id, progress=pct)
                        transient_retries = 0
                        continue
                    if chunk_resp.status_code in (200, 201):
                        data = chunk_resp.json()
                        video_id = str(data.get("id") or "")
                        self._update_upload(
                            upload_id,
                            status="completed",
                            progress=100,
                            video_id=video_id or None,
                            video_url=f"https://www.youtube.com/shorts/{video_id}" if video_id else None,
                        )
                        return
                    if chunk_resp.status_code in (500, 502, 503, 504):
                        transient_retries += 1
                        if transient_retries > 3:
                            raise YouTubeError(_format_api_error(chunk_resp, "YouTube upload failed"))
                        offset = self._query_resume_offset(upload_url, access_token, file_size, offset)
                        continue
                    raise YouTubeError(_format_api_error(chunk_resp, "YouTube upload failed"))

            raise YouTubeError("Upload stream ended before YouTube confirmed completion.")
        except Exception as exc:
            msg = str(exc) if isinstance(exc, YouTubeError) else f"Upload failed: {exc}"
            self._update_upload(upload_id, status="failed", error=msg)

    def _query_resume_offset(
        self, upload_url: str, access_token: str, file_size: int, fallback: int
    ) -> int:
        try:
            probe = self._http.put(
                upload_url,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Length": "0",
                    "Content-Range": f"bytes */{file_size}",
                },
            )
            if probe.status_code == 308:
                return _parse_range_end(probe.headers.get("Range"), fallback)
        except httpx.HTTPError:
            pass
        return fallback


def _parse_range_end(range_header: str | None, fallback: int) -> int:
    if not range_header or "-" not in range_header:
        return fallback
    try:
        end_str = range_header.rsplit("-", 1)[1].strip()
        return int(end_str) + 1
    except ValueError:
        return fallback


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
            warnings.append(f"{day_key} has {count} uploads scheduled/published (recommended max {max_per_day}/day).")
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
    fallback = (now_utc + timedelta(days=1)).replace(minute=0, second=0, microsecond=0)
    return fallback.strftime("%Y-%m-%dT%H:%M:%SZ")
