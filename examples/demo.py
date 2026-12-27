"""Exercise ClipForge's renderer with original footage and prepared caption timings."""

import json
import subprocess
import tempfile
from pathlib import Path

from app.config import Settings
from app.models import RankedClip, Word
from app.services.render import render_clips
from app.utils.ffmpeg import resolve_ffmpeg


def make_source(binary: str, target: Path, *, portrait: bool = False):
    scene = Path(__file__).with_name("sky.mjs")
    with subprocess.Popen(["node", scene], stdout=subprocess.PIPE) as frames:
        try:
            subprocess.run([
                binary, "-v", "error", "-f", "rawvideo", "-pixel_format", "rgb24",
                "-video_size", "960x540", "-framerate", "24", "-i", "pipe:0",
                *(["-vf", "crop=304:540,scale=360:640,setsar=1"] if portrait else []),
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "24" if portrait else "16",
                "-movflags", "+faststart", target,
            ], stdin=frames.stdout, check=True, timeout=120)
        finally:
            frames.stdout.close()
        if frames.wait():
            raise RuntimeError("Could not generate the sample scene")


def verify(video: Path):
    info = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-of", "json",
        "-show_entries", "stream=codec_name,width,height,duration", video,
    ]))["streams"][0]
    if (info["codec_name"], info["width"], info["height"]) != ("h264", 1080, 1920):
        raise ValueError(f"Unexpected export format for {video}")
    if abs(float(info["duration"]) - 6) > 0.1:
        raise ValueError(f"Unexpected export length for {video}")


def main():
    binary = resolve_ffmpeg(require_libass=True)
    base = Path("cache").resolve()
    base.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="demo-", dir=base))
    settings = Settings(
        root=root, jobs_dir=root, cache_dir=root, base_url="",
        ffmpeg_path=binary, video_encoder="libx264", caption_min_words=3, caption_max_words=3,
    )
    source = root / "source.mp4"
    make_source(binary, source)
    text = "The moon crosses. Day turns dark. Light returns slowly."
    words = [Word(i * 2 / 3, (i + 1) * 2 / 3, word) for i, word in enumerate(text.split())]
    for mode in ("center", "full"):
        render_clips(
            source, [RankedClip(0, "Eclipse", 0, 6, 0, "Offline demo")],
            root / mode, mode, settings, framing=mode, words=words, source_duration=6,
        )
        verify(root / mode / "clip1.mp4")
        if "The moon crosses." not in (root / mode / "clip1.ass").read_text():
            raise ValueError("Caption timing check failed")
    print(f"Source and two verified vertical exports saved in {root}")


if __name__ == "__main__":
    main()
