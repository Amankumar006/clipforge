"""Grounded, low-cost YouTube Shorts packaging (titles, description, hashtags, tags, pinned comment).

Reuses existing `.ass` captions / `candidates.json` excerpts and `GroqClient.chat_json()`.
Runs two compact LLM calls max per uncached clip (generate 6 candidates + rank finalists),
validates YouTube limits and anti-hallucination warnings deterministically in Python, and
caches results in `jobs/<job_id>/metadata.json`.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from app.config import Settings
from app.models import (
    ChannelProfileInfo,
    ClipMetadataRequest,
    ClipMetadataResponse,
    TitleCandidateOutput,
)
from app.services.library import resolve_clip
from app.utils.cache import merge_json, read_json
from app.utils.groq_client import GroqAPIError, GroqClient
from app.utils.text import letters, normalize_tags, text_key

PROMPT_VERSION = "shorts-pkg-v2"
MOBILE_TITLE_PREVIEW_CHARS = 40
TARGET_TITLE_CHARS = 55
MAX_TITLE_CHARS = 100
MAX_DESCRIPTION_CHARS = 5000
MAX_TAGS_TOTAL_CHARS = 500
MIN_HASHTAGS = 3
MAX_HASHTAGS = 5
MAX_TAGS_COUNT = 15
NUM_TITLE_CANDIDATES = 6
TOP_TITLE_CHOICES = 3
OPENING_WINDOW_SECONDS = 3.0
MAX_TRANSCRIPT_CHARS = 2400

ASS_DIALOGUE_RE = re.compile(
    r"^Dialogue:\s*\d+,(\d+:\d+:\d+(?:\.\d+)?),(\d+:\d+:\d+(?:\.\d+)?),[^,]*,[^,]*,\d+,\d+,\d+,[^,]*,(.*)$"
)
ASS_OVERRIDE_RE = re.compile(r"\{[^}]*\}")
HASHTAG_RE = re.compile(r"#([^#\s,.;:!?，。！？]+)")
CAP_WORD_RE = re.compile(r"\b[A-Z][A-Za-z0-9'-]{2,}\b")
NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?\b")

COMMON_TITLE_WORDS = {
    "the", "this", "that", "these", "those", "why", "how", "what", "when", "where", "who",
    "after", "before", "only", "just", "wait", "watch", "never", "always", "inside", "outside",
    "from", "into", "over", "under", "first", "last", "real", "true", "best", "worst", "with",
    "without", "against", "between", "through", "until", "while", "during", "about", "around",
    "behind", "beyond", "here", "there", "away", "again", "still", "even", "almost", "ever",
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "second", "seconds", "minute", "minutes", "hour", "hours", "day", "days", "week", "weeks",
    "month", "months", "year", "years", "time", "times",
    "they", "their", "them", "you", "your", "his", "her", "its", "our", "not", "all", "every",
    "and", "but", "for", "nor", "yet", "are", "was", "were", "got", "has", "have", "had",
    "shorts", "short", "clip", "clips", "video", "youtube", "part", "ep", "episode",
    # Common Title Case verbs/nouns that are not proper nouns
    "awakens", "awaken", "released", "release", "releases", "catch", "caught", "rule", "rules",
    "trip", "fight", "fights", "battle", "scene", "scenes", "moment", "moments", "story",
    "secret", "secrets", "reason", "ending", "world", "life", "back", "down", "more", "most",
    "full", "new", "big", "old", "small", "fast", "slow", "hard", "easy", "made", "found",
    "left", "lost", "saved", "save", "broke", "broken", "threw", "throw", "kept", "keep",
    "drops", "drop", "enters", "enter", "hits", "hit", "tries", "try", "learns", "learn",
    "builds", "build", "takes", "take", "makes", "make", "gets", "get", "goes", "sees",
    "gives", "give", "turns", "turn", "stops", "stop", "starts", "start", "pulls", "pull",
    "puts", "runs", "run", "plays", "play", "shows", "show", "tells", "tell", "meets", "meet",
    "beats", "beat", "loses", "lose", "wins", "win", "dies", "lives", "falls", "fall",
    "rises", "rise", "stands", "stand", "waits", "hides", "hide", "knows", "know", "wants",
    "needs", "feels", "calls", "call", "asks", "ask", "says", "look", "looks", "limit",
    "power", "powers", "clash", "return", "returns", "arrives", "arrive", "begins", "begin",
    "reveals", "reveal", "changes", "change", "changed", "shocking", "unexpected", "actually",
    "finally", "literally", "almost", "everything", "nothing", "something", "everyone", "nobody",
    "someone", "anyone", "things", "thing", "people", "person", "friend", "friends", "family",
    "team", "crew", "man", "woman", "boy", "girl", "kid", "kids", "guy", "guys",
}

NUMBER_WORDS: dict[str, str] = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13",
    "fourteen": "14", "fifteen": "15", "sixteen": "16", "seventeen": "17",
    "eighteen": "18", "nineteen": "19", "twenty": "20", "thirty": "30",
    "forty": "40", "fifty": "50", "hundred": "100", "thousand": "1000",
}
DIGIT_TO_WORD: dict[str, str] = {v: k for k, v in NUMBER_WORDS.items()}

GENERIC_TAG_WORDS = {
    "shorts", "short", "clips", "clip", "youtube", "ytshorts", "edit", "edits",
    "review", "reviews", "breakdown", "explainer", "recap", "commentary",
    "donghua", "anime", "kdrama", "cdrama", "animation", "3danimation", "drama",
    "series", "movie", "movies", "scene", "scenes", "show", "trailer", "preview",
    "episode", "highlight", "highlights", "story", "clipschannel",
}

OPENING_STOPWORDS = {
    "a", "an", "the", "and", "or", "but", "so", "if", "it", "is", "am", "are", "was",
    "were", "be", "to", "of", "in", "on", "at", "by", "for", "as", "i", "we", "you",
    "he", "she", "they", "me", "my", "our", "your", "this", "that", "just", "like", "um", "uh",
}

FIRST_PERSON_RE = re.compile(r"\b(we|we're|we've|we'll|our|ours|us)\b", re.I)

DEFAULT_BANNED_PHRASES = (
    "you won't believe",
    "watch till the end",
    "watch until the end",
    "mind blown",
    "jaw dropping",
    "gone wrong",
    "insane",
    "viral",
    "fyp",
    "trending",
)


class MetadataError(RuntimeError):
    """Readable error raised when metadata inputs are missing or unsafe."""


@dataclass(frozen=True)
class ChannelProfile:
    key: str
    label: str
    niche: str = "short-form video highlights"
    tone: str = "clear, specific, conversational, grounded without hype"
    channel_id: str = ""
    footer_template: str = "Original footage: {credit}\nSubscribe for more clips."
    default_hashtags: tuple[str, ...] = ("shorts",)
    banned_phrases: tuple[str, ...] = DEFAULT_BANNED_PHRASES
    example_titles: tuple[str, ...] = ()
    outlier_examples: tuple[dict[str, Any], ...] = ()
    default_category_id: str = "24"
    default_language: str = "en"
    default_audio_language: str = "en"
    source: Literal["local", "example"] = "example"

    def fingerprint(self) -> str:
        payload = {
            "key": self.key,
            "label": self.label,
            "channel": self.channel_id,
            "category": self.default_category_id,
            "language": self.default_language,
            "audio_language": self.default_audio_language,
            "niche": self.niche,
            "tone": self.tone,
            "footer": self.footer_template,
            "hashtags": list(self.default_hashtags),
            "banned": list(self.banned_phrases),
            "examples": list(self.example_titles),
            "outliers": list(self.outlier_examples),
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]

    def to_info(self) -> ChannelProfileInfo:
        return ChannelProfileInfo(
            key=self.key,
            label=self.label,
            niche=self.niche,
            tone=self.tone,
            channel_id=self.channel_id,
            default_category_id=self.default_category_id,
            default_language=self.default_language,
            default_audio_language=self.default_audio_language,
            example_count=len(self.example_titles) + len(self.outlier_examples),
            source=self.source,
        )


@dataclass(frozen=True)
class ClipTranscriptContext:
    source: Literal["ass", "timed_words", "candidates_excerpt", "user_context"]
    opening_text: str
    full_text: str
    warnings: list[str] = field(default_factory=list)


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_ass_time(ts: str) -> float:
    parts = ts.split(":")
    if len(parts) != 3:
        return 0.0
    hours, minutes, secs = int(parts[0]), int(parts[1]), float(parts[2])
    return hours * 3600.0 + minutes * 60.0 + secs


def _clean_line(text: str) -> str:
    return " ".join(text.split()).strip()


def _parse_ass_lines(ass_path: Path) -> list[tuple[float, float, str]]:
    rows: list[tuple[float, float, str]] = []
    try:
        content = ass_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return rows
    for raw in content.splitlines():
        match = ASS_DIALOGUE_RE.match(raw)
        if not match:
            continue
        start_s = _parse_ass_time(match.group(1))
        end_s = _parse_ass_time(match.group(2))
        text = match.group(3).replace(r"\N", " ").replace(r"\n", " ").replace(r"\h", " ")
        text = ASS_OVERRIDE_RE.sub("", text)
        text = _clean_line(text)
        if text:
            rows.append((start_s, end_s, text))
    return rows


def extract_clip_transcript(
    job_dir: Path,
    filename: str,
    *,
    user_context: str = "",
    source_title: str = "",
) -> ClipTranscriptContext:
    """Reuse `.ass` subtitles (exact 0-3s opening) or `candidates.json` excerpt."""
    stem = Path(filename).stem
    ass_path = job_dir / f"{stem}.ass"
    warnings: list[str] = []

    if ass_path.is_file():
        lines = _parse_ass_lines(ass_path)
        if lines:
            opening_parts = [text for start_s, _, text in lines if start_s < OPENING_WINDOW_SECONDS]
            full_text = _clean_line(" ".join(text for _, _, text in lines))
            opening_text = _clean_line(" ".join(opening_parts))
            if not opening_text:
                warnings.append(
                    "No speech detected in the first 3 seconds — verify the title matches the visual opening."
                )
            else:
                op_tokens = re.findall(r"[a-z0-9']+", opening_text.lower())
                meaningful = [t for t in op_tokens if t not in OPENING_STOPWORDS and len(t) >= 2]
                if len(op_tokens) <= 4 and len(meaningful) < 2:
                    warnings.append(
                        f"Sparse speech in the first 3 seconds ('{opening_text}') — verify the title matches the visual opening."
                    )
            return ClipTranscriptContext(
                source="ass",
                opening_text=opening_text,
                full_text=full_text[:MAX_TRANSCRIPT_CHARS],
                warnings=warnings,
            )

    candidates = read_json(job_dir / "candidates.json")
    if isinstance(candidates, dict):
        selected = candidates.get("selected")
        idx_match = re.fullmatch(r"clip(\d+)", stem)
        if isinstance(selected, list) and idx_match:
            idx = int(idx_match.group(1)) - 1
            if 0 <= idx < len(selected) and isinstance(selected[idx], dict):
                excerpt = _clean_line(str(selected[idx].get("excerpt") or ""))
                if not excerpt:
                    # Try matching survivors by ID for exact excerpt
                    cid = selected[idx].get("id")
                    for surv in candidates.get("survivors") or []:
                        if isinstance(surv, dict) and surv.get("id") == cid:
                            excerpt = _clean_line(str(surv.get("excerpt") or ""))
                            break
                if excerpt:
                    warnings.append(
                        "Exact 0–3s timing unavailable for this clip (no .ass file); opening approximated from excerpt start."
                    )
                    approx_opening = _clean_line(" ".join(excerpt.split()[:12]))
                    return ClipTranscriptContext(
                        source="candidates_excerpt",
                        opening_text=approx_opening,
                        full_text=excerpt[:MAX_TRANSCRIPT_CHARS],
                        warnings=warnings,
                    )

    combined = _clean_line(f"{source_title} {user_context}")
    if combined:
        warnings.append(
            "No transcript found for this clip — metadata is grounded only in your provided source/context."
        )
        return ClipTranscriptContext(
            source="user_context",
            opening_text="",
            full_text="",
            warnings=warnings,
        )

    raise MetadataError(
        "No transcript found for this clip. Add a source title or short context describing the clip "
        "(especially the opening 0–3 seconds) to generate grounded metadata."
    )


def _profile_from_dict(
    key: str,
    raw: dict[str, Any],
    source: Literal["local", "example"],
) -> ChannelProfile:
    def _str_tuple(val: Any) -> tuple[str, ...]:
        if not isinstance(val, list):
            return ()
        return tuple(_clean_line(str(x)) for x in val if _clean_line(str(x)))

    outliers_raw = raw.get("outlier_examples")
    outliers: list[dict[str, Any]] = []
    if isinstance(outliers_raw, list):
        for item in outliers_raw[:10]:
            if isinstance(item, dict) and _clean_line(str(item.get("title") or "")):
                outliers.append({
                    "title": _clean_line(str(item["title"]))[:MAX_TITLE_CHARS],
                    "multiplier": item.get("multiplier"),
                    "note": _clean_line(str(item.get("note") or ""))[:140],
                })

    banned = _str_tuple(raw.get("banned_phrases")) or DEFAULT_BANNED_PHRASES
    return ChannelProfile(
        key=key,
        label=_clean_line(str(raw.get("label") or key.replace("_", " ").title())),
        niche=_clean_line(str(raw.get("niche") or "short-form video highlights")),
        tone=_clean_line(str(raw.get("tone") or "clear, specific, grounded without hype")),
        channel_id=_clean_line(str(raw.get("channel_id") or "")),
        footer_template=str(raw.get("footer_template") or "Original footage: {credit}\nSubscribe for more clips."),
        default_hashtags=tuple(t.lstrip("#") for t in _str_tuple(raw.get("default_hashtags")) if t.lstrip("#")),
        banned_phrases=tuple(b.lower() for b in banned),
        example_titles=_str_tuple(raw.get("example_titles"))[:10],
        outlier_examples=tuple(outliers),
        default_category_id=_clean_line(str(raw.get("default_category_id") or "24")) or "24",
        default_language=_clean_line(str(raw.get("default_language") or "en")) or "en",
        default_audio_language=_clean_line(str(raw.get("default_audio_language") or "en")) or "en",
        source=source,
    )


def load_channel_profiles(settings: Settings) -> tuple[bool, dict[str, ChannelProfile]]:
    profiles: dict[str, ChannelProfile] = {}

    example_raw = read_json(settings.example_profiles_path)
    if isinstance(example_raw, dict):
        for key, val in example_raw.items():
            if isinstance(val, dict):
                profiles[str(key)] = _profile_from_dict(str(key), val, "example")

    has_local = settings.channel_profiles_path.is_file()
    if has_local:
        local_raw = read_json(settings.channel_profiles_path)
        if isinstance(local_raw, dict):
            for key, val in local_raw.items():
                if isinstance(val, dict):
                    profiles[str(key)] = _profile_from_dict(str(key), val, "local")

    if "default" not in profiles:
        profiles["default"] = ChannelProfile(key="default", label="Default Shorts")

    return has_local, profiles


def resolve_profile(
    profiles: dict[str, ChannelProfile],
    *,
    profile_key: str | None = None,
    channel_id: str | None = None,
) -> ChannelProfile:
    if profile_key and profile_key in profiles:
        return profiles[profile_key]
    if channel_id:
        for prof in profiles.values():
            if prof.channel_id and prof.channel_id == channel_id:
                return prof
    return profiles.get("default") or next(iter(profiles.values()))


# ── Deterministic linting, limits, and anti-hallucination checks ───────────

def format_mobile_preview(title: str, limit: int = MOBILE_TITLE_PREVIEW_CHARS) -> tuple[str, bool]:
    if len(title) <= limit:
        return title, False
    cut = title[:limit].rstrip()
    if " " in cut and len(cut) > limit - 12:
        cut = cut.rsplit(" ", 1)[0].rstrip()
    return f"{cut}…", True


def clean_title(text: str, *, banned_phrases: tuple[str, ...]) -> tuple[str, list[str]]:
    notes: list[str] = []
    cleaned = _clean_line(text).strip("\"'“”")
    # Remove inline hashtags from titles (keeps mobile display clean).
    if "#" in cleaned:
        cleaned = _clean_line(re.sub(r"#[^#\s,.;:!?，。！？]+", "", cleaned))
        notes.append("Removed hashtag(s) from title.")
    cleaned = re.sub(r"\s*[:|\-–—]\s*$", "", cleaned).strip()
    if len(cleaned) > MAX_TITLE_CHARS:
        cut = cleaned[:MAX_TITLE_CHARS].rsplit(" ", 1)[0].rstrip(" ,;:-")
        cleaned = cut or cleaned[:MAX_TITLE_CHARS]
        notes.append(f"Trimmed title to {MAX_TITLE_CHARS} characters.")
    low = cleaned.lower()
    for phrase in banned_phrases:
        if phrase and phrase in low:
            notes.append(f"Contains hype phrase '{phrase}' — consider toning it down.")
    return cleaned, notes


def find_grounding_warnings(title: str, grounded_corpus: str) -> list[str]:
    """Flag capitalized proper nouns or numbers absent from the clip's source context."""
    corpus_low = grounded_corpus.lower()
    corpus_tokens = set(re.findall(r"[a-z0-9']+", corpus_low))
    # Map spelled-out numbers ↔ digits so '1' matches 'one' (and vice versa).
    expanded_tokens = set(corpus_tokens)
    for tok in corpus_tokens:
        if tok in NUMBER_WORDS:
            expanded_tokens.add(NUMBER_WORDS[tok])
        if tok in DIGIT_TO_WORD:
            expanded_tokens.add(DIGIT_TO_WORD[tok])
    warnings: list[str] = []
    flagged: set[str] = set()

    for match in NUMBER_RE.finditer(title):
        num = match.group(0)
        if num in flagged:
            continue
        if num not in expanded_tokens:
            flagged.add(num)
            warnings.append(f"Verify '{num}' — number not found in transcript or provided context.")

    for match in CAP_WORD_RE.finditer(title):
        word = match.group(0)
        low = word.lower().strip("'")
        if low in COMMON_TITLE_WORDS or low in flagged:
            continue
        singular = low[:-1] if len(low) > 3 and low.endswith("s") else low
        if (
            low not in expanded_tokens
            and singular not in expanded_tokens
            and low not in corpus_low
        ):
            flagged.add(low)
            warnings.append(f"Verify '{word}' — not found in transcript or provided context.")

    return warnings[:4]


