from __future__ import annotations

import json
import time

import cv2
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_config
from ..db.models import Camera, Event, User
from ..db.session import get_db
from ..deps import audit, guard
from ..security import decrypt, encrypt, mask_url
from ..services import bus, camera_probe, mediamtx, storage

router = APIRouter(prefix="/api/cameras", tags=["cameras"], dependencies=[Depends(guard)])


def _check_roi(v):
    if v is None:
        return v
    if not isinstance(v, list) or (v and len(v) < 3):
        raise ValueError("roi must be a polygon of at least 3 [x, y] points, or empty")
    for pt in v:
        if not (isinstance(pt, (list, tuple)) and len(pt) == 2 and all(0 <= float(c) <= 1 for c in pt)):
            raise ValueError("roi points must be [x, y] in 0..1")
    return [[float(a), float(b)] for a, b in v] or None


def _check_url(v: str | None) -> str | None:
    if v is None or v == "":
        return None
    if not v.lower().startswith(("rtsp://", "rtsps://", "rtmp://", "http://", "https://", "srt://")):
        raise ValueError("expected an rtsp:// URL")
    return v.strip()


class CameraIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    location: str | None = Field(None, max_length=200)
    main_url: str
    sub_url: str | None = None
    direction: str = Field("in", pattern="^(in|out|both)$")
    roi: list[list[float]] | None = None
    enabled: bool = True

    _u = field_validator("main_url")(lambda cls, v: _check_url(v))
    _s = field_validator("sub_url")(lambda cls, v: _check_url(v))
    _r = field_validator("roi")(lambda cls, v: _check_roi(v))


class CameraPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100)
    location: str | None = None
    main_url: str | None = None
    sub_url: str | None = None
    clear_sub_url: bool = False
    direction: str | None = Field(None, pattern="^(in|out|both)$")
    roi: list[list[float]] | None = None
    clear_roi: bool = False
    enabled: bool | None = None

    _u = field_validator("main_url")(lambda cls, v: _check_url(v))
    _s = field_validator("sub_url")(lambda cls, v: _check_url(v))
    _r = field_validator("roi")(lambda cls, v: _check_roi(v))


class TestIn(BaseModel):
    main_url: str | None = None
    sub_url: str | None = None
    camera_id: int | None = None


def _health(status: dict | None, cam_id: int) -> dict:
    if not status or not status.get("online"):
        return {"state": "offline", "engine_online": False}
    h = (status.get("cameras") or {}).get(str(cam_id))
    if not h:
        return {"state": "not_running", "engine_online": True}
    return {**h, "engine_online": True}


def camera_out(c: Camera, status: dict | None = None, events: int | None = None) -> dict:
    main = decrypt(c.main_url_enc)
    sub = decrypt(c.sub_url_enc) if c.sub_url_enc else None
    return {
        "id": c.id, "name": c.name, "location": c.location, "direction": c.direction,
        "roi": c.roi, "enabled": c.enabled,
        "main_url_masked": mask_url(main), "sub_url_masked": mask_url(sub) if sub else None,
        "has_sub": bool(sub), "main_path": mediamtx.main_path(c.id),
        "sub_path": mediamtx.sub_path(c.id) if sub else None,
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
        "health": _health(status, c.id), "events": events,
    }


@router.get("")
def list_cameras(q: str | None = None, db: Session = Depends(get_db)):
    st = bus.engine_status()
    stmt = select(Camera).order_by(Camera.id)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(Camera.name.ilike(like) | Camera.location.ilike(like))
    counts = dict(db.execute(select(Event.camera_id, func.count()).group_by(Event.camera_id)).all())
    items = [camera_out(c, st, counts.get(c.id, 0)) for c in db.execute(stmt).scalars()]
    return {"items": items, "total": len(items), "webrtc_base": get_config().mediamtx_webrtc_public,
            "engine_online": bool(st and st.get("online"))}


def _sync_or_rollback(db: Session, c: Camera, main: str, sub: str | None) -> None:
    try:
        mediamtx.sync_camera(c.id, main, sub, c.enabled)
    except Exception as e:
        db.rollback()
        raise HTTPException(502, mask_url(str(e)) or "MediaMTX error")


@router.post("")
def create_camera(body: CameraIn, db: Session = Depends(get_db), user: User = Depends(guard)):
    c = Camera(name=body.name.strip(), location=body.location, main_url_enc=encrypt(body.main_url),
               sub_url_enc=encrypt(body.sub_url) if body.sub_url else None, direction=body.direction,
               roi=body.roi, enabled=body.enabled)
    db.add(c)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "a camera with this name already exists")
    _sync_or_rollback(db, c, body.main_url, body.sub_url)
    audit(db, user, "camera.create", str(c.id), {"name": c.name, "direction": c.direction,
                                                  "main_url": mask_url(body.main_url)})
    db.commit()
    return camera_out(c, bus.engine_status(), 0)


def _get(db: Session, cam_id: int) -> Camera:
    c = db.get(Camera, cam_id)
    if c is None:
        raise HTTPException(404, "camera not found")
    return c


