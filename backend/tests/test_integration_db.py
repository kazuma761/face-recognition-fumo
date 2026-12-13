"""Integration: triggers/NOTIFY -> gallery, event writing, attendance, duplicates, unknown clusters."""
import time
import uuid
from datetime import datetime, timedelta, timezone

import numpy as np
import psycopg
import pytest

from app.config import get_config
from app.security import encrypt, with_credentials
from engine.core import RecognitionCore, TrackState, vec_literal
from engine.decision import Verdict
from engine.gallery import Gallery

from .conftest import near, needs_db, rand_emb

pytestmark = needs_db
PROFILE = {"layout": "cpu", "max_queue": 500, "embeds": {"identified": 3, "unknown": 5}}


def conn():
    return psycopg.connect(get_config().psycopg_dsn, autocommit=True)


def mk_employee(c, code="E1", name="Asha", shift=True):
    sid = None
    if shift:
        sid = c.execute("INSERT INTO shifts (name, start_time, end_time, grace_minutes) VALUES (%s,'09:00','18:00',10) "
                        "ON CONFLICT (name) DO UPDATE SET name=excluded.name RETURNING id", ("General",)).fetchone()[0]
    return str(c.execute("INSERT INTO employees (employee_code, full_name, shift_id) VALUES (%s,%s,%s) RETURNING id",
                         (code, name, sid)).fetchone()[0])


def mk_camera(c, name="Gate", direction="in"):
    return c.execute("INSERT INTO cameras (name, main_url_enc, direction) VALUES (%s,%s,%s) RETURNING id",
                     (name, encrypt(with_credentials("rtsp://10.0.0.9/main", "u", "p")), direction)).fetchone()[0]


def mk_template(c, emp, emb, model="w600k_r50"):
    return str(c.execute(
        "INSERT INTO face_templates (employee_id, model_name, embedding, source, quality, image_path, crop_path) "
        "VALUES (%s,%s,%s::vector,'upload',0.9,'faces/x.jpg','crops/x.png') RETURNING id",
        (emp, model, vec_literal(emb))).fetchone()[0])


def test_notify_keeps_gallery_current(clean_db, rng):
    listen = conn()
    listen.execute("LISTEN gallery_changed")
    c = conn()
    g = Gallery("w600k_r50")
    g.resync(c)
    assert g.size == 0
    emp = mk_employee(c)
    e = rand_emb(rng)[0]
    t0 = time.perf_counter()
    tid = mk_template(c, emp, e)
    mk_template(c, emp, rand_emb(rng)[0], model="w600k_mbf")     # other model: ignored
    applied = []
    deadline = time.time() + 3
    while len(applied) < 2 and time.time() < deadline:
        for n in listen.notifies(timeout=0.5, stop_after=2):
            import json

            applied.append(g.apply_notification(c, json.loads(n.payload)))
    ms = (time.perf_counter() - t0) * 1000
    assert "upserted" in applied and g.size == 1 and g.contains_template(tid)
    assert ms < 1000, ms
    assert g.match(e)[0].employee_id == emp
    # employee made inactive -> gone from the gallery
    c.execute("UPDATE employees SET status='inactive' WHERE id=%s", (emp,))
    for n in listen.notifies(timeout=2, stop_after=1):
        import json

        g.apply_notification(c, json.loads(n.payload))
    assert g.size == 0
    # back to active -> loaded again; template delete -> removed
    c.execute("UPDATE employees SET status='active' WHERE id=%s", (emp,))
    for n in listen.notifies(timeout=2, stop_after=1):
        import json

        g.apply_notification(c, json.loads(n.payload))
    assert g.size == 1
    c.execute("DELETE FROM face_templates WHERE id=%s", (tid,))
    for n in listen.notifies(timeout=2, stop_after=1):
        import json

        g.apply_notification(c, json.loads(n.payload))
    assert g.size == 0


def make_core(c):
    core = RecognitionCore("w600k_r50", lambda crops: np.zeros((len(crops), 512), np.float32), PROFILE)
    core.load_settings(c)
    core.load_cameras(c)
    core.gallery.resync(c)
    return core


