"""Recognition core shared by both profiles: gallery (+ LISTEN), scheduler, per-track decision,
outputs (events, snapshots, attendance, unknown faces, feed, labels), live settings.

CPU profile: engine/recognizer.py feeds it crops from the camera workers' queue and runs W
embedding threads. GPU profile: engine/gpu_infer.py feeds it crops from its own detector and
embeds in batches.
"""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

import cv2
import numpy as np
import psycopg

from app import settings_schema
from app.config import get_config
from app.services import storage

from . import attendance
from .decision import Thresholds, TrackEvidence, Verdict
from .gallery import Gallery, Match
from .scheduler import Job, Scheduler
from .unknowns import link_cluster

log = logging.getLogger("engine.core")
RESYNC_EVERY_S = 600


def vec_literal(v: np.ndarray) -> str:
    return "[" + ",".join(f"{float(x):.7f}" for x in v) + "]"


def utc(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, tz=timezone.utc)


@dataclass
class TrackState:
    camera_id: int
    key: str
    first_seen: float
    last_activity: float
    evidence: TrackEvidence = field(default_factory=TrackEvidence)
    verdict: Verdict | None = None
    decided_at: float | None = None
    ended: bool = False
    inflight: int = 0
    queued: int = 0
    best_quality: float = -1.0
    best_ctx: bytes | None = None
    best_crop: np.ndarray | None = None
    best_emb: np.ndarray | None = None
    best_emb_quality: float = -1.0
    written: bool = False


