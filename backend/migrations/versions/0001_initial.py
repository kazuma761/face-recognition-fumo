"""Initial schema, change-notification triggers and settings defaults.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-14
"""
from __future__ import annotations

import json

from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = r"""
CREATE EXTENSION IF NOT EXISTS vector;
-- pgcrypto ships with pgvector/pgvector:pg16. gen_random_uuid() is core since PG13, so a dev
-- Postgres without contrib modules (pgserver bundle) still works.
DO $$ BEGIN
  CREATE EXTENSION IF NOT EXISTS pgcrypto;
EXCEPTION WHEN OTHERS THEN
  RAISE NOTICE 'pgcrypto not available; using built-in gen_random_uuid()';
END $$;

CREATE TABLE users (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email text UNIQUE NOT NULL,
  password_hash text NOT NULL,
  role text NOT NULL CHECK (role IN ('admin','viewer')),
  created_at timestamptz NOT NULL DEFAULT now(),
  last_login_at timestamptz
);

CREATE TABLE departments (id serial PRIMARY KEY, name text UNIQUE NOT NULL);

CREATE TABLE shifts (
  id serial PRIMARY KEY,
  name text UNIQUE NOT NULL,
  start_time time NOT NULL,
  end_time time NOT NULL,              -- earlier than start_time = night shift
  grace_minutes int NOT NULL DEFAULT 10
);

CREATE TABLE employees (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  employee_code text UNIQUE NOT NULL,
  full_name text NOT NULL,
  email text UNIQUE,
  phone text,
  department_id int REFERENCES departments(id),
  designation text,
  shift_id int REFERENCES shifts(id),
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','inactive')),
  profile_photo text,
  notes text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE face_templates (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  employee_id uuid NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
  model_name text NOT NULL,                 -- e.g. 'w600k_r50'
  embedding vector(512) NOT NULL,           -- L2-normalised
  source text NOT NULL CHECK (source IN ('upload','webcam','camera','unknown_assigned','auto')),
  quality real NOT NULL,
  image_path text NOT NULL,                 -- original photo
  crop_path text NOT NULL,                  -- aligned 112x112, used to re-embed with another model
  is_active boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX face_templates_employee ON face_templates(employee_id);
CREATE INDEX face_templates_hnsw ON face_templates USING hnsw (embedding vector_cosine_ops);

CREATE TABLE cameras (
  id serial PRIMARY KEY,
  name text UNIQUE NOT NULL,
  location text,
  main_url_enc bytea NOT NULL,              -- Fernet-encrypted RTSP URL
  sub_url_enc bytea,
  direction text NOT NULL DEFAULT 'in' CHECK (direction IN ('in','out','both')),
  roi jsonb,                                -- polygon, coordinates 0..1
  enabled boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE events (                       -- one row per person per pass, never per frame
  id bigserial PRIMARY KEY,
  camera_id int NOT NULL REFERENCES cameras(id),
  employee_id uuid REFERENCES employees(id) ON DELETE SET NULL,
  decision text NOT NULL CHECK (decision IN ('recognized','unknown')),
  score real,
  track_key text NOT NULL,
  first_seen_at timestamptz NOT NULL,
  decided_at timestamptz NOT NULL,
  embeds_used smallint NOT NULL,
  snapshot_path text,
  is_duplicate boolean NOT NULL DEFAULT false
);
CREATE INDEX events_time ON events(decided_at DESC);
CREATE INDEX events_employee_time ON events(employee_id, decided_at DESC);
CREATE INDEX events_camera_time ON events(camera_id, decided_at DESC);

CREATE TABLE attendance_days (
  employee_id uuid NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
  work_date date NOT NULL,
  first_in_at timestamptz,
  last_out_at timestamptz,
  first_camera_id int REFERENCES cameras(id),
  last_camera_id int REFERENCES cameras(id),
  status text NOT NULL DEFAULT 'present' CHECK (status IN ('present','late','manual')),
  PRIMARY KEY (employee_id, work_date)
);

CREATE TABLE unknown_faces (
  id bigserial PRIMARY KEY,
  event_id bigint REFERENCES events(id) ON DELETE CASCADE,
  camera_id int NOT NULL REFERENCES cameras(id),
  cluster_id bigint,                        -- same unknown person seen again
  model_name text NOT NULL,
  embedding vector(512) NOT NULL,
  crop_path text NOT NULL,
  quality real NOT NULL,
  seen_at timestamptz NOT NULL,
  status text NOT NULL DEFAULT 'new' CHECK (status IN ('new','assigned','dismissed'))
);
CREATE INDEX unknown_faces_hnsw ON unknown_faces USING hnsw (embedding vector_cosine_ops);
CREATE INDEX unknown_faces_time ON unknown_faces(seen_at DESC);
CREATE INDEX unknown_faces_cluster ON unknown_faces(cluster_id);

CREATE TABLE settings (
  key text PRIMARY KEY,
  value jsonb NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  updated_by uuid REFERENCES users(id)
);

CREATE TABLE audit_log (
  id bigserial PRIMARY KEY,
  user_id uuid REFERENCES users(id),
  action text NOT NULL,                     -- 'employee.create', 'face.delete', 'camera.update', ...
  target text,
  detail jsonb,
  at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_log_time ON audit_log(at DESC);
CREATE INDEX audit_log_target ON audit_log(target);

-- ---------------------------------------------------------------- change notifications

CREATE FUNCTION notify_gallery() RETURNS trigger AS $$
DECLARE r record;
BEGIN
  IF TG_OP = 'DELETE' THEN r := OLD; ELSE r := NEW; END IF;
  PERFORM pg_notify('gallery_changed',
    json_build_object('op', TG_OP, 'template_id', r.id, 'employee_id', r.employee_id)::text);
  RETURN NULL;
END $$ LANGUAGE plpgsql;

CREATE TRIGGER face_templates_notify AFTER INSERT OR UPDATE OR DELETE ON face_templates
  FOR EACH ROW EXECUTE FUNCTION notify_gallery();

CREATE FUNCTION notify_employee_status() RETURNS trigger AS $$
BEGIN
  IF NEW.status IS DISTINCT FROM OLD.status THEN
    PERFORM pg_notify('gallery_changed',
      json_build_object('op', 'EMPLOYEE', 'employee_id', NEW.id, 'status', NEW.status)::text);
  END IF;
  RETURN NULL;
END $$ LANGUAGE plpgsql;

CREATE TRIGGER employees_status_notify AFTER UPDATE OF status ON employees
  FOR EACH ROW EXECUTE FUNCTION notify_employee_status();

CREATE FUNCTION notify_cameras() RETURNS trigger AS $$
DECLARE r record;
BEGIN
  IF TG_OP = 'DELETE' THEN r := OLD; ELSE r := NEW; END IF;
  PERFORM pg_notify('cameras_changed', json_build_object('op', TG_OP, 'camera_id', r.id)::text);
  RETURN NULL;
END $$ LANGUAGE plpgsql;

CREATE TRIGGER cameras_notify AFTER INSERT OR UPDATE OR DELETE ON cameras
  FOR EACH ROW EXECUTE FUNCTION notify_cameras();

CREATE FUNCTION notify_settings() RETURNS trigger AS $$
BEGIN
  PERFORM pg_notify('settings_changed', json_build_object('key', NEW.key)::text);
  RETURN NULL;
END $$ LANGUAGE plpgsql;

CREATE TRIGGER settings_notify AFTER INSERT OR UPDATE ON settings
  FOR EACH ROW EXECUTE FUNCTION notify_settings();
"""

DOWN = """
DROP TABLE IF EXISTS audit_log, settings, unknown_faces, attendance_days, events, cameras,
  face_templates, employees, shifts, departments, users CASCADE;
DROP FUNCTION IF EXISTS notify_gallery, notify_employee_status, notify_cameras, notify_settings;
"""


def upgrade() -> None:
    op.execute(SCHEMA)
    from app.settings_schema import defaults

    conn = op.get_bind()
    for key, value in defaults().items():
        conn.exec_driver_sql(
            "INSERT INTO settings (key, value) VALUES (%s, %s::jsonb) ON CONFLICT (key) DO NOTHING",
            (key, json.dumps(value)),
        )


def downgrade() -> None:
    op.execute(DOWN)