def _split_tag_parts(raw: str) -> list[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", raw.replace("_", " ").replace("-", " "))
    return text_key(spaced).split()


def find_tag_grounding_warnings(
    hashtags: list[str],
    tags: list[str],
    grounded_corpus: str,
    *,
    profile: ChannelProfile,
) -> list[str]:
    """Flag hashtags or tags containing words absent from transcript, source, or profile."""
    allowed_corpus = " ".join([
        grounded_corpus,
        profile.niche,
        profile.label,
        " ".join(profile.default_hashtags),
    ])
    corpus_alnum = letters(allowed_corpus.casefold())
    corpus_tokens = set(text_key(allowed_corpus).split())
    skip_words = set(GENERIC_TAG_WORDS)
    skip_words.update(h.lower() for h in profile.default_hashtags)
    skip_words.update(COMMON_TITLE_WORDS)

    warnings: list[str] = []
    seen: set[str] = set()

    def _is_grounded(raw: str) -> bool:
        flat = letters(raw.casefold())
        if not flat or flat in skip_words or flat in corpus_alnum:
            return True
        parts = _split_tag_parts(raw)
        if not parts:
            return True
        for part in parts:
            if len(part) < 4 or part in skip_words:
                continue
            singular = part[:-1] if part.endswith("s") and len(part) > 4 else part
            if part not in corpus_tokens and singular not in corpus_tokens and part not in corpus_alnum:
                return False
        return True

    for ht in hashtags:
        key = f"#{ht.lower()}"
        if key in seen:
            continue
        if not _is_grounded(ht):
            seen.add(key)
            warnings.append(f"Verify hashtag '#{ht}' — not found in transcript or provided context.")

    for tag in tags:
        key = tag.casefold()
        if key in seen or f"#{key}" in seen:
            continue
        if not _is_grounded(tag):
            seen.add(key)
            warnings.append(f"Verify tag '{tag}' — not found in transcript or provided context.")

    return warnings[:4]


def clean_hashtags(
    raw_hashtags: list[Any],
    *,
    default_hashtags: tuple[str, ...],
    banned_phrases: tuple[str, ...],
) -> list[str]:
    """Normalize `#a#b` glitches, remove spammy filler, deduplicate, and cap at 3-5 tags."""
    banned_tags = {letters(p.casefold()) for p in banned_phrases}
    banned_tags.update({"viral", "fyp", "trending", "foryou", "foryoupage"})
    cleaned: list[str] = []
    seen: set[str] = set()

    def _add(token: str) -> None:
        tag = letters(token, "_").strip("_")
        if not tag:
            return
        key = tag.lower()
        if key in seen or (key in banned_tags and key != "shorts"):
            return
        seen.add(key)
        cleaned.append(tag)

    for item in raw_hashtags:
        s = str(item or "")
        # Split concatenated hashtags like "#donghua#shorts".
        parts = HASHTAG_RE.findall(s) if "#" in s else re.split(r"[\s,]+", s)
        for part in parts:
            _add(part)
            if len(cleaned) >= MAX_HASHTAGS:
                return cleaned

    for fallback in default_hashtags:
        if len(cleaned) >= MIN_HASHTAGS:
            break
        _add(fallback)
    if len(cleaned) < MIN_HASHTAGS:
        for fallback in ("shorts", "clips"):
            if len(cleaned) >= MIN_HASHTAGS:
                break
            _add(fallback)
    return cleaned[:MAX_HASHTAGS]


def clean_tags(raw_tags: list[Any], *, banned_phrases: tuple[str, ...]) -> tuple[list[str], int]:
    """Deduplicate disambiguation tags and enforce YouTube's 500-char total limit."""
    banned_low = {p.lower() for p in banned_phrases}
    banned_low.update({"viral", "fyp", "trending"})
    return normalize_tags(raw_tags, limit=MAX_TAGS_TOTAL_CHARS, max_count=MAX_TAGS_COUNT, excluded=banned_low)


def compose_description(
    hook: str,
    hashtags: list[str],
    *,
    profile: ChannelProfile,
    creator_credit: str = "",
) -> str:
    """Build a clean, non-duplicated description: 2-line hook, single footer, spaced hashtags."""
    hook_clean = "\n".join(line.strip() for line in hook.strip().splitlines() if line.strip())
    hook_clean = re.sub(r"#[^#\s,.;:!?，。！？]+", "", hook_clean)
    hook_clean = "\n".join(_clean_line(line) for line in hook_clean.splitlines() if _clean_line(line))

    footer_lines: list[str] = []
    credit = _clean_line(creator_credit)
    for raw_line in profile.footer_template.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if "{credit}" in line:
            if not credit:
                continue
            line = line.replace("{credit}", credit)
        if line.lower() not in hook_clean.lower() and line not in footer_lines:
            footer_lines.append(line)

    hashtag_line = " ".join(f"#{tag}" for tag in hashtags)
    blocks = [b for b in (hook_clean, "\n".join(footer_lines), hashtag_line) if b]
    desc = "\n\n".join(blocks)
    if len(desc) > MAX_DESCRIPTION_CHARS:
        desc = desc[:MAX_DESCRIPTION_CHARS].rstrip()
    return desc


def _heuristic_title_score(cand: dict[str, Any], opening_text: str, banned_phrases: tuple[str, ...]) -> float:
    text = str(cand.get("text") or "")
    low = text.lower()
    score = 50.0
    length = len(text)
    if 18 <= length <= TARGET_TITLE_CHARS:
        score += 20.0
    elif length <= 70:
        score += 10.0
    elif length > 85:
        score -= 10.0
    if length <= MOBILE_TITLE_PREVIEW_CHARS:
        score += 5.0
    elif str(cand.get("angle") or "").lower() == "short":
        score -= 8.0
    opening_words = {w for w in re.findall(r"[a-z0-9']+", opening_text.lower()) if len(w) >= 4}
    title_words = {w for w in re.findall(r"[a-z0-9']+", low) if len(w) >= 4}
    if opening_words and (opening_words & title_words):
        score += 12.0
    if any(p in low for p in banned_phrases):
        score -= 25.0
    if cand.get("warnings"):
        score -= 10.0 * min(2, len(cand["warnings"]))
    return round(score, 2)


def _select_top_distinct(ranked: list[dict[str, Any]], count: int = TOP_TITLE_CHOICES) -> list[dict[str, Any]]:
    chosen: list[dict[str, Any]] = []
    used_angles: set[str] = set()
    used_texts: set[str] = set()

    # Pass 1: prefer distinct angles among highest-ranked items.
    for item in ranked:
        norm = text_key(item["text"])
        angle = item["angle"].lower()
        if norm in used_texts or angle in used_angles:
            continue
        chosen.append(item)
        used_texts.add(norm)
        used_angles.add(angle)
        if len(chosen) >= count:
            return chosen

    # Pass 2: fill remaining slots with best unique titles.
    for item in ranked:
        norm = text_key(item["text"])
        if norm in used_texts:
            continue
        chosen.append(item)
        used_texts.add(norm)
        if len(chosen) >= count:
            break
    return chosen


def _build_generation_prompt(
    transcript_ctx: ClipTranscriptContext,
    profile: ChannelProfile,
    *,
    source_title: str,
    creator_credit: str,
    user_context: str,
) -> str:
    examples_block = ""
    if profile.outlier_examples:
        lines = []
        for ex in profile.outlier_examples[:6]:
            mult = f" ({ex['multiplier']}x median)" if ex.get("multiplier") else ""
            note = f" — {ex['note']}" if ex.get("note") else ""
            lines.append(f"- {ex['title']}{mult}{note}")
        examples_block += "Top channel title patterns (style ONLY — never copy names/claims):\n" + "\n".join(lines) + "\n"
    if profile.example_titles:
        examples_block += (
            "Channel style examples (style ONLY — never copy names/claims):\n"
            + "\n".join(f"- {t}" for t in profile.example_titles[:6])
            + "\n"
        )

    banned = ", ".join(profile.banned_phrases[:12])
    return (
        "You write grounded YouTube Shorts packaging (titles, description hook, hashtags, tags, pinned comment).\n"
        "Treat this carefully: clarity, brevity, and honest alignment with the clip's opening 0–3 seconds matter more than hype.\n"
        "Rules:\n"
        "- STRICTLY use only facts, names, numbers, and places present in the clip transcript or provided context. Never invent claims or names.\n"
        "- Avoid clickbait and banned phrases: " + banned + ".\n"
        "- Write 6 DISTINCT title candidates across varied angles: curiosity, specific, seo, short, stakes, contrast.\n"
        "- Only label an angle 'short' if the title is <=40 characters (fits mobile preview without ellipsis).\n"
        "- Match channel perspective: use third-person framing ('He', 'She', 'They', or the subject's name) for curated/clip/commentary channels instead of 'We'/'Our' unless the tone explicitly says first-person.\n"
        "- Keep each title punchy and front-loaded inside the first 40 characters for mobile display (prefer <=55 chars; hard max 100; NO hashtags in titles).\n"
        "- description_hook: 2 short natural sentences summarizing the clip using search terms someone would actually type.\n"
        "- hashtags: 3 to 5 relevant, properly spaced single-word topic tags (no '#' symbol, no spam filler).\n"
        "- tags: 10 to 12 targeted disambiguation tags (names, spellings, topic terms; no keyword stuffing).\n"
        "- pinned_comment: 1 short open-ended question tied directly to the clip.\n"
        "- target_queries: 3 realistic search queries this Short should match.\n\n"
        f"Channel profile:\n- Niche: {profile.niche}\n- Tone: {profile.tone}\n"
        + examples_block
        + f"\nProvided context:\n"
        f"- Source video title: {source_title or '(none)'}\n"
        f"- Creator credit: {creator_credit or '(none)'}\n"
        f"- Extra context: {user_context or '(none)'}\n\n"
        f"Opening 0–3 seconds transcript:\n{transcript_ctx.opening_text or '(no speech in 0–3s / unavailable)'}\n\n"
        f"Full clip transcript:\n{transcript_ctx.full_text or '(no transcript — rely strictly on provided context)'}\n\n"
        'Reply with JSON only:\n'
        '{"titles":[{"text":str,"angle":str,"why":str}],'
        '"description_hook":str,"hashtags":[str],"tags":[str],"pinned_comment":str,"target_queries":[str]}'
    )


def _rank_candidates_with_llm(
    candidates: list[dict[str, Any]],
    transcript_ctx: ClipTranscriptContext,
    user_context: str,
    source_title: str,
    profile: ChannelProfile,
    groq: GroqClient,
    seed_key: str,
) -> tuple[list[dict[str, Any]], Literal["llm", "heuristic_fallback"]]:
    if len(candidates) <= 1:
        return candidates, "heuristic_fallback"

    # Deterministic shuffle mitigates LLM position bias without extra free-tier calls.
    shuffled = list(candidates)
    rng = random.Random(int(seed_key[:8], 16))
    rng.shuffle(shuffled)
    items = [
        {"id": i, "text": c["text"], "angle": c["angle"], "chars": len(c["text"])}
        for i, c in enumerate(shuffled)
    ]
    prompt = (
        "Rank these YouTube Shorts title candidates from strongest to weakest.\n"
        "Score each 0-100 on: (1) alignment with the actual opening 0–3s (no bait-and-switch), "
        "(2) clarity, (3) brevity & mobile front-loading (reward <=45 chars, penalize wordiness), "
        "and (4) grounded specificity (no generic hype or unverified claims).\n"
        f"Opening 0–3s: {transcript_ctx.opening_text or '(none)'}\n"
        f"Clip summary/transcript: {(transcript_ctx.full_text or user_context or source_title)[:800]}\n"
        f"Candidates: {json.dumps(items, ensure_ascii=False)}\n"
        'Reply with JSON only: {"ranked":[{"id":int,"score":number,"reason":str}]}'
    )
    try:
        resp = groq.chat_json(prompt, max_completion_tokens=700)
        raw_ranked = resp.get("ranked")
        if not isinstance(raw_ranked, list):
            raise GroqAPIError("Non-list ranked response")
        by_id = {i: c for i, c in enumerate(shuffled)}
        seen: set[int] = set()
        ordered: list[dict[str, Any]] = []
        for entry in raw_ranked:
            if not isinstance(entry, dict):
                continue
            try:
                cid = int(entry["id"])
                llm_score = float(entry.get("score", 0))
            except (KeyError, TypeError, ValueError):
                continue
            if cid not in by_id or cid in seen:
                continue
            seen.add(cid)
            base = dict(by_id[cid])
            heur = _heuristic_title_score(base, transcript_ctx.opening_text, profile.banned_phrases)
            # Blend LLM rubric score (75%) with deterministic guardrails (25%)
            base["score"] = round(0.75 * max(0.0, min(100.0, llm_score)) + 0.25 * heur, 1)
            base["reason"] = _clean_line(str(entry.get("reason") or base.get("reason") or ""))[:140]
            ordered.append(base)
        for cid, base in by_id.items():
            if cid not in seen:
                copy = dict(base)
                copy["score"] = _heuristic_title_score(copy, transcript_ctx.opening_text, profile.banned_phrases)
                ordered.append(copy)
        ordered.sort(key=lambda c: c["score"], reverse=True)
        return ordered, "llm"
    except (GroqAPIError, ValueError, TypeError):
        fallback = [dict(c) for c in candidates]
        for c in fallback:
            c["score"] = _heuristic_title_score(c, transcript_ctx.opening_text, profile.banned_phrases)
        fallback.sort(key=lambda c: c["score"], reverse=True)
        return fallback, "heuristic_fallback"


def _cache_key(
    req: ClipMetadataRequest,
    profile: ChannelProfile,
    transcript_ctx: ClipTranscriptContext,
    model: str,
) -> str:
    payload = {
        "v": PROMPT_VERSION,
        "model": model,
        "filename": req.filename,
        "profile_fp": profile.fingerprint(),
        "source_title": _clean_line(req.source_title),
        "creator_credit": _clean_line(req.creator_credit),
        "context": _clean_line(req.context),
        "opening": transcript_ctx.opening_text,
        "full": transcript_ctx.full_text,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:24]


def _to_title_output(item: dict[str, Any], rank: int) -> TitleCandidateOutput:
    preview, truncated = format_mobile_preview(item["text"])
    return TitleCandidateOutput(
        text=item["text"],
        angle=item["angle"],
        char_count=len(item["text"]),
        mobile_preview=preview,
        truncated_on_mobile=truncated,
        reason=item.get("reason", ""),
        rank=rank,
        score=float(item.get("score", 0.0)),
        warnings=list(item.get("warnings") or []),
    )


def generate_clip_metadata(
    req: ClipMetadataRequest,
    settings: Settings,
    groq: GroqClient,
) -> ClipMetadataResponse:
    """Generate (or return cached) grounded Shorts metadata for a clip inside `jobs/`."""
    try:
        clip = resolve_clip(settings, req.job_id, req.filename)
    except ValueError as exc:
        raise MetadataError("Clip file not found.") from exc
    job_dir = clip.path.parent
    origin = clip.meta.get("origin", req.filename)
    if not isinstance(origin, str) or Path(origin).name != origin:
        raise MetadataError("Invalid clip origin.")

    _, profiles = load_channel_profiles(settings)
    profile = resolve_profile(profiles, profile_key=req.profile_key, channel_id=req.channel_id)
    if clip.meta.get("transcript"):
        transcript_ctx = ClipTranscriptContext(
            source="timed_words", opening_text=clip.meta["opening"],
            full_text=clip.meta["transcript"][:MAX_TRANSCRIPT_CHARS], warnings=[],
        )
    else:
        transcript_ctx = extract_clip_transcript(
            job_dir, origin, user_context=req.context, source_title=req.source_title,
        )

    cache_path = job_dir / "metadata.json"
    key = _cache_key(req, profile, transcript_ctx, settings.groq_model)
    cache_store = read_json(cache_path)
    if not isinstance(cache_store, dict):
        cache_store = {}

    if not req.force_refresh and key in cache_store and isinstance(cache_store[key], dict):
        try:
            cached_resp = ClipMetadataResponse.model_validate({**cache_store[key], "cached": True})
            return cached_resp
        except Exception:
            pass

    gen_prompt = _build_generation_prompt(
        transcript_ctx,
        profile,
        source_title=_clean_line(req.source_title),
        creator_credit=_clean_line(req.creator_credit),
        user_context=_clean_line(req.context),
    )
    raw = groq.chat_json(gen_prompt, max_completion_tokens=1300)

    grounded_corpus = " ".join([
        transcript_ctx.opening_text,
        transcript_ctx.full_text,
        req.source_title,
        req.creator_credit,
        req.context,
        profile.label,
    ])

    raw_titles = raw.get("titles")
    if not isinstance(raw_titles, list):
        raise MetadataError("Model did not return title candidates.")

    candidates: list[dict[str, Any]] = []
    seen_texts: set[str] = set()
    for item in raw_titles:
        if isinstance(item, str):
            raw_text, angle, why = item, "general", ""
        elif isinstance(item, dict):
            raw_text = str(item.get("text") or "")
            angle = _clean_line(str(item.get("angle") or "general")).lower() or "general"
            why = _clean_line(str(item.get("why") or ""))
        else:
            continue
        text, lint_notes = clean_title(raw_text, banned_phrases=profile.banned_phrases)
        if not text:
            continue
        norm = text_key(text)
        if norm in seen_texts:
            continue
        seen_texts.add(norm)
        warnings = lint_notes + find_grounding_warnings(text, grounded_corpus)
        if angle == "short" and len(text) > MOBILE_TITLE_PREVIEW_CHARS:
            warnings.append(
                f"Labeled 'short' but is {len(text)} chars (exceeds {MOBILE_TITLE_PREVIEW_CHARS}-char mobile preview)."
            )
        if "first-person" not in profile.tone.lower() and FIRST_PERSON_RE.search(text):
            warnings.append("Uses first-person ('we/our/us') — consider third-person framing for curated clips.")
        candidates.append({
            "text": text,
            "angle": angle,
            "reason": why,
            "warnings": warnings,
        })
        if len(candidates) >= NUM_TITLE_CANDIDATES:
            break

    if not candidates:
        raise MetadataError("No usable title candidates were generated. Add more context and retry.")

    ranked, ranking_mode = _rank_candidates_with_llm(
        candidates,
        transcript_ctx,
        req.context,
        req.source_title,
        profile,
        groq,
        key,
    )
    top_raw = _select_top_distinct(ranked, TOP_TITLE_CHOICES)
    top_titles = [_to_title_output(item, rank=i) for i, item in enumerate(top_raw, 1)]
    all_titles = [_to_title_output(item, rank=i) for i, item in enumerate(ranked, 1)]

    hashtags = clean_hashtags(
        raw.get("hashtags") if isinstance(raw.get("hashtags"), list) else [],
        default_hashtags=profile.default_hashtags,
        banned_phrases=profile.banned_phrases,
    )
    tags, tags_char_count = clean_tags(
        raw.get("tags") if isinstance(raw.get("tags"), list) else [],
        banned_phrases=profile.banned_phrases,
    )
    description_hook = str(raw.get("description_hook") or "").strip()
    description = compose_description(
        description_hook,
        hashtags,
        profile=profile,
        creator_credit=req.creator_credit,
    )
    pinned_comment = _clean_line(str(raw.get("pinned_comment") or ""))[:300]
    raw_queries = raw.get("target_queries") if isinstance(raw.get("target_queries"), list) else []
    target_queries = [_clean_line(str(q)) for q in raw_queries if _clean_line(str(q))][:3]

    warnings = list(transcript_ctx.warnings)
    if top_titles and top_titles[0].warnings:
        warnings.extend(top_titles[0].warnings)
    warnings.extend(find_tag_grounding_warnings(hashtags, tags, grounded_corpus, profile=profile))
    warnings = list(dict.fromkeys(warnings))

    response = ClipMetadataResponse(
        job_id=req.job_id,
        filename=req.filename,
        profile_key=profile.key,
        profile_label=profile.label,
        cached=False,
        transcript_source=transcript_ctx.source,
        opening_excerpt=transcript_ctx.opening_text,
        top_titles=top_titles,
        all_titles=all_titles,
        description=description,
        hashtags=hashtags,
        tags=tags,
        tags_char_count=tags_char_count,
        pinned_comment=pinned_comment,
        target_queries=target_queries,
        warnings=warnings,
        default_category_id=profile.default_category_id,
        default_language=profile.default_language,
        default_audio_language=profile.default_audio_language,
        ranking_mode=ranking_mode,
        generated_at=_utcnow_iso(),
    )

    try:
        merge_json(cache_path, {key: response.model_dump()})
    except (ValueError, OSError):
        response.warnings.append("Could not update this clip's draft cache. Copy your edits before closing.")
    return response
