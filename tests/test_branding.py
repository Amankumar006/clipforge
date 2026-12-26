"""Unit tests for reusable watermarking and cinema-frame branding overlays."""
from __future__ import annotations

import base64
import io
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from app.config import Settings
from app.models import BrandingConfig
from app.services.branding import (
    BrandingError,
    BrandingService,
    build_cinema_overlay,
    build_watermark_overlay,
    compute_frame_geometry,
)


def _tiny_png_data_url(color: tuple[int, int, int, int] = (200, 220, 255, 255)) -> str:
    img = Image.new("RGBA", (128, 128), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


class TestBrandingService(unittest.TestCase):
    def _make_settings(self, root: Path) -> Settings:
        jobs = root / "jobs"
        secrets = root / ".secrets"
        jobs.mkdir(parents=True, exist_ok=True)
        secrets.mkdir(parents=True, exist_ok=True)
        ex = root / "branding.example.json"
        ex.write_text(json.dumps({"default": {"label": "Default", "mode": "watermark", "handle": "@YourChannel"}}))
        return Settings(
            root=root,
            base_url="http://localhost:8000",
            jobs_dir=jobs,
            cache_dir=root / "cache",
            secrets_dir=secrets,
            branding_profiles_path=secrets / "branding_profiles.json",
            example_branding_path=ex,
            branding_logos_dir=secrets / "branding" / "logos",
        )

    def test_frame_geometry_preserves_aspect_ratio(self) -> None:
        self.assertEqual(compute_frame_geometry(3840, 2160), (1080, 608, 656))
        self.assertEqual(compute_frame_geometry(3840, 1640), (1080, 462, 729))
        self.assertEqual(compute_frame_geometry(1080, 1920), (1080, 1920, 0))

    def test_save_list_profiles_and_logo_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = self._make_settings(Path(tmp).resolve())
            svc = BrandingService(settings)
            try:
                logo_path = svc.save_logo("my_logo", _tiny_png_data_url())
                self.assertTrue(logo_path.is_file())
                self.assertEqual(logo_path.stat().st_mode & 0o777, 0o600)

                original = logo_path.read_bytes()
                new_logo = svc.save_logo("my_logo", _tiny_png_data_url((1, 2, 3, 255)))
                self.assertNotEqual(logo_path, new_logo)
                self.assertEqual(logo_path.read_bytes(), original)

                saved = svc.save_profile(
                    "channel_one",
                    BrandingConfig(
                        label="Channel One",
                        mode="cinema_frame",
                        logo_key=logo_path.stem,
                        wordmark="BRAND",
                        handle="@brand",
                        accent_hex="#F4B870",
                    ),
                )
                self.assertEqual(saved.key, "channel_one")
                self.assertEqual(saved.source, "local")
                # Ensure "key" is not duplicated inside stored JSON body
                raw = json.loads(settings.branding_profiles_path.read_text())
                self.assertNotIn("key", raw["channel_one"])

                has_local, profiles = svc.list_profiles()
                self.assertTrue(has_local)
                self.assertIn("channel_one", [p.key for p in profiles])

                with self.assertRaises(BrandingError):
                    svc.save_logo("../evil", _tiny_png_data_url())
                with self.assertRaises(BrandingError):
                    svc.save_logo("bad", "data:image/png;base64,not-an-image")
            finally:
                svc.close()

    def test_overlays_render_1080x1920_rgba(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            logo = root / "logo.png"
            Image.new("RGBA", (100, 100), (240, 240, 255, 255)).save(logo)

            wm = build_watermark_overlay(
                BrandingConfig(mode="watermark", position="top-right", handle="@TestChannel", opacity_pct=80),
                logo,
            )
            self.assertEqual(wm.size, (1080, 1920))
            self.assertEqual(wm.mode, "RGBA")
            self.assertIsNotNone(wm.getbbox())

            cf = build_cinema_overlay(
                BrandingConfig(
                    mode="cinema_frame",
                    wordmark="STUDIO",
                    kicker="SERIES · EP 1",
                    title="GRAND CLIMAX",
                    subtitle="Subtitle Text",
                    handle="@Studio",
                    tagline="SHORTS · CLIPS",
                    remove_dark_bg=False,
                ),
                logo,
                fg_h=462,
                fg_y=729,
            )
            self.assertEqual(cf.size, (1080, 1920))
            self.assertEqual(cf.mode, "RGBA")
            self.assertIsNotNone(cf.getbbox())


if __name__ == "__main__":
    unittest.main()
