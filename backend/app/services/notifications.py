"""Notifications: all off by default. Nothing is sent unless an admin enables them, except the
explicit "Send test" button. Never used by tests or development runs."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import smtplib
import time
from email.message import EmailMessage

import httpx

from ..security import decrypt, mask_url

log = logging.getLogger("app.notifications")


def _webhook(cfg: dict, payload: dict) -> dict:
    url_tok = cfg.get("webhook_url_enc")
    if not url_tok:
        return {"ok": False, "error": "no webhook URL configured"}
    url = decrypt(url_tok.encode())
    body = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    sec = cfg.get("webhook_secret_enc")
    if sec:
        sig = hmac.new(decrypt(sec.encode()).encode(), body, hashlib.sha256).hexdigest()
        headers["X-FaceAttend-Signature"] = f"sha256={sig}"
    try:
        r = httpx.post(url, content=body, headers=headers, timeout=5)
        return {"ok": r.status_code < 400, "status": r.status_code}
    except Exception as e:
        return {"ok": False, "error": mask_url(str(e))}


def _email(cfg: dict, to: list[str], subject: str, text: str) -> dict:
    if not (cfg.get("smtp_host") and cfg.get("sender") and to):
        return {"ok": False, "error": "SMTP host, sender and at least one recipient are required"}
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = cfg["sender"], ", ".join(to), subject
    msg.set_content(text)
    try:
        with smtplib.SMTP(cfg["smtp_host"], int(cfg.get("smtp_port") or 587), timeout=10) as s:
            if cfg.get("smtp_starttls", True):
                s.starttls()
            if cfg.get("smtp_user"):
                pw = decrypt(cfg["smtp_password_enc"].encode()) if cfg.get("smtp_password_enc") else ""
                s.login(cfg["smtp_user"], pw)
            s.send_message(msg)
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def send_test(cfg: dict, channel: str) -> dict:
    if channel == "webhook":
        return _webhook(cfg, {"type": "test", "ts": time.time(), "source": "faceattend"})
    recipients = sorted({r for lst in (cfg.get("recipients_by_department") or {}).values() for r in lst})
    return _email(cfg, recipients[:5], "FaceAttend test", "Test message from FaceAttend.")


def notify(cfg: dict, kind: str, payload: dict, department: str | None = None) -> None:
    """Rules engine entry point (engine side). Does nothing unless enabled by an admin."""
    if not cfg.get("enabled"):
        return
    if kind == "unknown" and payload.get("camera_id") not in (cfg.get("rule_unknown_cameras") or []):
        return
    if kind == "late" and not cfg.get("rule_employee_late"):
        return
    if cfg.get("webhook_url_enc"):
        _webhook(cfg, {"type": kind, **payload})
    rec = (cfg.get("recipients_by_department") or {}).get(department or "", [])
    if rec and cfg.get("smtp_host"):
        _email(cfg, rec, f"FaceAttend: {kind}", json.dumps(payload, indent=2, default=str))
