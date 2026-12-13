"""Bulk import: CSV (employee_code, full_name, email, phone, department, designation, shift) +
ZIP of photos named <employee_code>_<n>.jpg. Dry run first; the real import runs as a background
job with status in Redis at job:<id>."""
from __future__ import annotations

import csv
import io
import logging
import re
import zipfile
from datetime import time
from pathlib import PurePosixPath

from sqlalchemy import func, select

from facecore.analyze import decode_image, pick_main_face
from facecore.quality import enrollment_problems

from ..db.models import Department, Employee, Shift
from ..db.session import SessionLocal
from . import bus, enrollment

log = logging.getLogger("app.importer")

COLUMNS = ["employee_code", "full_name", "email", "phone", "department", "designation", "shift"]
PHOTO_RE = re.compile(r"^(?P<code>.+)_(?P<n>\d+)\.(jpe?g|png|webp)$", re.I)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_ROWS = 5000


def parse_csv(data: bytes) -> tuple[list[dict], list[str]]:
    text = data.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        return [], ["empty CSV"]
    cols = [c.strip().lower() for c in reader.fieldnames]
    missing = [c for c in ("employee_code", "full_name") if c not in cols]
    if missing:
        return [], [f"missing columns: {', '.join(missing)} (expected {', '.join(COLUMNS)})"]
    rows = []
    for i, raw in enumerate(reader, start=2):
        row = {k.strip().lower(): (v or "").strip() for k, v in raw.items() if k}
        rows.append({"line": i, **{c: row.get(c, "") for c in COLUMNS}})
        if len(rows) > MAX_ROWS:
            return rows[:MAX_ROWS], [f"more than {MAX_ROWS} rows; split the file"]
    return rows, []


def photos_in_zip(zf: zipfile.ZipFile) -> dict[str, list[str]]:
    by_code: dict[str, list[str]] = {}
    for name in zf.namelist():
        base = PurePosixPath(name).name
        if name.endswith("/") or base.startswith("."):
            continue
        m = PHOTO_RE.match(base)
        if m:
            by_code.setdefault(m["code"], []).append(name)
    for v in by_code.values():
        v.sort()
    return by_code


def check_photo(db, data: bytes) -> list[str]:
    rs = enrollment.recognition_settings(db)
    try:
        img = decode_image(data)
    except Exception:
        return ["not a readable image"]
    faces = enrollment.analyzer(rs.models_to_store).faces(img, embed=False)
    face, _ = pick_main_face(faces, img.shape)
    if face is None:
        return ["no face found"]
    return enrollment_problems(face.quality, min_face_px=rs.enroll_min_face_px,
                               min_det_score=rs.enroll_min_det_score, max_yaw=rs.enroll_max_yaw,
                               min_blur=rs.enroll_min_blur)


def dry_run(csv_bytes: bytes, zip_bytes: bytes | None) -> dict:
    rows, errors = parse_csv(csv_bytes)
    zf = zipfile.ZipFile(io.BytesIO(zip_bytes)) if zip_bytes else None
    photos = photos_in_zip(zf) if zf else {}
    db = SessionLocal()
    try:
        existing = set(db.execute(select(Employee.employee_code)).scalars())
        depts = {d.lower() for d in db.execute(select(Department.name)).scalars()}
        shifts = {s.lower() for s in db.execute(select(Shift.name)).scalars()}
        seen: set[str] = set()
        out_rows = []
        new_depts, new_shifts = set(), set()
        for r in rows:
            problems, warnings = [], []
            code = r["employee_code"]
            if not code:
                problems.append("employee_code is empty")
            elif code in seen:
                problems.append("employee_code repeated in the file")
            seen.add(code)
            if not r["full_name"]:
                problems.append("full_name is empty")
            if r["email"] and not EMAIL_RE.match(r["email"]):
                problems.append("email looks wrong")
            if code in existing:
                warnings.append("employee exists: details will be updated and photos added")
            if r["department"] and r["department"].lower() not in depts:
                new_depts.add(r["department"])
                warnings.append(f"new department '{r['department']}' will be created")
            if r["shift"] and r["shift"].lower() not in shifts:
                new_shifts.add(r["shift"])
                warnings.append(f"new shift '{r['shift']}' will be created (09:00-18:00; edit later)")
            ph = []
            for name in photos.get(code, []):
                probs = check_photo(db, zf.read(name)) if zf else []
                ph.append({"file": name, "ok": not probs, "problems": probs})
            good = sum(1 for p in ph if p["ok"])
            if good < enrollment.MIN_TEMPLATES:
                warnings.append(f"{good} usable photo(s); at least {enrollment.MIN_TEMPLATES} recommended")
            out_rows.append({**r, "ok": not problems, "problems": problems, "warnings": warnings,
                             "photos": ph})
        orphan = sorted(set(photos) - seen)
        return {"errors": errors, "rows": out_rows, "total_rows": len(out_rows),
                "ok_rows": sum(1 for r in out_rows if r["ok"]),
                "photos_total": sum(len(v) for v in photos.values()),
                "photos_ok": sum(1 for r in out_rows for p in r["photos"] if p["ok"]),
                "new_departments": sorted(new_depts), "new_shifts": sorted(new_shifts),
                "orphan_photo_codes": orphan[:50]}
    finally:
        db.close()


