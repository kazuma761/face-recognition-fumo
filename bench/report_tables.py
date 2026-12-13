"""Markdown tables for REPORT.md from bench/results/*.json.

    python bench/report_tables.py > bench/results/tables.md

One table per ramp file (ramp_<profile>[_<scenario>][_<tag>].json), then camera recovery.
Numbers are copied as measured; nothing is computed beyond rounding.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

RESULTS = Path(__file__).resolve().parent / "results"


def f(x, nd=2, unit=""):
    if x is None:
        return "-"
    if isinstance(x, float):
        x = round(x, nd)
    return f"{x}{unit}"


def ramp_table(path: Path) -> str:
    r = json.loads(path.read_text())
    if r.get("partial"):
        return f"### {path.name}\n\n(partial run: {len(r['steps'])} steps, no summary)\n"
    m = r["machine"]
    head = (f"### {path.stem}: {r['profile'].upper()} profile, {r['scenario']}\n\n"
            f"Measured {r['measured_at']} on {m.get('cpu')} ({m.get('physical_cores')} cores / {m.get('logical_cpus')} threads, "
            f"{m.get('ram_gb')} GB{', ' + m['gpu'] if m.get('gpu') else ''}); engine CPUs: {m.get('engine_cores')}; "
            f"{r['minutes_per_step']:g} min per step after {r['warmup_s']:g} s warm-up. "
            f"Knee: **{r['knee'] if r['knee'] is not None else 'not reached'}** ({r['knee_reason']}).\n\n")
    rows = ["| N | time to first ID p50 / p95 (s) | 'unknown' decided p95 (s) | passes seen / expected "
            "| enrolled: identified / missed | not enrolled: unknown / false accept "
            "| engine CPU avg / p95 (cores) | engine RAM (MB) | queue max / longest backlog (s) | worst drop % | GPU % | result |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for s in r["steps"]:
        t = s["ttfi_s"]
        u = s.get("unknown_decision_s") or {}
        cpu = s["engine_cpu_cores"]
        mem = s["engine_private_mb"]
        q = s["queue"]
        rows.append(f"| {s['n']} | {f(t['p50'])} / {f(t['p95'])} | {f(u.get('p95'))} | {s['passes_seen']} / {s['passes_expected']} "
                    f"| {s['known_correct']} / {s['false_rejects']} | {s['unknown_correct']} / {s['false_accepts']} "
                    f"| {f(cpu['avg'])} / {f(cpu['p95'])} "
                    f"| {f(mem['start'])} -> {f(mem['end'])} | {f(q['max'])} / {f(q.get('longest_backlog_s'))} "
                    f"| {f(s['worst_dropped_pct'], 1)} | {f(s.get('gpu_util_avg'), 0)} "
                    f"| {'ok' if s['ok'] else '; '.join(s['breaks'])} |")
    return head + "\n".join(rows) + "\n"


def recovery_table(path: Path) -> str:
    r = json.loads(path.read_text())
    rows = ["| outage (s) | noticed after (s) | live again after the stream returned (s) |", "|---|---|---|"]
    for x in r["rounds"]:
        rows.append(f"| {f(x['outage_s'], 0)} | {f(x['noticed_after_s'])} | {f(x['live_again_after_s'])} |")
    return (f"### Camera recovery ({r['engine_device']} engine, {r['measured_at']})\n\n"
            f"Max {r['max_live_again_s']} s against a target of {r['target_s']:g} s: **{r['status']}**. {r['note']}.\n\n"
            + "\n".join(rows) + "\n")


def main() -> int:
    out = []
    for p in sorted(RESULTS.glob("ramp_*.json")):
        if "smoke" in p.stem:
            continue
        out.append(ramp_table(p))
    rec = RESULTS / "camera_recovery.json"
    if rec.exists():
        out.append(recovery_table(rec))
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
