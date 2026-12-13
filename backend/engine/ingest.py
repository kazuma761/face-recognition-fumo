"""PyAV ingest from the MediaMTX relay (never directly from a camera).

Options: rtsp_transport=tcp, timeout=5000000, fflags=nobuffer, flags=low_delay, 1-2 decode threads.
Always keeps only the newest frame; frames overwritten before being used count as dropped.
Reconnects when the newest frame is over 5 s old, backing off 1, 2, 5 then 10 s.
``keyframes_only`` sets codec_context.skip_frame = 'NONKEY' (can be toggled live).
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

import numpy as np

from app.security import mask_url

log = logging.getLogger("engine.ingest")
BACKOFF = (1, 2, 5, 10)   # seconds, as the build prompt specifies
OPTIONS = {"rtsp_transport": "tcp", "timeout": "5000000", "fflags": "nobuffer", "flags": "low_delay"}


@dataclass
class FrameRef:
    frame: object          # av.VideoFrame (converted lazily)
    ts: float              # wall-clock receive time
    pts_s: float | None
    key: bool
    seq: int

    def bgr(self, max_width: int | None = None) -> np.ndarray:
        f = self.frame
        if max_width and f.width > max_width:
            h = int(round(f.height * max_width / f.width / 2) * 2)
            return f.to_ndarray(format="bgr24", width=max_width, height=h)
        return f.to_ndarray(format="bgr24")


class StreamReader(threading.Thread):
    def __init__(self, url: str, name: str, keyframes_only: bool = False, threads: int = 1,
                 stale_s: float = 5.0):
        super().__init__(daemon=True, name=f"ingest-{name}")
        self.url, self.label = url, name
        self.threads = threads
        self.stale_s = stale_s
        self._keyframes_only = keyframes_only
        self._want_kf = keyframes_only
        self._lock = threading.Lock()
        self._latest: FrameRef | None = None
        self._consumed_seq = 0
        self._stop = threading.Event()
        self.state = "connecting"
        self.frames = 0
        self.dropped = 0
        self.decode_errors = 0
        self.reconnects = 0
        self.width = self.height = None
        self.codec = None
        self.last_error: str | None = None
        self._container = None
        self._seq = 0
        self._rate_t0 = time.time()
        self._rate_n0 = 0
        self.fps_in = 0.0

    # ---------------------------------------------------------------- control
    def set_keyframes_only(self, v: bool) -> None:
        self._want_kf = v

    def stop(self) -> None:
        self._stop.set()

    def latest(self, mark: bool = True) -> FrameRef | None:
        with self._lock:
            f = self._latest
            if f is not None and mark:
                self._consumed_seq = f.seq
            return f

    def has_new(self) -> bool:
        f = self._latest
        return f is not None and f.seq != self._consumed_seq

    def age(self) -> float | None:
        f = self._latest
        return None if f is None else time.time() - f.ts

    def stats(self) -> dict:
        now = time.time()
        if now - self._rate_t0 >= 2:
            self.fps_in = (self.frames - self._rate_n0) / (now - self._rate_t0)
            self._rate_t0, self._rate_n0 = now, self.frames
        age = self.age()
        return {"state": self.state, "fps_in": round(self.fps_in, 2), "frames": self.frames,
                "dropped": self.dropped,
                "dropped_pct": round(100.0 * self.dropped / self.frames, 2) if self.frames else 0.0,
                "decode_errors": self.decode_errors, "reconnects": self.reconnects,
                "width": self.width, "height": self.height, "codec": self.codec,
                "frame_age_s": round(age, 2) if age is not None else None,
                "keyframes_only": self._keyframes_only, "error": self.last_error}

    # ---------------------------------------------------------------- loop
    def run(self) -> None:
        import av

        attempt = 0
        while not self._stop.is_set():
            try:
                self.state = "connecting" if self.reconnects == 0 and attempt == 0 else "reconnecting"
                self._container = av.open(self.url, options=OPTIONS, timeout=(5.0, 5.0))
                vs = next(s for s in self._container.streams if s.type == "video")
                vs.thread_type = "AUTO" if self.threads > 1 else "SLICE"
                vs.codec_context.thread_count = self.threads
                self.codec = vs.codec_context.name
                self._apply_skip(vs)
                attempt = 0
                self.last_error = None
                last_frame_t = time.time()
                for packet in self._container.demux(vs):
                    if self._stop.is_set():
                        break
                    if self._want_kf != self._keyframes_only:
                        self._apply_skip(vs)
                    if self._keyframes_only and not packet.is_keyframe:
                        if time.time() - last_frame_t > self.stale_s:
                            raise TimeoutError("no keyframe for too long")
                        continue
                    try:
                        frames = packet.decode()
                    except av.error.InvalidDataError:
                        self.decode_errors += 1
                        continue
                    except av.error.FFmpegError:
                        self.decode_errors += 1
                        continue
                    for fr in frames:
                        now = time.time()
                        last_frame_t = now
                        self.state = "live"
                        self.frames += 1
                        self.width, self.height = fr.width, fr.height
                        pts = float(fr.pts * fr.time_base) if fr.pts is not None and fr.time_base else None
                        with self._lock:
                            if self._latest is not None and self._latest.seq != self._consumed_seq:
                                self.dropped += 1
                            self._seq += 1
                            self._latest = FrameRef(fr, now, pts, bool(fr.key_frame), self._seq)
                    if time.time() - last_frame_t > self.stale_s:
                        raise TimeoutError("newest frame older than 5 s")
                if not self._stop.is_set():
                    raise EOFError("stream ended")
            except Exception as e:
                if self._stop.is_set():
                    break
                self.last_error = mask_url(str(e))[:200]
                delay = BACKOFF[min(attempt, len(BACKOFF) - 1)]
                attempt += 1
                self.reconnects += 1
                self.state = "reconnecting" if self.frames else "error" if attempt > 3 else "connecting"
                log.warning("%s: %s; reconnect in %ss", self.label, self.last_error, delay)
                self._stop.wait(delay)
            finally:
                try:
                    if self._container is not None:
                        self._container.close()
                except Exception:
                    pass
                self._container = None
        self.state = "stopped"

    def _apply_skip(self, vs) -> None:
        self._keyframes_only = self._want_kf
        try:
            vs.codec_context.skip_frame = "NONKEY" if self._keyframes_only else "DEFAULT"
        except Exception:  # older PyAV: fall back to packet filtering above
            pass


class Motion:
    """160 px greyscale running background (accumulateWeighted, alpha 0.05), threshold 25.
    Active when more than min_pct % of ROI pixels change, and for hold_s after."""

    def __init__(self, width: int = 160, alpha: float = 0.05, threshold: int = 25,
                 min_pct: float = 0.4, hold_s: float = 2.0):
        self.width, self.alpha, self.threshold = width, alpha, threshold
        self.min_pct, self.hold_s = min_pct, hold_s
        self.bg: np.ndarray | None = None
        self.mask: np.ndarray | None = None
        self.roi = None
        self.active_until = 0.0
        self.last_pct = 0.0

    def set_roi(self, roi) -> None:
        self.roi = roi
        self.mask = None

    def _mask(self, shape) -> np.ndarray:
        import cv2

        if self.mask is None or self.mask.shape != shape:
            m = np.zeros(shape, np.uint8)
            if self.roi and len(self.roi) >= 3:
                pts = (np.asarray(self.roi, np.float32) * [shape[1], shape[0]]).astype(np.int32)
                cv2.fillPoly(m, [pts], 255)
            else:
                m[:] = 255
            self.mask = m
        return self.mask

    def update(self, bgr: np.ndarray, now: float) -> bool:
        import cv2

        h, w = bgr.shape[:2]
        small = cv2.resize(bgr, (self.width, max(1, int(h * self.width / w))), interpolation=cv2.INTER_AREA)
        g = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (5, 5), 0).astype(np.float32)
        if self.bg is None or self.bg.shape != g.shape:
            self.bg = g.copy()
            self.active_until = now + self.hold_s
            return True
        diff = cv2.absdiff(g, self.bg)
        cv2.accumulateWeighted(g, self.bg, self.alpha)
        m = self._mask(g.shape)
        changed = (diff > self.threshold) & (m > 0)
        denom = max(1, int((m > 0).sum()))
        self.last_pct = 100.0 * float(changed.sum()) / denom
        if self.last_pct > self.min_pct:
            self.active_until = now + self.hold_s
        return now < self.active_until

    def active(self, now: float) -> bool:
        return now < self.active_until