def _dept(db, name: str) -> int | None:
    if not name:
        return None
    d = db.execute(select(Department).where(func.lower(Department.name) == name.lower())).scalar_one_or_none()
    if d is None:
        d = Department(name=name)
        db.add(d)
        db.flush()
    return d.id


def _shift(db, name: str) -> int | None:
    if not name:
        return None
    s = db.execute(select(Shift).where(func.lower(Shift.name) == name.lower())).scalar_one_or_none()
    if s is None:
        s = Shift(name=name, start_time=time(9, 0), end_time=time(18, 0), grace_minutes=10)
        db.add(s)
        db.flush()
    return s.id


def run_import(job_id: str, csv_bytes: bytes, zip_bytes: bytes | None, user_id) -> None:
    rows, errors = parse_csv(csv_bytes)
    if errors:
        bus.job_update(job_id, state="error", error="; ".join(errors))
        return
    zf = zipfile.ZipFile(io.BytesIO(zip_bytes)) if zip_bytes else None
    photos = photos_in_zip(zf) if zf else {}
    bus.job_update(job_id, state="running", total=len(rows), progress=0)
    report = {"created": 0, "updated": 0, "skipped": [], "photos_accepted": 0, "photos_rejected": [],
              "needs_faces": []}
    from ..db.models import AuditLog

    for i, r in enumerate(rows, start=1):
        db = SessionLocal()
        try:
            code = r["employee_code"]
            if not code or not r["full_name"]:
                report["skipped"].append({"line": r["line"], "reason": "code or name empty"})
                continue
            emp = db.execute(select(Employee).where(Employee.employee_code == code)).scalar_one_or_none()
            fields = {"full_name": r["full_name"], "email": r["email"] or None, "phone": r["phone"] or None,
                      "designation": r["designation"] or None, "department_id": _dept(db, r["department"]),
                      "shift_id": _shift(db, r["shift"])}
            if emp is None:
                emp = Employee(employee_code=code, **fields)
                db.add(emp)
                report["created"] += 1
            else:
                for k, v in fields.items():
                    if v is not None:
                        setattr(emp, k, v)
                report["updated"] += 1
            db.flush()
            db.add(AuditLog(user_id=user_id, action="employee.import", target=str(emp.id),
                            detail={"code": code, "job": job_id}))
            db.commit()
            cands = []
            for name in photos.get(code, [])[: enrollment.MAX_FILES]:
                c, probs = enrollment.candidate_from_photo(db, name, zf.read(name), "upload")
                if c is None:
                    report["photos_rejected"].append({"file": name, "reasons": probs})
                else:
                    cands.append(c)
            if cands:
                res = enrollment.enroll(db, emp, cands, confirm_duplicate=True)
                report["photos_accepted"] += len(res["accepted"])
                report["photos_rejected"] += [{"file": x["label"], "reasons": x["reasons"]} for x in res["rejected"]]
                if res.get("face_count", 0) < enrollment.MIN_TEMPLATES:
                    report["needs_faces"].append(code)
            else:
                report["needs_faces"].append(code)
        except Exception as e:
            db.rollback()
            log.exception("import row %s failed", r.get("line"))
            report["skipped"].append({"line": r["line"], "reason": str(e)[:200]})
        finally:
            db.close()
        bus.job_update(job_id, progress=i)
    bus.job_update(job_id, state="done", report=report)
