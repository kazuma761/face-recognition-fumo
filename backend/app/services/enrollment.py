"""Face enrollment (Section 5): server-side checks on CPU, embedding with every model in
``models_to_store``, same-person and duplicate checks, storage, one transaction per batch.

The engine picks new rows up through the ``face_templates_notify`` trigger within a second.
"""
from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from facecore.analyze import FaceAnalyzer, decode_image, pick_main_face
from facecore.quality import Quality, enrollment_problems, measure

from .. import settings_schema
from ..db.models import Employee, FaceTemplate, Setting
from . import storage

MAX_TEMPLATES = 10
MIN_TEMPLATES = 3
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_FILES = 10
ALLOWED_TYPES = {"image/jpeg", "image/png", "image/webp", "image/jpg"}

_lock = threading.Lock()
_analyzer: FaceAnalyzer | None = None
_analyzer_models: tuple[str, ...] = ()


def recognition_settings(db: Session) -> settings_schema.Recognition:
    row = db.get(Setting, "recognition")
    return settings_schema.load("recognition", row.value if row else None)  # type: ignore[return-value]


def analyzer(models: list[str]) -> FaceAnalyzer:
    """CPU-only analyser for the API (never competes with the engine for the GPU)."""
    global _analyzer, _analyzer_models
    key = tuple(models)
    with _lock:
        if _analyzer is None or _analyzer_models != key:
            _analyzer = FaceAnalyzer(list(models), detector="det_10g", threads=2)
            _analyzer_models = key
        return _analyzer


# ---------------------------------------------------------------- live check (webcam)


def check_frame(db: Session, data: bytes) -> dict[str, Any]:
    """POST /api/enroll/check: one webcam frame, stores nothing."""
    rs = recognition_settings(db)
    img = decode_image(data)
    an = analyzer(rs.models_to_store)
    faces = an.faces(img, embed=False)
    h, w = img.shape[:2]
    if not faces:
        return {"status": "no_face", "message": "no face found", "faces": 0}
    face, several = pick_main_face(faces, img.shape)
    assert face is not None
    probs = enrollment_problems(face.quality, min_face_px=rs.enroll_min_face_px,
                                min_det_score=rs.enroll_min_det_score, max_yaw=rs.enroll_max_yaw,
                                min_blur=rs.enroll_min_blur)
    box = [float(face.box[0] / w), float(face.box[1] / h), float(face.box[2] / w),
           float(face.box[3] / h)]
    if several and len([f for f in faces if (f.box[2] - f.box[0]) > 0.5 * (face.box[2] - face.box[0])]) > 1:
        return {"status": "two_faces", "message": "two faces", "faces": len(faces), "box": box,
                "quality": face.quality.as_dict()}
    if probs:
        return {"status": "adjust", "message": probs[0], "problems": probs, "faces": len(faces),
                "box": box, "quality": face.quality.as_dict()}
    return {"status": "good", "message": "good", "faces": len(faces), "box": box,
            "quality": face.quality.as_dict()}


# ---------------------------------------------------------------- enrollment


@dataclass
class Candidate:
    """One photo/crop on its way to becoming templates."""
    label: str                       # file name or crop id, echoed back to the client
    crop: np.ndarray                 # aligned 112x112 BGR
    image: np.ndarray                # photo to keep (original or context crop)
    quality: Quality
    source: str
    warnings: list[str] = field(default_factory=list)
    embeddings: dict[str, np.ndarray] = field(default_factory=dict)


def candidate_from_photo(db: Session, label: str, data: bytes, source: str) -> tuple[Candidate | None, list[str]]:
    rs = recognition_settings(db)
    try:
        img = decode_image(data)
    except Exception:
        return None, ["not a readable JPG, PNG or WebP image"]
    an = analyzer(rs.models_to_store)
    faces = an.faces(img, embed=True)
    if not faces:
        return None, ["no face found"]
    face, several = pick_main_face(faces, img.shape)
    assert face is not None
    probs = enrollment_problems(face.quality, min_face_px=rs.enroll_min_face_px,
                                min_det_score=rs.enroll_min_det_score, max_yaw=rs.enroll_max_yaw,
                                min_blur=rs.enroll_min_blur)
    if probs:
        return None, probs
    c = Candidate(label, face.crop, img, face.quality, source, embeddings=dict(face.embeddings))
    if several:
        c.warnings.append(f"{len(faces)} faces in the photo; used the largest one near the centre")
    return c, []


