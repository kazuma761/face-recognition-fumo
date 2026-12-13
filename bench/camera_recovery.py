"""Camera back after unplugging: how long after the stream returns is the camera live again?

    python bench/camera_recovery.py [--outages 10,60] [--rounds 2]

Needs a running engine. Publishes the simulated clip as sim8, adds a probe camera for it, and
"unplugs" it by stopping the publisher: MediaMTX loses the source, the engine's reader sees no
frames and reconnects with backoff (1, 2, 5, then 10 s). After each outage the publisher starts again
and the script measures until the engine reports the camera live with fresh frames.
Target (build prompt): live again <= 15 s after the camera returns.

Writes bench/results/camera_recovery.json. The probe camera is deleted afterwards.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench" / "gates"))

from _common import admin_session, bus, dotenv, engine_up, fail, get_config, say  # noqa: E402
from app.security import with_credentials  # noqa: E402

SIM = 8
TARGET_S = 15.0


def publisher() -> subprocess.Popen:
    log = open(ROOT / "bench" / "results" / "recovery_sim.log", "a")
    return subprocess.Popen([sys.executable, str(ROOT / "bench" / "sim_cameras.py"), "--first", str(SIM), "--count", "1"],
                            cwd=ROOT, stdout=log, stderr=log)


def stop(p: subprocess.Popen) -> None:
    try:
        kids = psutil.Process(p.pid).children(recursive=True)
    except psutil.NoSuchProcess:
        kids = []
    p.terminate()
    try:
        p.wait(5)
    except subprocess.TimeoutExpired:
        p.kill()
    _, alive = psutil.wait_procs(kids, timeout=5)
    for k in alive:
        k.kill()


def health(cid: int) -> dict:
    return ((bus.engine_status() or {}).get("cameras") or {}).get(str(cid)) or {}


def is_live(h: dict) -> bool:
    return h.get("state") == "live" and (h.get("fps_in") or 0) > 0 and (h.get("frame_age_s") or 99) < 2


def wait_for(pred, limit: float) -> float | None:
    t0 = time.time()
    while time.time() - t0 < limit:
        if pred():
            return round(time.time() - t0, 2)
        time.sleep(0.25)
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--outages", default="10,60", help="seconds the stream stays away, per round")
    ap.add_argument("--rounds", type=int, default=2, help="rounds per outage length")
    a = ap.parse_args()
    outages = [float(x) for x in a.outages.split(",")]
    st0 = engine_up()
    cfg = get_config()
    host = cfg.mediamtx_rtsp.split("://", 1)[1].rstrip("/")
    tok = cfg.engine_media_token or dotenv().get("ENGINE_MEDIA_TOKEN")
    api = admin_session()
    pub = publisher()
    time.sleep(3)
    body = {"name": f"Recovery probe {int(time.time())}", "location": "bench", "direction": "in",
            "main_url": with_credentials(f"rtsp://{host}/sim{SIM}", "engine", tok),
            "sub_url": with_credentials(f"rtsp://{host}/sim{SIM}_sub", "engine", tok)}
    r = api.post("/api/cameras", json=body)
    if r.status_code != 200:
        stop(pub)
        fail(f"POST /api/cameras: HTTP {r.status_code} {r.text[:200]}")
    cid = r.json()["id"]
    rounds = []
    try:
        if wait_for(lambda: is_live(health(cid)), 30) is None:
            fail("probe camera never went live")
        for outage in outages:
            for i in range(a.rounds):
                time.sleep(5)
                stop(pub)
                t_cut = time.time()
                lost = wait_for(lambda: not is_live(health(cid)), 30)
                time.sleep(max(0.0, outage - (time.time() - t_cut)))
                states = health(cid).get("state")
                pub = publisher()
                back = wait_for(lambda: is_live(health(cid)), 90)
                h = health(cid)
                rounds.append({"outage_s": outage, "noticed_after_s": lost, "state_during_outage": states,
                               "live_again_after_s": back, "reconnects": h.get("reconnects")})
                say(f"outage {outage:.0f} s: noticed after {lost} s, live again {back} s after the stream returned")
    finally:
        stop(pub)
        if api.delete(f"/api/cameras/{cid}").status_code != 200:
            api.patch(f"/api/cameras/{cid}", json={"enabled": False})
    st1 = bus.engine_status() or {}
    backs = [x["live_again_after_s"] for x in rounds if x["live_again_after_s"] is not None]
    out = {"measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "target_s": TARGET_S,
           "engine_device": st0.get("device"), "engine_restarted": st1.get("pid") != st0.get("pid"),
           "max_live_again_s": max(backs) if backs else None,
           "status": "pass" if backs and len(backs) == len(rounds) and max(backs) <= TARGET_S else "fail",
           "rounds": rounds,
           "note": "simulated camera on the local MediaMTX; a real camera adds its own boot and RTSP start time"}
    (ROOT / "bench" / "results" / "camera_recovery.json").write_text(json.dumps(out, indent=1))
    say(f"max {out['max_live_again_s']} s (target {TARGET_S:.0f} s): {out['status']}")
    print("CAMERA_RECOVERY_" + out["status"].upper())
    return 0 if out["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
