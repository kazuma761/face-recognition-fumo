"""G10: only one engine can run at a time.

If no engine runs, starts one (CPU) and waits until it is up. Then starts a second engine, which
must exit with code 3 (ENGINE_ALREADY_RUNNING) within 30 s, and checks the Postgres advisory lock
7001 is held. Stops only the engine it started itself.
"""
from __future__ import annotations

import subprocess
import sys
import time

from _common import ROOT, bus, db, fail, say

EXIT_LOCKED = 3


def stop_tree(p: subprocess.Popen) -> None:
    """Stop the engine we started and its worker processes (on Windows terminate() reaches only the parent)."""
    import psutil

    try:
        kids = psutil.Process(p.pid).children(recursive=True)
    except psutil.NoSuchProcess:
        kids = []
    p.terminate()
    try:
        p.wait(20)
    except subprocess.TimeoutExpired:
        p.kill()
    _, alive = psutil.wait_procs(kids, timeout=10)   # they also stop themselves once the parent is gone
    for k in alive:
        k.kill()


def online() -> bool:
    st = bus.engine_status()
    return bool(st and st.get("online"))


def main() -> None:
    mine = None
    if not online():
        say("no engine running: starting one")
        mine = subprocess.Popen([sys.executable, "-m", "engine", "--device", "cpu"], cwd=ROOT / "backend",
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        t0 = time.time()
        while not online():
            if mine.poll() is not None:
                fail(f"the first engine exited ({mine.returncode})")
            if time.time() - t0 > 180:
                fail("the first engine did not come up in 180 s")
            time.sleep(1)
    try:
        with db() as conn, conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(7001)")
            got = cur.fetchone()[0]
            if got:
                cur.execute("SELECT pg_advisory_unlock(7001)")
                fail("advisory lock 7001 was free while an engine runs")
        second = subprocess.run([sys.executable, "-m", "engine", "--device", "cpu"], cwd=ROOT / "backend",
                                capture_output=True, text=True, timeout=60)
        say(f"second engine exit {second.returncode}; output: {second.stdout.strip()[-80:]}")
        if second.returncode != EXIT_LOCKED or "ENGINE_ALREADY_RUNNING" not in second.stdout:
            fail("the second engine did not refuse to start")
        if not online():
            fail("the first engine went down")
    finally:
        if mine is not None:
            stop_tree(mine)
    print("SINGLE_ENGINE_OK")


if __name__ == "__main__":
    main()