def track(cam, key, emp, score, first, decided, decision="recognized", emb=None):
    st = TrackState(cam, key, first, decided)
    st.verdict = Verdict(decision, emp, score, 2, "single" if emp else "cap")
    st.decided_at = decided
    st.best_quality = 0.8
    st.best_crop = np.full((112, 112, 3), 100, np.uint8)
    st.best_emb = emb
    return st


def test_recognized_event_attendance_and_duplicates(clean_db, rng):
    c = conn()
    emp = mk_employee(c)
    cam = mk_camera(c, direction="both")
    core = make_core(c)
    base = datetime(2026, 3, 2, 3, 20, tzinfo=timezone.utc).timestamp()   # 08:50 IST
    w = psycopg.connect(get_config().psycopg_dsn)
    e1 = core.write_event(w, track(cam, "1-a-1", emp, 0.7, base, base + 1))
    row = c.execute("SELECT first_in_at, last_out_at, status FROM attendance_days WHERE employee_id=%s", (emp,)).fetchone()
    assert row[0].timestamp() == base and row[1] is None and row[2] == "present"
    # same person 2 minutes later: duplicate, still updates last_out
    e2 = core.write_event(w, track(cam, "1-a-2", emp, 0.7, base + 120, base + 121))
    dup = dict(c.execute("SELECT id, is_duplicate FROM events").fetchall())
    assert dup[e1] is False and dup[e2] is True
    row = c.execute("SELECT first_in_at, last_out_at FROM attendance_days WHERE employee_id=%s", (emp,)).fetchone()
    assert row[1].timestamp() == base + 120
    assert core.stats["duplicates"] == 1
    # manual row is never changed by the engine
    c.execute("UPDATE attendance_days SET status='manual' WHERE employee_id=%s", (emp,))
    core.write_event(w, track(cam, "1-a-3", emp, 0.7, base + 4000, base + 4001))
    row = c.execute("SELECT last_out_at, status FROM attendance_days WHERE employee_id=%s", (emp,)).fetchone()
    assert row[0].timestamp() == base + 120 and row[1] == "manual"


def test_late_arrival(clean_db):
    c = conn()
    emp = mk_employee(c)
    cam = mk_camera(c)
    core = make_core(c)
    t = datetime(2026, 3, 3, 4, 0, tzinfo=timezone.utc).timestamp()      # 09:30 IST
    core.write_event(psycopg.connect(get_config().psycopg_dsn), track(cam, "1-b-1", emp, 0.8, t, t + 1))
    assert c.execute("SELECT status FROM attendance_days").fetchone()[0] == "late"


def test_unknown_clusters_and_assign(clean_db, rng):
    c = conn()
    cam = mk_camera(c)
    core = make_core(c)
    w = psycopg.connect(get_config().psycopg_dsn)
    now = time.time()
    a, b = rand_emb(rng, 2)
    ids = [core.write_event(w, track(cam, f"1-u-{i}", None, 0.3, now + i * 400, now + i * 400 + 1, "unknown", emb))
           for i, emb in enumerate([a, near(a, rng, 0.3), b])]
    rows = c.execute("SELECT event_id, cluster_id FROM unknown_faces ORDER BY id").fetchall()
    assert len(rows) == 3
    assert rows[0][1] == rows[1][1] != rows[2][1]
    # assign the first cluster to a new employee (dashboard flow)
    emp = mk_employee(c, "E7", "Ravi")
    from app.db.session import SessionLocal
    from engine.attendance import apply_assigned_events

    with SessionLocal() as db:
        n = apply_assigned_events(db, [ids[0], ids[1]], uuid.UUID(emp))
        db.commit()
    assert n == 2
    ev = c.execute("SELECT decision, employee_id FROM events WHERE id = ANY(%s)", ([ids[0], ids[1]],)).fetchall()
    assert all(d == "recognized" and str(e) == emp for d, e in ev)
    assert c.execute("SELECT count(*) FROM attendance_days WHERE employee_id=%s", (emp,)).fetchone()[0] >= 1
    _ = timedelta