def candidate_from_crop(db: Session, label: str, crop112: np.ndarray, image: np.ndarray | None,
                        source: str, quality: Quality | None = None) -> Candidate:
    """Camera / unknown-face crops are already aligned: embed them with every stored model."""
    rs = recognition_settings(db)
    an = analyzer(rs.models_to_store)
    if quality is None:
        kps = np.array([[38.3, 51.7], [73.5, 51.5], [56.0, 71.7], [41.5, 92.4], [70.7, 92.2]],
                       np.float32)
        quality = measure(np.array([0, 0, 112, 112], np.float32), 0.9, kps, crop112)
    embs = an.embed_crops([crop112])
    return Candidate(label, crop112, image if image is not None else crop112, quality, source,
                     embeddings={m: e[0] for m, e in embs.items()})


def primary_model(rs: settings_schema.Recognition) -> str:
    return "w600k_r50" if "w600k_r50" in rs.models_to_store else rs.models_to_store[0]


def employee_mean(db: Session, employee_id: uuid.UUID, model: str) -> np.ndarray | None:
    rows = db.execute(select(FaceTemplate.embedding).where(
        FaceTemplate.employee_id == employee_id, FaceTemplate.model_name == model,
        FaceTemplate.is_active.is_(True))).scalars().all()
    if not rows:
        return None
    m = np.mean(np.asarray([np.asarray(r, np.float32) for r in rows]), axis=0)
    return m / max(1e-12, float(np.linalg.norm(m)))


def nearest_other(db: Session, emb: np.ndarray, model: str, exclude: uuid.UUID | None,
                  limit: int = 1) -> list[dict]:
    """pgvector: closest templates of OTHER employees (cosine)."""
    dist = FaceTemplate.embedding.cosine_distance(emb.tolist())
    q = (select(Employee.id, Employee.full_name, Employee.employee_code,
                func.min(dist).label("d"))
         .join(Employee, Employee.id == FaceTemplate.employee_id)
         .where(FaceTemplate.model_name == model, FaceTemplate.is_active.is_(True))
         .group_by(Employee.id, Employee.full_name, Employee.employee_code)
         .order_by(func.min(dist)).limit(limit))
    if exclude is not None:
        q = q.where(FaceTemplate.employee_id != exclude)
    return [{"employee_id": str(r.id), "full_name": r.full_name, "employee_code": r.employee_code,
             "score": round(1.0 - float(r.d), 4)} for r in db.execute(q)]


def active_count(db: Session, employee_id: uuid.UUID, model: str, *, auto: bool | None = None) -> int:
    q = select(func.count()).select_from(FaceTemplate).where(
        FaceTemplate.employee_id == employee_id, FaceTemplate.model_name == model,
        FaceTemplate.is_active.is_(True))
    if auto is True:
        q = q.where(FaceTemplate.source == "auto")
    elif auto is False:
        q = q.where(FaceTemplate.source != "auto")
    return int(db.execute(q).scalar_one())


