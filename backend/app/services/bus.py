"""Redis: short-lived messages only (overlays, heartbeats, feed, jobs, engine requests)."""
from __future__ import annotations

import json
import time
import uuid
from typing import Any

import redis
import redis.asyncio as aioredis

from ..config import get_config

FEED = "feed"
STATUS_CHANNEL = "status"
STATUS_KEY = "engine:status"
ENGINE_REQ = "engine:req"


def overlay_channel(camera_id: int) -> str:
    return f"overlay:{camera_id}"


_sync: redis.Redis | None = None


def r() -> redis.Redis:
    global _sync
    if _sync is None:
        _sync = redis.Redis.from_url(get_config().redis_url, decode_responses=True,
                                     socket_connect_timeout=2, socket_timeout=5)
    return _sync


def ar() -> aioredis.Redis:
    return aioredis.Redis.from_url(get_config().redis_url, decode_responses=True)


def engine_status() -> dict[str, Any] | None:
    try:
        raw = r().get(STATUS_KEY)
    except redis.RedisError:
        return None
    if not raw:
        return None
    st = json.loads(raw)
    st["age_s"] = round(time.time() - float(st.get("ts", 0)), 1)
    st["online"] = st["age_s"] < 10
    return st


def engine_request(kind: str, payload: dict[str, Any], timeout: float = 4.0) -> dict | None:
    """Ask the running engine for something (e.g. live crops) and wait for its reply."""
    req_id = uuid.uuid4().hex
    msg = {"id": req_id, "type": kind, **payload}
    try:
        receivers = r().publish(ENGINE_REQ, json.dumps(msg))
        if not receivers:
            return None
        res = r().blpop([f"engine:resp:{req_id}"], timeout=timeout)
    except redis.RedisError:
        return None
    if not res:
        return None
    return json.loads(res[1])


def engine_command(cmd: str, **kw: Any) -> int:
    try:
        return int(r().publish(ENGINE_REQ, json.dumps({"id": uuid.uuid4().hex, "type": cmd, **kw})))
    except redis.RedisError:
        return 0


# ---------------------------------------------------------------- jobs (job:<id>)


def job_create(kind: str) -> str:
    jid = uuid.uuid4().hex[:12]
    job_update(jid, kind=kind, state="queued", progress=0, total=0, report=None, error=None,
               created=time.time())
    return jid


def job_update(jid: str, **fields: Any) -> None:
    key = f"job:{jid}"
    cur = job_get(jid) or {"id": jid}
    cur.update(fields)
    r().set(key, json.dumps(cur, default=str), ex=7 * 24 * 3600)


def job_get(jid: str) -> dict | None:
    raw = r().get(f"job:{jid}")
    return json.loads(raw) if raw else None
