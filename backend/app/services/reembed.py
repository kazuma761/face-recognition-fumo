"""Re-embed every template from its stored 112x112 crop with another recogniser, so employees
never need to be photographed again when the engine's model changes."""
from __future__ import annotations

import logging
import uuid
from collections.abc import Callable

from sqlalchemy import select

from facecore.device import DeviceConfig
from facecore.embed import Recognizer

from ..db.models import FaceTemplate
from ..db.session import SessionLocal
from . import storage

log = logging.getLogger("app.reembed")


def reembed(model: str, progress: Callable[[int, int], None] | None = None, batch: int = 32) -> dict:
    rec = Recognizer(model, DeviceConfig("cpu"), threads=2)
    db = SessionLocal()
    try:
        rows = db.execute(select(FaceTemplate.employee_id, FaceTemplate.crop_path, FaceTemplate.source,
                                 FaceTemplate.quality, FaceTemplate.image_path, FaceTemplate.is_active)
                          .distinct(FaceTemplate.crop_path).order_by(FaceTemplate.crop_path)).all()
        existing = {(t.crop_path): t for t in db.execute(
            select(FaceTemplate).where(FaceTemplate.model_name == model)).scalars()}
        done = inserted = updated = missing = 0
        for i in range(0, len(rows), batch):
            chunk = rows[i:i + batch]
            crops, keep = [], []
            for r in chunk:
                img = storage.read_image(r.crop_path)
                if img is None:
                    missing += 1
                    continue
                crops.append(img)
                keep.append(r)
            if crops:
                embs = rec.embed(crops)
                for r, e in zip(keep, embs):
                    t = existing.get(r.crop_path)
                    if t is None:
                        db.add(FaceTemplate(id=uuid.uuid4(), employee_id=r.employee_id, model_name=model,
                                            embedding=e.tolist(), source=r.source, quality=r.quality,
                                            image_path=r.image_path, crop_path=r.crop_path,
                                            is_active=r.is_active))
                        inserted += 1
                    else:
                        t.embedding = e.tolist()
                        updated += 1
                db.commit()
            done += len(chunk)
            if progress:
                progress(done, len(rows))
        return {"model": model, "photos": len(rows), "inserted": inserted, "updated": updated,
                "missing_crops": missing}
    finally:
        db.close()
