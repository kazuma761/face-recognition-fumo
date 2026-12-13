import numpy as np

from engine.gallery import Gallery

from .conftest import near, rand_emb


def test_empty_gallery_matches_nothing(rng):
    g = Gallery("w600k_r50")
    m = g.match(rand_emb(rng))[0]
    assert m.employee_id is None and m.score == 0


def test_best_template_per_employee(rng):
    g = Gallery("w600k_r50")
    a, b = rand_emb(rng, 2)
    g.upsert("t1", "emp-a", a, "Alice", "A1")
    g.upsert("t2", "emp-a", rand_emb(rng)[0], "Alice", "A1")
    g.upsert("t3", "emp-b", b, "Bob", "B1")
    assert g.size == 3 and g.employees == 2
    m = g.match(near(a, rng, 0.3))[0]
    assert m.employee_id == "emp-a" and m.score > 0.8
    assert m.second_id == "emp-b"
    assert g.label("emp-a") == "Alice"


def test_add_remove_template_and_employee(rng):
    g = Gallery("w600k_r50")
    a = rand_emb(rng)[0]
    g.upsert("t1", "emp-a", a)
    g.upsert("t2", "emp-a", a)
    v0 = g.version
    assert g.remove_template("t1") and g.size == 1 and g.version > v0
    assert not g.remove_template("missing")
    assert g.remove_employee("emp-a") == 1
    assert g.size == 0
    assert g.match(a)[0].employee_id is None


def test_replace_all_resync(rng):
    g = Gallery("w600k_r50")
    g.upsert("old", "emp-x", rand_emb(rng)[0])
    e = rand_emb(rng)[0]
    rows = [("t9", "emp-y", "[" + ",".join(map(str, e)) + "]", "Yan", "Y9")]
    g.replace_all(rows)
    assert g.size == 1 and not g.contains_template("old") and g.contains_template("t9")
    assert g.match(e)[0].employee_id == "emp-y"


class FakeConn:
    def __init__(self, rows):
        self.rows = rows
        self.last = None

    def execute(self, sql, params):
        self.last = (sql, params)
        return self

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


def test_apply_notifications(rng):
    g = Gallery("w600k_r50")
    e = rand_emb(rng)[0]
    lit = "[" + ",".join(map(str, e)) + "]"
    assert g.apply_notification(FakeConn([("t1", "emp", lit, "N", "C", True)]),
                                {"op": "INSERT", "template_id": "t1"}) == "upserted"
    assert g.size == 1
    # deactivated template -> removed
    assert g.apply_notification(FakeConn([("t1", "emp", lit, "N", "C", False)]),
                                {"op": "UPDATE", "template_id": "t1"}) == "removed"
    g.upsert("t1", "emp", e)
    assert g.apply_notification(FakeConn([]), {"op": "DELETE", "template_id": "t1"}) == "removed"
    g.upsert("t2", "emp", e)
    assert g.apply_notification(FakeConn([]), {"op": "EMPLOYEE", "employee_id": "emp", "status": "inactive"}) \
        == "employee_removed:1"
    assert g.apply_notification(FakeConn([("t2", "emp", lit, "N", "C")]),
                                {"op": "EMPLOYEE", "employee_id": "emp", "status": "active"}) == "employee_loaded:1"
    assert g.size == 1


def test_match_speed_1000_employees(rng):
    import time

    g = Gallery("w600k_r50")
    embs = rand_emb(rng, 5000)
    g.replace_all([(f"t{i}", f"e{i // 5}", embs[i].tolist(), "", "") for i in range(5000)])
    q = rand_emb(rng, 8)
    t0 = time.perf_counter()
    for _ in range(20):
        g.match(q)
    ms = (time.perf_counter() - t0) / 20 * 1000
    assert g.employees == 1000
    assert ms < 50, ms
