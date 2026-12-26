"""HTTP endpoints for youtube."""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import RedirectResponse

from app.config import Settings
from app.models import (
    YouTubeChannelScheduleResponse,
    YouTubeConnectRequest,
    YouTubeConnectResponse,
    YouTubeStatusResponse,
    YouTubeUploadPatchRequest,
    YouTubeUploadRequest,
    YouTubeUploadResponse,
    YouTubeUploadRetryRequest,
)
from app.services.youtube import YouTubeError, YouTubeService


def router(settings: Settings, youtube: YouTubeService) -> APIRouter:
    routes = APIRouter()

    @routes.get("/youtube/status", response_model=YouTubeStatusResponse)
    def get_youtube_status() -> dict:
        return youtube.status()

    @routes.post("/youtube/connect", response_model=YouTubeConnectResponse)
    def connect_youtube(req: YouTubeConnectRequest | None = None) -> YouTubeConnectResponse:
        auth_url, client_key = youtube.start_auth(req.client_key if req else None)
        return YouTubeConnectResponse(auth_url=auth_url, client_key=client_key)

    @routes.get("/youtube/callback")
    def youtube_callback(
        code: str | None = Query(default=None),
        state: str | None = Query(default=None),
        error: str | None = Query(default=None),
    ) -> RedirectResponse:
        if error:
            qs = urlencode({"youtube": "error", "message": f"Google sign-in cancelled: {error}"})
            return RedirectResponse(f"{settings.frontend_url}/?{qs}")
        if not code or not state:
            qs = urlencode({"youtube": "error", "message": "Missing OAuth code or state."})
            return RedirectResponse(f"{settings.frontend_url}/?{qs}")
        try:
            channel = youtube.handle_callback(code, state)
        except YouTubeError as exc:
            qs = urlencode({"youtube": "error", "message": str(exc)})
            return RedirectResponse(f"{settings.frontend_url}/?{qs}")
        qs = urlencode({"youtube": "connected", "channel": channel["title"]})
        return RedirectResponse(f"{settings.frontend_url}/?{qs}")

    @routes.delete("/youtube/channels/{channel_id}")
    def disconnect_youtube_channel(channel_id: str) -> dict:
        if not youtube.disconnect(channel_id):
            raise HTTPException(404, "Channel not connected")
        return {"disconnected": channel_id}

    @routes.post("/youtube/upload", response_model=YouTubeUploadResponse)
    def upload_to_youtube(req: YouTubeUploadRequest) -> dict:
        return youtube.enqueue_upload(req)

    @routes.get("/youtube/uploads", response_model=list[YouTubeUploadResponse])
    def list_youtube_uploads() -> list[dict]:
        return youtube.list_uploads()

    @routes.get("/youtube/uploads/{upload_id}", response_model=YouTubeUploadResponse)
    def get_youtube_upload(upload_id: str) -> dict:
        record = youtube.get_upload(upload_id)
        if record is None:
            raise HTTPException(404, "Unknown upload")
        return record

    @routes.post("/youtube/uploads/{upload_id}/retry", response_model=YouTubeUploadResponse)
    def retry_youtube_upload(
        upload_id: str,
        req: YouTubeUploadRetryRequest | None = None,
    ) -> dict:
        return youtube.retry_upload(upload_id, publish_at=req.publish_at if req else None)

    @routes.patch("/youtube/uploads/{upload_id}", response_model=YouTubeUploadResponse)
    def patch_youtube_upload(upload_id: str, req: YouTubeUploadPatchRequest) -> dict:
        return youtube.update_upload_entry(upload_id, req)

    @routes.get("/youtube/channels/{channel_id}/scheduled", response_model=YouTubeChannelScheduleResponse)
    def get_youtube_channel_schedule(
        channel_id: str,
        tz_offset_minutes: int = Query(default=330, ge=-720, le=840),
        max_per_day: int = Query(default=3, ge=1, le=10),
        min_gap_hours: float = Query(default=3.5, ge=0.5, le=24.0),
        candidate_publish_at: str | None = Query(default=None),
    ) -> dict:
        try:
            return youtube.get_channel_schedule(
                channel_id,
                tz_offset_minutes=tz_offset_minutes,
                max_per_day=max_per_day,
                min_gap_hours=min_gap_hours,
                candidate_publish_at=candidate_publish_at,
            )
        except YouTubeError as exc:
            raise HTTPException(400, str(exc)) from exc

    return routes
