"""CPU layout: one process per camera does ingest, motion, detection, tracking and crops, and
sends aligned 112x112 crops to the central recogniser over a multiprocessing queue.

- Sub-stream (720p): keyframes only + motion check at fps_idle when idle; every frame at
  fps_active while motion is active.
- Main stream: keyframes only (skip_frame NONKEY). A track's box is mapped onto the nearest main
  keyframe, re-detected there with det_2.5g for precise points, and aligned from full resolution.
"""
from __future__ import annotations

import json
import logging
import queue
import time

import cv2
import numpy as np

from app.security import setup_logging
from app.services import storage
from app.services.mediamtx import relay_url
from facecore.align import norm_crop
from facecore.detect import Detections, SCRFDDetector, make_detector, roi_crop
from facecore.device import DeviceConfig
from facecore.quality import live_ok, measure, yaw_proxy

from .ingest import FrameRef, Motion, StreamReader
from .tracker import CropItem, IoUTracker, iou_matrix

log = logging.getLogger("engine.camera")


def context_jpeg(img: np.ndarray, box: np.ndarray, long_side: int = 320) -> bytes | None:
    h, w = img.shape[:2]
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    s = max(box[2] - box[0], box[3] - box[1]) * 1.6
    x1, y1 = int(max(0, cx - s)), int(max(0, cy - s * 1.1))
    x2, y2 = int(min(w, cx + s)), int(min(h, cy + s * 1.2))
    if x2 - x1 < 8 or y2 - y1 < 8:
        return None
    crop = img[y1:y2, x1:x2]
    k = long_side / max(crop.shape[:2])
    if k < 1:
        crop = cv2.resize(crop, (int(crop.shape[1] * k), int(crop.shape[0] * k)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 80])
    return buf.tobytes() if ok else None


def point_in_roi(x: float, y: float, roi) -> bool:
    if not roi or len(roi) < 3:
        return True
    poly = np.asarray(roi, np.float32)
    return cv2.pointPolygonTest(poly, (float(x), float(y)), False) >= 0


