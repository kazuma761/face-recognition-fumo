from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db.models import AuditLog, Setting, User
from ..db.session import get_db
from ..deps import audit, require_admin
from ..security import hash_password
from .auth import user_out

router = APIRouter(prefix="/api/users", tags=["users"], dependencies=[Depends(require_admin)])


class UserIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=200)
    role: str = Field("viewer", pattern="^(admin|viewer)$")


class UserPatch(BaseModel):
    role: str | None = Field(None, pattern="^(admin|viewer)$")
    password: str | None = Field(None, min_length=10, max_length=200)


@router.get("")
def list_users(db: Session = Depends(get_db)):
    return [user_out(u) for u in db.execute(select(User).order_by(User.email)).scalars()]


@router.post("")
def create_user(body: UserIn, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    u = User(email=body.email.lower(), password_hash=hash_password(body.password), role=body.role)
    db.add(u)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "a user with this email exists")
    audit(db, admin, "user.create", str(u.id), {"email": u.email, "role": u.role})
    db.commit()
    return user_out(u)


@router.patch("/{user_id}")
def update_user(user_id: uuid.UUID, body: UserPatch, db: Session = Depends(get_db),
                admin: User = Depends(require_admin)):
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "user not found")
    detail = {}
    if body.role and body.role != u.role:
        if u.role == "admin" and _admins(db) <= 1:
            raise HTTPException(409, "cannot demote the last admin")
        u.role = body.role
        detail["role"] = body.role
    if body.password:
        u.password_hash = hash_password(body.password)
        detail["password_reset"] = True
    audit(db, admin, "user.update", str(u.id), detail)
    db.commit()
    return user_out(u)


@router.delete("/{user_id}")
def delete_user(user_id: uuid.UUID, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "user not found")
    if u.id == admin.id:
        raise HTTPException(409, "you cannot delete yourself")
    if u.role == "admin" and _admins(db) <= 1:
        raise HTTPException(409, "cannot delete the last admin")
    # Keep the audit trail: detach references instead of deleting history.
    db.query(AuditLog).filter(AuditLog.user_id == u.id).update({AuditLog.user_id: None})
    db.query(Setting).filter(Setting.updated_by == u.id).update({Setting.updated_by: None})
    email = u.email
    db.delete(u)
    audit(db, admin, "user.delete", str(user_id), {"email": email})
    db.commit()
    return {"ok": True}


def _admins(db: Session) -> int:
    return int(db.execute(select(func.count()).select_from(User).where(User.role == "admin")).scalar_one())
