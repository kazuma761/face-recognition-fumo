"""IoU tracker with Hungarian matching: match at IoU >= 0.3, confirm after 2 hits, end after
1.5 s unseen. Each track keeps its best N aligned crops (by quality).

At 5 fps a person walking across the frame can move most of a face width between frames, so the
track box is first moved by its (smoothed) velocity, and when IoU is still below the threshold a
detection whose centre is within 0.7 face-widths of the prediction (similar size) still matches.
Without this one pass splits into two tracks and gives two events."""
from __future__ import annotations

import heapq
import itertools
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from scipy.optimize import linear_sum_assignment


def iou_matrix(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """a [N,4], b [M,4] (x1,y1,x2,y2) -> [N,M] IoU."""
    if len(a) == 0 or len(b) == 0:
        return np.zeros((len(a), len(b)), np.float32)
    a = a[:, None, :]
    b = b[None, :, :]
    ix1 = np.maximum(a[..., 0], b[..., 0])
    iy1 = np.maximum(a[..., 1], b[..., 1])
    ix2 = np.minimum(a[..., 2], b[..., 2])
    iy2 = np.minimum(a[..., 3], b[..., 3])
    inter = np.clip(ix2 - ix1, 0, None) * np.clip(iy2 - iy1, 0, None)
    area_a = (a[..., 2] - a[..., 0]) * (a[..., 3] - a[..., 1])
    area_b = (b[..., 2] - b[..., 0]) * (b[..., 3] - b[..., 1])
    return (inter / np.maximum(area_a + area_b - inter, 1e-6)).astype(np.float32)


@dataclass
class CropItem:
    quality: float
    seq: int
    crop: np.ndarray            # aligned 112x112 BGR
    context: bytes | None       # small JPEG around the face (snapshot / enrollment)
    ts: float
    meta: dict[str, Any] = field(default_factory=dict)

    def __lt__(self, other: "CropItem") -> bool:   # min-heap on quality
        return (self.quality, -self.seq) < (other.quality, -other.seq)


@dataclass
class Track:
    id: int
    key: str
    box: np.ndarray
    first_seen: float
    last_seen: float
    hits: int = 1
    confirmed: bool = False
    det_score: float = 0.0
    best: list[CropItem] = field(default_factory=list)   # heap of best crops
    sent: set[int] = field(default_factory=set)          # crop seqs already sent to the recogniser
    state: str = "pending"                               # pending | known | unknown
    label: str = ""
    score: float | None = None
    vel: np.ndarray = field(default_factory=lambda: np.zeros(2, np.float32))   # px/s of the centre

    def predict(self, now: float) -> np.ndarray:
        dt = min(max(now - self.last_seen, 0.0), 1.0)
        d = self.vel * dt
        return self.box + np.array([d[0], d[1], d[0], d[1]], np.float32)

    def move_to(self, box: np.ndarray, now: float) -> None:
        dt = now - self.last_seen
        if dt > 1e-3:
            c_old = (self.box[:2] + self.box[2:]) / 2
            c_new = (box[:2] + box[2:]) / 2
            v = (c_new - c_old) / dt
            self.vel = (0.5 * self.vel + 0.5 * v).astype(np.float32) if self.hits > 1 else v.astype(np.float32)
        self.box = box.astype(np.float32)
        self.last_seen = now

    def add_crop(self, item: CropItem, keep: int) -> bool:
        """Keep the best ``keep`` crops; returns True if the crop was kept."""
        if len(self.best) < keep:
            heapq.heappush(self.best, item)
            return True
        if item.quality > self.best[0].quality:
            heapq.heapreplace(self.best, item)
            return True
        return False

    def best_unsent(self) -> list[CropItem]:
        return sorted((c for c in self.best if c.seq not in self.sent), key=lambda c: -c.quality)


class IoUTracker:
    def __init__(self, camera_id: int | str, iou_thresh: float = 0.3, confirm_hits: int = 2,
                 max_age_s: float = 1.5, keep_crops: int = 8, max_centre_dist: float = 0.7):
        self.camera_id = camera_id
        self.iou_thresh = iou_thresh
        self.max_centre_dist = max_centre_dist
        self.confirm_hits = confirm_hits
        self.max_age_s = max_age_s
        self.keep_crops = keep_crops
        self.tracks: dict[int, Track] = {}
        self._ids = itertools.count(1)
        self._seq = itertools.count(1)
        self._epoch = None

    def next_seq(self) -> int:
        return next(self._seq)

    def update(self, boxes: np.ndarray, scores: np.ndarray, now: float) -> tuple[list[tuple[int, Track]], list[Track]]:
        """Returns (assignments [(det_index, track)], ended tracks)."""
        if self._epoch is None:
            self._epoch = int(now)
        live = list(self.tracks.values())
        assigned: list[tuple[int, Track]] = []
        unmatched = set(range(len(boxes)))
        if live and len(boxes):
            sim = self.similarity(np.stack([t.predict(now) for t in live]), boxes)
            rows, cols = linear_sum_assignment(-sim)
            for r, c in zip(rows, cols):
                if sim[r, c] > 0:
                    t = live[r]
                    t.move_to(boxes[c], now)
                    t.hits += 1
                    t.det_score = float(scores[c])
                    if t.hits >= self.confirm_hits:
                        t.confirmed = True
                    assigned.append((int(c), t))
                    unmatched.discard(int(c))
        for c in sorted(unmatched):
            tid = next(self._ids)
            t = Track(tid, f"{self.camera_id}-{self._epoch}-{tid}", boxes[c].astype(np.float32), now, now,
                      det_score=float(scores[c]))
            t.confirmed = self.confirm_hits <= 1
            self.tracks[tid] = t
            assigned.append((c, t))
        ended = self.expire(now)
        return assigned, ended

    def similarity(self, pred: np.ndarray, boxes: np.ndarray) -> np.ndarray:
        """IoU where it passes the threshold; otherwise a small score for a close centre and a
        similar size (so IoU matches always win); 0 = no match."""
        ious = iou_matrix(pred, boxes)
        pc = (pred[:, None, :2] + pred[:, None, 2:]) / 2
        bc = (boxes[None, :, :2] + boxes[None, :, 2:]) / 2
        size = np.maximum(pred[:, 2] - pred[:, 0], pred[:, 3] - pred[:, 1])[:, None]
        dist = np.linalg.norm(pc - bc, axis=2) / np.maximum(size, 1.0)
        area_p = ((pred[:, 2] - pred[:, 0]) * (pred[:, 3] - pred[:, 1]))[:, None]
        area_b = ((boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1]))[None, :]
        ratio = area_b / np.maximum(area_p, 1.0)
        near = (dist < self.max_centre_dist) & (ratio > 0.5) & (ratio < 2.0)
        fallback = np.where(near, 0.01 + 0.2 * (1 - dist / self.max_centre_dist), 0.0)
        return np.where(ious >= self.iou_thresh, ious, fallback).astype(np.float32)

    def expire(self, now: float) -> list[Track]:
        ended = [t for t in self.tracks.values() if now - t.last_seen > self.max_age_s]
        for t in ended:
            del self.tracks[t.id]
        return ended

    def get(self, key: str) -> Track | None:
        for t in self.tracks.values():
            if t.key == key:
                return t
        return None
