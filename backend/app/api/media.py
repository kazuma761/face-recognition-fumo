"""/api/media-auth (called by MediaMTX) and /media/{path} (face images and snapshots, logged-in only)."""
from __future__ import annotations

import hmac
import mimetypes
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from ..config import get_config
from ..db.models import User
from ..deps import current_user
from ..security import read_token
from ..services import storage

router = APIRouter(tags=["media"])


def _engine_ok(user: str | None, password: str | None) -> bool:
    tok = get_config().engine_media_token
    return bool(tok) and user == "engine" and hmac.compare_digest(password or "", tok)


@router.post("/api/media-auth")
async def media_auth(request: Request):
    """MediaMTX authHTTPAddress. 200 = allowed, 401 = denied.
    Engine: user 'engine' + ENGINE_MEDIA_TOKEN (read and publish, for simulated cameras).
    Dashboard: a short-lived media JWT from /api/auth/media-token (Bearer or ?token=), read only."""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "bad request")
    action = body.get("action")
    if _engine_ok(body.get("user"), body.get("password")) and action in ("read", "publish", "playback"):
        return {"ok": True}
    if action != "read":
        raise HTTPException(401, "denied")
    tok = body.get("token") or ""
    if not tok:
        q = parse_qs(body.get("query") or "")
        tok = (q.get("token") or q.get("jwt") or [""])[0]
    if not tok and body.get("password"):
        tok = body.get("password")
    payload = read_token(tok) if tok else None
    if payload and payload.get("scope") in ("media", None) and payload.get("sub"):
        return {"ok": True}
    raise HTTPException(401, "denied")


@router.get("/media/{path:path}")
def media(path: str, _: User = Depends(current_user)):
    try:
        p = storage.abs_path(path)
    except ValueError:
        raise HTTPException(404, "not found")
    if not p.is_file():
        raise HTTPException(404, "not found")
    mt = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    return FileResponse(p, media_type=mt, headers={"Cache-Control": "private, max-age=3600"})
