from __future__ import annotations

import platform
import threading

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import get_config
from ..db.models import User
from ..db.session import get_db
from ..deps import audit, guard, require_admin
from ..services import bus, mediamtx, retention, storage

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/system/status", dependencies=[Depends(guard)])
def system_status(db: Session = Depends(get_db)):
    out: dict = {"engine": bus.engine_status()}
    try:
        out["database"] = {"ok": True,
                           "size_bytes": db.execute(text("SELECT pg_database_size(current_database())")).scalar(),
                           "version": db.execute(text("SHOW server_version")).scalar(),
                           "pgvector": db.execute(text("SELECT extversion FROM pg_extension WHERE extname='vector'")).scalar()}
    except Exception as e:
        out["database"] = {"ok": False, "error": str(e)[:200]}
    try:
        out["redis"] = {"ok": bool(bus.r().ping())}
    except Exception as e:
        out["redis"] = {"ok": False, "error": str(e)[:200]}
    out["mediamtx"] = {"ok": mediamtx.healthy()}
    du = storage.disk_usage()
    out["disk"] = du.pop("_disk")
    out["data_dirs"] = du
    import fastapi
    import onnxruntime

    out["versions"] = {"python": platform.python_version(), "fastapi": fastapi.__version__,
                       "onnxruntime_api": onnxruntime.__version__, "platform": platform.platform()}
    return out


@router.post("/system/resync")
def resync(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    n = bus.engine_command("resync")
    audit(db, user, "system.resync", None, {"receivers": n})
    db.commit()
    if not n:
        raise HTTPException(503, "engine is not running")
    return {"ok": True}


class ReembedIn(BaseModel):
    model: str = "w600k_mbf"


@router.post("/system/reembed")
def reembed_all(body: ReembedIn, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    from facecore.models import RECOGNIZERS

    if body.model not in RECOGNIZERS:
        raise HTTPException(422, f"model must be one of {RECOGNIZERS}")
    jid = bus.job_create("reembed")
    audit(db, user, "system.reembed", body.model, {"job": jid})
    db.commit()

    def work():
        from ..services.reembed import reembed

        bus.job_update(jid, state="running")
        try:
            rep = reembed(body.model, lambda d, t: bus.job_update(jid, progress=d, total=t))
            bus.job_update(jid, state="done", report=rep)
        except Exception as e:  # pragma: no cover
            bus.job_update(jid, state="error", error=str(e)[:500])

    threading.Thread(target=work, daemon=True, name=f"reembed-{jid}").start()
    return {"job_id": jid}


@router.post("/system/retention/run")
def retention_now(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    rep = retention.run_once()
    audit(db, user, "system.retention", None, rep)
    db.commit()
    return rep


@router.get("/system/backup", dependencies=[Depends(require_admin)])
def backup_command():
    cfg = get_config()
    url = cfg.psycopg_dsn
    from urllib.parse import urlparse

    u = urlparse(url)
    cmd = (f"PGPASSWORD=<from .env> pg_dump -h {u.hostname} -p {u.port or 5432} -U {u.username} "
           f"-d {u.path.lstrip('/')} -Fc -f faceattend_$(date +%F).dump")
    docker = ("docker compose exec -T postgres pg_dump -U faceattend -d faceattend -Fc "
              "> faceattend_$(date +%F).dump")
    return {"pg_dump": cmd, "docker": docker, "note": "Also back up data/ (photos, crops, snapshots)."}


@router.get("/jobs/{job_id}", dependencies=[Depends(guard)])
def job(job_id: str):
    j = bus.job_get(job_id)
    if j is None:
        raise HTTPException(404, "job not found")
    return j
