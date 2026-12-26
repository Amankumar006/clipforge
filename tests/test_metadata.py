"""Unit tests for grounded YouTube Shorts metadata generation, linting, profiles, and caching."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from app.config import Settings
from app.models import ClipMetadataRequest
from app.services.metadata import (
    MAX_DESCRIPTION_CHARS,
    MAX_TAGS_TOTAL_CHARS,
    MAX_TITLE_CHARS,
    MetadataError,
    clean_hashtags,
    clean_tags,
    clean_title,
    compose_description,
    extract_clip_transcript,
    find_grounding_warnings,
    find_tag_grounding_warnings,
    format_mobile_preview,
    generate_clip_metadata,
    load_channel_profiles,
    resolve_profile,
)
from app.utils.groq_client import GroqAPIError


class FakeGroqClient:
    def __init__(self, responses: list[dict[str, Any] | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[str] = []

    def chat_json(self, prompt: str, *, max_completion_tokens: int, on_status=None) -> dict[str, Any]:
        self.calls.append(prompt)
        if not self._responses:
            raise AssertionError("Unexpected extra Groq call")
        nxt = self._responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def _sample_generation_payload() -> dict[str, Any]:
    return {
        "titles": [
            {"text": "She Caught a King Salmon in 30 Seconds #shorts", "angle": "specific", "why": "Direct opening fact"},
            {"text": "Why They Threw Back a King Salmon", "angle": "curiosity", "why": "Open loop on rule"},
            {"text": "Copper River King Salmon Catch", "angle": "seo", "why": "Search-friendly phrasing"},
            {"text": "King Salmon in 30 Seconds", "angle": "short", "why": "Fits mobile without cutoff"},
            {"text": "One King Salmon Limit Rule", "angle": "contrast", "why": "Rule contrast"},
            {"text": "You Won't Believe What Happened in Mars!", "angle": "stakes", "why": "Should trigger warnings"},
        ],
        "description_hook": (
            "Only 30 seconds into fishing on the Copper River, Becca caught a king salmon.\n"
            "They are allowed 1 king salmon, so they put this small one back."
        ),
        "hashtags": ["#salmon#fishing", "CopperRiver", "viral", "Alaska", "shorts", "extraTag"],
        "tags": ["king salmon", "Copper River", "Alaska fishing", "viral", "king salmon", "Becca", "sockeye"],
        "pinned_comment": "Would you have released a king salmon that early in the trip?",
        "target_queries": ["king salmon 30 seconds", "Copper River salmon rule", "catch and release king salmon"],
    }


class TestShortsMetadata(unittest.TestCase):
    def setUp(self):
        probe = patch("app.services.library._probe", return_value=1.0)
        probe.start()
        self.addCleanup(probe.stop)

    def _make_settings(self, root: Path) -> Settings:
        jobs = root / "jobs"
        secrets = root / ".secrets"
        jobs.mkdir(parents=True, exist_ok=True)
        secrets.mkdir(parents=True, exist_ok=True)
        example = root / "profiles.example.json"
        example.write_text(
            json.dumps({
                "default": {
                    "label": "Default Shorts",
                    "niche": "outdoor clips",
                    "tone": "grounded",
                    "footer_template": "Original footage: {credit}\nSubscribe for more clips.",
                    "default_hashtags": ["shorts"],
                    "example_titles": ["Why He Packed Extra Gear"],
                }
            }),
            encoding="utf-8",
        )
        return Settings(
            root=root,
            base_url="http://localhost:8000",
            jobs_dir=jobs,
            cache_dir=root / "cache",
            secrets_dir=secrets,
            channel_profiles_path=secrets / "channel_profiles.json",
            example_profiles_path=example,
        )

    def _write_ass(self, job_dir: Path, stem: str = "clip1", opening: str = "We only fished 30 seconds!") -> None:
        content = (
            "[Events]\n"
            f"Dialogue: 0,0:00:00.20,0:00:02.40,Default,,0,0,0,,{opening}\n"
            "Dialogue: 0,0:00:03.50,0:00:08.00,Default,,0,0,0,,Becca caught a king salmon on the Copper River.\n"
            "Dialogue: 0,0:00:08.10,0:00:12.00,Default,,0,0,0,,We can keep 70 red salmon and only 1 king salmon.\n"
        )
        (job_dir / f"{stem}.ass").write_text(content, encoding="utf-8")

    def test_extract_ass_opening_and_silent_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = Path(tmp).resolve()
            self._write_ass(job_dir)
            ctx = extract_clip_transcript(job_dir, "clip1.mp4")
            self.assertEqual(ctx.source, "ass")
            self.assertIn("30 seconds", ctx.opening_text)
            self.assertIn("Copper River", ctx.full_text)
            self.assertEqual(ctx.warnings, [])

            # Silent 0-3s opening produces warning
            (job_dir / "clip2.ass").write_text(
                "[Events]\nDialogue: 0,0:00:04.00,0:00:07.00,Default,,0,0,0,,Late speech starts here.\n",
                encoding="utf-8",
            )
            silent_ctx = extract_clip_transcript(job_dir, "clip2.mp4")
            self.assertEqual(silent_ctx.opening_text, "")
            self.assertTrue(any("first 3 seconds" in w for w in silent_ctx.warnings))

    def test_candidates_fallback_and_missing_context_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = Path(tmp).resolve()
            (job_dir / "candidates.json").write_text(
                json.dumps({"selected": [{"id": 0, "excerpt": "Quick excerpt from the river trip."}]}),
                encoding="utf-8",
            )
            ctx = extract_clip_transcript(job_dir, "clip1.mp4")
            self.assertEqual(ctx.source, "candidates_excerpt")
            self.assertIn("Quick excerpt", ctx.full_text)

            with self.assertRaises(MetadataError):
                extract_clip_transcript(job_dir, "clip9.mp4")

            user_ctx = extract_clip_transcript(job_dir, "clip9.mp4", source_title="Episode 12 Highlight")
            self.assertEqual(user_ctx.source, "user_context")

    def test_linting_limits_hashtags_tags_and_grounding(self) -> None:
        title, notes = clean_title("A " * 60 + "#shorts", banned_phrases=("you won't believe",))
        self.assertLessEqual(len(title), MAX_TITLE_CHARS)
        self.assertNotIn("#shorts", title)
        self.assertTrue(notes)

        preview, truncated = format_mobile_preview("She Caught a King Salmon in 30 Seconds on the River")
        self.assertTrue(truncated)
        self.assertTrue(preview.endswith("…"))
        self.assertLessEqual(len(preview), 41)

        hashtags = clean_hashtags(
            ["#salmon#fishing", "viral", "CopperRiver", "Alaska", "outdoors", "extra"],
            default_hashtags=("shorts",),
            banned_phrases=("viral",),
        )
        self.assertEqual(hashtags, ["salmon", "fishing", "CopperRiver", "Alaska", "outdoors"])
        self.assertNotIn("viral", [h.lower() for h in hashtags])

        tags, total = clean_tags(
            ["tag" + str(i) * 20 for i in range(40)],
            banned_phrases=(),
        )
        self.assertLessEqual(total, MAX_TAGS_TOTAL_CHARS)
        self.assertLessEqual(len(tags), 15)

        warnings = find_grounding_warnings(
            "Why Mars Ruled 99 Days",
            "Becca caught a king salmon in 30 seconds on the Copper River.",
        )
        self.assertTrue(any("Mars" in w for w in warnings))
        self.assertTrue(any("99" in w for w in warnings))

    def test_compose_description_avoids_duplicates_and_empty_credit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = self._make_settings(Path(tmp).resolve())
            _, profiles = load_channel_profiles(settings)
            prof = profiles["default"]
            desc = compose_description("Hook line one.\nHook line two.", ["salmon", "fishing", "shorts"], profile=prof)
            self.assertNotIn("{credit}", desc)
            self.assertNotIn("Original footage:", desc)
            self.assertEqual(desc.count("Subscribe for more clips."), 1)
            self.assertIn("#salmon #fishing #shorts", desc)

            desc_with_credit = compose_description(
                "Subscribe for more clips.\nHook line.",
                ["salmon", "shorts", "clips"],
                profile=prof,
                creator_credit="@examplecreator",
            )
            self.assertEqual(desc_with_credit.count("Subscribe for more clips."), 1)
            self.assertIn("Original footage: @examplecreator", desc_with_credit)
            self.assertLessEqual(len(desc_with_credit), MAX_DESCRIPTION_CHARS)

    def test_end_to_end_generation_ranking_cache_and_path_safety(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            settings = self._make_settings(root)
            job_dir = settings.jobs_dir / "job1"
            job_dir.mkdir(parents=True)
            (job_dir / "clip1.mp4").write_bytes(b"mp4")
            self._write_ass(job_dir)

            # Local profile matches channel_id and keeps secrets dir separate
            settings.channel_profiles_path.write_text(
                json.dumps({
                    "my_channel": {
                        "label": "Test Channel",
                        "channel_id": "UC_CHAN_1",
                        "niche": "fishing shorts",
                        "tone": "crisp and factual",
                        "footer_template": "Footage: {credit}\nFollow for daily clips.",
                        "default_hashtags": ["fishing", "shorts"],
                        "outlier_examples": [{"title": "30 Seconds Into Fishing", "multiplier": 4.5, "note": "Specific opening"}],
                        "default_category_id": "24",
                        "default_language": "en",
                        "default_audio_language": "en",
                    }
                }),
                encoding="utf-8",
            )

            has_local, profiles = load_channel_profiles(settings)
            self.assertTrue(has_local)
            matched = resolve_profile(profiles, channel_id="UC_CHAN_1")
            self.assertEqual(matched.key, "my_channel")

            groq = FakeGroqClient([
                _sample_generation_payload(),
                {"ranked": [
                    {"id": 0, "score": 91, "reason": "Clear opening fact"},
                    {"id": 1, "score": 88, "reason": "Strong open loop"},
                    {"id": 2, "score": 84, "reason": "Solid search phrasing"},
                    {"id": 3, "score": 82, "reason": "Very short"},
                    {"id": 4, "score": 78, "reason": "Clear rule"},
                    {"id": 5, "score": 15, "reason": "Banned hype + ungrounded"},
                ]},
            ])
            req = ClipMetadataRequest(
                job_id="job1",
                filename="clip1.mp4",
                channel_id="UC_CHAN_1",
                creator_credit="@example",
            )
            res = generate_clip_metadata(req, settings, groq)  # type: ignore[arg-type]
            self.assertFalse(res.cached)
            self.assertEqual(res.profile_key, "my_channel")
            self.assertEqual(res.ranking_mode, "llm")
            self.assertEqual(len(res.top_titles), 3)
            self.assertEqual(len(res.all_titles), 6)
            self.assertEqual(len({t.angle for t in res.top_titles}), 3)
            self.assertEqual(len(groq.calls), 2)
            # Opening 0-3s and outlier example must reach the generation prompt
            self.assertIn("30 seconds", groq.calls[0])
            self.assertIn("4.5x median", groq.calls[0])
            self.assertIn("Footage: @example", res.description)
            self.assertLessEqual(res.tags_char_count, MAX_TAGS_TOTAL_CHARS)
            self.assertTrue(3 <= len(res.hashtags) <= 5)

            # Second identical call hits cache -> 0 new Groq calls
            res_cached = generate_clip_metadata(req, settings, groq)  # type: ignore[arg-type]
            self.assertTrue(res_cached.cached)
            self.assertEqual(len(groq.calls), 2)

            # force_refresh triggers regeneration; ranking failure falls back cleanly
            groq_fb = FakeGroqClient([_sample_generation_payload(), GroqAPIError("rate limit")])
            res_fb = generate_clip_metadata(
                req.model_copy(update={"force_refresh": True}),
                settings,
                groq_fb,  # type: ignore[arg-type]
            )
            self.assertFalse(res_fb.cached)
            self.assertEqual(res_fb.ranking_mode, "heuristic_fallback")
            self.assertEqual(len(res_fb.top_titles), 3)
            # Ungrounded hype candidate must not outrank clean grounded titles
            self.assertNotIn("Mars", res_fb.top_titles[0].text)

            # Path traversal rejected
            with self.assertRaises(MetadataError):
                generate_clip_metadata(
                    ClipMetadataRequest(job_id="../etc", filename="passwd"),
                    settings,
                    groq_fb,  # type: ignore[arg-type]
                )

    def test_qa_regressions_title_case_numbers_tags_sparse_opening_and_perspective(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            settings = self._make_settings(root)
            _, profiles = load_channel_profiles(settings)
            prof = profiles["default"]
            job_dir = settings.jobs_dir / "job_qa"
            job_dir.mkdir(parents=True)

            # 1. Sparse 0-3s opening emits warning
            (job_dir / "clip_sparse.ass").write_text(
                "[Events]\n"
                "Dialogue: 0,0:00:00.20,0:00:01.00,Default,,0,0,0,,and so I\n"
                "Dialogue: 0,0:00:07.80,0:00:12.00,Default,,0,0,0,,caught one king salmon on the river.\n",
                encoding="utf-8",
            )
            sparse_ctx = extract_clip_transcript(job_dir, "clip_sparse.mp4")
            self.assertTrue(any("Sparse speech" in w for w in sparse_ctx.warnings))

            # 2. Title Case words & digit-vs-word do NOT trigger false positives
            ok_warnings = find_grounding_warnings(
                "The Beast Awakens When He Released 1 Catch",
                "The beast only kept one fish on the river.",
            )
            self.assertEqual(ok_warnings, [])

            # 3. Real ungrounded proper nouns & numbers STILL trigger warnings
            bad_warnings = find_grounding_warnings("Mars Awakens 99 Times", "He kept one fish.")
            self.assertTrue(any("Mars" in w for w in bad_warnings))
            self.assertTrue(any("99" in w for w in bad_warnings))

            # 4. Hashtag & tag grounding catches hallucinated #outdoorbears while accepting @OutdoorBoys
            tag_warnings = find_tag_grounding_warnings(
                ["outdoorbears", "CopperRiver", "outdoorboys", "shorts"],
                ["bear attack", "king salmon"],
                "Becca caught a king salmon on the Copper River. Credit: @OutdoorBoys",
                profile=prof,
            )
            self.assertTrue(any("#outdoorbears" in w for w in tag_warnings))
            self.assertTrue(any("bear attack" in w for w in tag_warnings))
            self.assertFalse(any("CopperRiver" in w for w in tag_warnings))
            self.assertFalse(any("outdoorboys" in w for w in tag_warnings))

            # 5. 'short' angle > 40 chars and first-person 'We' on non-first-person profile warn
            (job_dir / "clip_fp.mp4").write_bytes(b"mp4")
            self._write_ass(job_dir, stem="clip_fp")
            groq = FakeGroqClient([
                {
                    "titles": [
                        {
                            "text": "We Caught a Huge King Salmon on the Copper River Today",
                            "angle": "short",
                            "why": "Too long and first-person",
                        },
                        {"text": "Copper River King Salmon Rule", "angle": "specific", "why": "Clean"},
                        {"text": "30-Second Salmon Catch", "angle": "curiosity", "why": "Short"},
                    ],
                    "description_hook": "Becca caught a king salmon in 30 seconds.",
                    "hashtags": ["outdoorbears", "CopperRiver", "shorts"],
                    "tags": ["king salmon", "Copper River"],
                    "pinned_comment": "Would you release it?",
                    "target_queries": ["king salmon rule"],
                },
                {"ranked": [
                    {"id": 0, "score": 60, "reason": "Wordy"},
                    {"id": 1, "score": 90, "reason": "Grounded"},
                    {"id": 2, "score": 88, "reason": "Concise"},
                ]},
            ])
            res = generate_clip_metadata(
                ClipMetadataRequest(job_id="job_qa", filename="clip_fp.mp4", creator_credit="@OutdoorBoys"),
                settings,
                groq,  # type: ignore[arg-type]
            )
            long_short = next(t for t in res.all_titles if t.angle == "short")
            self.assertTrue(any("exceeds 40-char" in w for w in long_short.warnings))
            self.assertTrue(any("first-person" in w for w in long_short.warnings))
            self.assertTrue(any("#outdoorbears" in w for w in res.warnings))
            self.assertIn("third-person", groq.calls[0].lower())


if __name__ == "__main__":
    unittest.main()
