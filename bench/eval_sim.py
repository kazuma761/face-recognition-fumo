"""Score engine events against the simulator's truth (synthetic clip; pipeline check only).

  python bench/eval_sim.py --since 2026-12-14T01:50:00+05:30 [--enrolled 0,1]

Lines each event up with bench/clips/sim_truth.json via sim_state.json (written by
sim_cameras.py) and reports, per pass: events (fragmentation), correct / wrong identity
(false accept), enrolled person left unknown (false reject), and time to identification.
Identical source photos make scores unrealistically high: real accuracy needs bench/gt clips.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def pct(xs, p):
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))], 3)


def main() -> int:
    import psycopg

    from app.config import get_config

    ap = argparse.ArgumentParser()
    ap.add_argument("--since", required=True, help="ISO time; only events after it")
    ap.add_argument("--until", default=None)
    ap.add_argument("--enrolled", default="0,1")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    truth = json.loads((ROOT / "bench/clips/sim_truth.json").read_text())
    state = json.loads((ROOT / "bench/clips/sim_state.json").read_text())
    enrolled = {int(x) for x in a.enrolled.split(",") if x.strip()}
    clip_s = truth["seconds"]
    since = datetime.fromisoformat(a.since)
    until = datetime.fromisoformat(a.until) if a.until else datetime.now(since.tzinfo)
    with psycopg.connect(get_config().psycopg_dsn) as c:
        rows = c.execute("""
            SELECT e.id, c.name, e.decision, m.employee_code, e.score, e.embeds_used,
                   extract(epoch from e.first_seen_at), extract(epoch from e.decided_at), e.is_duplicate
            FROM events e JOIN cameras c ON c.id = e.camera_id LEFT JOIN employees m ON m.id = e.employee_id
            WHERE e.decided_at >= %s AND e.decided_at < %s ORDER BY e.id""", (since, until)).fetchall()
    by_pass: dict[tuple, list] = defaultdict(list)
    stray = []
    for eid, cam, decision, code, score, used, first, decided, dup in rows:
        sim = "sim" + cam.split()[-1]
        st = state.get(sim)
        if not st:
            stray.append((eid, "no sim state"))
            continue
        span = st.get("duration_s") or clip_s
        k, pos = divmod(float(first) - st["t0"], span)
        hit = next((i for i, p in enumerate(truth["passes"]) if p["t_start"] - 0.6 <= pos <= p["t_end"] + 0.6), None)
        if hit is None:
            stray.append((eid, f"{sim} at {pos:.1f}s: nobody on screen"))
            continue
        by_pass[(sim, int(k), hit)].append({"id": eid, "decision": decision, "code": code, "score": float(score or 0),
                                            "used": used, "tti": float(decided) - float(first), "dup": dup})
    passes = len(by_pass)
    frag = sum(1 for evs in by_pass.values() if len(evs) > 1)
    correct = wrong = false_reject = unknown_ok = 0
    tti, used_known, used_unknown = [], [], []
    for (sim, k, i), evs in by_pass.items():
        person = truth["passes"][i]["person"]
        first = min(evs, key=lambda e: e["id"])
        if person in enrolled:
            if first["decision"] == "recognized" and first["code"] == f"SIM{person}":
                correct += 1
                tti.append(first["tti"])
                used_known.append(first["used"])
            elif first["decision"] == "recognized":
                wrong += 1
            else:
                false_reject += 1
        else:
            if first["decision"] == "recognized":
                wrong += 1
            else:
                unknown_ok += 1
                used_unknown.append(first["used"])
    known_passes = sum(1 for (s, k, i) in by_pass if truth["passes"][i]["person"] in enrolled)
    out = {"events": len(rows), "passes_seen": passes, "passes_with_extra_events": frag,
           "known_passes": known_passes, "identified_correctly": correct, "false_accepts": wrong,
           "false_rejects": false_reject, "unknown_passes_correct": unknown_ok,
           "time_to_id_s": {"p50": pct(tti, 50), "p95": pct(tti, 95), "max": pct(tti, 100)},
           "embeds_used_known_mean": round(sum(used_known) / len(used_known), 2) if used_known else None,
           "embeds_used_unknown_mean": round(sum(used_unknown) / len(used_unknown), 2) if used_unknown else None,
           "stray_events": len(stray), "stray_examples": stray[:5]}
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
