"""Bounded resumable upload state machine. A probe can also complete the upload."""

import re
from collections.abc import Callable
from typing import BinaryIO

import httpx


class UnconfirmedUpload(RuntimeError):
    def __init__(self):
        super().__init__("Upload outcome unknown. Check YouTube Studio before uploading again.")


def upload_stream(
    http: httpx.Client,
    url: str,
    token: str,
    fh: BinaryIO,
    size: int,
    chunk_size: int,
    progress: Callable[[int], None],
) -> str:
    offset = stalls = 0
    probe = False
    last_end = -1
    while stalls < 4:
        headers = {"Authorization": f"Bearer {token}"}
        if probe:
            content = b""
            headers["Content-Range"] = f"bytes */{size}"
        else:
            fh.seek(offset)
            content = fh.read(min(chunk_size, size - offset))
            if not content:
                raise RuntimeError("Clip ended before its recorded size")
            last_end = offset + len(content) - 1
            headers.update(
                {"Content-Type": "video/mp4", "Content-Range": f"bytes {offset}-{last_end}/{size}"}
            )
        headers["Content-Length"] = str(len(content))
        try:
            response = http.put(url, headers=headers, content=content)
        except httpx.HTTPError:
            stalls += 1
            probe = True
            continue
        code = response.status_code
        if code in (200, 201):
            try:
                result = response.json()
            except ValueError:
                result = None
            if isinstance(result, dict) and isinstance(result.get("id"), str) and result["id"].strip():
                return result["id"]
            raise UnconfirmedUpload()
        if code == 308:
            match = re.fullmatch(r"bytes=0-(\d+)", response.headers.get("Range", ""))
            confirmed = int(match[1]) + 1 if match else None
            if confirmed is None or not offset <= confirmed <= last_end + 1 or confirmed == size:
                # Do not infer receipt from the number of bytes sent.
                probe = True
                stalls += 1
                continue
            probe = False
            if confirmed == offset:
                stalls += 1
            else:
                offset, stalls = confirmed, 0
                progress(min(99, offset * 100 // size))
            continue
        if code in (408, 429, 500, 502, 503, 504):
            stalls += 1
            probe = True
            continue
        if probe and last_end == size - 1:
            raise UnconfirmedUpload()
        raise RuntimeError(f"YouTube rejected the upload (HTTP {code})")
    if probe and last_end == size - 1:
        raise UnconfirmedUpload()
    raise RuntimeError("YouTube upload stopped making progress")