class CameraWorker:
    def __init__(self, cam: dict, profile: dict, settings: dict, crop_q, status_q, ctrl_q, stop_evt):
        self.cam = cam
        self.id = int(cam["id"])
        self.profile = profile
        self.crop_q, self.status_q, self.ctrl_q, self.stop_evt = crop_q, status_q, ctrl_q, stop_evt
        self.apply_settings(settings)
        cfg = DeviceConfig("cpu")
        self.det = make_detector(profile["detector"], cfg, int(profile["detector_size"]), det_thresh=0.5, threads=1)
        self.has_sub = bool(cam.get("has_sub"))
        self.redet = SCRFDDetector(profile["redetector"], cfg, 320, det_thresh=0.4, threads=1) if self.has_sub else None
        threads = int(profile.get("decode_threads", 1))
        self.sub = StreamReader(relay_url(self.id, sub=self.has_sub), f"cam{self.id}{'_sub' if self.has_sub else ''}",
                                keyframes_only=True, threads=threads)
        self.main = StreamReader(relay_url(self.id), f"cam{self.id}", keyframes_only=True, threads=1) if self.has_sub else None
        m = profile["motion"]
        self.motion = Motion(m["width"], m["alpha"], self.pipeline.get("motion_threshold", m["threshold"]),
                             self.pipeline.get("motion_min_pct", m["min_pct"]), self.pipeline.get("motion_hold_s", m["hold_s"]))
        self.roi = cam.get("roi")
        self.motion.set_roi(self.roi)
        t = profile["tracker"]
        self.tracker = IoUTracker(self.id, t["iou"], t["confirm_hits"], t["max_age_s"], int(profile["crops_per_track"]))
        import redis

        from app.config import get_config

        self.redis = redis.Redis.from_url(get_config().redis_url, decode_responses=True, socket_timeout=2)
        self.frames_processed = 0
        self.frames_missed = 0
        self._missed_n0 = 0
        self._dropped_n0 = 0
        self._dropped_pct = 0.0
        self.detect_ms = 0.0
        self._proc_t0, self._proc_n0, self.fps_proc = time.time(), 0, 0.0
        self._main_cache: tuple[int, np.ndarray] | None = None
        self._last_overlay = 0.0
        self._last_status = 0.0
        self._overlay_had_tracks = False
        self.labels: dict[str, dict] = {}
        self.last_img: np.ndarray | None = None
        self.recent_ended: list = []

    def apply_settings(self, settings: dict) -> None:
        self.rec = settings.get("recognition", {})
        self.pipeline = settings.get("pipeline", {})
        self.fps_idle = float(self.pipeline.get("fps_idle") or self.profile["fps_idle"])
        self.fps_active = float(self.pipeline.get("fps_active") or self.profile["fps_active"])
        if hasattr(self, "motion"):
            self.motion.threshold = self.pipeline.get("motion_threshold", self.motion.threshold)
            self.motion.min_pct = self.pipeline.get("motion_min_pct", self.motion.min_pct)
            self.motion.hold_s = self.pipeline.get("motion_hold_s", self.motion.hold_s)

    # ------------------------------------------------------------------ main loop
    def run(self) -> None:
        self.sub.start()
        if self.main:
            self.main.start()
        next_t = 0.0
        try:
            while not self.stop_evt.is_set():
                self._handle_ctrl()
                now = time.time()
                active = self.motion.active(now) or bool(self.tracker.tracks)
                self.sub.set_keyframes_only(not active)
                fps = self.fps_active if active else self.fps_idle
                if now < next_t or not self.sub.has_new():
                    self._periodic(now)
                    time.sleep(0.005)
                    continue
                period = 1.0 / fps
                next_t = next_t + period if now - next_t < period else now + period   # no drift
                fr = self.sub.latest()
                img = fr.bgr()
                self.last_img = img
                moving = self.motion.update(img, now)
                if moving or self.tracker.tracks:
                    self._process(img, fr, now)
                    if next_t - now > 1.0 / self.fps_active:
                        next_t = now + 1.0 / self.fps_active   # motion just started: leave idle pacing now
                self.frames_processed += 1
                busy = time.time() - now
                if busy > period:
                    self.frames_missed += int(busy / period)   # processing took longer than the frame period
                self._periodic(now)
        finally:
            self.sub.stop()
            if self.main:
                self.main.stop()

    def _periodic(self, now: float) -> None:
        ended = self.tracker.expire(now)
        for t in ended:
            self._end_track(t)
        hz = float(self.profile.get("overlay_hz", 5))
        if now - self._last_overlay >= 1.0 / hz:
            self._publish_overlay(now)
            self._last_overlay = now
        if now - self._last_status >= 2.0:
            self._publish_status(now)
            self._last_status = now

    # ------------------------------------------------------------------ detection + crops
    def _main_keyframe(self, fr: FrameRef) -> tuple[np.ndarray, float] | None:
        if not self.main:
            return None
        mk = self.main.latest(mark=False)
        if mk is None or abs(mk.ts - fr.ts) > 1.5:
            return None
        if self._main_cache is None or self._main_cache[0] != mk.seq:
            self._main_cache = (mk.seq, mk.bgr())
        return self._main_cache[1], mk.ts

    def _process(self, img: np.ndarray, fr: FrameRef, now: float) -> None:
        h, w = img.shape[:2]
        region, dx, dy = roi_crop(img, self.roi) if self.profile.get("detect_on_roi", True) else (img, 0, 0)
        t0 = time.perf_counter()
        dets = self.det.detect(region)
        self.detect_ms = (time.perf_counter() - t0) * 1000
        if dx or dy:
            dets = dets.offset(dx, dy)
        if len(dets) and self.roi:
            keep = [i for i in range(len(dets)) if point_in_roi(
                (dets.boxes[i, 0] + dets.boxes[i, 2]) / 2 / w, (dets.boxes[i, 1] + dets.boxes[i, 3]) / 2 / h, self.roi)]
            dets = dets.select(np.asarray(keep, np.int64)) if keep else Detections.empty()
        assigned, ended = self.tracker.update(dets.boxes, dets.scores, now)
        for t in ended:
            self._end_track(t)
        mk = None
        for di, tr in assigned:
            if not tr.confirmed:
                continue
            if self.labels.get(tr.key, {}).get("state") in ("known", "unknown"):
                continue   # decided: no more crops needed
            box, score, kps = dets.boxes[di], float(dets.scores[di]), dets.kps[di]
            if score < self.rec.get("min_det_score", 0.6) or yaw_proxy(kps) > self.rec.get("max_yaw", 0.35):
                continue
            src, src_box, src_kps = img, box, kps
            if self.has_sub:
                if mk is None:
                    mk = self._main_keyframe(fr) or False
                if mk:
                    hi = self._redetect(mk[0], box, w, h)
                    if hi is not None:
                        src, src_box, src_kps = mk[0], hi[0], hi[1]
            crop = norm_crop(src, src_kps)
            q = measure(src_box, score, src_kps, crop)
            if not live_ok(q, min_face_px=self.rec.get("min_face_px", 60), min_det_score=self.rec.get("min_det_score", 0.6),
                           max_yaw=self.rec.get("max_yaw", 0.35), min_blur=self.rec.get("min_blur", 40)):
                continue
            ctx = context_jpeg(src, src_box, int(self.profile.get("context_px", 320)))
            item = CropItem(q.score, self.tracker.next_seq(), crop, ctx, now, {"face_px": q.face_px})
            if tr.add_crop(item, self.tracker.keep_crops):
                tr.sent.add(item.seq)
                try:
                    self.crop_q.put_nowait(("crop", self.id, tr.key, crop, float(q.score), ctx, tr.first_seen))
                except queue.Full:
                    pass

    def _redetect(self, main_img: np.ndarray, sub_box: np.ndarray, sw: int, sh: int):
        """Map the sub-stream box onto the main keyframe and re-detect with det_2.5g there."""
        mh, mw = main_img.shape[:2]
        sx, sy = mw / sw, mh / sh
        b = sub_box * np.array([sx, sy, sx, sy], np.float32)
        bw, bh = b[2] - b[0], b[3] - b[1]
        x1, y1 = int(max(0, b[0] - bw * 0.6)), int(max(0, b[1] - bh * 0.6))
        x2, y2 = int(min(mw, b[2] + bw * 0.6)), int(min(mh, b[3] + bh * 0.6))
        if x2 - x1 < 24 or y2 - y1 < 24:
            return None
        region = main_img[y1:y2, x1:x2]
        d = self.redet.detect(region, input_size=320 if max(region.shape[:2]) <= 480 else 640)
        if not len(d):
            return None
        d = d.offset(x1, y1)
        ious = iou_matrix(b[None, :], d.boxes)[0]
        i = int(np.argmax(ious))
        if ious[i] < 0.2:
            return None
        return d.boxes[i], d.kps[i]

    def _end_track(self, tr) -> None:
        self.recent_ended.append((time.time(), tr))
        self.recent_ended = [(t, x) for t, x in self.recent_ended if time.time() - t < 10][-50:]
        if tr.confirmed and tr.sent:
            try:
                self.crop_q.put_nowait(("end", self.id, tr.key))
            except queue.Full:
                pass

    # ------------------------------------------------------------------ overlay / status
    def _refresh_labels(self) -> None:
        try:
            raw = self.redis.hgetall(f"labels:{self.id}")
        except Exception:
            return
        self.labels = {k: json.loads(v) for k, v in raw.items()}

    def _publish_overlay(self, now: float) -> None:
        tracks = [t for t in self.tracker.tracks.values() if t.confirmed and now - t.last_seen < 1.0]
        if not tracks and not self._overlay_had_tracks:
            return
        self._refresh_labels()
        img = self.last_img
        if img is None:
            return
        h, w = img.shape[:2]
        out = []
        for t in tracks:
            lab = self.labels.get(t.key, {})
            out.append({"id": t.key, "box": [round(float(t.box[0] / w), 4), round(float(t.box[1] / h), 4),
                                             round(float(t.box[2] / w), 4), round(float(t.box[3] / h), 4)],
                        "state": lab.get("state", "pending"), "label": lab.get("label", "…"),
                        "score": lab.get("score")})
        self._overlay_had_tracks = bool(out)
        try:
            self.redis.publish(f"overlay:{self.id}", json.dumps({"ts": now, "camera_id": self.id, "tracks": out}))
        except Exception:
            pass

    def _publish_status(self, now: float) -> None:
        dt = now - self._proc_t0
        if dt >= 2:
            self.fps_proc = (self.frames_processed - self._proc_n0) / dt
            self._proc_t0, self._proc_n0 = now, self.frames_processed
        s = self.sub.stats()
        # frames we meant to process but could not (falling behind); frames skipped on purpose
        # (processing rate below the camera rate, idle keyframes-only) do not count
        # only frames that were due while the worker was still busy count; frames skipped on purpose
        # (processing rate below the camera rate, keyframes-only while idle) do not
        dm = self.frames_missed - self._missed_n0
        dp = self.frames_processed - self._dropped_n0
        if dt >= 2:
            self._missed_n0, self._dropped_n0 = self.frames_missed, self.frames_processed
            self._dropped_pct = 100.0 * dm / (dm + dp) if dm + dp else 0.0
        dropped = self._dropped_pct
        st = {"state": s["state"], "fps_in": s["fps_in"], "fps_proc": round(self.fps_proc, 2),
              "frame_age_s": s["frame_age_s"], "reconnects": s["reconnects"], "dropped_pct": round(dropped, 1),
              "decode_errors": s["decode_errors"], "width": s["width"], "height": s["height"], "codec": s["codec"],
              "motion": self.motion.active(now), "decode": "keyframes" if s.get("keyframes_only") else "all", "motion_pct": round(self.motion.last_pct, 3),
              "tracks": len(self.tracker.tracks), "detect_ms": round(self.detect_ms, 1), "error": s["error"]}
        if self.main:
            m = self.main.stats()
            st["main"] = {k: m[k] for k in ("state", "fps_in", "width", "height", "codec", "frame_age_s", "reconnects")}
        try:
            self.status_q.put_nowait(("camera", self.id, st))
        except queue.Full:
            pass

    # ------------------------------------------------------------------ control
    def _handle_ctrl(self) -> None:
        while True:
            try:
                msg = self.ctrl_q.get_nowait()
            except queue.Empty:
                return
            kind = msg.get("type")
            if kind == "roi":
                self.roi = msg.get("roi")
                self.motion.set_roi(self.roi)
            elif kind == "settings":
                self.apply_settings(msg["settings"])
            elif kind == "live_crops":
                self._reply(msg["id"], {"crops": self._save_live_crops()})
            elif kind == "snapshot":
                self._reply(msg["id"], {"path": self._save_snapshot()})

    def _reply(self, req_id: str, data: dict) -> None:
        key = f"engine:resp:{req_id}"
        try:
            self.redis.rpush(key, json.dumps(data))
            self.redis.expire(key, 30)
        except Exception:
            pass

    def _save_live_crops(self) -> list[dict]:
        out = []
        now = time.time()
        tracks = list(self.tracker.tracks.values()) + [t for ts, t in self.recent_ended if now - ts < 5]
        for t in tracks:
            if not t.best:
                continue
            best = max(t.best, key=lambda c: c.quality)
            cid = f"c{self.id}_{t.id}_{int(now)}"
            storage.save_png(f"live_crops/{cid}.png", best.crop)
            if best.context:
                p = storage.abs_path(f"live_crops/{cid}.jpg")
                p.write_bytes(best.context)
            lab = self.labels.get(t.key, {})
            out.append({"id": cid, "track_key": t.key, "quality": round(best.quality, 3),
                        "state": lab.get("state", "pending"), "label": lab.get("label")})
        return sorted(out, key=lambda c: -c["quality"])

    def _save_snapshot(self) -> str | None:
        img = self.last_img
        mk = self.main.latest(mark=False) if self.main else None
        if mk is not None:
            img = mk.bgr()
        if img is None:
            return None
        rel = f"live_crops/snap_cam{self.id}.jpg"
        storage.save_jpeg(rel, img, 85)
        return rel


def run_camera_worker(cam: dict, profile: dict, settings: dict, crop_q, status_q, ctrl_q, stop_evt) -> None:
    setup_logging()
    from .watchdog import watch_parent
    watch_parent(stop_evt)
    cv2.setNumThreads(1)
    try:
        CameraWorker(cam, profile, settings, crop_q, status_q, ctrl_q, stop_evt).run()
    except Exception:
        log.exception("camera %s worker crashed", cam.get("id"))
        raise
