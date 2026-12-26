"""HTTP endpoints for branding."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.config import Settings
from app.models import (
    BrandingApplyRequest,
    BrandingJobResponse,
    BrandingLogoUploadRequest,
    BrandingLogoUploadResponse,
    BrandingPreviewRequest,
    BrandingPreviewResponse,
    BrandingProfileEntry,
    BrandingProfileSaveRequest,
    BrandingProfilesResponse,
)
from app.services.branding import BrandingService


def router(settings: Settings, branding: BrandingService) -> APIRouter:
    routes = APIRouter()

    @routes.get("/branding/jobs", response_model=list[BrandingJobResponse])
    def recent_renders():
        return branding.list_jobs()

    @routes.get("/branding/profiles", response_model=BrandingProfilesResponse)
    def get_branding_profiles() -> BrandingProfilesResponse:
        has_local, profiles = branding.list_profiles()
        return BrandingProfilesResponse(has_local_file=has_local, profiles=profiles)

    @routes.post("/branding/profiles", response_model=BrandingProfileEntry)
    def save_branding_profile(req: BrandingProfileSaveRequest) -> BrandingProfileEntry:
        return branding.save_profile(req.key, req)

    @routes.post("/branding/logos", response_model=BrandingLogoUploadResponse)
    def upload_branding_logo(req: BrandingLogoUploadRequest) -> BrandingLogoUploadResponse:
        path = branding.save_logo(req.logo_key, req.data_url)
        key = path.stem
        return BrandingLogoUploadResponse(
            logo_key=key,
            logo_url=f"{settings.base_url}/branding/logos/{key}",
        )

    @routes.get("/branding/logos/{logo_key}")
    def get_branding_logo(logo_key: str) -> FileResponse:
        path = branding.logo_path(logo_key)
        if path is None:
            raise HTTPException(404, "Logo not found")
        return FileResponse(path, media_type="image/png", filename=path.name)

    @routes.post("/branding/preview", response_model=BrandingPreviewResponse)
    def preview_branding(req: BrandingPreviewRequest) -> dict:
        return branding.render_preview(req.job_id, req.filename, req.config, req.preview_time_s)

    @routes.post("/branding/apply", response_model=BrandingJobResponse)
    def apply_branding(req: BrandingApplyRequest) -> dict:
        return branding.enqueue_apply(req.job_id, req.filename, req.config)

    @routes.get("/branding/jobs/{render_id}", response_model=BrandingJobResponse)
    def get_branding_job(render_id: str) -> dict:
        rec = branding.get_job(render_id)
        if rec is None:
            raise HTTPException(404, "Unknown render job")
        return rec

    return routes
