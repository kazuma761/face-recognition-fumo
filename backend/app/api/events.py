from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, asc, desc, func, select
from sqlalchemy.orm import Session

from ..db.models import Camera, Employee, Event
from ..db.session import get_db
from ..deps import Paging, guard, page_out
from ..services import storage

router = APIRouter(prefix="/api/events", tags=["events"], dependencies=[Depends(guard)])


def event_out(e: Event, cam_name: str | None, emp: Employee | None) -> dict:
    return {
        "id": e.id, "camera_id": e.camera_id, "camera": cam_name,
        "employee_id": str(e.employee_id) if e.employee_id else None,
        "employee_name": emp.full_name if emp else None,
        "employee_code": emp.employee_code if emp else None,
        "decision": e.decision, "score": round(float(e.score), 4) if e.score is not None else None,
        "track_key": e.track_key, "first_seen_at": e.first_seen_at.isoformat(),
        "decided_at": e.decided_at.isoformat(), "embeds_used": e.embeds_used,
        "snapshot_url": storage.media_url(e.snapshot_path), "is_duplicate": e.is_duplicate,
        "time_to_id_s": round((e.decided_at - e.first_seen_at).total_seconds(), 3),
    }


@router.get("")
def list_events(p: Paging = Depends(), camera_id: int | None = None,
                employee_id: uuid.UUID | None = None, decision: str | None = Query(None, pattern="^(recognized|unknown)$"),
                since: datetime | None = None, until: datetime | None = None,
                include_duplicates: bool = True, limit: int | None = Query(None, ge=1, le=500),
                db: Session = Depends(get_db)):
    q = (select(Event, Camera.name, Employee).join(Camera, Camera.id == Event.camera_id)
         .outerjoin(Employee, Employee.id == Event.employee_id))
    conds = []
    if camera_id:
        conds.append(Event.camera_id == camera_id)
    if employee_id:
        conds.append(Event.employee_id == employee_id)
    if decision:
        conds.append(Event.decision == decision)
    if since:
        conds.append(Event.decided_at >= since)
    if until:
        conds.append(Event.decided_at < until)
    if not include_duplicates:
        conds.append(Event.is_duplicate.is_(False))
    if p.q:
        like = f"%{p.q}%"
        conds.append(Employee.full_name.ilike(like) | Employee.employee_code.ilike(like))
    if conds:
        q = q.where(and_(*conds))
    if limit:  # feed refetch: /api/events?limit=50
        p.page_size = limit
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    col = {"score": Event.score, "camera": Camera.name, "employee": Employee.full_name}.get(p.sort or "", Event.decided_at)
    q = q.order_by((asc if p.order == "asc" else desc)(col).nulls_last(), Event.id.desc())
    rows = db.execute(q.offset(p.offset).limit(p.page_size)).all()
    return page_out([event_out(e, cn, emp) for e, cn, emp in rows], total, p)


@router.get("/{event_id}")
def read_event(event_id: int, db: Session = Depends(get_db)):
    row = db.execute(select(Event, Camera.name, Employee).join(Camera, Camera.id == Event.camera_id)
                     .outerjoin(Employee, Employee.id == Event.employee_id).where(Event.id == event_id)).first()
    if not row:
        raise HTTPException(404, "event not found")
    return event_out(*row)
