"""CPU layout: the central recogniser process. One shared w600k_r50 session; W = physical cores - 3
worker threads (minimum 2), 1 ORT thread each, pulling from the round-robin scheduler."""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time

import psutil

from app.security import setup_logging
from facecore.device import EXIT_DEVICE_ERROR, DeviceConfig, DeviceError, default_recognizer_workers
from facecore.embed import Recognizer

from .core import RecognitionCore

log = logging.getLogger("engine.recognizer")


def make_label_cb(redis_client):
    def cb(camera_id: int, key: str, state: str, label: str, score):
        try:
            k = f"labels:{camera_id}"
            redis_client.hset(k, key, json.dumps({"state": state, "label": label,
                                                  "score": round(float(score), 3) if score is not None else None}))
            redis_client.expire(k, 120)
        except Exception:
            pass
    return cb


def run_recognizer(profile: dict, device: dict, crop_q, status_q, ctrl_q, stop_evt) -> None:
    setup_logging()
    from .watchdog import watch_parent
    watch_parent(stop_evt)
    import redis

    from app.config import get_config

    r = redis.Redis.from_url(get_config().redis_url, decode_responses=True, socket_timeout=2)
    cfg = DeviceConfig("cpu", openvino=device.get("openvino", False))
    workers = profile.get("recognizer_workers", "auto")
    w = default_recognizer_workers() if workers in (None, "auto") else int(workers)
    try:
        rec = Recognizer(profile["recognizer"], cfg, threads=1)
    except DeviceError as e:
        log.error("DEVICE_ERROR: %s", e)
        os._exit(EXIT_DEVICE_ERROR)
    core = RecognitionCore(profile["recognizer"], rec.embed, profile, make_label_cb(r), r)
    core.start()
    status_q.put(("ready", 0, {"providers": cfg.active_providers, "workers": w}))
    log.info("recogniser %s on %s with %d worker threads", profile["recognizer"], cfg.active_providers, w)

    def inbound():
        while not stop_evt.is_set():
            try:
                msg = crop_q.get(timeout=0.5)
            except queue.Empty:
                continue
            except (EOFError, OSError):
                return
            if msg[0] == "crop":
                _, cam, key, crop, q, ctx, first = msg
                core.on_crop(cam, key, crop, q, ctx, first)
            elif msg[0] == "end":
                core.on_track_end(msg[2])

    def worker():
        while not stop_evt.is_set():
            jobs = core.take(1, timeout=0.2)
            if jobs:
                try:
                    core.process(jobs)
                except Exception:
                    log.exception("embedding failed")

    threads = [threading.Thread(target=inbound, daemon=True, name="inbound")]
    threads += [threading.Thread(target=worker, daemon=True, name=f"embed-{i}") for i in range(w)]
    for t in threads:
        t.start()
    proc = psutil.Process(os.getpid())
    proc.cpu_percent(None)
    while not stop_evt.is_set():
        try:
            msg = ctrl_q.get(timeout=2.0)
            if msg.get("type") == "resync":
                core.resync()
            elif msg.get("type") == "gallery":
                core.answer_gallery(msg)
            elif msg.get("type") == "stop":
                break
        except queue.Empty:
            pass
        st = core.status()
        st.update({"workers": w, "providers": cfg.active_providers, "model": profile["recognizer"],
                   "cpu_pct": proc.cpu_percent(None), "rss_mb": round(proc.memory_info().rss / 2**20, 1),
                   "ts": time.time()})
        try:
            status_q.put_nowait(("recognizer", 0, st))
        except queue.Full:
            pass
    core.stop()
