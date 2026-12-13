"""In-memory gallery: every active template of the engine's model, for active employees, as one
float32 matrix + row->employee map. Postgres NOTIFY gallery_changed keeps it current (< 1 s);
a full resync runs on every (re)connect and every 10 minutes. Live matching never queries Postgres.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass

import numpy as np

log = logging.getLogger("engine.gallery")

LOAD_ALL = """
SELECT t.id::text, t.employee_id::text, t.embedding::text, e.full_name, e.employee_code
FROM face_templates t JOIN employees e ON e.id = t.employee_id
WHERE t.model_name = %s AND t.is_active AND e.status = 'active'
"""
LOAD_ONE = """
SELECT t.id::text, t.employee_id::text, t.embedding::text, e.full_name, e.employee_code,
       t.is_active AND e.status = 'active' AND t.model_name = %s AS ok
FROM face_templates t JOIN employees e ON e.id = t.employee_id WHERE t.id = %s
"""
LOAD_EMP = LOAD_ALL.replace("WHERE t.model_name = %s", "WHERE t.model_name = %s AND t.employee_id = %s")


def parse_vec(s) -> np.ndarray:
    if isinstance(s, np.ndarray):
        return s.astype(np.float32)
    if isinstance(s, (list, tuple)):
        return np.asarray(s, np.float32)
    return np.asarray(json.loads(s), np.float32)


@dataclass(frozen=True)
class Snapshot:
    matrix: np.ndarray        # [T,512] rows sorted by employee
    emp_of_row: np.ndarray    # [T] employee index
    starts: np.ndarray        # reduceat starts per employee
    emp_ids: list[str]        # employee index -> id


@dataclass
class Match:
    employee_id: str | None
    score: float
    second_id: str | None
    second_score: float
    top: list[tuple[str, float]]


class Gallery:
    def __init__(self, model_name: str):
        self.model_name = model_name
        self._rows: dict[str, tuple[str, np.ndarray]] = {}    # template_id -> (employee_id, emb)
        self.names: dict[str, tuple[str, str]] = {}           # employee_id -> (name, code)
        self._lock = threading.Lock()
        self._snap: Snapshot | None = None
        self.version = 0
        self.last_change = 0.0
        self.last_resync = 0.0

    # ------------------------------------------------------------------ mutation
    def _rebuild(self) -> None:
        by_emp: dict[str, list[np.ndarray]] = {}
        for emp, e in self._rows.values():
            by_emp.setdefault(emp, []).append(e)
        emp_ids = sorted(by_emp)
        if not emp_ids:
            self._snap = Snapshot(np.zeros((0, 512), np.float32), np.zeros(0, np.int32),
                                  np.zeros(0, np.int64), [])
        else:
            mats, idx, starts, pos = [], [], [], 0
            for i, emp in enumerate(emp_ids):
                starts.append(pos)
                for e in by_emp[emp]:
                    mats.append(e)
                    idx.append(i)
                    pos += 1
            m = np.stack(mats).astype(np.float32)
            m /= np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-12)
            self._snap = Snapshot(np.ascontiguousarray(m), np.asarray(idx, np.int32),
                                  np.asarray(starts, np.int64), emp_ids)
        self.version += 1
        self.last_change = time.time()

    def replace_all(self, rows: list[tuple]) -> None:
        with self._lock:
            self._rows = {r[0]: (r[1], parse_vec(r[2])) for r in rows}
            self.names = {r[1]: (r[3], r[4]) for r in rows}
            self._rebuild()
            self.last_resync = time.time()

    def upsert(self, template_id: str, employee_id: str, emb, name: str = "", code: str = "") -> None:
        with self._lock:
            self._rows[template_id] = (employee_id, parse_vec(emb))
            if name or employee_id not in self.names:
                self.names[employee_id] = (name, code)
            self._rebuild()

    def remove_template(self, template_id: str) -> bool:
        with self._lock:
            if self._rows.pop(template_id, None) is None:
                return False
            self._rebuild()
            return True

    def remove_employee(self, employee_id: str) -> int:
        with self._lock:
            drop = [t for t, (emp, _) in self._rows.items() if emp == employee_id]
            for t in drop:
                del self._rows[t]
            if drop:
                self._rebuild()
            return len(drop)

    # ------------------------------------------------------------------ DB sync
    def resync(self, conn) -> int:
        rows = conn.execute(LOAD_ALL, (self.model_name,)).fetchall()
        self.replace_all(rows)
        log.info("gallery resync: %d templates, %d employees (%s)", len(rows), self.employees, self.model_name)
        return len(rows)

    def apply_notification(self, conn, payload: dict) -> str:
        """Apply one gallery_changed payload. Returns what happened (for logs/tests)."""
        op = payload.get("op")
        if op == "DELETE":
            return "removed" if self.remove_template(str(payload["template_id"])) else "noop"
        if op == "EMPLOYEE":
            emp = str(payload["employee_id"])
            if payload.get("status") != "active":
                return f"employee_removed:{self.remove_employee(emp)}"
            rows = conn.execute(LOAD_EMP, (self.model_name, emp)).fetchall()
            for r in rows:
                self.upsert(r[0], r[1], r[2], r[3], r[4])
            return f"employee_loaded:{len(rows)}"
        if op in ("INSERT", "UPDATE"):
            r = conn.execute(LOAD_ONE, (self.model_name, str(payload["template_id"]))).fetchone()
            if r is None or not r[5]:
                return "removed" if self.remove_template(str(payload["template_id"])) else "skipped"
            self.upsert(r[0], r[1], r[2], r[3], r[4])
            return "upserted"
        return "unknown_op"

    # ------------------------------------------------------------------ matching
    @property
    def size(self) -> int:
        s = self._snap
        return 0 if s is None else int(s.matrix.shape[0])

    @property
    def employees(self) -> int:
        s = self._snap
        return 0 if s is None else len(s.emp_ids)

    def contains_template(self, template_id: str) -> bool:
        return template_id in self._rows

    def describe(self, employee_id: str | None = None) -> dict:
        """What the engine holds now (answers the 'gallery' engine request)."""
        with self._lock:
            ids = [t for t, (emp, _) in self._rows.items() if emp == employee_id] if employee_id else []
            return {"model": self.model_name, "size": len(self._rows), "employee_templates": len(ids),
                    "template_ids": ids, "version": self.version, "last_change": self.last_change}

    def per_employee(self, embs: np.ndarray) -> tuple[np.ndarray, list[str]]:
        """[K,512] -> ([K,E] best score per employee (best template), employee ids)."""
        s = self._snap
        if s is None or s.matrix.shape[0] == 0:
            return np.zeros((len(embs), 0), np.float32), []
        scores = np.asarray(embs, np.float32) @ s.matrix.T          # one matrix multiply
        best = np.maximum.reduceat(scores, s.starts, axis=1)        # best template per employee
        return best, s.emp_ids

    def match(self, embs: np.ndarray, k: int = 5) -> list[Match]:
        embs = np.atleast_2d(embs)
        best, ids = self.per_employee(embs)
        out = []
        for row in best:
            if len(ids) == 0:
                out.append(Match(None, 0.0, None, 0.0, []))
                continue
            kk = min(k, len(ids))
            top_idx = np.argpartition(-row, kk - 1)[:kk]
            top_idx = top_idx[np.argsort(-row[top_idx])]
            top = [(ids[i], float(row[i])) for i in top_idx]
            sec = top[1] if len(top) > 1 else (None, 0.0)
            out.append(Match(top[0][0], top[0][1], sec[0], sec[1], top))
        return out

    def label(self, employee_id: str | None) -> str:
        if not employee_id:
            return ""
        return self.names.get(employee_id, ("", ""))[0] or employee_id[:8]
