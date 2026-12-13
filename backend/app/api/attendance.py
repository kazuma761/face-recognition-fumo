from __future__ import annotations

import csv
import io
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import settings_schema
from ..db.models import AttendanceDay, Employee, Setting, User
from ..db.session import get_db
from ..deps import Paging, audit, guard, page_out

router = APIRouter(prefix="/api/attendance", tags=["attendance"], dependencies=[Depends(guard)])

SQL = """
WITH days AS (SELECT generate_series(CAST(:d_from AS date), CAST(:d_to AS date), interval '1 day')::date AS work_date)
SELECT e.id AS employee_id, e.employee_code, e.full_name, d.name AS department, s.name AS shift,
       days.work_date, a.first_in_at, a.last_out_at, a.first_camera_id, a.last_camera_id,
       COALESCE(a.status, 'absent') AS status
FROM employees e
CROSS JOIN days
LEFT JOIN attendance_days a ON a.employee_id = e.id AND a.work_date = days.work_date
LEFT JOIN departments d ON d.id = e.department_id
LEFT JOIN shifts s ON s.id = e.shift_id
WHERE (e.status = 'active' OR a.employee_id IS NOT NULL)
  AND (CAST(:dept AS int) IS NULL OR e.department_id = CAST(:dept AS int))
  AND (CAST(:shift AS int) IS NULL OR e.shift_id = CAST(:shift AS int))
  AND (CAST(:q AS text) IS NULL OR e.full_name ILIKE CAST(:q AS text) OR e.employee_code ILIKE CAST(:q AS text))
  AND (CAST(:status AS text) IS NULL OR COALESCE(a.status, 'absent') = CAST(:status AS text))
"""

SORTS = {"full_name": "full_name", "employee_code": "employee_code", "work_date": "work_date",
         "first_in_at": "first_in_at", "last_out_at": "last_out_at", "status": "status",
         "department": "department"}


def _params(d_from: date, d_to: date, department_id, shift_id, q, status):
    if d_to < d_from:
        raise HTTPException(422, "date_to is before date_from")
    if (d_to - d_from).days > 92:
        raise HTTPException(422, "at most 93 days at once")
    return {"d_from": d_from, "d_to": d_to, "dept": department_id, "shift": shift_id,
            "q": f"%{q}%" if q else None, "status": status}


def _row(r, tz: ZoneInfo) -> dict:
    hours = None
    if r.first_in_at and r.last_out_at and r.last_out_at > r.first_in_at:
        hours = round((r.last_out_at - r.first_in_at).total_seconds() / 3600, 2)
    fmt = lambda t: t.astimezone(tz).isoformat() if t else None  # noqa: E731
    return {"employee_id": str(r.employee_id), "employee_code": r.employee_code,
            "full_name": r.full_name, "department": r.department, "shift": r.shift,
            "work_date": r.work_date.isoformat(), "first_in_at": fmt(r.first_in_at),
            "last_out_at": fmt(r.last_out_at), "hours": hours, "status": r.status,
            "first_camera_id": r.first_camera_id, "last_camera_id": r.last_camera_id}


def site_tz(db: Session) -> ZoneInfo:
    row = db.get(Setting, "site")
    return ZoneInfo(settings_schema.load("site", row.value if row else None).timezone)  # type: ignore[attr-defined]


@router.get("")
def list_attendance(date_from: date | None = None, date_to: date | None = None,
                    department_id: int | None = None, shift_id: int | None = None,
                    status: str | None = Query(None, pattern="^(present|late|manual|absent)$"),
                    format: str = Query("json", pattern="^(json|csv)$"), p: Paging = Depends(),
                    db: Session = Depends(get_db)):
    tz = site_tz(db)
    today = datetime.now(tz).date()
    d_from = date_from or today
    d_to = date_to or d_from
    params = _params(d_from, d_to, department_id, shift_id, p.q, status)
    sort = SORTS.get(p.sort or "", "work_date")
    order = "ASC" if p.order == "asc" else "DESC"
    base = f"{SQL} ORDER BY {sort} {order} NULLS LAST, employee_code"
    if format == "csv":
        rows = db.execute(text(base), params).all()
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["employee_code", "full_name", "department", "shift", "work_date", "first_in",
                    "last_out", "hours", "status"])
        for r in rows:
            o = _row(r, tz)
            w.writerow([o["employee_code"], o["full_name"], o["department"] or "", o["shift"] or "",
                        o["work_date"], o["first_in_at"] or "", o["last_out_at"] or "",
                        o["hours"] if o["hours"] is not None else "", o["status"]])
        name = f"attendance_{d_from}_{d_to}.csv"
        return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                                 headers={"Content-Disposition": f'attachment; filename="{name}"'})
    total = db.execute(text(f"SELECT count(*) FROM ({SQL}) x"), params).scalar_one()
    rows = db.execute(text(f"{base} LIMIT :lim OFFSET :off"),
                      {**params, "lim": p.page_size, "off": p.offset}).all()
    summary = db.execute(text(f"SELECT status, count(*) FROM ({SQL}) x GROUP BY status"), params).all()
    out = page_out([_row(r, tz) for r in rows], total, p)
    out["summary"] = {s: n for s, n in summary}
    out["date_from"], out["date_to"] = d_from.isoformat(), d_to.isoformat()
    return out


