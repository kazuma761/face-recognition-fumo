"""FastAPI app: uvicorn app.main:app --port 8091 (always in venv-cpu)."""
from __future__ import annotations

import asyncio
import contextlib
import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .api import (attendance, auth, cameras, employees, enroll, events, imports, media, org,
                  settings, system, unknowns, users)
from .config import get_config
from .security import setup_logging
from .services import retention, storage
from .ws import router as ws_router

setup_logging()
log = logging.getLogger("app")


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = get_config()
    if not cfg.jwt_secret or not cfg.app_encryption_key:
        raise RuntimeError("JWT_SECRET and APP_ENCRYPTION_KEY must be set in .env")
    storage.root()
    task = asyncio.create_task(retention.nightly_loop())
    yield
    task.cancel()


app = FastAPI(title="FaceAttend API", version="0.1.0", lifespan=lifespan,
              docs_url="/api/docs", openapi_url="/api/openapi.json")

app.add_middleware(CORSMiddleware, allow_origins=[get_config().dashboard_origin],
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

for r in (auth, imports, employees, org, enroll, cameras, events, attendance, unknowns, settings,
          system, users, media):
    app.include_router(r.router)
app.include_router(ws_router)


@app.get("/api/health")
def health():
    return {"ok": True}


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):  # pragma: no cover
    log.exception("unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse({"detail": "internal error"}, status_code=500)
