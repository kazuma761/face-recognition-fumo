from __future__ import annotations

import json
import uuid
from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import and_, asc, desc, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db.models import AttendanceDay, AuditLog, Employee, Event, FaceTemplate, User
from ..db.session import get_db
from ..deps import Paging, audit, guard, page_out
from ..services import enrollment, storage

router = APIRouter(prefix="/api/employees", tags=["employees"], dependencies=[Depends(guard)])


class EmployeeIn(BaseModel):
    employee_code: str = Field(min_length=1, max_length=64)
    full_name: str = Field(min_length=1, max_length=200)
    email: EmailStr | None = None
    phone: str | None = Field(None, max_length=40)
    department_id: int | None = None
    designation: str | None = Field(None, max_length=120)
    shift_id: int | None = None
    status: str = Field("active", pattern="^(active|inactive)$")
    notes: str | None = Field(None, max_length=2000)


class EmployeePatch(BaseModel):
    employee_code: str | None = Field(None, min_length=1, max_length=64)
    full_name: str | None = Field(None, min_length=1, max_length=200)
    email: EmailStr | None = None
    phone: str | None = None
    department_id: int | None = None
    designation: str | None = None
    shift_id: int | None = None
    status: str | None = Field(None, pattern="^(active|inactive)$")
    notes: str | None = None


def _face_count_sq():
    return (select(FaceTemplate.employee_id, func.count(func.distinct(FaceTemplate.crop_path)).label("n"))
            .where(FaceTemplate.is_active.is_(True), FaceTemplate.source != "auto")
            .group_by(FaceTemplate.employee_id).subquery())


def _last_seen_sq():
    return (select(Event.employee_id, func.max(Event.decided_at).label("last_seen"))
            .where(Event.employee_id.is_not(None)).group_by(Event.employee_id).subquery())


def employee_out(e: Employee, face_count: int | None = None, last_seen=None) -> dict:
    return {
        "id": str(e.id), "employee_code": e.employee_code, "full_name": e.full_name,
        "email": e.email, "phone": e.phone, "department_id": e.department_id,
        "department": e.department.name if e.department else None, "designation": e.designation,
        "shift_id": e.shift_id, "shift": e.shift.name if e.shift else None, "status": e.status,
        "profile_photo_url": storage.media_url(e.profile_photo), "notes": e.notes,
        "created_at": e.created_at.isoformat() if e.created_at else None,
        "updated_at": e.updated_at.isoformat() if e.updated_at else None,
        "face_count": face_count, "last_seen": last_seen.isoformat() if last_seen else None,
    }


SORTS = {"full_name": Employee.full_name, "employee_code": Employee.employee_code,
         "created_at": Employee.created_at, "status": Employee.status}


@router.get("")
def list_employees(p: Paging = Depends(), department_id: int | None = None,
                   shift_id: int | None = None, status: str | None = None,
                   needs_faces: bool = False, db: Session = Depends(get_db)):
    fc = _face_count_sq()
    ls = _last_seen_sq()
    q = (select(Employee, func.coalesce(fc.c.n, 0).label("face_count"), ls.c.last_seen)
         .outerjoin(fc, fc.c.employee_id == Employee.id)
         .outerjoin(ls, ls.c.employee_id == Employee.id))
    conds = []
    if p.q:
        like = f"%{p.q.strip()}%"
        conds.append(or_(Employee.full_name.ilike(like), Employee.employee_code.ilike(like),
                         Employee.email.ilike(like), Employee.designation.ilike(like)))
    if department_id:
        conds.append(Employee.department_id == department_id)
    if shift_id:
        conds.append(Employee.shift_id == shift_id)
    if status:
        conds.append(Employee.status == status)
    if needs_faces:
        conds.append(func.coalesce(fc.c.n, 0) < enrollment.MIN_TEMPLATES)
    if conds:
        q = q.where(and_(*conds))
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    sort_col = {"face_count": func.coalesce(fc.c.n, 0), "last_seen": ls.c.last_seen}.get(
        p.sort or "", SORTS.get(p.sort or "", Employee.created_at))
    direction = asc if p.order == "asc" else desc
    q = q.order_by(direction(sort_col).nulls_last(), Employee.employee_code).offset(p.offset).limit(p.page_size)
    items = [employee_out(e, n, seen) for e, n, seen in db.execute(q).unique().all()]
    return page_out(items, total, p)


@router.post("")
def create_employee(body: EmployeeIn, db: Session = Depends(get_db), user: User = Depends(guard)):
    e = Employee(**body.model_dump())
    db.add(e)
    try:
        db.flush()
    except IntegrityError as ex:
        db.rollback()
        msg = "employee code already exists" if "employee_code" in str(ex.orig) else "email already in use"
        raise HTTPException(409, msg)
    audit(db, user, "employee.create", str(e.id), {"code": e.employee_code, "name": e.full_name})
    db.commit()
    db.refresh(e)
    return employee_out(e, 0, None)


def get_employee(db: Session, emp_id: uuid.UUID) -> Employee:
    e = db.get(Employee, emp_id)
    if e is None:
        raise HTTPException(404, "employee not found")
    return e


@router.get("/{emp_id}")
def read_employee(emp_id: uuid.UUID, db: Session = Depends(get_db)):
    e = get_employee(db, emp_id)
    n = db.execute(select(func.count(func.distinct(FaceTemplate.crop_path))).where(
        FaceTemplate.employee_id == e.id, FaceTemplate.is_active.is_(True),
        FaceTemplate.source != "auto")).scalar_one()
    seen = db.execute(select(func.max(Event.decided_at)).where(Event.employee_id == e.id)).scalar()
    return employee_out(e, n, seen)


