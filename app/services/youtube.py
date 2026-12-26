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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

from app.config import Settings
from app.models import YouTubeChannelInfo, YouTubeOAuthClientInfo, YouTubeUploadRequest

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
YOUTUBE_CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"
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
        self._lock = threading.Lock()
        self._pending_states: dict[str, _PendingAuth] = {}
        self._uploads: dict[str, dict[str, Any]] = {}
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

    def _write_tokens(self, tokens: dict[str, dict[str, Any]]) -> None:
        self._settings.secrets_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self._settings.secrets_dir, 0o700)
        except OSError:
            pass
        tmp = self._tokens_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(tokens, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self._tokens_path)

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
        }
        with self._lock:
            self._uploads[upload_id] = record
        self._ensure_worker()
        self._upload_queue.put((upload_id, normalized, file_path))
        return dict(record)

    def get_upload(self, upload_id: str) -> dict[str, Any] | None:
        with self._lock:
            record = self._uploads.get(upload_id)
            return dict(record) if record is not None else None

    def list_uploads(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in reversed(list(self._uploads.values()))]

    def _update_upload(self, upload_id: str, **fields: Any) -> None:
        with self._lock:
            record = self._uploads.get(upload_id)
            if record is not None:
                record.update(fields)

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