class RecognitionCore:
    def __init__(self, model_name: str, embed_fn: Callable[[list[np.ndarray]], np.ndarray],
                 profile: dict, label_cb: Callable[[int, str, str, str, float | None], None] | None = None,
                 redis_client=None):
        self.cfg = get_config()
        self.model_name = model_name
        self.embed_fn = embed_fn
        self.profile = profile
        self.label_cb = label_cb or (lambda *a: None)
        self.redis = redis_client
        self.gallery = Gallery(model_name)
        self.scheduler = Scheduler(max_queue=int(profile.get("max_queue", 500)),
                                   default_cap=int(profile["embeds"]["unknown"]))
        self.tracks: dict[str, TrackState] = {}
        self._tlock = threading.RLock()
        self.cameras: dict[int, dict] = {}
        self.settings: dict[str, Any] = {}
        self.th = Thresholds()
        self._out_q: queue.Queue = queue.Queue(maxsize=10000)
        self._stop = threading.Event()
        self.stats = {"embeds": 0, "events": 0, "recognized": 0, "unknown": 0, "duplicates": 0,
                      "no_face_tracks": 0, "gallery_changes": 0, "last_gallery_change_ms": None}
        self._extra_recs: dict[str, Any] = {}
        self.listen_ok = False

    # ================================================================== settings / cameras
    def load_settings(self, conn) -> None:
        rows = dict(conn.execute("SELECT key, value FROM settings").fetchall())
        self.settings = {k: settings_schema.load(k, rows.get(k)).model_dump() for k in settings_schema.SCHEMAS}
        r = self.settings["recognition"]
        self.th = Thresholds(r["accept_single"], r["accept_mean"], r["min_margin"])
        self.caps = {"identified": int(self.profile["embeds"]["identified"]),
                     "unknown": int(r["embeds_unknown"] if self.profile.get("layout") == "cpu"
                                    else r.get("gpu_embeds_max", self.profile["embeds"]["unknown"]))}
        self.scheduler.default_cap = self.caps["unknown"]
        from zoneinfo import ZoneInfo

        self.tz = ZoneInfo(self.settings["site"]["timezone"])
        log.info("settings loaded: thresholds=%s caps=%s tz=%s", self.th, self.caps, self.tz)

    def load_cameras(self, conn) -> None:
        rows = conn.execute("SELECT id, name, direction, enabled, roi FROM cameras").fetchall()
        self.cameras = {r[0]: {"name": r[1], "direction": r[2], "enabled": r[3], "roi": r[4]} for r in rows}

    # ================================================================== DB listener
    def start(self) -> None:
        self._db = psycopg.connect(self.cfg.psycopg_dsn, autocommit=True)
        self.load_settings(self._db)
        self.load_cameras(self._db)
        self.gallery.resync(self._db)
        threading.Thread(target=self._listen_loop, daemon=True, name="listen").start()
        threading.Thread(target=self._writer_loop, daemon=True, name="writer").start()
        threading.Thread(target=self._housekeeping, daemon=True, name="housekeeping").start()

    def stop(self) -> None:
        self._stop.set()

    def _listen_loop(self) -> None:
        while not self._stop.is_set():
            try:
                conn = psycopg.connect(self.cfg.psycopg_dsn, autocommit=True)
                for ch in ("gallery_changed", "settings_changed", "cameras_changed"):
                    conn.execute(f"LISTEN {ch}")
                q = psycopg.connect(self.cfg.psycopg_dsn, autocommit=True)
                # NOTIFYs are lost while disconnected: full resync on every (re)connect.
                self.gallery.resync(q)
                self.load_settings(q)
                self.load_cameras(q)
                self.listen_ok = True
                last_resync = time.time()
                while not self._stop.is_set():
                    for n in conn.notifies(timeout=0.5, stop_after=200):
                        self._on_notify(q, n.channel, n.payload)
                    if time.time() - last_resync > RESYNC_EVERY_S:
                        self.gallery.resync(q)
                        last_resync = time.time()
            except Exception as e:
                self.listen_ok = False
                log.warning("LISTEN connection lost (%s); reconnecting", e)
                self._stop.wait(1.0)

    def _on_notify(self, q, channel: str, payload: str) -> None:
        try:
            data = json.loads(payload) if payload else {}
        except json.JSONDecodeError:
            data = {}
        t0 = time.perf_counter()
        if channel == "gallery_changed":
            what = self.gallery.apply_notification(q, data)
            self.stats["gallery_changes"] += 1
            self.stats["last_gallery_change_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            log.info("gallery %s %s -> %s (%d templates)", data.get("op"), data.get("template_id") or data.get("employee_id"),
                     what, self.gallery.size)
        elif channel == "settings_changed":
            self.load_settings(q)
            self.on_settings_changed(data.get("key"))
        elif channel == "cameras_changed":
            self.load_cameras(q)

    def on_settings_changed(self, key: str | None) -> None:  # overridden by profiles
        pass

    def answer_gallery(self, req: dict) -> None:
        if self.redis is None:
            return
        key = f"engine:resp:{req['id']}"
        self.redis.rpush(key, json.dumps(self.gallery.describe(req.get("employee_id"))))
        self.redis.expire(key, 30)

    def resync(self) -> None:
        with psycopg.connect(self.cfg.psycopg_dsn, autocommit=True) as q:
            self.gallery.resync(q)

    # ================================================================== tracks in
    def on_crop(self, camera_id: int, key: str, crop: np.ndarray, quality: float, ctx: bytes | None,
                first_seen: float) -> None:
        now = time.time()
        with self._tlock:
            st = self.tracks.get(key)
            if st is None:
                st = self.tracks[key] = TrackState(camera_id, key, first_seen, now)
            st.last_activity = now
            if st.verdict is not None:
                return
            if quality > st.best_quality:
                st.best_quality = quality
                if ctx:
                    st.best_ctx = ctx
                st.best_crop = crop
            if self.scheduler.put(Job(key, camera_id, quality, crop), cap=self.caps["unknown"]):
                st.queued += 1

    def on_track_end(self, key: str) -> None:
        with self._tlock:
            st = self.tracks.get(key)
            if st is None:
                return
            st.ended = True
            st.last_activity = time.time()
            self._maybe_finalize(st)

    # ================================================================== embedding
    def take(self, n: int = 1, timeout: float = 0.2) -> list[Job]:
        jobs = self.scheduler.get_batch(n, timeout=timeout) if n > 1 else (
            [j] if (j := self.scheduler.get(timeout=timeout)) else [])
        with self._tlock:
            for j in jobs:
                st = self.tracks.get(j.track_key)
                if st:
                    st.inflight += 1
                    st.queued = max(0, st.queued - 1)
        return jobs

    def process(self, jobs: list[Job]) -> None:
        if not jobs:
            return
        crops = [j.payload for j in jobs]
        embs = self.embed_fn(crops)
        self.stats["embeds"] += len(jobs)
        matches = self.gallery.match(embs)
        for j, e, m in zip(jobs, embs, matches):
            self._on_match(j, e, m)

    def _on_match(self, job: Job, emb: np.ndarray, m: Match) -> None:
        with self._tlock:
            st = self.tracks.get(job.track_key)
            if st is None:
                return
            st.inflight = max(0, st.inflight - 1)
            if st.verdict is not None:
                return
            st.evidence.add(m)
            if job.quality > st.best_emb_quality:
                st.best_emb, st.best_emb_quality = emb, job.quality
                st.best_crop = job.payload
            v = st.evidence.evaluate(self.th)
            if v is not None:
                self._decide(st, v)
            elif st.evidence.n >= self.caps["unknown"]:
                self._decide(st, st.evidence.final(self.th, "cap"))
            else:
                self._maybe_finalize(st)

    def _maybe_finalize(self, st: TrackState) -> None:
        if st.verdict is not None or not st.ended:
            return
        if self.scheduler.queued(st.key) > 0 or st.inflight > 0:
            return
        if st.evidence.n == 0:
            self.stats["no_face_tracks"] += 1
            self.tracks.pop(st.key, None)
            self.scheduler.forget(st.key)
            return
        self._decide(st, st.evidence.final(self.th, "ended"))

    def _decide(self, st: TrackState, v: Verdict) -> None:
        st.verdict = v
        st.decided_at = time.time()
        self.scheduler.close(st.key)
        if v.decision == "recognized":
            self.label_cb(st.camera_id, st.key, "known", self.gallery.label(v.employee_id), v.score)
        else:
            self.label_cb(st.camera_id, st.key, "unknown", "Unknown", v.score)
        try:
            self._out_q.put_nowait(st)
        except queue.Full:
            log.error("output queue full; dropping event for %s", st.key)

    def state_of(self, key: str) -> tuple[str, str, float | None]:
        st = self.tracks.get(key)
        if st is None or st.verdict is None:
            return "pending", "…", None
        v = st.verdict
        if v.decision == "recognized":
            return "known", self.gallery.label(v.employee_id), v.score
        return "unknown", "Unknown", v.score

    # ================================================================== outputs
    def _writer_loop(self) -> None:
        conn = None
        while not self._stop.is_set():
            try:
                st = self._out_q.get(timeout=0.5)
            except queue.Empty:
                continue
            for attempt in range(3):
                try:
                    if conn is None or conn.closed:
                        conn = psycopg.connect(self.cfg.psycopg_dsn)
                    self.write_event(conn, st)
                    break
                except Exception:
                    log.exception("writing event for %s failed (attempt %d)", st.key, attempt + 1)
                    try:
                        conn.rollback()
                    except Exception:
                        conn = None
                    time.sleep(0.5)

    def write_event(self, conn, st: TrackState) -> int:
        v = st.verdict
        assert v is not None
        cam = self.cameras.get(st.camera_id, {"name": str(st.camera_id), "direction": "in"})
        rs = self.settings["recognition"]
        first = utc(st.first_seen)
        decided = utc(st.decided_at or time.time())
        day = first.astimezone(self.tz).strftime("%Y-%m-%d")
        snap_rel = None
        if st.best_ctx:
            snap_rel = f"snapshots/{day}/{st.key}.jpg"
            p = storage.abs_path(snap_rel)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(st.best_ctx)
        dup = False
        with conn.transaction():
            if v.employee_id:
                dup = attendance.is_duplicate(conn, v.employee_id, decided, int(rs["dedupe_s"]))
            eid = conn.execute(
                "INSERT INTO events (camera_id, employee_id, decision, score, track_key, first_seen_at, decided_at, "
                "embeds_used, snapshot_path, is_duplicate) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                (st.camera_id, v.employee_id, v.decision, float(v.score), st.key, first, decided,
                 int(v.embeds_used), snap_rel, dup)).fetchone()[0]
            if v.decision == "recognized":
                attendance.record(conn, v.employee_id, first, st.camera_id, cam["direction"], self.tz)
            else:
                crop_rel = f"unknown/{day}/{eid}.png"
                if st.best_crop is not None:
                    storage.save_png(crop_rel, st.best_crop)
                emb = st.best_emb if st.best_emb is not None else np.zeros(512, np.float32)
                link_cluster(conn, eid, st.camera_id, self.model_name, emb, crop_rel,
                             max(0.0, float(st.best_quality)), first, float(rs.get("unknown_cluster_min", 0.5)))
        self.stats["events"] += 1
        self.stats["recognized" if v.decision == "recognized" else "unknown"] += 1
        if dup:
            self.stats["duplicates"] += 1
        st.written = True
        self.publish_feed(st, eid, snap_rel, dup)
        if v.decision == "recognized" and rs.get("auto_enrich") and not dup:
            try:
                self.auto_enrich(conn, st)
            except Exception:
                log.exception("auto-enrich failed")
        self.notify(st, eid)
        return eid

    def publish_feed(self, st: TrackState, event_id: int, snap_rel: str | None, dup: bool) -> None:
        if self.redis is None or dup:
            return   # duplicates don't appear as a new pass in the feed
        v = st.verdict
        name, code = self.gallery.names.get(v.employee_id or "", ("", ""))
        msg = {"event_id": event_id, "camera_id": st.camera_id,
               "camera": self.cameras.get(st.camera_id, {}).get("name"),
               "employee_id": v.employee_id, "employee_name": name or None, "employee_code": code or None,
               "decision": v.decision, "score": round(float(v.score), 4), "embeds_used": v.embeds_used,
               "snapshot_url": storage.media_url(snap_rel), "decided_at": utc(st.decided_at).isoformat(),
               "first_seen_at": utc(st.first_seen).isoformat(),
               "time_to_id_s": round((st.decided_at or 0) - st.first_seen, 3)}
        try:
            self.redis.publish("feed", json.dumps(msg))
        except Exception as e:
            log.warning("feed publish failed: %s", e)

    def notify(self, st: TrackState, event_id: int) -> None:
        cfg = self.settings.get("notifications") or {}
        if not cfg.get("enabled"):
            return   # off until an admin turns notifications on
        try:
            from app.services import notifications

            if st.verdict.decision == "unknown":
                notifications.notify(cfg, "unknown", {"camera_id": st.camera_id, "event_id": event_id})
        except Exception:
            log.exception("notification failed")

    def auto_enrich(self, conn, st: TrackState) -> None:
        """Learning from the cameras: score >= 0.65 and crop quality >= 0.8; at most 3 auto
        templates per employee, at most one new per 7 days; the oldest is replaced."""
        v = st.verdict
        if v.score < 0.65 or st.best_quality < 0.8 or st.best_crop is None:
            return
        emp = v.employee_id
        last = conn.execute("SELECT max(created_at) FROM face_templates WHERE employee_id=%s AND source='auto'",
                            (emp,)).fetchone()[0]
        if last is not None and (datetime.now(timezone.utc) - last).days < 7:
            return
        models = self.settings["recognition"]["models_to_store"]
        embs = {}
        for m in models:
            if m == self.model_name and st.best_emb is not None:
                embs[m] = st.best_emb
            else:
                if m not in self._extra_recs:
                    from facecore.device import DeviceConfig
                    from facecore.embed import Recognizer

                    self._extra_recs[m] = Recognizer(m, DeviceConfig("cpu"), threads=1)
                embs[m] = self._extra_recs[m].embed([st.best_crop])[0]
        tid = uuid.uuid4()
        img_rel, crop_rel = f"faces/{emp}/{tid}.jpg", f"crops/{emp}/{tid}.png"
        ctx = cv2.imdecode(np.frombuffer(st.best_ctx, np.uint8), cv2.IMREAD_COLOR) if st.best_ctx else st.best_crop
        storage.save_jpeg(img_rel, ctx, 90)
        storage.save_png(crop_rel, st.best_crop)
        with conn.transaction():
            old = conn.execute("SELECT DISTINCT crop_path, min(created_at) c FROM face_templates WHERE employee_id=%s "
                               "AND source='auto' GROUP BY crop_path ORDER BY c", (emp,)).fetchall()
            if len(old) >= 3:
                conn.execute("DELETE FROM face_templates WHERE employee_id=%s AND crop_path=%s", (emp, old[0][0]))
                storage.delete(old[0][0])
                storage.delete(old[0][0].replace("crops/", "faces/").replace(".png", ".jpg"))
            for i, m in enumerate(models):
                conn.execute("INSERT INTO face_templates (id, employee_id, model_name, embedding, source, quality, "
                             "image_path, crop_path) VALUES (%s,%s,%s,%s::vector,'auto',%s,%s,%s)",
                             (str(tid) if i == 0 else str(uuid.uuid4()), emp, m, vec_literal(embs[m]),
                              float(st.best_quality), img_rel, crop_rel))
        log.info("auto-enrich: added camera template for %s", emp)

    # ================================================================== housekeeping
    def _housekeeping(self) -> None:
        while not self._stop.wait(2.0):
            now = time.time()
            with self._tlock:
                for key, st in list(self.tracks.items()):
                    if st.verdict is not None and st.written and now - (st.decided_at or now) > 30:
                        self.tracks.pop(key, None)
                        self.scheduler.forget(key)
                    elif st.verdict is None and now - st.last_activity > 30:
                        # worker died or end message lost: finalize what we have
                        st.ended = True
                        self._maybe_finalize(st)
                        if st.verdict is None and now - st.last_activity > 120:
                            self.tracks.pop(key, None)
                            self.scheduler.forget(key)

    def status(self) -> dict:
        return {**self.scheduler.stats(), **self.stats, "gallery_templates": self.gallery.size,
                "gallery_employees": self.gallery.employees, "gallery_version": self.gallery.version,
                "listen_ok": self.listen_ok, "open_tracks": len(self.tracks),
                "output_backlog": self._out_q.qsize()}
