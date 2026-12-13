"""Auth dependencies, role guard (viewers: GET only), audit helper, paging helpers."""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from .db.models import AuditLog, User
from .db.session import get_db
from .security import COOKIE_NAME, read_token

READ_METHODS = {"GET", "HEAD", "OPTIONS"}


def _token_from(request: Request) -> str | None:
    tok = request.cookies.get(COOKIE_NAME)
    if tok:
        return tok
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return None


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    tok = _token_from(request)
    payload = read_token(tok) if tok else None
    if not payload or payload.get("scope") not in (None, "session"):
        raise HTTPException(401, "not logged in")
    try:
        uid = uuid.UUID(str(payload["sub"]))
    except (KeyError, ValueError):
        raise HTTPException(401, "bad session")
    user = db.get(User, uid)
    if user is None:
        raise HTTPException(401, "user no longer exists")
    request.state.user = user
    return user


def guard(request: Request, user: User = Depends(current_user)) -> User:
    """Every /api route: logged in; viewers may only call GET routes."""
    if request.method not in READ_METHODS and user.role != "admin":
        raise HTTPException(403, "admin role required")
    return user


def require_admin(user: User = Depends(current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(403, "admin role required")
    return user


def audit(db: Session, user: User | None, action: str, target: str | None = None,
          detail: dict[str, Any] | None = None) -> None:
    db.add(AuditLog(user_id=user.id if user else None, action=action, target=target,
                    detail=detail or {}))


class Paging:
    def __init__(self, page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=500),
                 sort: str | None = None, order: str = Query("desc", pattern="^(asc|desc)$"),
                 q: str | None = None):
        self.page, self.page_size, self.sort, self.order, self.q = page, page_size, sort, order, q

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


def page_out(items: list, total: int, p: Paging) -> dict:
    return {"items": items, "total": total, "page": p.page, "page_size": p.page_size}
