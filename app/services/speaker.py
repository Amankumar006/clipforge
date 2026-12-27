"""Estimate the speaking face using local YuNet landmarks and short-lived motion tracks."""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from app.services.pauses import QUIET_RMS


@dataclass
class Face:
    key: int
    center: np.ndarray
    width: float
    patch: np.ndarray
    activity: float = 0
    votes: int = 0


def mouth_patch(frame: np.ndarray, face: np.ndarray) -> np.ndarray | None:
    # Normalize roll, position and scale using the two mouth corners. Keep adjacent
    # skin for a motion baseline so a turn or exposure change has less influence.
    left, right = sorted(face[10:14].reshape(2, 2), key=lambda p: p[0])
    width = float(np.linalg.norm(right - left))
    if not 5 <= width <= face[2] * 0.85:
        return None
    dx, dy = right - left
    points = np.float32([left, right, left + [-dy, dx]])
    warp = cv2.getAffineTransform(points, np.float32([[8, 12], [32, 12], [8, 36]]))
    patch = cv2.warpAffine(frame, warp, (40, 24), borderMode=cv2.BORDER_REPLICATE)
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    return cv2.GaussianBlur(gray, (3, 3), 0)


def motion(previous: np.ndarray, current: np.ndarray) -> float:
    delta = cv2.absdiff(previous, current)
    lips = delta[7:18, 9:31].mean()
    skin = delta[:, [0, 1, 2, 3, 36, 37, 38, 39]].mean()
    return float(np.clip(lips - 1.2 * skin, 0, 45))


class SpeakerTracker:
    """Associate nearby detections, then require sustained evidence before changing shots."""

    def __init__(self, levels: np.ndarray, fps: float):
        self.levels = levels
        self.fps = fps
        self.reset()

    def reset(self):
        self.previous: list[Face] = []
        self.active = None
        self.next_id = 0
        self.last_switch = -1.0

    def choose(self, frame: np.ndarray, rows: np.ndarray | None, time: float,
               fallback: float | None) -> tuple[np.ndarray | None, bool]:
        if rows is None or not len(rows):
            self.reset()
            return rows, False
        window = self.levels[max(0, round((time - 1/self.fps) * 100)):round((time + 0.06) * 100)]
        audible = np.count_nonzero(window >= QUIET_RMS) >= 2
        available = self.previous.copy()
        faces: list[tuple[Face, np.ndarray]] = []
        for row in rows:
            x, y, w, h = row[:4]
            if w < 22 or h < 24 or y <= 0.025 * frame.shape[0] or y + h >= 0.985 * frame.shape[0]:
                continue
            patch = mouth_patch(frame, row)
            if patch is None:
                continue
            center = np.array([x + w/2, y + h/2])
            matches = [(float(np.linalg.norm(old.center - center)) / w, i)
                       for i, old in enumerate(available) if 0.6 <= old.width / w <= 1.65]
            distance, index = min(matches, default=(1, -1))
            if distance < 0.62:
                old = available.pop(index)
                value = motion(old.patch, patch) if audible else 0.0
                face = Face(old.key, center, w, patch, 0.55 * old.activity + 0.45 * value,
                            old.votes + 1 if value >= 4 else 0)
            else:
                self.next_id += 1
                face = Face(self.next_id, center, w, patch)
            faces.append((face, row))
        self.previous = [f for f, _ in faces]
        if not faces or fallback is None:
            self.active = None
            return rows, False
        incumbent = next((f for f, _ in faces if f.key == self.active), None)
        if incumbent is None:
            base = min(self.previous, key=lambda f: abs(f.center[0] - fallback))
            if abs(base.center[0] - fallback) > base.width * 0.5:
                self.active = None
                return rows, False
            incumbent = base
        winner, _ = max(faces, key=lambda pair: pair[0].activity)
        other = max((f.activity for f in self.previous if f is not winner), default=0)
        switch = (winner is not incumbent and winner.votes >= 2 and winner.activity > 5 + 1.35 * other
                  and time - self.last_switch >= 0.85)
        if switch:
            self.last_switch = time
            incumbent = winner
        self.active = incumbent.key
        selected = next(r for f, r in faces if f is incumbent)
        return selected.reshape(1, -1), switch
