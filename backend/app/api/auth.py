from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_config
from ..db.models import User
from ..db.session import get_db
from ..deps import audit, current_user
from ..security import COOKIE_NAME, RateLimiter, make_token, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])
_limiter = RateLimiter(limit=5, window=60)


class LoginIn(BaseModel):
    email: str
    password: str


def user_out(u: User) -> dict:
    return {"id": str(u.id), "email": u.email, "role": u.role,
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None}


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = request.client.host if request.client else "?"
    if not _limiter.allow(ip):
        raise HTTPException(429, "too many login attempts; wait a minute")
    user = db.execute(select(User).where(func.lower(User.email) == body.email.strip().lower())).scalar_one_or_none()
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "wrong email or password")
    user.last_login_at = datetime.now(timezone.utc)
    audit(db, user, "auth.login", user.email)
    db.commit()
    cfg = get_config()
    response.set_cookie(COOKIE_NAME, make_token(str(user.id), user.role), httponly=True,
                        samesite="lax", secure=cfg.cookie_secure, max_age=cfg.session_hours * 3600,
                        path="/")
    return user_out(user)


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(current_user)):
    return user_out(user)


@router.get("/media-token")
def media_token(user: User = Depends(current_user)):
    """Short-lived token the WHEP player sends to MediaMTX (checked by /api/media-auth)."""
    import jwt as pyjwt

    now = int(datetime.now(timezone.utc).timestamp())
    tok = pyjwt.encode({"sub": str(user.id), "scope": "media", "iat": now, "exp": now + 600},
                       get_config().jwt_secret, algorithm="HS256")
    return {"token": tok, "webrtc_base": get_config().mediamtx_webrtc_public, "expires_in": 600}
