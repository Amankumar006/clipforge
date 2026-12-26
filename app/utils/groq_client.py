"""Reusable Groq HTTP client for Whisper transcription and JSON chat completions."""
from __future__ import annotations

import email.utils
import json
import math
import re
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from app.config import Settings

StatusCallback = Callable[[str], None]

DAILY_LIMIT_MARKERS = (
    "per day",
    "daily",
    "(rpd)",
    "(tpd)",
    "(aspd)",
    "(asd)",
    "rpd:",
    "tpd:",
    "aspd:",
    "asd:",
)
WINDOW_LIMIT_MARKERS = (
    "per minute",
    "(rpm)",
    "(tpm)",
    "per hour",
    "(ash)",
    "(asph)",
)
DURATION_TOKEN_RE = re.compile(r"(\d+(?:\.\d+)?)(ms|h|m|s)")
DURATION_UNITS = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}

TRANSCRIPTIONS_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
CHAT_COMPLETIONS_URL = "https://api.groq.com/openai/v1/chat/completions"


class GroqAPIError(RuntimeError):
    """Raised when Groq returns an error response or malformed JSON."""


class DailyLimitError(GroqAPIError):
    """Raised when Groq rejects a request due to a daily (or long-window) quota."""


def parse_duration_text(text: str) -> float | None:
    match = re.search(r"try again in\s+((?:\s*\d+(?:\.\d+)?(?:ms|h|m|s))+)", text, re.IGNORECASE)
    if not match:
        return None
    total = 0.0
    for amount, unit in DURATION_TOKEN_RE.findall(match.group(1).lower()):
        total += float(amount) * DURATION_UNITS[unit]
    return total if total > 0 else None


def parse_retry_after(headers: httpx.Headers, message: str) -> float | None:
    raw = headers.get("retry-after")
    if raw:
        raw = raw.strip()
        try:
            value = float(raw)
            if math.isfinite(value) and value >= 0:
                return value
        except ValueError:
            try:
                target = email.utils.parsedate_to_datetime(raw)
                if target.tzinfo is None:
                    target = target.replace(tzinfo=timezone.utc)
                return max(0.0, (target - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError):
                pass
    return parse_duration_text(message)


def extract_error_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
        err = payload.get("error")
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])
    except ValueError:
        pass
    return response.text.strip()[:500]


def is_daily_limit(
    headers: httpx.Headers,
    message: str,
    retry_after: float | None,
    max_retry_wait_seconds: float,
) -> bool:
    low = message.lower()
    if any(marker in low for marker in DAILY_LIMIT_MARKERS):
        return True
    if retry_after is not None and retry_after > max_retry_wait_seconds:
        return True
    remaining_requests = headers.get("x-ratelimit-remaining-requests")
    if remaining_requests is not None and remaining_requests.strip() == "0":
        if not any(marker in low for marker in WINDOW_LIMIT_MARKERS):
            return True
    return False


def format_wait(seconds: float) -> str:
    secs = max(0, math.ceil(seconds))
    if secs >= 3600:
        h, rem = divmod(secs, 3600)
        m = rem // 60
        return f"{h}h {m}m" if m else f"{h}h"
    if secs >= 60:
        m, s = divmod(secs, 60)
        return f"{m}m {s}s" if s else f"{m}m"
    return f"{secs}s"


