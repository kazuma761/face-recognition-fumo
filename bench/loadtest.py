"""Load ramp: N simulated cameras per step, one engine, knee per profile.

    python bench/loadtest.py --profile cpu                      # N = 1,2,4,5,6,8, 10 min each
    venv-gpu/bin/python bench/loadtest.py --profile gpu
    python bench/loadtest.py --profile cpu --steps 5 --cores 0-3 --tag cores4   # smaller box

What it does
- Starts the engine itself (python -m engine --device <profile>), optionally pinned to --cores
  (like taskset -c; children inherit it), and stops it at the end. Refuses to run if another
  engine is up, because it could not measure that one.
- Publishes bench/clips/sim_main.mp4 + sim_sub.mp4 as sim21.. (bench/sim_cameras.py). Scenario
  'staggered' spreads the cameras over the clip; 'shift_change' starts them all at once, so every
  camera shows the same people at the same moment.
- Uses cameras named "Load sim <n>" (created once, enabled per step, disabled at the end). Other
  enabled cameras are disabled for the run and enabled again afterwards.
- Every 2 s: engine status (queue depth, per-camera fps and dropped %) and the CPU / private
  memory of the engine's process tree (the publishers are not counted).
- Per step: events of the load cameras are matched to the clip's known passes (bench/clips/
  sim_truth.json + sim_state.json): time to first ID (decided - first seen), recall of passes,
  identities of the enrolled sim people (SIM0, SIM1; bench/dev/seed_sim.py), false accepts.

Time to first ID = decided_at - first_seen_at of the first event of a pass by an enrolled person
that was identified correctly; passes decided 'unknown' are reported apart (they run to the
embedding cap by design).

Knee = the smallest N where the queue keeps growing for 60 s, p95 time to first ID breaks its
target, a camera drops more than 5% of frames, or a camera is not live.

Writes bench/results/ramp_<profile>[_<tag>].json and merges the profile into
bench/results/summary.json ({profile: {knee, targets, steps, machine, ...}}).

The simulated clip pastes the same photo of each person into every pass, so identity numbers are
a pipeline check, not an accuracy result; accuracy needs real clips and reviewed ground truth.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "bench" / "gates"))

from _common import admin_session, dotenv, fail, say  # noqa: E402
from app.config import get_config  # noqa: E402
from app.security import with_credentials  # noqa: E402
from app.services import bus  # noqa: E402

RESULTS = ROOT / "bench" / "results"
FIRST_SIM = 21
TARGETS = {   # from the build prompt; time to first ID p95 depends on the scenario
    "cpu": {"ttfi_p95_staggered_s": 2.0, "ttfi_p95_shift_change_s": 5.0, "queue_drain_s": 15.0,
            "engine_cpu_cores_avg": 3.0, "recall": 0.95},
    "gpu": {"ttfi_p95_staggered_s": 1.0, "ttfi_p95_shift_change_s": 2.0, "queue_drain_s": 5.0,
            "engine_cpu_cores_avg": 1.5, "recall": 0.97},
}
DROP_LIMIT_PCT = 5.0


def pct(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    k = (len(xs) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 3)


def parse_cores(spec: str | None) -> list[int] | None:
    if not spec:
        return None
    out: list[int] = []
    for part in spec.split(","):
        if "-" in part:
            a, b = part.split("-")
            out.extend(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return out


def cpu_name() -> str:
    try:
        if sys.platform == "win32":
            import winreg

            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            return str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


def machine(cores: list[int] | None) -> dict:
    info = {"host_os": platform.platform(), "cpu": cpu_name(),
            "physical_cores": psutil.cpu_count(False), "logical_cpus": psutil.cpu_count(),
            "ram_gb": round(psutil.virtual_memory().total / 2**30, 1), "engine_cores": cores or "all"}
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=10)
        if out.returncode == 0:
            info["gpu"] = out.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return info


# --------------------------------------------------------------------------- engine process tree
class EngineTree:
    def __init__(self, proc: subprocess.Popen, cores: list[int] | None):
        self.proc = proc
        self.cores = cores
        self.cache: dict[int, psutil.Process] = {}

    def procs(self) -> list[psutil.Process]:
        try:
            root = psutil.Process(self.proc.pid)
            ps = [root] + root.children(recursive=True)
        except psutil.NoSuchProcess:
            return []
        out = []
        for p in ps:
            if p.pid not in self.cache:
                self.cache[p.pid] = p
                p.cpu_percent(None)            # prime the counter
                if self.cores:
                    try:
                        p.cpu_affinity(self.cores)
                    except (psutil.Error, AttributeError):
                        pass
            out.append(self.cache[p.pid])
        return out

    def sample(self) -> tuple[float, float]:
        cpu = mem = 0.0
        for p in self.procs():
            try:
                cpu += p.cpu_percent(None)
                mi = p.memory_info()
                mem += getattr(mi, "private", None) or mi.rss
            except psutil.Error:
                pass
        return cpu / 100.0, mem / 2**20


def start_engine(profile: str, cores: list[int] | None, log_path: Path) -> subprocess.Popen:
    log = open(log_path, "w")
    cmd = [sys.executable, "-m", "engine", "--device", profile]
    if cores and shutil.which("taskset"):
        cmd = ["taskset", "-c", ",".join(map(str, cores))] + cmd
    elif cores:
        # no taskset (Windows): pin the interpreter itself before any engine code runs; every process
        # the engine starts inherits the mask, and the recogniser pool is sized to it
        cmd = [sys.executable, "-c",
               "import psutil, runpy, sys; psutil.Process().cpu_affinity(%r); "
               "sys.argv = ['engine', '--device', %r]; runpy.run_module('engine', run_name='__main__', alter_sys=True)"
               % (cores, profile)]
    p = subprocess.Popen(cmd, cwd=ROOT / "backend", stdout=log, stderr=subprocess.STDOUT)
    t0 = time.time()
    while True:
        st = bus.engine_status()
        if st and st.get("online"):
            try:   # on Windows a venv's python.exe is a launcher: the engine is its child
                ours = {p.pid} | {c.pid for c in psutil.Process(p.pid).children(recursive=True)}
            except psutil.NoSuchProcess:
                ours = {p.pid}
            if st.get("pid") in ours:
                return p
        if p.poll() is not None:
            fail(f"the engine exited with {p.returncode}; see {log_path}")
        if time.time() - t0 > 240:
            fail("the engine did not come up in 240 s")
        time.sleep(1)


def stop_tree(p: subprocess.Popen) -> None:
    try:
        kids = psutil.Process(p.pid).children(recursive=True)
    except psutil.NoSuchProcess:
        kids = []
    p.terminate()
    try:
        p.wait(20)
    except subprocess.TimeoutExpired:
        p.kill()
    _, alive = psutil.wait_procs(kids, timeout=10)
    for k in alive:
        k.kill()


# --------------------------------------------------------------------------- cameras + streams
class Cameras:
    def __init__(self, api, host: str, token: str):
        self.api = api
        self.host = host
        self.token = token
        self.load: dict[int, int] = {}        # sim number -> camera id
        self.paused: list[int] = []           # other cameras we disabled

    def prepare(self, n_max: int) -> None:
        items = self.api.get("/api/cameras").json()["items"]
        by_name = {c["name"]: c for c in items}
        for c in items:
            if c["enabled"] and not c["name"].startswith("Load sim "):
                self.api.patch(f"/api/cameras/{c['id']}", json={"enabled": False})
                self.paused.append(c["id"])
        if self.paused:
            say(f"disabled other cameras for the run: {self.paused}")
        for i in range(n_max):
            sim = FIRST_SIM + i
            name = f"Load sim {sim}"
            body = {"main_url": with_credentials(f"rtsp://{self.host}/sim{sim}", "engine", self.token),
                    "sub_url": with_credentials(f"rtsp://{self.host}/sim{sim}_sub", "engine", self.token),
                    "direction": "both", "enabled": False}
            if name in by_name:
                r = self.api.patch(f"/api/cameras/{by_name[name]['id']}", json=body)
                cid = by_name[name]["id"]
            else:
                r = self.api.post("/api/cameras", json={**body, "name": name, "location": "load test"})
                cid = r.json().get("id")
            if r.status_code != 200:
                fail(f"camera {name}: HTTP {r.status_code} {r.text[:200]}")
            self.load[sim] = cid

    def enable(self, n: int) -> list[int]:
        on = []
        for i, (sim, cid) in enumerate(sorted(self.load.items())):
            self.api.patch(f"/api/cameras/{cid}", json={"enabled": i < n})
            if i < n:
                on.append(cid)
        return on

    def restore(self) -> None:
        for cid in self.load.values():
            self.api.patch(f"/api/cameras/{cid}", json={"enabled": False})
        for cid in self.paused:
            self.api.patch(f"/api/cameras/{cid}", json={"enabled": True})


def start_streams(n: int, stagger: float, log_path: Path) -> subprocess.Popen:
    log = open(log_path, "w")
    return subprocess.Popen([sys.executable, str(ROOT / "bench" / "sim_cameras.py"), "--first", str(FIRST_SIM),
                             "--count", str(n), "--stagger", f"{stagger:.2f}"], cwd=ROOT, stdout=log, stderr=log)


# --------------------------------------------------------------------------- scoring
def score(rows: list[tuple], cam_sim: dict[int, int], truth: dict, state: dict, enrolled: set[int],
          t_from: float, t_to: float) -> dict:
    clip_s = truth["seconds"]
    passes = truth["passes"]
    by_pass: dict[tuple, list] = defaultdict(list)
    stray = 0
    for cid, decision, code, first, decided, used in rows:
        st = state.get(f"sim{cam_sim[cid]}")
        if not st:
            stray += 1
            continue
        span = st.get("duration_s") or clip_s
        k, pos = divmod(first - st["t0"], span)
        hit = next((i for i, p in enumerate(passes) if p["t_start"] - 0.6 <= pos <= p["t_end"] + 0.6), None)
        if hit is None:
            stray += 1
            continue
        by_pass[(cid, int(k), hit)].append((decision, code, decided - first, used))
    # passes that started and ended inside the window (so the engine had the whole pass)
    expected = 0
    for cid, sim in cam_sim.items():
        st = state.get(f"sim{sim}")
        if not st:
            continue
        span = st.get("duration_s") or clip_s
        k0 = int((t_from - st["t0"]) // span) - 1
        k1 = int((t_to - st["t0"]) // span) + 1
        for k in range(k0, k1 + 1):
            for p in passes:
                s = st["t0"] + k * span + p["t_start"]
                e = st["t0"] + k * span + p["t_end"]
                if s >= t_from and e + 3 <= t_to:
                    expected += 1
    seen_in_window = 0
    tti, tti_unknown, correct, false_acc, false_rej, unknown_ok = [], [], 0, 0, 0, 0
    for (cid, k, i), evs in by_pass.items():
        st = state[f"sim{cam_sim[cid]}"]
        span = st.get("duration_s") or clip_s
        s = st["t0"] + k * span + passes[i]["t_start"]
        e = st["t0"] + k * span + passes[i]["t_end"]
        if not (s >= t_from and e + 3 <= t_to):
            continue
        seen_in_window += 1
        decision, code, t, used = evs[0]
        person = passes[i]["person"]
        if person in enrolled:
            if decision == "recognized" and code == f"SIM{person}":
                correct += 1
                tti.append(t)          # time to first ID: an enrolled person identified
            elif decision == "recognized":
                false_acc += 1
            else:
                false_rej += 1
        elif decision == "recognized":
            false_acc += 1
        else:
            unknown_ok += 1
            tti_unknown.append(t)  # decided 'unknown' once the embedding cap is reached
    return {"events": len(rows), "passes_expected": expected, "passes_seen": seen_in_window,
            "recall": round(seen_in_window / expected, 4) if expected else None,
            "known_correct": correct, "false_accepts": false_acc, "false_rejects": false_rej,
            "unknown_correct": unknown_ok, "stray_events": stray,
            "ttfi_s": {"p50": pct(tti, 50), "p95": pct(tti, 95), "max": pct(tti, 100), "n": len(tti)},
            "unknown_decision_s": {"p50": pct(tti_unknown, 50), "p95": pct(tti_unknown, 95), "n": len(tti_unknown)}}


def longest_backlog_s(samples: list[dict], at_least: int = 2) -> float:
    """Longest stretch with >= at_least crops waiting (2 s resolution): how long a burst takes to drain."""
    best = run = 0.0
    prev_t = None
    for s in samples:
        if s["queue"] >= at_least:
            run += (s["t"] - prev_t) if prev_t is not None else 2.0
            best = max(best, run)
        else:
            run = 0.0
        prev_t = s["t"]
    return round(best, 1)


def queue_growing(samples: list[dict]) -> bool:
    """Depth rose in each of 6 consecutive 10 s buckets (medians) and ended >= 5."""
    if not samples:
        return False
    t0 = samples[0]["t"]
    buckets: dict[int, list[int]] = defaultdict(list)
    for s in samples:
        buckets[int((s["t"] - t0) // 10)].append(s["queue"])
    med = [statistics.median(buckets[b]) for b in sorted(buckets)]
    for i in range(len(med) - 5):
        w = med[i:i + 6]
        if all(b > a for a, b in zip(w, w[1:])) and w[-1] >= 5:
            return True
    return False


# --------------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", choices=("cpu", "gpu"), required=True)
    ap.add_argument("--steps", default="1,2,4,5,6,8")
    ap.add_argument("--minutes", type=float, default=10.0, help="measured minutes per step (the build prompt asks for 10)")
    ap.add_argument("--warmup", type=float, default=40.0, help="seconds after enabling cameras before measuring")
    ap.add_argument("--scenario", choices=("staggered", "shift_change"), default="staggered")
    ap.add_argument("--cores", default=None, help="pin the engine to these CPUs, e.g. 0-3 (like taskset -c)")
    ap.add_argument("--sim-cores", default=None, help="pin the simulated cameras' publishers to these CPUs")
    ap.add_argument("--tag", default=None, help="suffix for the result file, e.g. cores4")
    ap.add_argument("--no-summary", action="store_true", help="do not merge into bench/results/summary.json")
    a = ap.parse_args()

    steps = [int(x) for x in a.steps.split(",")]
    cores = parse_cores(a.cores)
    RESULTS.mkdir(parents=True, exist_ok=True)
    name = f"ramp_{a.profile}" + (f"_{a.scenario}" if a.scenario != "staggered" else "") + (f"_{a.tag}" if a.tag else "")
    # the status key outlives an engine by up to 10 s: wait that out, and ignore a status whose pid is gone
    t_wait = time.time()
    while True:
        st = bus.engine_status() or {}
        if not st.get("online") or not psutil.pid_exists(int(st.get("pid") or 0)):
            break
        if time.time() - t_wait > 15:
            fail("an engine is already running; stop it first (the ramp starts and measures its own)")
        time.sleep(1)
    cfg = get_config()
    host = cfg.mediamtx_rtsp.split("://", 1)[1].rstrip("/")
    token = cfg.engine_media_token or dotenv().get("ENGINE_MEDIA_TOKEN")
    truth = json.loads((ROOT / "bench/clips/sim_truth.json").read_text())
    target = TARGETS[a.profile]
    ttfi_target = target["ttfi_p95_shift_change_s" if a.scenario == "shift_change" else "ttfi_p95_staggered_s"]

    import psycopg

    with psycopg.connect(cfg.psycopg_dsn) as c:
        enrolled = {int(code[3:]) for (code,) in c.execute(
            "SELECT employee_code FROM employees WHERE employee_code ~ '^SIM[0-9]+$' AND status = 'active'").fetchall()}
    if not enrolled:
        say("no SIM<n> employees enrolled (bench/dev/seed_sim.py): identity numbers will all be 'unknown'")

    api = admin_session()
    cams = Cameras(api, host, token)
    out_steps: list[dict] = []
    engine = streams = None
    # one set of publishers for the whole ramp: staggered spreads the largest N over the clip
    n_max = max(steps)
    stagger = 0.0 if a.scenario == "shift_change" else truth["seconds"] / n_max
    try:
        cams.prepare(n_max)
        streams = start_streams(n_max, stagger, RESULTS / f"{name}_sim.log")
        sim_cores = parse_cores(a.sim_cores)
        if sim_cores:
            time.sleep(2)
            try:
                sp_ = psutil.Process(streams.pid)
                for proc in [sp_] + sp_.children(recursive=True):
                    proc.cpu_affinity(sim_cores)
            except psutil.Error as e:
                say(f"could not pin the publishers to {sim_cores}: {e}")
        engine = start_engine(a.profile, cores, RESULTS / f"{name}_engine.log")
        tree = EngineTree(engine, cores)
        tree.procs()
        say(f"engine up (pid {engine.pid}, profile {a.profile}, cores {cores or 'all'})")
        first = True
        for n in steps:
            on = cams.enable(n)
            cam_sim = {cid: sim for sim, cid in cams.load.items() if cid in on}
            warm = a.warmup + ((n_max - 1) * stagger if first else 0)
            first = False
            say(f"N={n}: cameras {on}; warm-up {warm:.0f} s, then {a.minutes:g} min")
            time.sleep(warm)
            samples: list[dict] = []
            stop = threading.Event()

            def sampler() -> None:
                tree.sample()
                while not stop.wait(2.0):
                    st = bus.engine_status() or {}
                    cpu, mem = tree.sample()
                    cs = st.get("cameras") or {}
                    samples.append({"t": time.time(), "queue": int(st.get("queue_depth") or 0), "cpu_cores": cpu,
                                    "mem_mb": mem, "gpu_util": (st.get("gpu") or {}).get("util_pct"),
                                    "cams": {int(k): {"state": v.get("state"), "fps_in": v.get("fps_in"),
                                                      "fps_proc": v.get("fps_proc"), "dropped": v.get("dropped_pct")}
                                             for k, v in cs.items() if int(k) in on}})

            t_from = time.time()
            th = threading.Thread(target=sampler, daemon=True)
            th.start()
            time.sleep(a.minutes * 60)
            stop.set()
            th.join()
            t_to = time.time()
            state = json.loads((ROOT / "bench/clips/sim_state.json").read_text())
            with psycopg.connect(cfg.psycopg_dsn) as c:
                rows = c.execute("""
                    SELECT e.camera_id, e.decision, m.employee_code, extract(epoch from e.first_seen_at)::float8,
                           extract(epoch from e.decided_at)::float8, e.embeds_used
                    FROM events e LEFT JOIN employees m ON m.id = e.employee_id
                    WHERE e.camera_id = ANY(%s) AND e.first_seen_at >= to_timestamp(%s) - interval '10 seconds'
                      AND e.decided_at < to_timestamp(%s) + interval '10 seconds' ORDER BY e.id""",
                                 (on, t_from, t_to)).fetchall()
            sc = score(rows, cam_sim, truth, state, enrolled, t_from, t_to)
            per_cam: dict[int, dict] = {}
            for cid in on:
                xs = [s["cams"].get(cid) for s in samples if s["cams"].get(cid)]
                live = [x for x in xs if x["state"] == "live"]
                per_cam[cid] = {"live_pct": round(100 * len(live) / len(xs), 1) if xs else 0.0,
                                "fps_in": round(statistics.mean(x["fps_in"] or 0 for x in xs), 2) if xs else None,
                                "fps_proc": round(statistics.mean(x["fps_proc"] or 0 for x in xs), 2) if xs else None,
                                "dropped_pct": round(statistics.mean(x["dropped"] or 0 for x in xs), 2) if xs else None}
            cpu = [s["cpu_cores"] for s in samples]
            mem = [s["mem_mb"] for s in samples]
            q = [s["queue"] for s in samples]
            gpu = [s["gpu_util"] for s in samples if s["gpu_util"] is not None]
            reasons = []
            if queue_growing(samples):
                reasons.append("queue kept growing for 60 s")
            if sc["ttfi_s"]["p95"] is not None and sc["ttfi_s"]["p95"] > ttfi_target:
                reasons.append(f"p95 time to first ID {sc['ttfi_s']['p95']} s > {ttfi_target} s")
            worst = max((v["dropped_pct"] or 0) for v in per_cam.values()) if per_cam else 0
            if worst > DROP_LIMIT_PCT:
                reasons.append(f"a camera dropped {worst}% of frames")
            not_live = [cid for cid, v in per_cam.items() if v["live_pct"] < 95]
            if not_live:
                reasons.append(f"cameras not live: {not_live}")
            step = {"n": n, "seconds": round(t_to - t_from), "samples": len(samples), **sc,
                    "engine_cpu_cores": {"avg": round(statistics.mean(cpu), 2) if cpu else None,
                                         "p95": pct(cpu, 95)},
                    "engine_private_mb": {"start": round(mem[0]) if mem else None, "end": round(mem[-1]) if mem else None,
                                          "max": round(max(mem)) if mem else None},
                    "queue": {"max": max(q) if q else None, "end": q[-1] if q else None,
                              "longest_backlog_s": longest_backlog_s(samples)},
                    "gpu_util_avg": round(statistics.mean(gpu), 1) if gpu else None,
                    "cameras": per_cam, "worst_dropped_pct": worst, "breaks": reasons, "ok": not reasons}
            out_steps.append(step)
            say(f"N={n}: p95 TTFI {sc['ttfi_s']['p95']} s, recall {sc['recall']}, cpu {step['engine_cpu_cores']['avg']} cores, "
                f"queue max {step['queue']['max']}, worst drop {worst}% -> {'OK' if not reasons else '; '.join(reasons)}")
            (RESULTS / f"{name}.json").write_text(json.dumps({"partial": True, "steps": out_steps}, indent=1))
    finally:
        if streams is not None:
            stop_tree(streams)
        if engine is not None:
            stop_tree(engine)
        cams.restore()

    knee = next((s for s in out_steps if not s["ok"]), None)
    at5 = next((s for s in out_steps if s["n"] == 5), None)

    def tgt(measured, limit, lower_is_better=True):
        if measured is None:
            return {"target": limit, "measured": None, "status": "not_measured"}
        ok = measured <= limit if lower_is_better else measured >= limit
        return {"target": limit, "measured": measured, "status": "pass" if ok else "fail"}

    targets = {
        "queue_drain_s (5 cameras; longest backlog >= 2 crops)": tgt(at5["queue"]["longest_backlog_s"] if at5 else None,
                                                                     target["queue_drain_s"]),
        f"ttfi_p95_{a.scenario}_s (5 cameras)": tgt(at5["ttfi_s"]["p95"] if at5 else None, ttfi_target),
        "engine_cpu_cores_avg (5 cameras)": tgt(at5["engine_cpu_cores"]["avg"] if at5 else None, target["engine_cpu_cores_avg"]),
        "pass_recall_sim (5 cameras; simulated clip, not ground truth)": tgt(at5["recall"] if at5 else None, target["recall"], False),
        "false_accepts_sim (5 cameras)": tgt(at5["false_accepts"] if at5 else None, 0),
    }
    result = {
        "profile": a.profile, "scenario": a.scenario, "sim_cores": a.sim_cores, "minutes_per_step": a.minutes, "warmup_s": a.warmup,
        "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "machine": machine(cores),
        "knee": knee["n"] if knee else None,
        "knee_reason": "; ".join(knee["breaks"]) if knee else f"not reached up to N={max(steps)}",
        "targets": targets, "steps": out_steps,
        "note": ("short ramp: fewer minutes per step than the 10 the build prompt asks for" if a.minutes < 10 else ""),
    }
    (RESULTS / f"{name}.json").write_text(json.dumps(result, indent=1))
    if not a.no_summary:
        sp = RESULTS / "summary.json"
        summary = json.loads(sp.read_text()) if sp.exists() else {}
        key = a.profile if not a.tag and a.scenario == "staggered" else f"{a.profile}_{a.scenario}" + (f"_{a.tag}" if a.tag else "")
        summary[key] = {k: v for k, v in result.items() if k != "steps"} | {
            "steps": [{k: s[k] for k in ("n", "ok", "breaks", "ttfi_s", "unknown_decision_s", "recall", "engine_cpu_cores", "queue",
                                         "worst_dropped_pct", "gpu_util_avg", "engine_private_mb")} for s in out_steps],
            "file": f"bench/results/{name}.json"}
        sp.write_text(json.dumps(summary, indent=1))
    say(f"knee: {result['knee']} ({result['knee_reason']}); written bench/results/{name}.json")
    print("LOADTEST_DONE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
