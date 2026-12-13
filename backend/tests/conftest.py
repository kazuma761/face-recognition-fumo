"""Test setup. Integration tests run against a separate database (``<db>_test`` on the same
server, created and migrated here) and a temporary DATA_DIR; Redis is replaced by fakeredis.
They are skipped when Postgres is not reachable."""
import os
import tempfile
from pathlib import Path

import numpy as np
import pytest

from app.config import Config, get_config

_base = Config()
TEST_DB_URL = os.environ.get("FA_TEST_DATABASE_URL") or _base.database_url.rsplit("/", 1)[0] + "/faceattend_test"
os.environ["DATABASE_URL"] = TEST_DB_URL
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="fa-test-data-"))
os.environ.setdefault("JWT_SECRET", "test-secret-" + "x" * 40)
if not _base.app_encryption_key:
    from cryptography.fernet import Fernet

    os.environ["APP_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
os.environ.setdefault("ENGINE_MEDIA_TOKEN", "test-media-token")
get_config.cache_clear()

BACKEND = Path(__file__).resolve().parents[1]


def rand_emb(rng, n=1):
    v = rng.standard_normal((n, 512)).astype(np.float32)
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def near(base, rng, noise=0.5):
    v = base + noise * rand_emb(rng)[0] / np.sqrt(1 + noise ** 2)
    return (v / np.linalg.norm(v)).astype(np.float32)


@pytest.fixture
def rng():
    return np.random.default_rng(7)


def _ensure_test_db() -> bool:
    if os.environ.get("FA_SKIP_DB") == "1":
        return False
    try:
        import psycopg

        admin = _base.psycopg_dsn.rsplit("/", 1)[0] + "/postgres"
        name = TEST_DB_URL.rsplit("/", 1)[1]
        with psycopg.connect(admin, autocommit=True, connect_timeout=3) as c:
            if not c.execute("SELECT 1 FROM pg_database WHERE datname=%s", (name,)).fetchone():
                c.execute(f'CREATE DATABASE "{name}"')
        from alembic import command
        from alembic.config import Config as AlembicConfig

        command.upgrade(AlembicConfig(str(BACKEND / "alembic.ini")), "head")
        return True
    except Exception as e:  # pragma: no cover
        print("integration DB unavailable:", e)
        return False


DB_OK = _ensure_test_db()
needs_db = pytest.mark.skipif(not DB_OK, reason="Postgres not reachable (start dev services or docker compose)")

TABLES = "audit_log, unknown_faces, attendance_days, events, face_templates, employees, cameras, shifts, departments, users"


@pytest.fixture
def clean_db():
    import psycopg

    with psycopg.connect(get_config().psycopg_dsn, autocommit=True) as c:
        c.execute(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")
        from app import settings_schema
        from psycopg.types.json import Jsonb

        for k, v in settings_schema.defaults().items():
            c.execute("UPDATE settings SET value=%s WHERE key=%s", (Jsonb(v), k))
    yield


@pytest.fixture
def fake_redis(monkeypatch):
    import fakeredis

    from app.services import bus

    srv = fakeredis.FakeServer()
    r = fakeredis.FakeRedis(server=srv, decode_responses=True)
    monkeypatch.setattr(bus, "_sync", r)
    return r


_FACES = None


def sample_faces() -> list[np.ndarray]:
    """One enrollment-sized photo per person in insightface's t1.jpg sample (6 people)."""
    global _FACES
    if _FACES is None:
        import cv2

        from facecore.analyze import FaceAnalyzer
        from facecore.models import model_path

        img = cv2.imread(str(model_path("sample_t1")))
        fa = FaceAnalyzer([], "det_10g", threads=2)
        # frontal faces only (enrollment refuses turned heads), left to right
        faces = sorted((f for f in fa.faces(img, embed=False) if f.quality.yaw <= 0.2), key=lambda f: f.box[0])
        out = []
        h, w = img.shape[:2]
        for f in faces:
            x1, y1, x2, y2 = f.box
            s = max(x2 - x1, y2 - y1)
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            a, b = int(max(0, cx - s * 0.95)), int(max(0, cy - s * 1.05))
            c, d = int(min(w, cx + s * 0.95)), int(min(h, cy + s * 1.1))
            crop = img[b:d, a:c]
            k = 360 / max(crop.shape[:2])
            out.append(cv2.resize(crop, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC))
        _FACES = out
    return _FACES