class GroqClient:
    """Single reusable HTTP client for Groq transcription and chat calls with 429 retry."""

    def __init__(self, settings: Settings, *, transport: httpx.BaseTransport | None = None) -> None:
        self.settings = settings
        self._client = httpx.Client(timeout=settings.groq_timeout_seconds, transport=transport)

    def __enter__(self) -> GroqClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def require_api_key(self) -> str:
        key = self.settings.groq_api_key.strip()
        if not key:
            raise GroqAPIError("GROQ_API_KEY is not set. Add it to .env or the server environment.")
        return key

    def _sleep_for_rate_limit(self, wait_seconds: float, on_status: StatusCallback | None) -> None:
        deadline = time.monotonic() + wait_seconds
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if on_status is not None:
                on_status(f"waiting for rate limit ({format_wait(remaining)})")
            time.sleep(min(1.0, remaining))
        if on_status is not None:
            on_status("")

    def _post_with_retry(
        self,
        url: str,
        *,
        json_body: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        file_path: Path | None = None,
        timeout: float | None = None,
        on_status: StatusCallback | None = None,
    ) -> dict[str, Any]:
        key = self.require_api_key()
        headers = {"Authorization": f"Bearer {key}"}

        for attempt in range(self.settings.max_rate_limit_retries + 1):
            if file_path is not None:
                # Stream audio chunk from disk rather than buffering full bytes in memory.
                with file_path.open("rb") as fh:
                    files = {"file": (file_path.name, fh, "audio/mpeg")}
                    response = self._client.post(
                        url, headers=headers, data=data, files=files, timeout=timeout
                    )
            else:
                response = self._client.post(
                    url, headers=headers, json=json_body, data=data, timeout=timeout
                )

            if response.status_code == 429:
                detail = extract_error_message(response)
                retry_after = parse_retry_after(response.headers, detail)
                if is_daily_limit(response.headers, detail, retry_after, self.settings.max_retry_wait_seconds):
                    wait_hint = f" (resets in ~{format_wait(retry_after)})" if retry_after else ""
                    low = detail.lower()
                    kind = (
                        "Groq hourly quota limit reached"
                        if any(m in low for m in ("per hour", "(ash)", "(asph)"))
                        else "Groq daily limit reached"
                    )
                    raise DailyLimitError(
                        f"{kind}{wait_hint}. Completed chunks are cached; try again after the limit resets. "
                        f"Details: {detail or 'HTTP 429'}"
                    )
                if attempt >= self.settings.max_rate_limit_retries:
                    raise GroqAPIError(
                        f"Groq rate limit persisted after {self.settings.max_rate_limit_retries} retries: "
                        f"{detail or 'HTTP 429'}"
                    )
                wait_seconds = max(1.0, retry_after if retry_after is not None else 30.0)
                print(f"[groq] HTTP 429; waiting {wait_seconds:.1f}s before retry", flush=True)
                self._sleep_for_rate_limit(wait_seconds, on_status)
                continue

            if response.status_code >= 400:
                detail = extract_error_message(response)
                raise GroqAPIError(f"Groq API error (HTTP {response.status_code}): {detail or response.reason_phrase}")

            try:
                payload = response.json()
            except ValueError as exc:
                raise GroqAPIError(f"Groq returned invalid JSON: {exc}") from exc
            if not isinstance(payload, dict):
                raise GroqAPIError("Groq returned a non-object JSON payload")
            return payload

        raise GroqAPIError("Groq rate limit: try again later")

    def transcribe_chunk(
        self,
        chunk_path: Path,
        *,
        include_words: bool = True,
        prompt: str = "",
        on_status: StatusCallback | None = None,
    ) -> dict[str, Any]:
        granularities = ["segment", "word"] if include_words else ["segment"]
        form_fields: dict[str, Any] = {
            "model": self.settings.whisper_model,
            "response_format": "verbose_json",
            "timestamp_granularities[]": granularities,
        }
        if prompt.strip():
            form_fields["prompt"] = prompt.strip()[:800]
        payload = self._post_with_retry(
            TRANSCRIPTIONS_URL,
            data=form_fields,
            file_path=chunk_path,
            timeout=self.settings.groq_timeout_seconds,
            on_status=on_status,
        )
        if "segments" not in payload and "text" not in payload:
            raise GroqAPIError(f"Unexpected Groq transcription response for {chunk_path.name}")
        return payload

    def chat_json(
        self,
        prompt: str,
        *,
        max_completion_tokens: int,
        on_status: StatusCallback | None = None,
    ) -> dict[str, Any]:
        payload = self._post_with_retry(
            CHAT_COMPLETIONS_URL,
            json_body={
                "model": self.settings.groq_model,
                "messages": [{"role": "user", "content": prompt}],
                "response_format": {"type": "json_object"},
                "reasoning_effort": "low",
                "max_completion_tokens": max_completion_tokens,
            },
            timeout=120.0,
            on_status=on_status,
        )
        try:
            content = payload["choices"][0]["message"]["content"]
            parsed = json.loads(content)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise GroqAPIError(f"Could not parse JSON response from Groq: {exc}") from exc
        if not isinstance(parsed, dict):
            raise GroqAPIError("Groq returned a non-object JSON payload.")
        return parsed
