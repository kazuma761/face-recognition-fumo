"""G8: a camera added in the API is live in the engine within 20 s, with no engine restart.

Publishes the simulated clip as sim8, adds a camera for it through the API, and polls the engine
status until that camera reports state 'live' with frames arriving. The engine's pid and uptime
must not change. The probe camera is deleted afterwards (disabled if it already has events).
"""
from __future__ import annotations

import time

from _common import admin_session, bus, dotenv, engine_up, fail, get_config, say, sim_stream
from app.security import with_credentials

LIMIT_S = 20.0
SIM = 8


def main() -> None:
    before = engine_up()
    cfg = get_config()
    host = cfg.mediamtx_rtsp.split("://", 1)[1].rstrip("/")
    tok = cfg.engine_media_token or dotenv().get("ENGINE_MEDIA_TOKEN")
    api = admin_session()
    for c in api.get("/api/cameras", params={"q": "Gate G8"}).json().get("items", []):
        if api.delete(f"/api/cameras/{c['id']}").status_code != 200 and c["enabled"]:
            api.patch(f"/api/cameras/{c['id']}", json={"enabled": False})
    with sim_stream(SIM):
        body = {"name": f"Gate G8 probe {int(time.time())}", "location": "gate", "direction": "in",
                "main_url": with_credentials(f"rtsp://{host}/sim{SIM}", "engine", tok),
                "sub_url": with_credentials(f"rtsp://{host}/sim{SIM}_sub", "engine", tok)}
        t0 = time.time()
        r = api.post("/api/cameras", json=body)
        if r.status_code != 200:
            fail(f"POST /api/cameras: HTTP {r.status_code} {r.text[:200]}")
        cid = r.json()["id"]
        live_at = None
        try:
            while time.time() - t0 < LIMIT_S + 5:
                st = bus.engine_status() or {}
                h = (st.get("cameras") or {}).get(str(cid)) or {}
                if h.get("state") == "live" and (h.get("fps_in") or 0) > 0 and (h.get("frame_age_s") or 99) < 2:
                    live_at = time.time() - t0
                    break
                time.sleep(0.25)
            after = bus.engine_status() or {}
        finally:
            if api.delete(f"/api/cameras/{cid}").status_code != 200:
                api.patch(f"/api/cameras/{cid}", json={"enabled": False})
    if live_at is None:
        fail(f"camera {cid} not live within {LIMIT_S + 5:.0f} s")
    restarted = after.get("pid") != before.get("pid") or after.get("uptime_s", 0) < before.get("uptime_s", 0)
    say(f"camera {cid} live after {live_at:.1f} s (limit {LIMIT_S:.0f} s); engine pid {before.get('pid')} -> {after.get('pid')}")
    if restarted:
        fail("the engine restarted")
    if live_at > LIMIT_S:
        fail("slower than 20 s")
    print("CAMERA_LIVE_OK")


if __name__ == "__main__":
    main()
