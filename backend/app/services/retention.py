"""Nightly retention job (02:00 site time): events 90 d, snapshots 30 d, unknown faces 30 d,
live enrollment crops 1 d (defaults; Settings -> Data retention)."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text

from .. import settings_schema
from ..db.models import Setting
from ..db.session import SessionLocal
from . import storage

log = logging.getLogger("app.retention")


def run_once() -> dict:
    db = SessionLocal()
    try:
        row = db.get(Setting, "retention")
        rt = settings_schema.load("retention", row.value if row else None)
        out: dict = {}
        # Unknown faces (rows + crop files)
        old_unknown = db.execute(text(
            "DELETE FROM unknown_faces WHERE seen_at < now() - make_interval(days => :d) RETURNING crop_path"),
            {"d": rt.unknown_days}).scalars().all()
        for p in old_unknown:
            storage.delete(p)
        out["unknown_faces_deleted"] = len(old_unknown)
        # Snapshots older than snapshots_days: drop the file, keep the event row
        snaps = db.execute(text(
            "WITH old AS (SELECT id, snapshot_path FROM events WHERE snapshot_path IS NOT NULL "
            "AND decided_at < now() - make_interval(days => :d)) "
            "UPDATE events e SET snapshot_path = NULL FROM old WHERE e.id = old.id RETURNING old.snapshot_path"),
            {"d": rt.snapshots_days}).scalars().all()
        for p in snaps:
            storage.delete(p)
        out["snapshots_cleared"] = len(snaps)
        # Events (cascades to unknown_faces via event_id)
        n = db.execute(text("DELETE FROM events WHERE decided_at < now() - make_interval(days => :d)"),
                       {"d": rt.events_days}).rowcount
        out["events_deleted"] = n
        db.commit()
    finally:
        db.close()
    out["snapshot_files_deleted"] = _prune_dir("snapshots", rt.snapshots_days * 86400)
    out["live_crops_deleted"] = _prune_dir("live_crops", rt.live_crops_days * 86400)
    out["unknown_files_deleted"] = _prune_dir("unknown", rt.unknown_days * 86400)
    log.info("retention: %s", out)
    return out


def _prune_dir(sub: str, max_age_s: float) -> int:
    cutoff = time.time() - max_age_s
    n = 0
    for f in (storage.root() / sub).rglob("*"):
        if f.is_file() and f.stat().st_mtime < cutoff:
            f.unlink(missing_ok=True)
            n += 1
    for d in sorted((storage.root() / sub).rglob("*"), reverse=True):
        if d.is_dir():
            try:
                d.rmdir()
            except OSError:
                pass
    return n


async def nightly_loop() -> None:
    """Sleeps until the next run_at (site timezone), runs, repeats."""
    while True:
        try:
            db = SessionLocal()
            try:
                site = settings_schema.load("site", (db.get(Setting, "site") or Setting(value={})).value)
                rt = settings_schema.load("retention", (db.get(Setting, "retention") or Setting(value={})).value)
            finally:
                db.close()
            tz = ZoneInfo(site.timezone)
            hh, mm = map(int, rt.run_at.split(":"))
            now = datetime.now(tz)
            nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if nxt <= now:
                nxt += timedelta(days=1)
            await asyncio.sleep(max(1.0, (nxt - now).total_seconds()))
            await asyncio.to_thread(run_once)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("retention loop error")
            await asyncio.sleep(600)