class AttendancePatch(BaseModel):
    first_in_at: datetime | None = None
    last_out_at: datetime | None = None
    clear: bool = False
    note: str | None = Field(None, max_length=500)


@router.patch("/{employee_id}/{work_date}")
def correct_attendance(employee_id: uuid.UUID, work_date: date, body: AttendancePatch,
                       db: Session = Depends(get_db), user: User = Depends(guard)):
    """Manual correction: sets status 'manual'; who changed it goes to audit_log."""
    if db.get(Employee, employee_id) is None:
        raise HTTPException(404, "employee not found")
    row = db.get(AttendanceDay, (employee_id, work_date))
    before = None
    if row is not None:
        before = {"first_in_at": str(row.first_in_at), "last_out_at": str(row.last_out_at),
                  "status": row.status}
    if body.clear:
        if row is not None:
            db.delete(row)
    else:
        if row is None:
            row = AttendanceDay(employee_id=employee_id, work_date=work_date)
            db.add(row)
        if body.first_in_at is not None:
            row.first_in_at = body.first_in_at
        if body.last_out_at is not None:
            row.last_out_at = body.last_out_at
        row.status = "manual"
    audit(db, user, "attendance.correct", str(employee_id),
          {"work_date": work_date.isoformat(), "before": before, "note": body.note,
           "first_in_at": str(body.first_in_at) if body.first_in_at else None,
           "last_out_at": str(body.last_out_at) if body.last_out_at else None, "clear": body.clear})
    db.commit()
    return {"ok": True}


@router.get("/today/summary")
def today_summary(db: Session = Depends(get_db)):
    """Overview cards and the arrivals-per-15-minutes chart."""
    tz = site_tz(db)
    today = datetime.now(tz).date()
    active = db.execute(text("SELECT count(*) FROM employees WHERE status='active'")).scalar_one()
    present = db.execute(text("SELECT count(*) FROM attendance_days WHERE work_date=:d"), {"d": today}).scalar_one()
    late = db.execute(text("SELECT count(*) FROM attendance_days WHERE work_date=:d AND status='late'"),
                      {"d": today}).scalar_one()
    start = datetime.combine(today, datetime.min.time(), tz)
    unknown = db.execute(text("SELECT count(DISTINCT coalesce(cluster_id, id)) FROM unknown_faces WHERE seen_at >= :s"),
                         {"s": start}).scalar_one()
    buckets = db.execute(text("""
        SELECT date_bin('15 minutes', first_in_at AT TIME ZONE :tz, TIMESTAMP '2000-01-01') AS b, count(*)
        FROM attendance_days WHERE work_date = :d AND first_in_at IS NOT NULL GROUP BY b ORDER BY b"""),
        {"tz": str(tz), "d": today}).all()
    passes = db.execute(text("""
        SELECT date_bin('15 minutes', decided_at AT TIME ZONE :tz, TIMESTAMP '2000-01-01') AS b,
               count(*) FILTER (WHERE decision='recognized') AS known,
               count(*) FILTER (WHERE decision='unknown') AS unknown
        FROM events WHERE decided_at >= :s AND NOT is_duplicate GROUP BY b ORDER BY b"""),
        {"tz": str(tz), "s": start}).all()
    return {"date": today.isoformat(), "active_employees": active, "present": present, "late": late,
            "unknown_today": unknown,
            "arrivals_15min": [{"t": b.strftime("%H:%M"), "count": n} for b, n in buckets],
            "passes_15min": [{"t": b.strftime("%H:%M"), "known": k, "unknown": u} for b, k, u in passes]}


def month_bounds(month: str) -> tuple[date, date]:
    y, m = map(int, month.split("-"))
    start = date(y, m, 1)
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return start, nxt - timedelta(days=1)
