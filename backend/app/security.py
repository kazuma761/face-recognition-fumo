"""Passwords (Argon2), JWT sessions, Fernet encryption at rest, and credential masking for logs."""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.fernet import Fernet, InvalidToken

from .config import get_config

_ph = PasswordHasher()
COOKIE_NAME = "fa_session"

# ---------------------------------------------------------------- passwords


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return _ph.verify(hashed, pw)
    except (VerificationError, InvalidHashError):
        return False


# ---------------------------------------------------------------- JWT


def make_token(user_id: str, role: str, hours: int | None = None) -> str:
    cfg = get_config()
    if not cfg.jwt_secret:
        raise RuntimeError("JWT_SECRET is not set (.env)")
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=hours or cfg.session_hours)).timestamp()),
    }
    return jwt.encode(payload, cfg.jwt_secret, algorithm="HS256")


def read_token(token: str) -> dict[str, Any] | None:
    cfg = get_config()
    try:
        return jwt.decode(token, cfg.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None


# ---------------------------------------------------------------- Fernet


def _fernet() -> Fernet:
    key = get_config().app_encryption_key
    if not key:
        raise RuntimeError("APP_ENCRYPTION_KEY is not set (.env)")
    return Fernet(key.encode())


def encrypt(text: str) -> bytes:
    return _fernet().encrypt(text.encode())


def decrypt(blob: bytes | memoryview | None) -> str | None:
    if blob is None:
        return None
    try:
        return _fernet().decrypt(bytes(blob)).decode()
    except InvalidToken as e:
        raise RuntimeError("cannot decrypt value: APP_ENCRYPTION_KEY changed?") from e


# ---------------------------------------------------------------- masking

# scheme://user:password@host  ->  scheme://user:***@host
_URL_CRED = re.compile(r"(?P<scheme>[a-zA-Z][a-zA-Z0-9+.\-]*://)(?P<user>[^:/@\s]+):(?P<pw>[^@\s]+)@")
# scheme://password@host (user-only form is left alone; token-only forms are rare for RTSP)
_KV_SECRET = re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api_key)=([^&\s]+)")


def mask_url(text: str | None) -> str | None:
    """Mask credentials in any URL inside ``text``: scheme://user:pass@host -> scheme://user:***@host."""
    if text is None:
        return None
    text = _URL_CRED.sub(lambda m: f"{m['scheme']}{m['user']}:***@", text)
    return _KV_SECRET.sub(lambda m: f"{m.group(1)}=***", text)


def with_credentials(url: str, user: str, password: str) -> str:
    """Put user and password into a URL (percent-encoded). Used to build relay and test URLs, so
    no credential-carrying URL is ever written literally in the source."""
    from urllib.parse import quote, urlsplit, urlunsplit

    p = urlsplit(url)
    host = p.netloc.rsplit("@", 1)[-1]
    return urlunsplit((p.scheme, f"{quote(user, safe='')}:{quote(password, safe='')}@{host}", p.path, p.query,
                       p.fragment))


class MaskingFilter(logging.Filter):
    """Logging filter that masks credentials in every record (message and args)."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # pragma: no cover - malformed record
            return True
        masked = mask_url(msg)
        if masked != msg or record.args:
            record.msg = masked
            record.args = None
        return True


def install_log_masking() -> None:
    """Attach the masking filter to the root logger and all of its handlers (idempotent)."""
    root = logging.getLogger()
    if not any(isinstance(f, MaskingFilter) for f in root.filters):
        root.addFilter(MaskingFilter())
    for h in root.handlers:
        if not any(isinstance(f, MaskingFilter) for f in h.filters):
            h.addFilter(MaskingFilter())
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "engine", "app", "facecore"):
        lg = logging.getLogger(name)
        if not any(isinstance(f, MaskingFilter) for f in lg.filters):
            lg.addFilter(MaskingFilter())


def setup_logging(level: int = logging.INFO) -> None:
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    install_log_masking()


# ---------------------------------------------------------------- login rate limit


class RateLimiter:
    """In-memory sliding window: at most ``limit`` hits per ``window`` seconds per key."""

    def __init__(self, limit: int = 5, window: float = 60.0):
        self.limit, self.window = limit, window
        self._hits: dict[str, list[float]] = {}

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        hits = [t for t in self._hits.get(key, []) if now - t < self.window]
        if len(hits) >= self.limit:
            self._hits[key] = hits
            return False
        hits.append(now)
        self._hits[key] = hits
        return True