@router.patch("/{emp_id}")
def update_employee(emp_id: uuid.UUID, body: EmployeePatch, db: Session = Depends(get_db),
                    user: User = Depends(guard)):
    e = get_employee(db, emp_id)
    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(e, k, v)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "employee code or email already in use")
    action = "employee.status" if set(changes) == {"status"} else "employee.update"
    audit(db, user, action, str(e.id), json.loads(json.dumps(changes, default=str)))
    db.commit()
    return read_employee(emp_id, db)


@router.delete("/{emp_id}")
def delete_employee(emp_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(guard)):
    """Rows and files deleted; events keep history with employee_id NULL (FK ON DELETE SET NULL)."""
    e = get_employee(db, emp_id)
    info = {"code": e.employee_code, "name": e.full_name}
    db.delete(e)
    audit(db, user, "employee.delete", str(emp_id), info)
    db.commit()
    storage.delete_tree(f"faces/{emp_id}")
    storage.delete_tree(f"crops/{emp_id}")
    return {"ok": True}


# ---------------------------------------------------------------- faces


@router.get("/{emp_id}/faces")
def list_faces(emp_id: uuid.UUID, db: Session = Depends(get_db)):
    get_employee(db, emp_id)
    faces = enrollment.templates_for(db, emp_id)
    return {"enrolled": [f for f in faces if f["source"] != "auto"],
            "auto": [f for f in faces if f["source"] == "auto"],
            "min": enrollment.MIN_TEMPLATES, "max": enrollment.MAX_TEMPLATES}


@router.post("/{emp_id}/faces")
async def add_faces(emp_id: uuid.UUID, files: list[UploadFile] = File(default=[]),
                    source: str = Form("upload"), live_crops: str = Form(""),
                    confirm_duplicate: bool = Form(False), override_same_person: bool = Form(False),
                    db: Session = Depends(get_db), user: User = Depends(guard)):
    """Add photos (multipart). Runs the Section 5 checks; returns accepted and rejected with reasons.
    ``live_crops``: comma-separated crop ids from /api/enroll/from-camera (source=camera)."""
    e = get_employee(db, emp_id)
    if source not in ("upload", "webcam", "camera"):
        raise HTTPException(422, "source must be upload, webcam or camera")
    if len(files) > enrollment.MAX_FILES:
        raise HTTPException(422, f"at most {enrollment.MAX_FILES} files at once")
    candidates, rejected = [], []
    for f in files:
        data = await f.read()
        label = f.filename or "photo"
        if f.content_type and f.content_type not in enrollment.ALLOWED_TYPES:
            rejected.append({"label": label, "reasons": ["only JPG, PNG or WebP"]})
            continue
        if len(data) > enrollment.MAX_UPLOAD_BYTES:
            rejected.append({"label": label, "reasons": ["larger than 10 MB"]})
            continue
        c, probs = enrollment.candidate_from_photo(db, label, data, source)
        if c is None:
            rejected.append({"label": label, "reasons": probs})
        else:
            candidates.append(c)
    for crop_id in [c for c in live_crops.split(",") if c.strip()]:
        crop_id = crop_id.strip()
        if not crop_id.replace("_", "").replace("-", "").isalnum():
            rejected.append({"label": crop_id, "reasons": ["bad crop id"]})
            continue
        crop = storage.read_image(f"live_crops/{crop_id}.png")
        ctx = storage.read_image(f"live_crops/{crop_id}.jpg")
        if crop is None:
            rejected.append({"label": crop_id, "reasons": ["crop expired; pick again"]})
            continue
        candidates.append(enrollment.candidate_from_crop(db, crop_id, crop, ctx, "camera"))
    res = enrollment.enroll(db, e, candidates, confirm_duplicate=confirm_duplicate,
                            override_same_person=override_same_person)
    res["rejected"] = rejected + res["rejected"]
    if res["accepted"]:
        audit(db, user, "face.add", str(e.id), {"count": len(res["accepted"]), "source": source,
                                                 "templates": [a["template_id"] for a in res["accepted"]]})
        db.commit()
    return res


@router.delete("/{emp_id}/faces/{template_id}")
def delete_face(emp_id: uuid.UUID, template_id: uuid.UUID, db: Session = Depends(get_db),
                user: User = Depends(guard)):
    e = get_employee(db, emp_id)
    if not enrollment.delete_template(db, e, template_id):
        raise HTTPException(404, "face not found")
    audit(db, user, "face.delete", str(emp_id), {"template_id": str(template_id)})
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- employee page extras


@router.get("/{emp_id}/attendance")
def employee_attendance(emp_id: uuid.UUID, month: str = Query(..., pattern=r"^\d{4}-\d{2}$"),
                        db: Session = Depends(get_db)):
    y, m = map(int, month.split("-"))
    start = date(y, m, 1)
    end = date(y + (m == 12), (m % 12) + 1, 1)
    rows = db.execute(select(AttendanceDay).where(
        AttendanceDay.employee_id == emp_id, AttendanceDay.work_date >= start,
        AttendanceDay.work_date < end)).scalars().all()
    return [{"work_date": r.work_date.isoformat(), "status": r.status,
             "first_in_at": r.first_in_at.isoformat() if r.first_in_at else None,
             "last_out_at": r.last_out_at.isoformat() if r.last_out_at else None} for r in rows]


@router.get("/{emp_id}/audit")
def employee_audit(emp_id: uuid.UUID, limit: int = Query(50, le=200), db: Session = Depends(get_db)):
    rows = db.execute(select(AuditLog, User.email).outerjoin(User, User.id == AuditLog.user_id)
                      .where(AuditLog.target == str(emp_id)).order_by(AuditLog.at.desc()).limit(limit)).all()
    return [{"id": a.id, "action": a.action, "detail": a.detail, "at": a.at.isoformat(), "by": email}
            for a, email in rows]
