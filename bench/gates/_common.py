"""Shared helpers for the gate scripts. Run them from the repo root with the CPU venv's python.

Each gate prints exactly its EXPECT token on stdout when it passes; measurements and reasons go
to stderr. They use the running stack (Postgres, Redis, MediaMTX, API on :8091, engine).
"""
from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.config import get_config  # noqa: E402
from app.services import bus  # noqa: E402


def say(*a) -> None:
    print(*a, file=sys.stderr, flush=True)


def fail(msg: str) -> None:
    say(f"FAIL: {msg}")
    sys.exit(1)


def engine_up() -> dict:
    st = bus.engine_status()
    if not st or not st.get("online"):
        fail("the engine is not running (start it: python -m engine --device cpu)")
    return st


def db():
    import psycopg

    return psycopg.connect(get_config().psycopg_dsn, autocommit=False)


def admin_session(api: str = "http://127.0.0.1:8091"):
    """An HTTP session logged in as GATE_EMAIL / GATE_PASSWORD (falls back to E2E_EMAIL / E2E_PASSWORD)."""
    import httpx

    env = dotenv()
    email = os.environ.get("GATE_EMAIL") or env.get("GATE_EMAIL") or os.environ.get("E2E_EMAIL") or env.get("E2E_EMAIL")
    pw = os.environ.get("GATE_PASSWORD") or env.get("GATE_PASSWORD") or os.environ.get("E2E_PASSWORD") or env.get("E2E_PASSWORD")
    if not email or not pw:
        fail("set GATE_EMAIL / GATE_PASSWORD (an admin; python -m app.cli create-admin) in the environment or .env")
    c = httpx.Client(base_url=api, timeout=30)
    r = c.post("/api/auth/login", json={"email": email, "password": pw})
    if r.status_code != 200:
        fail(f"login as {email} failed: HTTP {r.status_code}")
    return c


def dotenv() -> dict[str, str]:
    out: dict[str, str] = {}
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip("'\"")
    return out


@contextlib.contextmanager
def sim_stream(n: int):
    """Publish bench/clips/sim_main.mp4 (+ sub) as sim<n> for the duration of the block."""
    log = open(ROOT / "bench" / "results" / f"gate_sim{n}.log", "w") if (ROOT / "bench" / "results").is_dir() else subprocess.DEVNULL
    p = subprocess.Popen([sys.executable, str(ROOT / "bench" / "sim_cameras.py"), "--first", str(n), "--count", "1"],
                         cwd=ROOT, stdout=log, stderr=log)
    try:
        time.sleep(3)
        if p.poll() is not None:
            fail(f"simulated stream sim{n} did not start (is MediaMTX running? bench/clips made?)")
        yield
    finally:
        p.terminate()
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()
