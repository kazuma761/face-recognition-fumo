from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from engine.attendance import DayRow, ShiftInfo, is_late, merge, status_for, work_date_for

TZ = ZoneInfo("Asia/Kolkata")
DAY = ShiftInfo(time(9, 0), time(18, 0), 10)
NIGHT = ShiftInfo(time(22, 0), time(6, 0), 10)


def at(y, m, d, hh, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=TZ)


def test_work_date_is_local_date():
    # 20:00 UTC on the 1st is 01:30 IST on the 2nd
    ts = datetime(2026, 3, 1, 20, 0, tzinfo=timezone.utc)
    assert work_date_for(ts, TZ, DAY) == date(2026, 3, 2)


def test_night_shift_belongs_to_previous_day_until_end_plus_4h():
    assert work_date_for(at(2026, 3, 1, 22, 5), TZ, NIGHT) == date(2026, 3, 1)
    assert work_date_for(at(2026, 3, 2, 5, 55), TZ, NIGHT) == date(2026, 3, 1)
    assert work_date_for(at(2026, 3, 2, 9, 59), TZ, NIGHT) == date(2026, 3, 1)
    assert work_date_for(at(2026, 3, 2, 10, 1), TZ, NIGHT) == date(2026, 3, 2)
    # a day shift never shifts the date
    assert work_date_for(at(2026, 3, 2, 0, 30), TZ, DAY) == date(2026, 3, 2)


def test_late_after_grace():
    d = date(2026, 3, 2)
    assert not is_late(at(2026, 3, 2, 9, 10), d, DAY, TZ)
    assert is_late(at(2026, 3, 2, 9, 11), d, DAY, TZ)
    assert not is_late(None, d, DAY, TZ)
    assert is_late(at(2026, 3, 1, 22, 15), date(2026, 3, 1), NIGHT, TZ)


def test_merge_in_out_both():
    r = merge(None, at(2026, 3, 2, 9), 1, "in")
    r = merge(r, at(2026, 3, 2, 8, 50), 2, "in")
    assert r.first_in_at == at(2026, 3, 2, 8, 50) and r.first_camera_id == 2
    r = merge(r, at(2026, 3, 2, 18), 3, "out")
    r = merge(r, at(2026, 3, 2, 17), 3, "out")
    assert r.last_out_at == at(2026, 3, 2, 18)
    # both: first sighting is in, latest is out
    b = merge(None, at(2026, 3, 2, 9), 5, "both")
    assert b.first_in_at == at(2026, 3, 2, 9) and b.last_out_at is None
    b = merge(b, at(2026, 3, 2, 13), 5, "both")
    b = merge(b, at(2026, 3, 2, 12), 5, "both")
    assert b.first_in_at == at(2026, 3, 2, 9) and b.last_out_at == at(2026, 3, 2, 13)


def test_manual_rows_untouched():
    r = DayRow(at(2026, 3, 2, 9), None, 1, None, "manual")
    r2 = merge(r, at(2026, 3, 2, 8), 2, "in")
    assert r2.first_in_at == at(2026, 3, 2, 9)
    assert status_for(r2, date(2026, 3, 2), DAY, TZ) == "manual"


def test_status_present_or_late():
    r = merge(None, at(2026, 3, 2, 9, 30), 1, "in")
    assert status_for(r, date(2026, 3, 2), DAY, TZ) == "late"
    r = merge(None, at(2026, 3, 2, 8, 30), 1, "in")
    assert status_for(r, date(2026, 3, 2), DAY, TZ) == "present"
    assert status_for(r, date(2026, 3, 2), None, TZ) == "present"
    _ = timedelta
