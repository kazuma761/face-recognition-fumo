from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

from facecore.analyze import decode_image, pick_main_face

from ..db.models import Camera
from ..db.session import get_db
from ..deps import guard
from ..services import bus, enrollment, storage

router = APIRouter(prefix="/api", tags=["enroll"], dependencies=[Depends(guard)])


@router.post("/enroll/check")
async def enroll_check(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Check one webcam frame live (every 500 ms from the browser); stores nothing."""
    data = await file.read()
    if len(data) > enrollment.MAX_UPLOAD_BYTES:
        raise HTTPException(413, "frame too large")
    try:
        return enrollment.check_frame(db, data)
    except Exception:
        return {"status": "error", "message": "could not read the frame"}


@router.post("/enroll/from-camera/{camera_id}")
def from_camera(camera_id: int, db: Session = Depends(get_db)):
    """Best crops of everyone tracked on that camera now. The engine saves them under
    data/live_crops/ and replies through Redis."""
    if db.get(Camera, camera_id) is None:
        raise HTTPException(404, "camera not found")
    res = bus.engine_request("live_crops", {"camera_id": camera_id}, timeout=4.0)
    if res is None:
        raise HTTPException(503, "engine is not running or did not answer")
    crops = []
    for c in res.get("crops", []):
        cid = c["id"]
        crops.append({**c, "crop_url": storage.media_url(f"live_crops/{cid}.png"),
                      "image_url": storage.media_url(f"live_crops/{cid}.jpg")})
    return {"camera_id": camera_id, "crops": crops}


@router.post("/search/face")
async def search_face(file: UploadFile = File(...), limit: int = Query(5, ge=1, le=20),
                      db: Session = Depends(get_db)):
    """Photo in, closest employees out (pgvector)."""
    data = await file.read()
    rs = enrollment.recognition_settings(db)
    try:
        img = decode_image(data)
    except Exception:
        raise HTTPException(422, "not a readable image")
    faces = enrollment.analyzer(rs.models_to_store).faces(img)
    face, several = pick_main_face(faces, img.shape)
    if face is None:
        return {"matches": [], "message": "no face found"}
    pm = enrollment.primary_model(rs)
    matches = enrollment.nearest_other(db, face.embeddings[pm], pm, None, limit=limit)
    for m in matches:
        m["above_accept_single"] = m["score"] >= rs.accept_single
    return {"matches": matches, "model": pm, "several_faces": several,
            "quality": face.quality.as_dict()}
