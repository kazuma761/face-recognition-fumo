from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import settings_schema
from ..db.models import Setting, User
from ..db.session import get_db
from ..deps import audit, require_admin
from ..security import decrypt, encrypt, mask_url
from ..services import notifications

router = APIRouter(prefix="/api/settings", tags=["settings"], dependencies=[Depends(require_admin)])

SECRET_FIELDS = {"smtp_password_enc": "smtp_password", "webhook_url_enc": "webhook_url",
                 "webhook_secret_enc": "webhook_secret"}


def read_value(db: Session, key: str) -> dict[str, Any]:
    row = db.get(Setting, key)
    return settings_schema.load(key, row.value if row else None).model_dump()


def public_value(key: str, value: dict[str, Any]) -> dict[str, Any]:
    """Never return secrets in full."""
    if key != "notifications":
        return value
    out = dict(value)
    for enc, plain in SECRET_FIELDS.items():
        tok = out.pop(enc, None)
        if not tok:
            out[plain] = None
        elif plain == "webhook_url":
            try:
                out[plain] = mask_url(decrypt(tok.encode()))
            except RuntimeError:
                out[plain] = "***"
        else:
            out[plain] = "***"
    return out


@router.get("")
def all_settings(db: Session = Depends(get_db)):
    return {k: public_value(k, read_value(db, k)) for k in settings_schema.SCHEMAS} | {
        "_note": settings_schema.RESTART_NOTE}


@router.get("/{key}")
def get_setting(key: str, db: Session = Depends(get_db)):
    if key not in settings_schema.SCHEMAS:
        raise HTTPException(404, "unknown setting")
    return public_value(key, read_value(db, key))


@router.put("/{key}")
def put_setting(key: str, body: dict[str, Any] = Body(...), db: Session = Depends(get_db),
                user: User = Depends(require_admin)):
    if key not in settings_schema.SCHEMAS:
        raise HTTPException(404, "unknown setting")
    current = read_value(db, key)
    incoming = dict(body)
    if key == "notifications":
        for enc, plain in SECRET_FIELDS.items():
            incoming.pop(enc, None)
            if plain in incoming:
                v = incoming.pop(plain)
                if v in (None, ""):
                    current[enc] = None
                elif v != "***" and not (plain == "webhook_url" and "***" in str(v)):
                    current[enc] = encrypt(str(v)).decode()
    merged = {**current, **incoming}
    try:
        value = settings_schema.validate(key, merged)
    except ValidationError as e:
        raise HTTPException(422, e.errors(include_url=False, include_context=False))
    row = db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=value, updated_by=user.id))
    else:
        row.value = value
        row.updated_by = user.id
    changed = {k: v for k, v in value.items() if current.get(k) != v and not k.endswith("_enc")}
    audit(db, user, "settings.update", key, {"changed": changed})
    db.commit()   # settings_notify -> engine reloads live
    return public_value(key, value)


@router.get("/recognition/stats")
def recognition_stats(db: Session = Depends(get_db)):
    """What the thresholds did over the last 7 days."""
    rs = read_value(db, "recognition")
    counts = dict(db.execute(text("""SELECT decision, count(*) FROM events
        WHERE decided_at >= now() - interval '7 days' AND NOT is_duplicate GROUP BY decision""")).all())
    hist = db.execute(text("""SELECT width_bucket(score, 0, 1, 20) AS b, decision, count(*)
        FROM events WHERE decided_at >= now() - interval '7 days' AND score IS NOT NULL
        GROUP BY b, decision ORDER BY b""")).all()
    near = db.execute(text("""SELECT
          count(*) FILTER (WHERE decision='recognized' AND score < :s + 0.05) AS rec_near_single,
          count(*) FILTER (WHERE decision='unknown' AND score >= :m - 0.05) AS unk_near_mean,
          percentile_cont(0.05) WITHIN GROUP (ORDER BY score) FILTER (WHERE decision='recognized') AS rec_p05,
          percentile_cont(0.95) WITHIN GROUP (ORDER BY score) FILTER (WHERE decision='unknown') AS unk_p95
        FROM events WHERE decided_at >= now() - interval '7 days' AND score IS NOT NULL"""),
        {"s": rs["accept_single"], "m": rs["accept_mean"]}).one()
    return {
        "recognized": counts.get("recognized", 0), "unknown": counts.get("unknown", 0),
        "histogram": [{"from": round((b - 1) / 20, 2), "to": round(b / 20, 2), "decision": d, "count": n}
                      for b, d, n in hist if b is not None],
        "recognized_within_0_05_of_accept_single": near.rec_near_single,
        "unknown_within_0_05_of_accept_mean": near.unk_near_mean,
        "recognized_score_p05": round(near.rec_p05, 3) if near.rec_p05 is not None else None,
        "unknown_score_p95": round(near.unk_p95, 3) if near.unk_p95 is not None else None,
        "thresholds": {k: rs[k] for k in ("accept_single", "accept_mean", "min_margin")},
    }


@router.post("/notifications/test")
def test_notification(channel: str = "webhook", db: Session = Depends(get_db),
                      user: User = Depends(require_admin)):
    """Only when an admin presses "Send test"; nothing is sent automatically during development."""
    cfg = read_value(db, "notifications")
    res = notifications.send_test(cfg, channel)
    audit(db, user, "notifications.test", channel, {"ok": res.get("ok")})
    db.commit()
    return res
