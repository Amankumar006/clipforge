"""Checks for source distributions and the bundled model. No account required."""

import hashlib
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class DistributionTests(unittest.TestCase):
    def test_yunet_asset_and_notice(self):
        assets = ROOT / "app" / "assets"
        model = assets / "face_detection_yunet_2023mar.onnx"
        digest = hashlib.sha256(model.read_bytes()).hexdigest()
        self.assertEqual(digest, "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4")
        self.assertIn(digest, (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8"))
        self.assertIn("Shiqi Yu", (assets / "YUNET-LICENSE.txt").read_text(encoding="utf-8"))

    def test_document_links_and_examples(self):
        for name in ["README.md", "CONTRIBUTING.md", "SECURITY.md", "THIRD_PARTY_NOTICES.md"]:
            text = (ROOT / name).read_text(encoding="utf-8")
            for link in re.findall(r"\]\(([^)]+)\)", text):
                if "://" not in link:
                    self.assertTrue((ROOT / link.split("#")[0]).exists(), f"{name} links to {link}")
        config = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertIn("GROQ_API_KEY=", config.splitlines())

    def test_version_and_vector_assets(self):
        import json
        from xml.etree import ElementTree

        from app import __version__

        for name in ["package.json", "package-lock.json"]:
            manifest = json.loads((ROOT / "frontend" / name).read_text())
            self.assertEqual(manifest["version"], __version__)
        for name in ["docs/banner.svg", "frontend/public/clipforge.svg"]:
            self.assertTrue(ElementTree.parse(ROOT / name).getroot().tag.endswith("}svg"))
