"""IoU tracker with Hungarian matching: match at IoU >= 0.3, confirm after 2 hits, end after
1.5 s unseen. Each track keeps its best N aligned crops (by quality)."""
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
                 max_age_s: float = 1.5, keep_crops: int = 8):
        self.camera_id = camera_id
        self.iou_thresh = iou_thresh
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
            ious = iou_matrix(np.stack([t.box for t in live]), boxes)
            rows, cols = linear_sum_assignment(-ious)
            for r, c in zip(rows, cols):
                if ious[r, c] >= self.iou_thresh:
                    t = live[r]
                    t.box = boxes[c].astype(np.float32)
                    t.last_seen = now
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