def enroll(db: Session, employee: Employee, candidates: list[Candidate], *,
           confirm_duplicate: bool = False, override_same_person: bool = False) -> dict[str, Any]:
    """Run same-person / duplicate / limit checks, store files and rows in one transaction.

    Returns {accepted: [...], rejected: [...], needs_confirmation: [...], warnings: [...]}.
    Nothing is written if a duplicate needs confirmation and confirm_duplicate is false."""
    rs = recognition_settings(db)
    pm = primary_model(rs)
    accepted: list[dict] = []
    rejected: list[dict] = []
    confirm: list[dict] = []
    mean = employee_mean(db, employee.id, pm)
    batch_embs: list[np.ndarray] = []
    room = MAX_TEMPLATES - active_count(db, employee.id, pm, auto=False)

    keep: list[Candidate] = []
    for c in candidates:
        e = c.embeddings[pm]
        ref = mean
        if ref is None and batch_embs:
            m = np.mean(batch_embs, axis=0)
            ref = m / max(1e-12, float(np.linalg.norm(m)))
        if ref is not None:
            s = float(np.dot(e, ref))
            if s < rs.same_person_min and not override_same_person:
                rejected.append({"label": c.label, "reasons": ["this looks like a different person"],
                                 "same_person_score": round(s, 3), "overridable": True})
                continue
        dup = nearest_other(db, e, pm, employee.id)
        if dup and dup[0]["score"] >= rs.duplicate_warn:
            d = dup[0]
            msg = f"may already be registered as {d['full_name']} ({d['employee_code']})"
            if not confirm_duplicate:
                confirm.append({"label": c.label, "message": msg, **d})
                continue
            c.warnings.append(msg)
        if c.source != "auto" and room <= 0:
            rejected.append({"label": c.label, "reasons": [f"already {MAX_TEMPLATES} faces; delete one first"]})
            continue
        room -= 1
        batch_embs.append(e)
        keep.append(c)

    if confirm and not confirm_duplicate:
        # The admin must confirm before saving: write nothing yet.
        return {"accepted": [], "rejected": rejected, "needs_confirmation": confirm,
                "warnings": [], "saved": False}

    written_files: list[str] = []
    try:
        for c in keep:
            tid = uuid.uuid4()
            img_rel = f"faces/{employee.id}/{tid}.jpg"
            crop_rel = f"crops/{employee.id}/{tid}.png"
            written_files += [storage.save_jpeg(img_rel, c.image, 90), storage.save_png(crop_rel, c.crop)]
            first = True
            for model in rs.models_to_store:
                db.add(FaceTemplate(id=tid if first else uuid.uuid4(), employee_id=employee.id,
                                    model_name=model, embedding=c.embeddings[model].tolist(),
                                    source=c.source, quality=float(c.quality.score),
                                    image_path=img_rel, crop_path=crop_rel, is_active=True))
                first = False
            accepted.append({"label": c.label, "template_id": str(tid), "quality": c.quality.as_dict(),
                             "image_url": storage.media_url(img_rel),
                             "crop_url": storage.media_url(crop_rel), "warnings": c.warnings})
        if keep:
            update_profile_photo(db, employee, keep, accepted)
        db.commit()
    except Exception:
        db.rollback()
        for f in written_files:
            storage.delete(f)
        raise
    n = active_count(db, employee.id, pm, auto=False)
    warnings = [] if n >= MIN_TEMPLATES else [f"{n} face(s) enrolled; add at least {MIN_TEMPLATES}"]
    return {"accepted": accepted, "rejected": rejected, "needs_confirmation": [],
            "warnings": warnings, "saved": bool(accepted), "face_count": n}


def update_profile_photo(db: Session, employee: Employee, keep: list[Candidate], accepted: list[dict]) -> None:
    """The best-quality enrolled photo becomes the profile photo."""
    best_i = int(np.argmax([c.quality.score for c in keep]))
    best_q = keep[best_i].quality.score
    current_q = None
    if employee.profile_photo:
        current_q = db.execute(select(func.max(FaceTemplate.quality)).where(
            FaceTemplate.employee_id == employee.id,
            FaceTemplate.image_path == employee.profile_photo)).scalar()
    if current_q is None or best_q > float(current_q):
        employee.profile_photo = f"faces/{employee.id}/{accepted[best_i]['template_id']}.jpg"


def delete_template(db: Session, employee: Employee, template_id: uuid.UUID) -> bool:
    """Delete one face: every model's row for that photo, and its files."""
    t = db.get(FaceTemplate, template_id)
    if t is None or t.employee_id != employee.id:
        return False
    rows = db.execute(select(FaceTemplate).where(FaceTemplate.employee_id == employee.id,
                                                 FaceTemplate.crop_path == t.crop_path)).scalars().all()
    paths = {t.image_path, t.crop_path}
    for r in rows:
        db.delete(r)
    if employee.profile_photo in paths:
        employee.profile_photo = None
        db.flush()
        nxt = db.execute(select(FaceTemplate.image_path).where(
            FaceTemplate.employee_id == employee.id).order_by(FaceTemplate.quality.desc()).limit(1)).scalar()
        employee.profile_photo = nxt
    db.commit()
    for p in paths:
        storage.delete(p)
    return True


def templates_for(db: Session, employee_id: uuid.UUID) -> list[dict]:
    """One entry per photo (rows of all models grouped by crop_path)."""
    rows = db.execute(select(FaceTemplate).where(FaceTemplate.employee_id == employee_id)
                      .order_by(FaceTemplate.created_at)).scalars().all()
    by_crop: dict[str, dict] = {}
    for r in rows:
        e = by_crop.get(r.crop_path)
        if e is None:
            e = by_crop[r.crop_path] = {
                "id": str(r.id), "source": r.source, "quality": round(float(r.quality), 3),
                "is_active": r.is_active, "created_at": r.created_at.isoformat() if r.created_at else None,
                "image_url": storage.media_url(r.image_path), "crop_url": storage.media_url(r.crop_path),
                "models": []}
        e["models"].append(r.model_name)
    return list(by_crop.values())
