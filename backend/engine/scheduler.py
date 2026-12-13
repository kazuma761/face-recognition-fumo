"""One embedding queue for all cameras.

- Round-robin: no track gets its 2nd embedding while another waits for its 1st (lowest
  ``served`` count first, then arrival order).
- Best crop first within a track; a per-track cap.
- Crops of ended tracks still go through.
- Above ``max_queue`` queued crops, drop extra crops of tracks already served, never a track's first.
"""
from __future__ import annotations

import itertools
import threading
from collections import deque
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Job:
    track_key: str
    camera_id: int
    quality: float
    payload: Any
    seq: int = 0


@dataclass
class _TrackQ:
    key: str
    order: int                      # arrival order of the track (FIFO among equals)
    served: int = 0                 # embeddings already handed out
    cap: int = 5
    closed: bool = False            # decided: drop everything
    items: list[Job] = field(default_factory=list)   # sorted best-first


class Scheduler:
    def __init__(self, max_queue: int = 500, default_cap: int = 5):
        self.max_queue = max_queue
        self.default_cap = default_cap
        self._tracks: dict[str, _TrackQ] = {}
        self._order = itertools.count()
        self._seq = itertools.count()
        self._lock = threading.Condition()
        self.dropped = 0

    # ------------------------------------------------------------------ producer side
    def put(self, job: Job, cap: int | None = None) -> bool:
        with self._lock:
            tq = self._tracks.get(job.track_key)
            if tq is None:
                tq = self._tracks[job.track_key] = _TrackQ(job.track_key, next(self._order),
                                                           cap=cap or self.default_cap)
            if tq.closed or tq.served + len(tq.items) >= tq.cap:
                # over the cap: keep only if better than the worst waiting crop
                if tq.closed or not tq.items or job.quality <= tq.items[-1].quality:
                    self.dropped += 1
                    return False
                tq.items.pop()
                self.dropped += 1
            job.seq = next(self._seq)
            tq.items.append(job)
            tq.items.sort(key=lambda j: (-j.quality, j.seq))
            if self.depth() > self.max_queue:
                self._shed()
            self._lock.notify()
            return True

    def _shed(self) -> None:
        """Drop extra crops of tracks already served (or with >1 waiting), never a track's first."""
        while self.depth() > self.max_queue:
            victims = [t for t in self._tracks.values()
                       if t.items and (t.served >= 1 or len(t.items) > 1)]
            if not victims:
                return
            # the most-served track loses its worst crop first
            v = max(victims, key=lambda t: (t.served, len(t.items), -t.order))
            if v.served == 0 and len(v.items) <= 1:
                return
            v.items.pop()
            self.dropped += 1

    def close(self, track_key: str) -> int:
        """Track decided: drop its waiting crops."""
        with self._lock:
            tq = self._tracks.get(track_key)
            if tq is None:
                return 0
            n = len(tq.items)
            tq.items.clear()
            tq.closed = True
            return n

    def forget(self, track_key: str) -> None:
        with self._lock:
            self._tracks.pop(track_key, None)

    def set_cap(self, track_key: str, cap: int) -> None:
        with self._lock:
            if track_key in self._tracks:
                self._tracks[track_key].cap = cap

    # ------------------------------------------------------------------ consumer side
    def _pick(self) -> Job | None:
        best: _TrackQ | None = None
        for t in self._tracks.values():
            if not t.items:
                continue
            if best is None or (t.served, t.order) < (best.served, best.order):
                best = t
        if best is None:
            return None
        best.served += 1
        return best.items.pop(0)

    def get(self, timeout: float | None = None) -> Job | None:
        with self._lock:
            job = self._pick()
            if job is None and timeout:
                self._lock.wait(timeout)
                job = self._pick()
            return job

    def get_batch(self, n: int, timeout: float | None = None) -> list[Job]:
        """GPU profile: up to n jobs, still in round-robin order."""
        with self._lock:
            out: list[Job] = []
            job = self._pick()
            if job is None and timeout:
                self._lock.wait(timeout)
                job = self._pick()
            while job is not None:
                out.append(job)
                if len(out) >= n:
                    break
                job = self._pick()
            return out

    def depth(self) -> int:
        return sum(len(t.items) for t in self._tracks.values())

    def queued(self, track_key: str) -> int:
        t = self._tracks.get(track_key)
        return len(t.items) if t else 0

    def served(self, track_key: str) -> int:
        t = self._tracks.get(track_key)
        return t.served if t else 0

    def pending_tracks(self) -> int:
        return sum(1 for t in self._tracks.values() if t.items)

    def stats(self) -> dict:
        with self._lock:
            return {"queued": self.depth(), "tracks": len(self._tracks),
                    "waiting_first": sum(1 for t in self._tracks.values() if t.items and t.served == 0),
                    "dropped": self.dropped}
