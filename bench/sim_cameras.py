"""Simulated cameras: loop-publish bench/clips/sim_main.mp4 + sim_sub.mp4 into MediaMTX as
sim<i> and sim<i>_sub (stream copy, real-time pacing; no re-encoding, so it is cheap).
Publishing uses the engine credentials (ENGINE_MEDIA_TOKEN from .env); nothing touches a real camera.

  python bench/sim_cameras.py --count 4 [--first 1] [--stagger 7] [--rtsp rtsp://127.0.0.1:8554]

Then add cameras in the dashboard (or bench/dev/seed_sim.py) pointing at the relay paths
sim1 / sim1_sub, with user "engine" and the ENGINE_MEDIA_TOKEN as the password.
"""
from __future__ import annotations

import argparse
import logging
import sys
import threading
import time
from pathlib import Path

import av

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
log = logging.getLogger("sim")


STATE = ROOT / "bench" / "clips" / "sim_state.json"
_state_lock = threading.Lock()


def _record_start(path: str, t0: float, duration_s: float | None = None) -> None:
    """Wall time of pts 0 per simulated path, so bench/eval_sim.py can line events up with
    sim_truth.json (loop position = (t - t0) mod clip length)."""
    import json

    with _state_lock:
        try:
            st = json.loads(STATE.read_text())
        except Exception:
            st = {}
        st[path] = {"t0": t0, "duration_s": duration_s}
        STATE.write_text(json.dumps(st, indent=1))


def publish(src: Path, url: str, stop: threading.Event, start_delay: float) -> None:
    stop.wait(start_delay)
    while not stop.is_set():
        try:
            _loop(src, url, stop)
        except Exception as e:
            log.warning("%s: %s; retry in 2 s", url.split("@")[-1], e)
            stop.wait(2)


def _loop(src: Path, url: str, stop: threading.Event) -> None:
    out = av.open(url, "w", format="rtsp", options={"rtsp_transport": "tcp"})
    try:
        inp = av.open(str(src))
        ins = inp.streams.video[0]
        outs = out.add_stream_from_template(ins)
        tb = ins.time_base
        dur = None
        offset = 0
        t0 = time.monotonic()
        clip_s = float(ins.duration * tb) if ins.duration else None
        _record_start(url.rsplit("/", 1)[1], time.time(), clip_s)
        while not stop.is_set():
            inp.seek(0)
            last = 0
            for pkt in inp.demux(ins):
                if pkt.dts is None:
                    continue
                ts = pkt.pts + offset
                due = t0 + float(ts * tb)
                wait = due - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                pkt.pts = ts
                pkt.dts = pkt.dts + offset
                last = max(last, pkt.pts + (pkt.duration or 0))
                pkt.stream = outs
                out.mux(pkt)
                if stop.is_set():
                    break
            dur = last - offset if dur is None else dur
            offset += dur
        inp.close()
    finally:
        out.close()


def main() -> int:
    from app.config import get_config
    from app.security import with_credentials

    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=4)
    ap.add_argument("--first", type=int, default=1, help="number of the first path (sim<first>)")
    ap.add_argument("--stagger", type=float, default=7.0, help="seconds between camera start times")
    ap.add_argument("--rtsp", default=None, help="MediaMTX RTSP base (default MEDIAMTX_RTSP)")
    ap.add_argument("--clips", default=str(ROOT / "bench" / "clips"))
    ap.add_argument("--no-sub", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = get_config()
    base = (a.rtsp or cfg.mediamtx_rtsp).rstrip("/")
    host = base.split("://", 1)[1]
    tok = cfg.engine_media_token
    clips = Path(a.clips)
    stop = threading.Event()
    threads = []
    for i in range(a.first, a.first + a.count):
        for name, clip in (("", "sim_main.mp4"), ("_sub", "sim_sub.mp4")):
            if name and a.no_sub:
                continue
            url = with_credentials(f"rtsp://{host}/sim{i}{name}", "engine", tok)
            t = threading.Thread(target=publish, args=(clips / clip, url, stop, (i - a.first) * a.stagger), daemon=True)
            t.start()
            threads.append(t)
    log.info("publishing %d simulated cameras to %s/sim%d..sim%d", a.count, base, a.first, a.first + a.count - 1)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        stop.set()
    return 0


if __name__ == "__main__":
    sys.exit(main())
