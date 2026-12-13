"""Dev/bench seed through the public API: enroll sample people and add simulated cameras.

  python bench/dev/seed_sim.py --email admin@local --password-env ADMIN_PASSWORD \
      --enroll 0,1 --cameras 2 [--api http://127.0.0.1:8091]

People are bench/clips/person<i>.jpg (from make_clip.py); the rest stay unknown on purpose.
Cameras point at the simulator paths sim<i>/sim<i>_sub on the local MediaMTX.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))


def main() -> int:
    from app.config import get_config
    from app.security import with_credentials

    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8091")
    ap.add_argument("--email", required=True)
    ap.add_argument("--password-env", default="ADMIN_PASSWORD")
    ap.add_argument("--enroll", default="0,1")
    ap.add_argument("--cameras", type=int, default=2)
    ap.add_argument("--direction", default="both")
    a = ap.parse_args()
    pw = os.environ.get(a.password_env)
    if not pw:
        print(f"set {a.password_env}", file=sys.stderr)
        return 1
    c = httpx.Client(base_url=a.api, timeout=120)
    r = c.post("/api/auth/login", json={"email": a.email, "password": pw})
    r.raise_for_status()
    shifts = c.get("/api/shifts").json()
    shift = next((s for s in shifts if s["name"] == "General"), None) or \
        c.post("/api/shifts", json={"name": "General", "start_time": "09:00", "end_time": "18:00"}).json()
    existing = {e["employee_code"]: e for e in c.get("/api/employees", params={"page_size": 500}).json()["items"]}
    for i in [int(x) for x in a.enroll.split(",") if x.strip()]:
        code = f"SIM{i}"
        emp = existing.get(code) or c.post("/api/employees", json={
            "employee_code": code, "full_name": f"Sim Person {i}", "shift_id": shift["id"]}).json()
        if emp.get("face_count", 0) >= 1:
            print(f"{code}: already enrolled")
            continue
        photo = ROOT / "bench" / "clips" / f"person{i}.jpg"
        res = c.post(f"/api/employees/{emp['id']}/faces",
                     files=[("files", (photo.name, photo.read_bytes(), "image/jpeg"))]).json()
        print(f"{code}: accepted={len(res['accepted'])} rejected={res['rejected']}")
    tok = get_config().engine_media_token
    host = get_config().mediamtx_rtsp.split("://", 1)[1]
    cl = c.get("/api/cameras").json()
    cams = {cam["name"]: cam for cam in (cl["items"] if isinstance(cl, dict) else cl)}
    for i in range(1, a.cameras + 1):
        name = f"Sim {i}"
        if name in cams:
            print(f"{name}: exists (id {cams[name]['id']})")
            continue
        r = c.post("/api/cameras", json={"name": name, "location": "simulator",
                                         "main_url": with_credentials(f"rtsp://{host}/sim{i}", "engine", tok),
                                         "sub_url": with_credentials(f"rtsp://{host}/sim{i}_sub", "engine", tok),
                                         "direction": a.direction})
        print(f"{name}: {r.status_code} {r.json().get('id', r.text[:200])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
