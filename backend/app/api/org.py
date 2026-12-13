"""Departments and shifts (Settings -> Site and shifts)."""
from __future__ import annotations

from datetime import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db.models import Department, Employee, Shift, User
from ..db.session import get_db
from ..deps import audit, guard

router = APIRouter(prefix="/api", tags=["org"], dependencies=[Depends(guard)])


class DeptIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ShiftIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    start_time: time
    end_time: time
    grace_minutes: int = Field(10, ge=0, le=240)


def shift_out(s: Shift) -> dict:
    return {"id": s.id, "name": s.name, "start_time": s.start_time.strftime("%H:%M"),
            "end_time": s.end_time.strftime("%H:%M"), "grace_minutes": s.grace_minutes,
            "night": s.end_time < s.start_time}


@router.get("/departments")
def list_departments(db: Session = Depends(get_db)):
    counts = dict(db.execute(select(Employee.department_id, func.count()).group_by(Employee.department_id)).all())
    return [{"id": d.id, "name": d.name, "employees": counts.get(d.id, 0)}
            for d in db.execute(select(Department).order_by(Department.name)).scalars()]


@router.post("/departments")
def create_department(body: DeptIn, db: Session = Depends(get_db), user: User = Depends(guard)):
    d = Department(name=body.name.strip())
    db.add(d)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "department already exists")
    audit(db, user, "department.create", str(d.id), {"name": d.name})
    db.commit()
    return {"id": d.id, "name": d.name}


@router.patch("/departments/{dept_id}")
def rename_department(dept_id: int, body: DeptIn, db: Session = Depends(get_db), user: User = Depends(guard)):
    d = db.get(Department, dept_id) or _404()
    d.name = body.name.strip()
    audit(db, user, "department.update", str(d.id), {"name": d.name})
    db.commit()
    return {"id": d.id, "name": d.name}


@router.delete("/departments/{dept_id}")
def delete_department(dept_id: int, db: Session = Depends(get_db), user: User = Depends(guard)):
    d = db.get(Department, dept_id) or _404()
    if db.execute(select(func.count()).select_from(Employee).where(Employee.department_id == dept_id)).scalar():
        raise HTTPException(409, "department has employees")
    db.delete(d)
    audit(db, user, "department.delete", str(dept_id))
    db.commit()
    return {"ok": True}


@router.get("/shifts")
def list_shifts(db: Session = Depends(get_db)):
    return [shift_out(s) for s in db.execute(select(Shift).order_by(Shift.start_time)).scalars()]


@router.post("/shifts")
def create_shift(body: ShiftIn, db: Session = Depends(get_db), user: User = Depends(guard)):
    s = Shift(**body.model_dump())
    db.add(s)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "shift already exists")
    audit(db, user, "shift.create", str(s.id), body.model_dump(mode="json"))
    db.commit()
    return shift_out(s)


@router.patch("/shifts/{shift_id}")
def update_shift(shift_id: int, body: ShiftIn, db: Session = Depends(get_db), user: User = Depends(guard)):
    s = db.get(Shift, shift_id) or _404()
    for k, v in body.model_dump().items():
        setattr(s, k, v)
    audit(db, user, "shift.update", str(s.id), body.model_dump(mode="json"))
    db.commit()
    return shift_out(s)


@router.delete("/shifts/{shift_id}")
def delete_shift(shift_id: int, db: Session = Depends(get_db), user: User = Depends(guard)):
    s = db.get(Shift, shift_id) or _404()
    if db.execute(select(func.count()).select_from(Employee).where(Employee.shift_id == shift_id)).scalar():
        raise HTTPException(409, "shift has employees")
    db.delete(s)
    audit(db, user, "shift.delete", str(shift_id))
    db.commit()
    return {"ok": True}


def _404():
    raise HTTPException(404, "not found")
