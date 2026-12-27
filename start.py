"""Install ClipForge locally and supervise its two loopback servers on macOS/Linux."""

import argparse
import hashlib
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
PYTHON = VENV / "bin/python"
UI = ROOT / "frontend"
VITE = UI / "node_modules/.bin/vite"


def check_tools():
    if sys.version_info < (3, 10):
        raise SystemExit("Use Python 3.10 or newer. Python 3.12 is recommended.")
    for tool in ("node", "npm", "ffprobe"):
        if not shutil.which(tool):
            raise SystemExit(f"Missing {tool}. See setup.md for installation instructions.")
    version = subprocess.check_output(["node", "-p", "process.versions.node"], text=True)
    major, minor, *_ = map(int, version.strip().split("."))
    if not ((major == 20 and minor >= 19) or (major, minor) >= (22, 12)):
        raise SystemExit("Use Node 20.19.x or Node 22.12 and newer.")
    from app.utils.ffmpeg import CommandError, resolve_ffmpeg

    try:
        resolve_ffmpeg(preferred_path=os.getenv("FFMPEG_PATH", ""))
    except CommandError as exc:
        raise SystemExit(str(exc)) from exc


def install_if_changed(stamp, files, command, *, force=False):
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.read_bytes())
    expected = digest.hexdigest()
    if not force and stamp.is_file() and stamp.read_text() == expected:
        return
    subprocess.run(command, check=True)
    stamp.write_text(expected)


def install(refresh=False):
    if not PYTHON.is_file():
        subprocess.run([sys.executable, "-m", "venv", VENV], check=True)
    requirements = ROOT / "requirements.txt"
    install_if_changed(
        VENV / ".clipforge-deps", [requirements],
        [PYTHON, "-m", "pip", "install", "-r", requirements],
        force=refresh or not (VENV / "bin/uvicorn").exists(),
    )
    install_if_changed(
        UI / "node_modules/.clipforge-deps", [UI / "package.json", UI / "package-lock.json"],
        ["npm", "--prefix", UI, "ci"], force=refresh or not VITE.exists(),
    )
    env = ROOT / ".env"
    if not env.exists():
        with env.open("xb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write((ROOT / ".env.example").read_bytes())
        print("Created .env. Use --local for Whisper or set GROQ_API_KEY for cloud processing.")


def serve():
    children = []
    try:
        children.append(subprocess.Popen([
            PYTHON, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
            "--port", "8000", "--no-access-log",
        ], cwd=ROOT))
        children.append(subprocess.Popen([
            VITE, "--host", "127.0.0.1", "--port", "5173", "--strictPort",
        ], cwd=UI))
        print("Editor at http://127.0.0.1:5173 • Press Ctrl+C to stop both servers.", flush=True)
        while True:
            for child in children:
                status = child.poll()
                if status is not None:
                    return status
            time.sleep(0.25)
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
        for child in children:
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true", help="run both dependency installers again")
    parser.add_argument("--install-only", action="store_true", help="install without starting servers")
    parser.add_argument("--local", action="store_true", help="install local Whisper and fetch missing model weights")
    args = parser.parse_args()
    check_tools()
    install(args.refresh)
    if args.local:
        requirements = ROOT / "requirements-local.txt"
        install_if_changed(
            VENV / ".clipforge-local", [requirements],
            [PYTHON, "-m", "pip", "install", "-r", requirements], force=args.refresh,
        )
        subprocess.run([PYTHON, "-m", "app.services.local_whisper"], cwd=ROOT, check=True)
    if args.install_only:
        return 0
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    return serve()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
