"""API flows with a real database, fakeredis and the real face models (CPU)."""
import cv2
import psycopg
import pytest
from fastapi.testclient import TestClient

from app.config import get_config
from app.security import hash_password

from .conftest import needs_db, sample_faces

pytestmark = needs_db


def jpg(img) -> bytes:
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes()


@pytest.fixture
def client(clean_db, fake_redis, monkeypatch):
    from app.api import auth as auth_api
    from app.main import app

    auth_api._limiter._hits.clear()
    with psycopg.connect(get_config().psycopg_dsn, autocommit=True) as c:
        for email, role in (("admin@test.local", "admin"), ("viewer@test.local", "viewer")):
            c.execute("INSERT INTO users (email, password_hash, role) VALUES (%s,%s,%s)",
                      (email, hash_password("pw-" + role), role))
    with TestClient(app) as tc:
        yield tc


def login(c, role="admin"):
    r = c.post("/api/auth/login", json={"email": f"{role}@test.local", "password": "pw-" + role})
    assert r.status_code == 200, r.text
    return r


def test_login_session_and_roles(client):
    assert client.get("/api/employees").status_code == 401
    assert client.post("/api/auth/login", json={"email": "admin@test.local", "password": "nope"}).status_code == 401
    r = login(client, "viewer")
    assert "fa_session" in r.cookies or "fa_session" in client.cookies
    assert "httponly" in r.headers.get("set-cookie", "").lower()
    assert client.get("/api/auth/me").json()["role"] == "viewer"
    assert client.get("/api/employees").status_code == 200
    assert client.post("/api/departments", json={"name": "Ops"}).status_code == 403
    client.post("/api/auth/logout")
    login(client, "admin")
    assert client.post("/api/departments", json={"name": "Ops"}).status_code in (200, 201)
    audit = psycopg.connect(get_config().psycopg_dsn).execute("SELECT count(*) FROM audit_log").fetchone()[0]
    assert audit >= 1


def test_login_rate_limit(client):
    codes = [client.post("/api/auth/login", json={"email": "x@test.local", "password": "bad"}).status_code
             for _ in range(7)]
    assert 429 in codes


def test_enroll_flow_checks_and_search(client):
    faces = sample_faces()
    assert len(faces) >= 3
    login(client)
    sh = client.post("/api/shifts", json={"name": "Day", "start_time": "09:00", "end_time": "18:00"}).json()
    a = client.post("/api/employees", json={"employee_code": "A1", "full_name": "Person A", "shift_id": sh["id"]}).json()
    b = client.post("/api/employees", json={"employee_code": "B1", "full_name": "Person B"}).json()

    # check endpoint: quality report for one photo
    chk = client.post("/api/enroll/check", files={"file": ("a.jpg", jpg(faces[0]), "image/jpeg")}).json()
    assert chk.get("ok") is True or not chk.get("problems"), chk

    flipped = cv2.flip(faces[0], 1)
    r = client.post(f"/api/employees/{a['id']}/faces",
                    files=[("files", ("a1.jpg", jpg(faces[0]), "image/jpeg")),
                           ("files", ("a2.jpg", jpg(flipped), "image/jpeg"))]).json()
    assert len(r["accepted"]) == 2, r
    templates = client.get(f"/api/employees/{a['id']}/faces").json()
    assert len(templates["enrolled"]) >= 2

    # a different person's photo on A's profile is refused (same-person check)
    r = client.post(f"/api/employees/{a['id']}/faces", files=[("files", ("x.jpg", jpg(faces[1]), "image/jpeg"))]).json()
    assert not r["accepted"] and r["rejected"], r

    r = client.post(f"/api/employees/{b['id']}/faces", files=[("files", ("b.jpg", jpg(faces[1]), "image/jpeg"))]).json()
    assert len(r["accepted"]) == 1, r

    # A's face on B's profile -> duplicate warning, needs confirmation
    r = client.post(f"/api/employees/{b['id']}/faces", files=[("files", ("dup.jpg", jpg(faces[0]), "image/jpeg"))]).json()
    assert not r["accepted"]

    # search by photo finds A first
    s = client.post("/api/search/face", files={"file": ("q.jpg", jpg(faces[0]), "image/jpeg")}).json()
    top = s["matches"][0]
    assert top["employee_id"] == a["id"], s

    emp = client.get(f"/api/employees/{a['id']}").json()
    assert emp["face_count"] >= 1
    # a photo with no face is rejected with a reason
    import numpy as np

    blank = np.full((400, 400, 3), 128, np.uint8)
    r = client.post(f"/api/employees/{a['id']}/faces", files=[("files", ("blank.jpg", jpg(blank), "image/jpeg"))]).json()
    assert not r["accepted"] and r["rejected"][0]["reasons"]


def test_camera_urls_encrypted_and_masked(client, monkeypatch):
    from app.services import mediamtx

    calls = []
    monkeypatch.setattr(mediamtx, "sync_camera", lambda *a, **k: calls.append(a))
    login(client)
    from app.security import with_credentials

    main = with_credentials("rtsp://10.1.1.5:554/101", "admin", "Sup3rSecret")
    subu = with_credentials("rtsp://10.1.1.5:554/102", "admin", "Sup3rSecret")
    r = client.post("/api/cameras", json={"name": "Gate", "main_url": main, "sub_url": subu, "direction": "in"})
    assert r.status_code in (200, 201), r.text
    assert "Sup3rSecret" not in r.text
    assert calls and "Sup3rSecret" in calls[0][1]          # the relay gets the real URL
    lst = client.get("/api/cameras").text
    assert "Sup3rSecret" not in lst
    raw = psycopg.connect(get_config().psycopg_dsn).execute("SELECT main_url_enc FROM cameras").fetchone()[0]
    assert b"Sup3rSecret" not in bytes(raw)


def test_settings_validation_and_secret_masking(client):
    login(client)
    rec = client.get("/api/settings/recognition").json()
    val = rec.get("value", rec)
    assert abs(val["accept_single"] - 0.60) < 1e-9
    val["accept_single"] = 0.62
    assert client.put("/api/settings/recognition", json=val).status_code == 200
    val["accept_single"] = 7
    assert client.put("/api/settings/recognition", json=val).status_code == 422
    n = client.get("/api/settings/notifications").json()
    nv = n.get("value", n)
    assert nv["enabled"] is False
    nv["smtp_password"] = "mail-secret-123"
    assert client.put("/api/settings/notifications", json=nv).status_code == 200
    assert "mail-secret-123" not in client.get("/api/settings/notifications").text
    raw = psycopg.connect(get_config().psycopg_dsn).execute("SELECT value::text FROM settings WHERE key='notifications'").fetchone()[0]
    assert "mail-secret-123" not in raw


def test_attendance_lists_absent_employees(client):
    login(client)
    client.post("/api/employees", json={"employee_code": "Z1", "full_name": "Zed"})
    r = client.get("/api/attendance", params={"date_from": "2026-03-02", "date_to": "2026-03-02"})
    assert r.status_code == 200, r.text
    body = r.json()
    items = body["items"] if isinstance(body, dict) else body
    assert any(i["status"] == "absent" for i in items)
    csv = client.get("/api/attendance", params={"date_from": "2026-03-02", "date_to": "2026-03-02", "format": "csv"})
    assert csv.status_code == 200 and "Zed" in csv.text
