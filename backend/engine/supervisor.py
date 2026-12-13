"""Engine supervisor: one per box (Postgres advisory lock 7001). Starts one worker process per
enabled camera plus the central recogniser (CPU) or GPU process, reacts to cameras_changed with
no restart, relays engine requests from Redis, and publishes a heartbeat every 2 s."""
from __future__ import annotations

import json
import logging
import multiprocessing as mp
import os
import queue
import signal
import threading
import time
from pathlib import Path

import psutil
import psycopg
import redis as redislib
import yaml

from app import settings_schema
from app.config import get_config
from facecore.device import gpu_stats

log = logging.getLogger("engine.supervisor")
LOCK_ID = 7001
EXIT_LOCKED = 3
PROFILES = Path(__file__).parent / "profiles"


def load_profile(device: str, path: str | None = None) -> dict:
    p = Path(path) if path else PROFILES / f"{device}.yaml"
    with open(p) as f:
        prof = yaml.safe_load(f)
    prof["_file"] = str(p)
    return prof


class Supervisor:
    def __init__(self, device: str, profile: dict, openvino: bool = False, allow_cpu_fallback: bool = False):
        self.cfg = get_config()
        self.device = device
        self.profile = profile
        self.dev_opts = {"device": device, "openvino": openvino, "allow_cpu_fallback": allow_cpu_fallback}
        self.ctx = mp.get_context("spawn")
        self.stop_evt = self.ctx.Event()
        self.status_q = self.ctx.Queue(maxsize=1000)
        self.crop_q = self.ctx.Queue(maxsize=int(profile.get("max_queue", 500)) * 4)
        self.workers: dict[int, dict] = {}       # cam id -> {proc, ctrl, stop, cam, started, restarts}
        self.central: dict | None = None
        self.cam_status: dict[int, dict] = {}
        self.central_status: dict = {}
        self.redis = redislib.Redis.from_url(self.cfg.redis_url, decode_responses=True, socket_timeout=3)
        self.started = time.time()
        self.central_ready: dict | None = None
        self._lock_conn = None
        self.settings: dict = {}
        self._dirty = threading.Event()
        self.proc = psutil.Process(os.getpid())
        self.proc.cpu_percent(None)
        self._ps: dict[int, psutil.Process] = {}

    # ------------------------------------------------------------------ lock
    def acquire_lock(self) -> bool:
        self._lock_conn = psycopg.connect(self.cfg.psycopg_dsn, autocommit=True)
        ok = self._lock_conn.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_ID,)).fetchone()[0]
        return bool(ok)

    # ------------------------------------------------------------------ cameras
    def load_cameras(self, conn) -> dict[int, dict]:
        rows = conn.execute("SELECT id, name, sub_url_enc IS NOT NULL, roi, direction, enabled FROM cameras").fetchall()
        return {r[0]: {"id": r[0], "name": r[1], "has_sub": r[2], "roi": r[3], "direction": r[4], "enabled": r[5]}
                for r in rows}

    def load_settings(self, conn) -> None:
        rows = dict(conn.execute("SELECT key, value FROM settings").fetchall())
        self.settings = {k: settings_schema.load(k, rows.get(k)).model_dump() for k in settings_schema.SCHEMAS}

    def start_central(self) -> None:
        ctrl = self.ctx.Queue()
        stop = self.ctx.Event()
        if self.profile["layout"] == "cpu":
            from .recognizer import run_recognizer

            p = self.ctx.Process(target=run_recognizer, name="recognizer",
                                 args=(self.profile, self.dev_opts, self.crop_q, self.status_q, ctrl, stop), daemon=True)
        else:
            from .gpu_infer import run_gpu

            p = self.ctx.Process(target=run_gpu, name="gpu-infer",
                                 args=(self.profile, self.dev_opts, self.crop_q, self.status_q, ctrl, stop), daemon=True)
        p.start()
        self.central = {"proc": p, "ctrl": ctrl, "stop": stop, "started": time.time(),
                        "restarts": (self.central or {}).get("restarts", -1) + 1}

    def start_worker(self, cam: dict) -> None:
        ctrl = self.ctx.Queue()
        stop = self.ctx.Event()
        if self.profile["layout"] == "cpu":
            from .camera_worker import run_camera_worker

            p = self.ctx.Process(target=run_camera_worker, name=f"cam{cam['id']}",
                                 args=(cam, self.profile, self.settings, self.crop_q, self.status_q, ctrl, stop), daemon=True)
        else:
            from .gpu_infer import run_decoder

            p = self.ctx.Process(target=run_decoder, name=f"dec{cam['id']}",
                                 args=(cam, self.profile, self.settings, self.crop_q, self.status_q, ctrl, stop), daemon=True)
        p.start()
        prev = self.workers.get(cam["id"], {})
        self.workers[cam["id"]] = {"proc": p, "ctrl": ctrl, "stop": stop, "cam": cam, "started": time.time(),
                                   "restarts": prev.get("restarts", -1) + 1}
        log.info("camera %s (%s): worker started (pid %s)", cam["id"], cam["name"], p.pid)

    def stop_worker(self, cam_id: int) -> None:
        w = self.workers.pop(cam_id, None)
        if not w:
            return
        w["stop"].set()
        w["proc"].join(timeout=5)
        if w["proc"].is_alive():
            w["proc"].terminate()
        self.cam_status.pop(cam_id, None)
        log.info("camera %s: worker stopped", cam_id)

    def reconcile(self, conn) -> None:
        cams = {i: c for i, c in self.load_cameras(conn).items() if c["enabled"]}
        for cid in list(self.workers):
            if cid not in cams:
                self.stop_worker(cid)
        for cid, cam in cams.items():
            w = self.workers.get(cid)
            if w is None:
                self.start_worker(cam)
            elif w["cam"]["has_sub"] != cam["has_sub"]:
                self.stop_worker(cid)
                self.start_worker(cam)
            elif w["cam"].get("roi") != cam.get("roi"):
                w["ctrl"].put({"type": "roi", "roi": cam.get("roi")})
                w["cam"] = cam
                if self.profile["layout"] == "gpu" and self.central:
                    self.central["ctrl"].put({"type": "roi", "camera_id": cid, "roi": cam.get("roi")})
            else:
                w["cam"] = cam

    # ------------------------------------------------------------------ loops
    def _listen(self) -> None:
        while not self.stop_evt.is_set():
            try:
                conn = psycopg.connect(self.cfg.psycopg_dsn, autocommit=True)
                conn.execute("LISTEN cameras_changed")
                conn.execute("LISTEN settings_changed")
                q = psycopg.connect(self.cfg.psycopg_dsn, autocommit=True)
                self.load_settings(q)
                self.reconcile(q)
                while not self.stop_evt.is_set():
                    for n in conn.notifies(timeout=1.0, stop_after=50):
                        if n.channel == "cameras_changed":
                            self.reconcile(q)
                        elif n.channel == "settings_changed":
                            self.load_settings(q)
                            for w in self.workers.values():
                                w["ctrl"].put({"type": "settings", "settings": self.settings})
                    self._dirty.wait(0)
            except Exception as e:
                log.warning("supervisor LISTEN lost (%s); reconnecting", e)
                time.sleep(1.0)

    def _requests(self) -> None:
        while not self.stop_evt.is_set():
            try:
                ps = self.redis.pubsub(ignore_subscribe_messages=True)
                ps.subscribe("engine:req")
                while not self.stop_evt.is_set():
                    msg = ps.get_message(timeout=1.0)
                    if not msg or msg.get("type") != "message":
                        continue
                    self._route(json.loads(msg["data"]))
            except Exception as e:
                log.warning("request listener: %s", e)
                time.sleep(1.0)

    def _route(self, req: dict) -> None:
        kind = req.get("type")
        if kind in ("live_crops", "snapshot"):
            cid = int(req.get("camera_id", -1))
            if self.profile["layout"] == "gpu" and kind == "live_crops" and self.central:
                self.central["ctrl"].put(req)
            elif cid in self.workers:
                self.workers[cid]["ctrl"].put(req)
            else:
                self._reply(req["id"], {"crops": [], "error": "camera not running"})
        elif kind == "resync" and self.central:
            self.central["ctrl"].put({"type": "resync"})
        elif kind == "gallery" and self.central:
            self.central["ctrl"].put(req)

    def _reply(self, req_id: str, data: dict) -> None:
        self.redis.rpush(f"engine:resp:{req_id}", json.dumps(data))
        self.redis.expire(f"engine:resp:{req_id}", 30)

    def _drain_status(self) -> None:
        while True:
            try:
                kind, ident, st = self.status_q.get_nowait()
            except queue.Empty:
                return
            st["ts"] = time.time()
            if kind == "ready":
                self.central_ready = st
                self.central_status.update(st)
            elif kind == "camera":
                if ident in self.workers:
                    self.cam_status[ident] = st
            else:
                self.central_status = st

    def heartbeat(self) -> dict:
        self._drain_status()
        now = time.time()
        cams = {}
        for cid, w in self.workers.items():
            st = dict(self.cam_status.get(cid) or {"state": "connecting"})
            if now - st.get("ts", now) > 10:
                st["state"] = "error"
                st["error"] = "worker not reporting"
            g = (self.central_status.get("cameras") or {}).get(cid)
            if g:   # GPU layout: frames the GPU process never got to count as dropped too
                st["dropped_pct"] = max(float(st.get("dropped_pct") or 0), float(g.get("dropped_pct") or 0))
            st["name"] = w["cam"]["name"]
            st["restarts"] = w["restarts"]
            st["pid"] = w["proc"].pid
            cams[str(cid)] = st
        live = sum(1 for c in cams.values() if c.get("state") == "live")
        cpu_total = self.proc.cpu_percent(None)
        pids = [w["proc"].pid for w in self.workers.values()] + ([self.central["proc"].pid] if self.central else [])
        for pid in pids:
            try:
                if pid not in self._ps:
                    self._ps[pid] = psutil.Process(pid)
                    self._ps[pid].cpu_percent(None)
                cpu_total += self._ps[pid].cpu_percent(None)
            except Exception:
                self._ps.pop(pid, None)
        hb = {"ts": now, "device": self.device, "profile": Path(self.profile["_file"]).stem,
              "layout": self.profile["layout"], "providers": self.central_status.get("providers"),
              "models": {"detector": self.profile["detector"], "recognizer": self.profile["recognizer"],
                         "redetector": self.profile.get("redetector")},
              "cameras": cams, "cameras_live": live, "cameras_total": len(cams),
              "queue_depth": self.central_status.get("queued", 0), "recognizer": self.central_status,
              "process_cpu_pct": round(cpu_total, 1), "cpu_cores_used": round(cpu_total / 100.0, 2),
              "uptime_s": round(now - self.started), "pid": os.getpid()}
        if self.device == "gpu":
            hb["gpu"] = gpu_stats()
        return hb

    def run(self) -> int:
        if not self.acquire_lock():
            log.error("another engine holds advisory lock %d; exiting", LOCK_ID)
            print("ENGINE_ALREADY_RUNNING", flush=True)
            return EXIT_LOCKED
        log.info("engine starting: device=%s profile=%s", self.device, self.profile["_file"])
        self.start_central()
        # Wait for the models to load on the chosen device before starting any camera: a GPU
        # that is not usable must stop the engine (exit 2), never fall back to CPU.
        deadline = time.time() + 180
        while self.central_ready is None and time.time() < deadline:
            self._drain_status()
            if not self.central["proc"].is_alive():
                code = self.central["proc"].exitcode
                log.error("central process exited during start (exit %s)", code)
                return 2 if code == 2 else 1
            time.sleep(0.2)
        if self.central_ready is None:
            log.error("central process did not become ready in 180 s")
            self.central["proc"].terminate()
            return 1
        log.info("central process ready: %s", self.central_ready.get("providers"))
        threading.Thread(target=self._listen, daemon=True, name="listen").start()
        threading.Thread(target=self._requests, daemon=True, name="requests").start()

        def _sig(*_):
            self.stop_evt.set()
        signal.signal(signal.SIGINT, _sig)
        try:
            signal.signal(signal.SIGTERM, _sig)
        except (ValueError, AttributeError):
            pass
        last_hist = 0.0
        while not self.stop_evt.is_set():
            hb = self.heartbeat()
            try:
                js = json.dumps(hb, default=str)
                self.redis.set("engine:status", js, ex=10)
                self.redis.publish("status", js)
                if time.time() - last_hist >= 10:
                    last_hist = time.time()
                    pipe = self.redis.pipeline()
                    for cid, st in hb["cameras"].items():
                        k = f"health:{cid}"
                        pipe.rpush(k, json.dumps({"ts": hb["ts"], **{x: st.get(x) for x in (
                            "state", "fps_in", "fps_proc", "frame_age_s", "dropped_pct", "reconnects", "decode_errors")}}))
                        pipe.ltrim(k, -360, -1)
                        pipe.expire(k, 7200)
                    pipe.execute()
            except Exception as e:
                log.warning("heartbeat publish failed: %s", e)
            # restart crashed children with a small back-off
            if self.central and not self.central["proc"].is_alive():
                code = self.central["proc"].exitcode
                if code == 2:
                    log.error("central process exited with device error (2); stopping engine")
                    self.stop_evt.set()
                    break
                log.error("central process died (exit %s); restarting", code)
                time.sleep(1)
                self.start_central()
            for cid, w in list(self.workers.items()):
                if not w["proc"].is_alive() and not w["stop"].is_set():
                    log.error("camera %s worker died (exit %s); restarting", cid, w["proc"].exitcode)
                    self.start_worker(w["cam"])
            self.stop_evt.wait(2.0)
        log.info("engine stopping")
        for cid in list(self.workers):
            self.stop_worker(cid)
        if self.central:
            self.central["stop"].set()
            self.central["proc"].join(timeout=5)
            if self.central["proc"].is_alive():
                self.central["proc"].terminate()
            if self.central["proc"].exitcode == 2:
                return 2
        try:
            self.redis.delete("engine:status")
        except Exception:
            pass
        return 0
