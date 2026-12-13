from __future__ import annotations

import uuid

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from ..db.models import Camera, Employee, Event, UnknownFace, User
from ..db.session import get_db
from ..deps import Paging, audit, guard, page_out
from ..services import enrollment, storage

router = APIRouter(prefix="/api/unknowns", tags=["unknowns"], dependencies=[Depends(guard)])

CLUSTERS = """
SELECT coalesce(u.cluster_id, u.id) AS cluster_id, count(*) AS times_seen,
       min(u.seen_at) AS first_seen, max(u.seen_at) AS last_seen,
       array_agg(DISTINCT u.camera_id) AS camera_ids,
       (array_agg(u.id ORDER BY u.quality DESC))[1] AS best_id
FROM unknown_faces u
WHERE u.status = CAST(:status AS text)
  AND (CAST(:since AS timestamptz) IS NULL OR u.seen_at >= CAST(:since AS timestamptz))
  AND (CAST(:camera AS int) IS NULL OR u.camera_id = CAST(:camera AS int))
GROUP BY coalesce(u.cluster_id, u.id)
"""


def _cluster_rows(db: Session, cluster_id: int, status: str = "new") -> list[UnknownFace]:
    return db.execute(select(UnknownFace).where(
        (UnknownFace.cluster_id == cluster_id) | ((UnknownFace.cluster_id.is_(None)) & (UnknownFace.id == cluster_id)),
        UnknownFace.status == status).order_by(UnknownFace.quality.desc())).scalars().all()


SUGGEST_MIN = 0.30   # below this, ArcFace cosine similarity means "a different person": no hint


def suggestions(db: Session, emb, model: str, k: int = 3) -> list[dict]:
    near = enrollment.nearest_other(db, np.asarray(emb, np.float32), model, None, limit=k)
    return [s for s in near if s["score"] >= SUGGEST_MIN]


@router.get("")
def list_clusters(p: Paging = Depends(), status: str = Query("new", pattern="^(new|assigned|dismissed)$"),
                  camera_id: int | None = None, since: str | None = None, db: Session = Depends(get_db)):
    params = {"status": status, "since": since, "camera": camera_id}
    total = db.execute(text(f"SELECT count(*) FROM ({CLUSTERS}) x"), params).scalar_one()
    order = "ASC" if p.order == "asc" else "DESC"
    col = {"times_seen": "times_seen", "first_seen": "first_seen"}.get(p.sort or "", "last_seen")
    rows = db.execute(text(f"{CLUSTERS} ORDER BY {col} {order} LIMIT :lim OFFSET :off"),
                      {**params, "lim": p.page_size, "off": p.offset}).all()
    cams = dict(db.execute(select(Camera.id, Camera.name)).all())
    items = []
    for r in rows:
        best = db.get(UnknownFace, r.best_id)
        sugg = suggestions(db, best.embedding, best.model_name) if best is not None else []
        items.append({
            "cluster_id": r.cluster_id, "times_seen": r.times_seen,
            "first_seen": r.first_seen.isoformat(), "last_seen": r.last_seen.isoformat(),
            "cameras": [{"id": c, "name": cams.get(c)} for c in (r.camera_ids or [])],
            "best_crop_url": storage.media_url(best.crop_path) if best else None,
            "best_quality": round(float(best.quality), 3) if best else None,
            "suggestions": sugg,
        })
    return page_out(items, total, p)


@router.get("/{cluster_id}")
def cluster_detail(cluster_id: int, db: Session = Depends(get_db)):
    rows = db.execute(select(UnknownFace).where(
        (UnknownFace.cluster_id == cluster_id) | ((UnknownFace.cluster_id.is_(None)) & (UnknownFace.id == cluster_id))
    ).order_by(UnknownFace.seen_at.desc()).limit(200)).scalars().all()
    if not rows:
        raise HTTPException(404, "cluster not found")
    return {"cluster_id": cluster_id, "faces": [
        {"id": u.id, "event_id": u.event_id, "camera_id": u.camera_id, "seen_at": u.seen_at.isoformat(),
         "quality": round(float(u.quality), 3), "status": u.status, "crop_url": storage.media_url(u.crop_path)}
        for u in rows]}


class AssignIn(BaseModel):
    employee_id: uuid.UUID
    max_crops: int = Field(5, ge=1, le=10)
    update_events: bool = True
    confirm_duplicate: bool = True
    override_same_person: bool = False


@router.post("/{cluster_id}/assign")
def assign_cluster(cluster_id: int, body: AssignIn, db: Session = Depends(get_db), user: User = Depends(guard)):
    """Add the cluster's best crops to an employee as templates (source 'unknown_assigned')."""
    emp = db.get(Employee, body.employee_id)
    if emp is None:
        raise HTTPException(404, "employee not found")
    rows = _cluster_rows(db, cluster_id)
    if not rows:
        raise HTTPException(404, "cluster not found or already handled")
    cands = []
    for u in rows[: body.max_crops]:
        crop = storage.read_image(u.crop_path)
        if crop is not None:
            cands.append(enrollment.candidate_from_crop(db, f"unknown:{u.id}", crop, None, "unknown_assigned"))
    res = enrollment.enroll(db, emp, cands, confirm_duplicate=body.confirm_duplicate,
                            override_same_person=body.override_same_person)
    if not res.get("saved") and cands:
        return res
    ids = [u.id for u in rows]
    db.execute(update(UnknownFace).where(UnknownFace.id.in_(ids)).values(status="assigned"))
    n_events = 0
    if body.update_events:
        event_ids = [u.event_id for u in rows if u.event_id]
        if event_ids:
            from engine.attendance import apply_assigned_events

            n_events = apply_assigned_events(db, event_ids, emp.id)
    audit(db, user, "unknown.assign", str(emp.id), {"cluster_id": cluster_id, "faces": len(ids),
                                                     "templates": len(res.get("accepted", [])),
                                                     "events_updated": n_events})
    db.commit()
    res["events_updated"] = n_events
    return res


@router.post("/{cluster_id}/dismiss")
def dismiss_cluster(cluster_id: int, db: Session = Depends(get_db), user: User = Depends(guard)):
    rows = _cluster_rows(db, cluster_id)
    if not rows:
        raise HTTPException(404, "cluster not found or already handled")
    db.execute(update(UnknownFace).where(UnknownFace.id.in_([u.id for u in rows])).values(status="dismissed"))
    audit(db, user, "unknown.dismiss", str(cluster_id), {"faces": len(rows)})
    db.commit()
    return {"ok": True, "faces": len(rows)}


@router.get("/{cluster_id}/events")
def cluster_events(cluster_id: int, db: Session = Depends(get_db)):
    ids = [u.event_id for u in _cluster_rows(db, cluster_id) if u.event_id]
    if not ids:
        return []
    return [{"id": e.id, "camera_id": e.camera_id, "decided_at": e.decided_at.isoformat(),
             "snapshot_url": storage.media_url(e.snapshot_path)}
            for e in db.execute(select(Event).where(Event.id.in_(ids)).order_by(Event.decided_at.desc())).scalars()]
