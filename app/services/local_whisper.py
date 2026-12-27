"""Optional CPU transcription. Only the explicit setup command may fetch weights."""

from __future__ import annotations

import json
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

from app.config import Settings
from app.utils.groq_client import StatusCallback

MODEL_FILES = ["config.json", "model.bin", "tokenizer.json", "vocabulary.*", "preprocessor_config.json"]
INSTALL = "Run python3 start.py --local --install-only, then restart ClipForge."


def model_path(name: str, *, download: bool = False) -> Path:
    if name not in {"tiny", "base", "small", "medium"}:
        raise ValueError("LOCAL_WHISPER_MODEL must be tiny, base, small or medium.")
    try:
        from importlib.util import find_spec

        from huggingface_hub import snapshot_download

        if find_spec("faster_whisper") is None:
            raise ImportError("Missing faster-whisper")
        folder = Path(snapshot_download(
            f"Systran/faster-whisper-{name}", allow_patterns=MODEL_FILES, local_files_only=not download,
        ))
        # A missing tokenizer could make faster-whisper try an online fallback.
        if not all((folder / p).is_file() for p in MODEL_FILES[:3]) or not any(folder.glob("vocabulary.*")):
            raise FileNotFoundError("Incomplete model cache")
        return folder
    except Exception as exc:
        if download:
            raise RuntimeError(f"Could not install Whisper {name}. Check package access and available space.") from exc
        raise RuntimeError(f"Local Whisper {name} is unavailable. {INSTALL}") from exc


@lru_cache(maxsize=1)
def _load(folder: Path):
    from faster_whisper import WhisperModel

    return WhisperModel(str(folder), device="cpu", compute_type="int8", local_files_only=True)


class LocalWhisper:
    def __init__(self, folder: Path):
        self.folder = folder

    def transcribe_chunk(
        self, path: Path, *, include_words: bool, prompt: str = "", on_status: StatusCallback | None = None,
    ) -> dict:
        # Keep PyAV and OpenCV's separate FFmpeg builds in different processes on macOS.
        # The private prompt goes through stdin, never shell arguments or logs.
        if on_status:
            on_status("Local Whisper · CPU")
        try:
            result = subprocess.run(
                [sys.executable, "-m", "app.services.local_whisper", "--chunk"],
                input=json.dumps({"folder": str(self.folder), "path": str(path.resolve()),
                                  "include_words": include_words, "prompt": prompt}),
                capture_output=True, text=True, timeout=3600, check=True,
            )
            return json.loads(result.stdout)
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Local transcription failed. Check audio, memory and the model. {INSTALL}") from exc
        finally:
            if on_status:
                on_status("")

    def decode(self, path: Path, include_words: bool, prompt: str) -> dict:
        from faster_whisper.audio import decode_audio

        audio = decode_audio(str(path), sampling_rate=16000)
        duration = len(audio) / 16000
        model = _load(self.folder)
        rows, _ = model.transcribe(
            audio, beam_size=3, word_timestamps=include_words, initial_prompt=prompt or None,
            vad_filter=True, condition_on_previous_text=False,
        )
        segments, words = [], []
        for row in rows:
            start, end = max(0.0, float(row.start)), min(duration, float(row.end))
            text = row.text.strip()
            if not text or end <= start:
                continue
            segments.append({"start": start, "end": end, "text": text})
            for word in row.words or []:
                a, b = max(0.0, float(word.start)), min(duration, float(word.end))
                if word.word.strip() and b > a:
                    words.append({"start": a, "end": b, "word": word.word.strip()})
        return {"segments": segments, "words": words}


if __name__ == "__main__":
    if sys.argv[1:] == ["--chunk"]:
        request = json.load(sys.stdin)
        engine = LocalWhisper(Path(request["folder"]))
        result = engine.decode(Path(request["path"]), request["include_words"], request["prompt"])
        print(json.dumps(result, allow_nan=False))
        sys.exit(0)
    model_name = Settings.from_env().local_whisper_model
    try:
        folder = model_path(model_name)
    except RuntimeError:
        folder = model_path(model_name, download=True)
    _load(folder)
    print(f"Local Whisper {model_name} is ready on CPU.")
