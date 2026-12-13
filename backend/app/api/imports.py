from __future__ import annotations

import threading

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile

from ..db.models import User
from ..deps import guard
from ..services import bus, importer

router = APIRouter(prefix="/api/employees", tags=["import"], dependencies=[Depends(guard)])

MAX_ZIP = 1024 * 1024 * 1024


@router.post("/import")
async def import_employees(csv_file: UploadFile = File(..., alias="csv"),
                           zip_file: UploadFile | None = File(None, alias="zip"),
                           dry_run: bool = Query(True), user: User = Depends(guard)):
    """?dry_run=true returns the preview (nothing written); otherwise returns a job id."""
    csv_bytes = await csv_file.read()
    zip_bytes = await zip_file.read() if zip_file is not None else None
    if zip_bytes is not None and len(zip_bytes) > MAX_ZIP:
        raise HTTPException(413, "ZIP larger than 1 GB")
    if dry_run:
        import asyncio

        return await asyncio.to_thread(importer.dry_run, csv_bytes, zip_bytes)
    jid = bus.job_create("import")
    threading.Thread(target=importer.run_import, args=(jid, csv_bytes, zip_bytes, user.id),
                     daemon=True, name=f"import-{jid}").start()
    return {"job_id": jid}
