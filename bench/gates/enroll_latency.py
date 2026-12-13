"""G7: a new face reaches the running engine within 1 s, and a removed one leaves within 1 s.

Adds a probe employee with one face template (random unit vector, for the engine's model) straight
in Postgres, then asks the engine (Redis request 'gallery') until it holds it; then deletes the
template and asks until it is gone. 5 rounds; the slowest round must be under 1 s each way.
Measured from just before COMMIT to the engine's answer (so it includes the request round trip).
"""
from __future__ import annotations

import time
import uuid

import numpy as np

from _common import bus, db, engine_up, fail, say

ROUNDS = 5
LIMIT_S = 1.0


def ask(emp: str) -> dict:
    r = bus.engine_request("gallery", {"employee_id": emp}, timeout=2.0)
    if r is None:
        fail("the engine did not answer the 'gallery' request")
    return r


def wait_for(emp: str, want: int, t0: float, limit: float = 5.0) -> tuple[float, float]:
    while True:
        r = ask(emp)
        now = time.time()
        if r["employee_templates"] == want:
            return now - t0, r["last_change"] - t0
        if now - t0 > limit:
            fail(f"engine still has {r['employee_templates']} template(s) for the probe after {limit} s")
        time.sleep(0.01)


def main() -> None:
    engine_up()
    model = ask(str(uuid.uuid4()))["model"]
    adds, removes = [], []
    with db() as conn:
        for i in range(ROUNDS):
            emp = uuid.uuid4()
            code = f"GATE-G7-{emp.hex[:8]}"
            v = np.random.default_rng(i).standard_normal(512).astype(np.float32)
            v /= np.linalg.norm(v)
            vec = "[" + ",".join(f"{x:.6f}" for x in v) + "]"
            with conn.cursor() as cur:
                cur.execute("INSERT INTO employees (id, employee_code, full_name, status) VALUES (%s, %s, %s, 'active')",
                            (emp, code, "Gate G7 probe"))
                cur.execute("INSERT INTO face_templates (employee_id, model_name, embedding, source, quality, image_path, crop_path)"
                            " VALUES (%s, %s, %s::vector, 'upload', 0.9, '', '') RETURNING id", (emp, model, vec))
                tid = cur.fetchone()[0]
            t0 = time.time()
            conn.commit()
            seen, applied = wait_for(str(emp), 1, t0)
            adds.append(seen)
            with conn.cursor() as cur:
                cur.execute("DELETE FROM face_templates WHERE id = %s", (tid,))
            t1 = time.time()
            conn.commit()
            gone, applied_rm = wait_for(str(emp), 0, t1)
            removes.append(gone)
            with conn.cursor() as cur:
                cur.execute("DELETE FROM employees WHERE id = %s", (emp,))
            conn.commit()
            say(f"round {i + 1}: add seen {seen * 1000:.0f} ms (applied {applied * 1000:.0f} ms), "
                f"remove seen {gone * 1000:.0f} ms (applied {applied_rm * 1000:.0f} ms)")
    say(f"model {model}; add max {max(adds) * 1000:.0f} ms, remove max {max(removes) * 1000:.0f} ms (limit {LIMIT_S * 1000:.0f} ms)")
    if max(adds) > LIMIT_S or max(removes) > LIMIT_S:
        fail("propagation slower than 1 s")
    print("ENROLL_PROPAGATION_OK")


if __name__ == "__main__":
    main()
