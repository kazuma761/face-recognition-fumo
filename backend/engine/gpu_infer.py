"""GPU layout.

Camera workers (``run_decoder``) only decode the main stream, check motion and downscale; they
write frames into shared memory (3 slots per camera) and send a small notice on a queue.
ONE central GPU process (``run_gpu``) takes the newest frame per camera round-robin, detects
(det_10g), tracks, aligns crops from the full-resolution frame and embeds in batches of up to 32.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
from multiprocessing import shared_memory

import cv2
import numpy as np

from app.security import setup_logging
from app.services import storage
from app.services.mediamtx import relay_url
from facecore.align import norm_crop
from facecore.detect import Detections, make_detector, roi_crop
from facecore.device import EXIT_DEVICE_ERROR, DeviceConfig, DeviceError, gpu_stats
from facecore.embed import Recognizer
from facecore.quality import live_ok, measure, yaw_proxy

from .camera_worker import context_jpeg, point_in_roi
from .core import RecognitionCore
from .ingest import Motion, StreamReader
from .tracker import CropItem, IoUTracker

log = logging.getLogger("engine.gpu")
SLOTS = 3


def shm_name(camera_id: int) -> str:
    return f"fa_cam{camera_id}_{os.getppid()}"   # supervisor pid: decoders and GPU process share it


class FrameRing:
    """3 fixed slots of max_w x max_h x 3 bytes in one shared-memory block."""

    def __init__(self, name: str, max_w: int, max_h: int, create: bool):
        self.max_w, self.max_h = max_w, max_h
        self.slot_bytes = max_w * max_h * 3
        size = self.slot_bytes * SLOTS
        if create:
            try:
                old = shared_memory.SharedMemory(name=name)
                old.close()
                old.unlink()
            except FileNotFoundError:
                pass
            self.shm = shared_memory.SharedMemory(name=name, create=True, size=size)
        else:
            self.shm = shared_memory.SharedMemory(name=name)
            if os.name != "nt":   # attaching must not register for cleanup (py3.12 has no track=False)
                try:
                    from multiprocessing import resource_tracker

                    resource_tracker.unregister(self.shm._name, "shared_memory")
                except Exception:
                    pass
        self.created = create

    def write(self, slot: int, img: np.ndarray) -> None:
        h, w = img.shape[:2]
        view = np.ndarray((h, w, 3), np.uint8, self.shm.buf, offset=slot * self.slot_bytes)
        view[:] = img

    def read(self, slot: int, h: int, w: int) -> np.ndarray:
        view = np.ndarray((h, w, 3), np.uint8, self.shm.buf, offset=slot * self.slot_bytes)
        return view.copy()

    def close(self) -> None:
        try:
            self.shm.close()
            if self.created:
                self.shm.unlink()
        except Exception:
            pass


# =========================================================================== decoder process


def run_decoder(cam: dict, profile: dict, settings: dict, frame_q, status_q, ctrl_q, stop_evt) -> None:
    setup_logging()
    from .watchdog import watch_parent
    watch_parent(stop_evt)
    cv2.setNumThreads(1)
    cid = int(cam["id"])
    max_w = int(profile.get("frame_max_width", 1920))
    ring = FrameRing(shm_name(cid), max_w, max_w, create=True)
    reader = StreamReader(relay_url(cid), f"cam{cid}", keyframes_only=False, threads=int(profile.get("decode_threads", 2)))
    pipe = settings.get("pipeline", {})
    m = profile["motion"]
    motion = Motion(m["width"], m["alpha"], pipe.get("motion_threshold", m["threshold"]),
                    pipe.get("motion_min_pct", m["min_pct"]), pipe.get("motion_hold_s", m["hold_s"]))
    motion.set_roi(cam.get("roi"))
    fps_idle = float(pipe.get("fps_idle") or profile["fps_idle"])
    fps_active = float(pipe.get("fps_active") or profile["fps_active"])
    reader.start()
    seq, next_t, last_status, sent = 0, 0.0, 0.0, 0
    t0, n0, fps_proc = time.time(), 0, 0.0
    ticks, missed, ticks0, missed0 = 0, 0, 0, 0   # frames due / due but missed while busy
    last_img = None
    try:
        while not stop_evt.is_set():
            now = time.time()
            try:
                msg = ctrl_q.get_nowait()
                if msg.get("type") == "roi":
                    motion.set_roi(msg.get("roi"))
                elif msg.get("type") == "settings":
                    pipe = msg["settings"].get("pipeline", {})
                    fps_idle = float(pipe.get("fps_idle") or profile["fps_idle"])
                    fps_active = float(pipe.get("fps_active") or profile["fps_active"])
                elif msg.get("type") == "snapshot" and last_img is not None:
                    rel = f"live_crops/snap_cam{cid}.jpg"
                    storage.save_jpeg(rel, last_img, 85)
                    _reply(msg["id"], {"path": rel})
            except queue.Empty:
                pass
            if now - last_status >= 2:
                dt = now - t0
                fps_proc, t0, n0 = (sent - n0) / dt, now, sent
                s = reader.stats()
                st = {k: s[k] for k in ("state", "fps_in", "frame_age_s", "reconnects", "dropped_pct", "decode_errors",
                                        "width", "height", "codec", "error")}
                due, lost = ticks - ticks0, missed - missed0
                ticks0, missed0 = ticks, missed
                # frames skipped because nothing moved are by design; only frames we were too busy for count
                st["dropped_pct"] = round(100.0 * lost / (due + lost), 1) if due + lost else 0.0
                st.update({"fps_proc": round(fps_proc, 2), "motion": motion.active(now),
                           "motion_pct": round(motion.last_pct, 3)})
                try:
                    status_q.put_nowait(("camera", cid, st))
                except queue.Full:
                    pass
                last_status = now
            fps = fps_active if motion.active(now) else fps_idle
            if now < next_t or not reader.has_new():
                time.sleep(0.003)
                continue
            period = 1.0 / fps
            next_t = next_t + period if now - next_t < period else now + period
            ticks += 1
            fr = reader.latest()
            img = fr.bgr(max_width=max_w)
            last_img = img
            if not motion.update(img, now):
                continue
            h, w = img.shape[:2]
            if h > ring.max_h or w > ring.max_w:
                continue
            slot = seq % SLOTS
            ring.write(slot, img)
            seq += 1
            sent += 1
            try:
                frame_q.put_nowait(("frame", cid, slot, h, w, fr.ts, seq))
            except queue.Full:
                missed += 1
            busy = time.time() - now
            if busy > period:
                missed += int(busy / period)
    finally:
        reader.stop()
        ring.close()


def _reply(req_id: str, data: dict) -> None:
    import redis

    from app.config import get_config

    r = redis.Redis.from_url(get_config().redis_url, decode_responses=True, socket_timeout=2)
    r.rpush(f"engine:resp:{req_id}", json.dumps(data))
    r.expire(f"engine:resp:{req_id}", 30)


# =========================================================================== central GPU process


class GpuPipeline:
    def __init__(self, profile: dict, dev: dict, frame_q, status_q, ctrl_q, stop_evt):
        import redis

        from app.config import get_config

        self.profile = profile
        self.frame_q, self.status_q, self.ctrl_q, self.stop_evt = frame_q, status_q, ctrl_q, stop_evt
        self.redis = redis.Redis.from_url(get_config().redis_url, decode_responses=True, socket_timeout=2)
        self.cfg = DeviceConfig("gpu", allow_cpu_fallback=bool(dev.get("allow_cpu_fallback")))
        self.det = make_detector(profile["detector"], self.cfg, int(profile["detector_size"]), det_thresh=0.5)
        self.rec = Recognizer(profile["recognizer"], self.cfg, max_batch=int(profile.get("batch", 32)))
        self.core = RecognitionCore(profile["recognizer"], self.rec.embed, profile, None, self.redis)
        self.rings: dict[int, FrameRing] = {}
        self.pending: dict[int, tuple] = {}
        self.trackers: dict[int, IoUTracker] = {}
        self.last_overlay: dict[int, float] = {}
        self.overlay_had: dict[int, bool] = {}
        self.frame_size: dict[int, tuple[int, int]] = {}
        self.detect_ms = 0.0
        self.embed_batches = 0
        self.embed_batch_sum = 0
        self.frames = 0
        self.dropped = 0
        self.cam_got: dict[int, int] = {}       # frames announced per camera
        self.cam_skip: dict[int, int] = {}      # replaced by a newer frame before the GPU got to them
        self._cam_last: dict[int, tuple[int, int]] = {}
        self.recent_ended: list = []

    def tracker(self, cid: int) -> IoUTracker:
        if cid not in self.trackers:
            t = self.profile["tracker"]
            self.trackers[cid] = IoUTracker(cid, t["iou"], t["confirm_hits"], t["max_age_s"], int(self.profile["crops_per_track"]))
        return self.trackers[cid]

    def ring(self, cid: int) -> FrameRing | None:
        if cid not in self.rings:
            w = int(self.profile.get("frame_max_width", 1920))
            try:
                self.rings[cid] = FrameRing(shm_name(cid), w, w, create=False)
            except FileNotFoundError:
                return None
        return self.rings[cid]

    def _drain(self) -> None:
        while True:
            try:
                msg = self.frame_q.get_nowait()
            except queue.Empty:
                return
            if msg[0] == "frame":
                cid = msg[1]
                self.cam_got[cid] = self.cam_got.get(cid, 0) + 1
                if cid in self.pending:
                    self.dropped += 1
                    self.cam_skip[cid] = self.cam_skip.get(cid, 0) + 1
                self.pending[cid] = msg

    def embed_loop(self) -> None:
        n = int(self.profile.get("batch", 32))
        while not self.stop_evt.is_set():
            jobs = self.core.take(n, timeout=0.05)
            if jobs:
                try:
                    self.core.process(jobs)
                    self.embed_batches += 1
                    self.embed_batch_sum += len(jobs)
                except Exception:
                    log.exception("embedding batch failed")

    def run(self) -> None:
        self.core.start()
        threading.Thread(target=self.embed_loop, daemon=True, name="embed").start()
        try:
            self.status_q.put(("ready", 0, {"providers": self.cfg.active_providers}))
        except Exception:
            pass
        rr: list[int] = []
        last_status = 0.0
        while not self.stop_evt.is_set():
            self._ctrl()
            self._drain()
            now = time.time()
            for cid, tr in self.trackers.items():
                for t in tr.expire(now):
                    self._end(t)
            if not self.pending:
                time.sleep(0.003)
            else:
                order = sorted(self.pending, key=lambda c: rr.index(c) if c in rr else -1)
                cid = order[0]
                msg = self.pending.pop(cid)
                if cid in rr:
                    rr.remove(cid)
                rr.append(cid)
                self._frame(msg)
            for cid in list(self.trackers):
                self._overlay(cid, now)
            if now - last_status >= 2:
                self._status()
                last_status = now
        self.core.stop()
        for r in self.rings.values():
            r.close()

    def _frame(self, msg) -> None:
        _, cid, slot, h, w, ts, seq = msg
        ring = self.ring(cid)
        if ring is None:
            return
        img = ring.read(slot, h, w)
        self.frame_size[cid] = (w, h)
        self.frames += 1
        cam = self.core.cameras.get(cid, {})
        roi = cam.get("roi")
        rs = self.core.settings.get("recognition", {})
        region, dx, dy = roi_crop(img, roi)
        t0 = time.perf_counter()
        dets = self.det.detect(region)
        self.detect_ms = (time.perf_counter() - t0) * 1000
        if dx or dy:
            dets = dets.offset(dx, dy)
        if len(dets) and roi:
            keep = [i for i in range(len(dets)) if point_in_roi(
                (dets.boxes[i, 0] + dets.boxes[i, 2]) / 2 / w, (dets.boxes[i, 1] + dets.boxes[i, 3]) / 2 / h, roi)]
            dets = dets.select(np.asarray(keep, np.int64)) if keep else Detections.empty()
        tracker = self.tracker(cid)
        now = time.time()
        assigned, ended = tracker.update(dets.boxes, dets.scores, now)
        for t in ended:
            self._end(t)
        for di, tr in assigned:
            if not tr.confirmed:
                continue
            state, _, _ = self.core.state_of(tr.key)
            if state != "pending":
                continue
            box, score, kps = dets.boxes[di], float(dets.scores[di]), dets.kps[di]
            if score < rs.get("min_det_score", 0.6) or yaw_proxy(kps) > rs.get("max_yaw", 0.35):
                continue
            crop = norm_crop(img, kps)
            q = measure(box, score, kps, crop)
            if not live_ok(q, min_face_px=rs.get("min_face_px", 60), min_det_score=rs.get("min_det_score", 0.6),
                           max_yaw=rs.get("max_yaw", 0.35), min_blur=rs.get("min_blur", 40)):
                continue
            ctx = context_jpeg(img, box, int(self.profile.get("context_px", 320)))
            item = CropItem(q.score, tracker.next_seq(), crop, ctx, now)
            if tr.add_crop(item, tracker.keep_crops):
                tr.sent.add(item.seq)
                self.core.on_crop(cid, tr.key, crop, float(q.score), ctx, tr.first_seen)

    def _end(self, t) -> None:
        self.recent_ended.append((time.time(), t))
        self.recent_ended = [(ts, x) for ts, x in self.recent_ended if time.time() - ts < 10][-50:]
        if t.confirmed and t.sent:
            self.core.on_track_end(t.key)

    def _overlay(self, cid: int, now: float) -> None:
        hz = float(self.profile.get("overlay_hz", 5))
        if now - self.last_overlay.get(cid, 0) < 1.0 / hz:
            return
        self.last_overlay[cid] = now
        tracks = [t for t in self.trackers[cid].tracks.values() if t.confirmed and now - t.last_seen < 1.0]
        if not tracks and not self.overlay_had.get(cid):
            return
        w, h = self.frame_size.get(cid, (1, 1))
        out = []
        for t in tracks:
            state, label, score = self.core.state_of(t.key)
            out.append({"id": t.key, "box": [round(float(t.box[0] / w), 4), round(float(t.box[1] / h), 4),
                                             round(float(t.box[2] / w), 4), round(float(t.box[3] / h), 4)],
                        "state": state, "label": label, "score": round(score, 3) if score is not None else None})
        self.overlay_had[cid] = bool(out)
        try:
            self.redis.publish(f"overlay:{cid}", json.dumps({"ts": now, "camera_id": cid, "tracks": out}))
        except Exception:
            pass

    def _ctrl(self) -> None:
        while True:
            try:
                msg = self.ctrl_q.get_nowait()
            except queue.Empty:
                return
            kind = msg.get("type")
            if kind == "resync":
                self.core.resync()
            elif kind == "gallery":
                self.core.answer_gallery(msg)
            elif kind == "live_crops":
                cid = int(msg.get("camera_id", -1))
                _reply(msg["id"], {"crops": self._live_crops(cid)})

    def _live_crops(self, cid: int) -> list[dict]:
        tr = self.trackers.get(cid)
        if tr is None:
            return []
        now = time.time()
        out = []
        tracks = list(tr.tracks.values()) + [t for ts, t in self.recent_ended if now - ts < 5 and t.key.startswith(f"{cid}-")]
        for t in tracks:
            if not t.best:
                continue
            best = max(t.best, key=lambda c: c.quality)
            cropid = f"c{cid}_{t.id}_{int(now)}"
            storage.save_png(f"live_crops/{cropid}.png", best.crop)
            if best.context:
                storage.abs_path(f"live_crops/{cropid}.jpg").write_bytes(best.context)
            state, label, _ = self.core.state_of(t.key)
            out.append({"id": cropid, "track_key": t.key, "quality": round(best.quality, 3), "state": state, "label": label})
        return sorted(out, key=lambda c: -c["quality"])

    def _status(self) -> None:
        st = self.core.status()
        cams = {}
        for cid, got in self.cam_got.items():
            g0, k0 = self._cam_last.get(cid, (0, 0))
            skip = self.cam_skip.get(cid, 0)
            dg, dk = got - g0, skip - k0
            self._cam_last[cid] = (got, skip)
            cams[cid] = {"dropped_pct": round(100.0 * dk / dg, 1) if dg else 0.0, "frames": got}
        st["cameras"] = cams
        st.update({"providers": self.cfg.active_providers, "model": self.profile["recognizer"],
                   "detector": self.profile["detector"], "detect_ms": round(self.detect_ms, 1),
                   "frames": self.frames, "frames_dropped": self.dropped,
                   "mean_batch": round(self.embed_batch_sum / self.embed_batches, 2) if self.embed_batches else 0,
                   "gpu": gpu_stats(), "ts": time.time()})
        try:
            self.status_q.put_nowait(("recognizer", 0, st))
        except queue.Full:
            pass


def run_gpu(profile: dict, dev: dict, frame_q, status_q, ctrl_q, stop_evt) -> None:
    setup_logging()
    from .watchdog import watch_parent
    watch_parent(stop_evt)
    try:
        pipe = GpuPipeline(profile, dev, frame_q, status_q, ctrl_q, stop_evt)
    except DeviceError as e:
        log.error("DEVICE_ERROR: %s", e)
        print(f"DEVICE_ERROR: {e}", flush=True)
        os._exit(EXIT_DEVICE_ERROR)
    pipe.run()
