"""Attendance rules (first in, last out, per shift).

- work_date = local date in the site timezone. For a shift that crosses midnight
  (end_time < start_time), an event before end_time + 4 h belongs to the previous day.
- Camera direction 'in' sets first_in_at (earliest); 'out' sets last_out_at (latest);
  'both': the first sighting of the day is "in" and the latest is "out".
- 'late' when first_in_at is after shift start + grace minutes.
- Rows with status 'manual' (admin corrections) are never changed by the engine.
- The same employee again within dedupe_s on any camera -> is_duplicate (still updates last_out_at).

Pure functions are unit-tested; ``record`` does the upsert on a psycopg connection.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

NIGHT_TAIL = timedelta(hours=4)


@dataclass
class ShiftInfo:
    start: time
    end: time
    grace_minutes: int = 10

    @property
    def night(self) -> bool:
        return self.end < self.start


def work_date_for(ts: datetime, tz: ZoneInfo, shift: ShiftInfo | None) -> date:
    local = ts.astimezone(tz)
    d = local.date()
    if shift and shift.night:
        cutoff = datetime.combine(d, shift.end, tz) + NIGHT_TAIL
        if cutoff.date() != d:      # end + 4 h runs past midnight: cap at the end of the day
            cutoff = datetime.combine(d, time(23, 59, 59), tz)
        if local < cutoff:
            return d - timedelta(days=1)
    return d


def shift_start_at(work_date: date, shift: ShiftInfo, tz: ZoneInfo) -> datetime:
    return datetime.combine(work_date, shift.start, tz)


def is_late(first_in: datetime | None, work_date: date, shift: ShiftInfo | None, tz: ZoneInfo) -> bool:
    if first_in is None or shift is None:
        return False
    limit = shift_start_at(work_date, shift, tz) + timedelta(minutes=shift.grace_minutes)
    return first_in > limit


@dataclass
class DayRow:
    first_in_at: datetime | None = None
    last_out_at: datetime | None = None
    first_camera_id: int | None = None
    last_camera_id: int | None = None
    status: str = "present"


def merge(row: DayRow | None, ts: datetime, camera_id: int, direction: str) -> DayRow:
    """New values for the day after a sighting at ``ts`` on a camera with ``direction``."""
    r = DayRow(**vars(row)) if row else DayRow()
    if r.status == "manual":
        return r
    if direction == "in":
        if r.first_in_at is None or ts < r.first_in_at:
            r.first_in_at, r.first_camera_id = ts, camera_id
    elif direction == "out":
        if r.last_out_at is None or ts > r.last_out_at:
            r.last_out_at, r.last_camera_id = ts, camera_id
    else:  # both
        if r.first_in_at is None or ts < r.first_in_at:
            if r.first_in_at is not None and (r.last_out_at is None or r.first_in_at > r.last_out_at):
                r.last_out_at, r.last_camera_id = r.first_in_at, r.first_camera_id
            r.first_in_at, r.first_camera_id = ts, camera_id
        elif ts > r.first_in_at and (r.last_out_at is None or ts > r.last_out_at):
            r.last_out_at, r.last_camera_id = ts, camera_id
    return r


def status_for(r: DayRow, work_date: date, shift: ShiftInfo | None, tz: ZoneInfo) -> str:
    if r.status == "manual":
        return "manual"
    return "late" if is_late(r.first_in_at, work_date, shift, tz) else "present"


# ---------------------------------------------------------------------------- DB


def load_shift(conn, employee_id) -> ShiftInfo | None:
    row = conn.execute(
        "SELECT s.start_time, s.end_time, s.grace_minutes FROM employees e JOIN shifts s ON s.id = e.shift_id "
        "WHERE e.id = %s", (str(employee_id),)).fetchone()
    return ShiftInfo(row[0], row[1], row[2]) if row else None


def site_tz(conn) -> ZoneInfo:
    row = conn.execute("SELECT value->>'timezone' FROM settings WHERE key='site'").fetchone()
    return ZoneInfo(row[0] if row and row[0] else "Asia/Kolkata")


def record(conn, employee_id, ts: datetime, camera_id: int, direction: str, tz: ZoneInfo,
           shift: ShiftInfo | None = None) -> tuple[date, DayRow]:
    """Upsert attendance_days for one recognised pass (inside the caller's transaction)."""
    if shift is None:
        shift = load_shift(conn, employee_id)
    wd = work_date_for(ts, tz, shift)
    cur = conn.execute(
        "SELECT first_in_at, last_out_at, first_camera_id, last_camera_id, status FROM attendance_days "
        "WHERE employee_id = %s AND work_date = %s FOR UPDATE", (str(employee_id), wd)).fetchone()
    old = DayRow(*cur) if cur else None
    new = merge(old, ts, camera_id, direction)
    new.status = status_for(new, wd, shift, tz)
    if old is None:
        conn.execute(
            "INSERT INTO attendance_days (employee_id, work_date, first_in_at, last_out_at, first_camera_id, "
            "last_camera_id, status) VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (str(employee_id), wd, new.first_in_at, new.last_out_at, new.first_camera_id,
             new.last_camera_id, new.status))
    elif vars(new) != vars(old):
        conn.execute(
            "UPDATE attendance_days SET first_in_at=%s, last_out_at=%s, first_camera_id=%s, last_camera_id=%s, "
            "status=%s WHERE employee_id=%s AND work_date=%s",
            (new.first_in_at, new.last_out_at, new.first_camera_id, new.last_camera_id, new.status,
             str(employee_id), wd))
    return wd, new


def is_duplicate(conn, employee_id, ts: datetime, dedupe_s: int, exclude_event: int | None = None) -> bool:
    row = conn.execute(
        "SELECT 1 FROM events WHERE employee_id = %s AND decision='recognized' AND decided_at > %s "
        "AND decided_at <= %s AND (%s::bigint IS NULL OR id <> %s::bigint) LIMIT 1",
        (str(employee_id), ts - timedelta(seconds=dedupe_s), ts, exclude_event, exclude_event)).fetchone()
    return row is not None


def apply_assigned_events(db, event_ids: list[int], employee_id) -> int:
    """API: an unknown cluster was assigned to an employee -> relabel its events and update
    attendance. ``db`` is a SQLAlchemy Session (uses its psycopg connection, same transaction)."""
    conn = db.connection().connection.driver_connection
    tz = site_tz(conn)
    shift = load_shift(conn, employee_id)
    rows = conn.execute(
        "SELECT e.id, e.decided_at, e.camera_id, c.direction FROM events e JOIN cameras c ON c.id = e.camera_id "
        "WHERE e.id = ANY(%s) ORDER BY e.decided_at", (list(event_ids),)).fetchall()
    for eid, ts, cam, direction in rows:
        conn.execute("UPDATE events SET employee_id=%s, decision='recognized' WHERE id=%s", (str(employee_id), eid))
        record(conn, employee_id, ts, cam, direction, tz, shift)
    return len(rows)