@router.get("/{cam_id}")
def read_camera(cam_id: int, db: Session = Depends(get_db)):
    c = _get(db, cam_id)
    n = db.execute(select(func.count()).select_from(Event).where(Event.camera_id == cam_id)).scalar_one()
    out = camera_out(c, bus.engine_status(), n)
    out["webrtc_base"] = get_config().mediamtx_webrtc_public
    return out


@router.patch("/{cam_id}")
def update_camera(cam_id: int, body: CameraPatch, db: Session = Depends(get_db), user: User = Depends(guard)):
    c = _get(db, cam_id)
    ch = body.model_dump(exclude_unset=True)
    detail: dict = {}
    for k in ("name", "location", "direction", "enabled"):
        if k in ch and ch[k] is not None:
            setattr(c, k, ch[k])
            detail[k] = ch[k]
    if body.main_url:
        c.main_url_enc = encrypt(body.main_url)
        detail["main_url"] = mask_url(body.main_url)
    if body.sub_url:
        c.sub_url_enc = encrypt(body.sub_url)
        detail["sub_url"] = mask_url(body.sub_url)
    if body.clear_sub_url:
        c.sub_url_enc = None
        detail["sub_url"] = None
    if "roi" in ch and ch["roi"] is not None:
        c.roi = ch["roi"]
        detail["roi"] = ch["roi"]
    if body.clear_roi:
        c.roi = None
        detail["roi"] = None
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "a camera with this name already exists")
    if {"main_url", "sub_url", "enabled"} & set(detail):
        _sync_or_rollback(db, c, decrypt(c.main_url_enc) or "", decrypt(c.sub_url_enc))
    action = "camera.disable" if detail.get("enabled") is False else "camera.update"
    audit(db, user, action, str(c.id), detail)
    db.commit()
    return read_camera(cam_id, db)


@router.delete("/{cam_id}")
def delete_camera(cam_id: int, db: Session = Depends(get_db), user: User = Depends(guard)):
    c = _get(db, cam_id)
    n = db.execute(select(func.count()).select_from(Event).where(Event.camera_id == cam_id)).scalar_one()
    if n:
        raise HTTPException(409, f"camera has {n} events; disable it instead so history stays intact")
    name = c.name
    db.delete(c)
    db.flush()
    try:
        mediamtx.remove_camera(cam_id)
    except Exception as e:
        db.rollback()
        raise HTTPException(502, mask_url(str(e)))
    audit(db, user, "camera.delete", str(cam_id), {"name": name})
    db.commit()
    return {"ok": True}


@router.post("/test")
def test_camera(body: TestIn, db: Session = Depends(get_db)):
    main, sub = body.main_url, body.sub_url
    if body.camera_id is not None:
        c = _get(db, body.camera_id)
        main = main or decrypt(c.main_url_enc)
        sub = sub or (decrypt(c.sub_url_enc) if c.sub_url_enc else None)
    if not main:
        raise HTTPException(422, "main_url is required")
    for u in (main, sub):
        if u:
            try:
                _check_url(u)
            except ValueError as e:
                raise HTTPException(422, str(e))
    r_main = camera_probe.probe(main)
    r_sub = camera_probe.probe(sub) if sub else None
    return {"ok": bool(r_main.get("ok")), "main": r_main, "sub": r_sub,
            "warnings": camera_probe.warnings_for(r_main, r_sub)}


@router.get("/{cam_id}/snapshot")
def snapshot(cam_id: int, db: Session = Depends(get_db)):
    """Latest frame as JPEG (for the ROI editor): from the engine if it runs, else via the relay."""
    c = _get(db, cam_id)
    res = bus.engine_request("snapshot", {"camera_id": cam_id}, timeout=3.0)
    if res and res.get("path"):
        img = storage.read_image(res["path"])
        if img is not None:
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
            return Response(buf.tobytes(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    for sub in (True, False):
        if sub and not c.sub_url_enc:
            continue
        r = camera_probe.probe(mediamtx.relay_url(cam_id, sub=sub), seconds=0.1)
        if r.get("ok") and r.get("snapshot_jpeg_b64"):
            import base64

            return Response(base64.b64decode(r["snapshot_jpeg_b64"]), media_type="image/jpeg",
                            headers={"Cache-Control": "no-store"})
    raise HTTPException(503, "no frame available (engine and relay unreachable)")


@router.get("/{cam_id}/health")
def health_history(cam_id: int, minutes: int = Query(60, ge=1, le=24 * 60)):
    """Samples the engine pushes every 10 s to Redis list health:<camera_id> (last hour kept)."""
    _ = cam_id
    cutoff = time.time() - minutes * 60
    try:
        raw = bus.r().lrange(f"health:{cam_id}", 0, -1)
    except Exception:
        raw = []
    out = []
    for x in raw:
        try:
            d = json.loads(x)
        except json.JSONDecodeError:
            continue
        if d.get("ts", 0) >= cutoff:
            out.append(d)
    return sorted(out, key=lambda d: d["ts"])
