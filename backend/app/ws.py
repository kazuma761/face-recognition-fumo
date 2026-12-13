"""/ws/live: relays Redis pub/sub to the dashboard. Client sends
{"subscribe": ["feed", "overlay:3", "status"]}; server forwards {"channel": ..., "data": ...}."""
from __future__ import annotations

import asyncio
import json
import logging
import re

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from .db.models import User
from .db.session import SessionLocal
from .security import COOKIE_NAME, read_token
from .services import bus

log = logging.getLogger("app.ws")
router = APIRouter()
ALLOWED = re.compile(r"^(feed|status|overlay:\d+)$")


def _auth(ws: WebSocket) -> User | None:
    tok = ws.cookies.get(COOKIE_NAME) or ws.query_params.get("token")
    payload = read_token(tok) if tok else None
    if not payload:
        return None
    db = SessionLocal()
    try:
        import uuid

        return db.get(User, uuid.UUID(payload["sub"]))
    except Exception:
        return None
    finally:
        db.close()


@router.websocket("/ws/live")
async def live(ws: WebSocket):
    user = await asyncio.to_thread(_auth, ws)
    if user is None:
        await ws.close(code=4401)
        return
    await ws.accept()
    redis = bus.ar()
    pubsub = redis.pubsub()
    subscribed: set[str] = set()

    async def reader():
        while True:
            msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
            if msg is None:
                if not subscribed:
                    await asyncio.sleep(0.2)
                continue
            ch = msg["channel"]
            try:
                data = json.loads(msg["data"])
            except (TypeError, json.JSONDecodeError):
                data = msg["data"]
            await ws.send_text(json.dumps({"channel": ch, "data": data}))

    task = None
    try:
        # Send the current engine status straight away.
        st = await asyncio.to_thread(bus.engine_status)
        await ws.send_text(json.dumps({"channel": "status", "data": st or {"online": False}}))
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            want = {c for c in msg.get("subscribe", []) if isinstance(c, str) and ALLOWED.match(c)}
            drop = {c for c in msg.get("unsubscribe", []) if c in subscribed}
            if msg.get("replace"):
                drop |= subscribed - want
            new = want - subscribed
            if drop:
                await pubsub.unsubscribe(*drop)
                subscribed.difference_update(drop)
            if new:
                await pubsub.subscribe(*new)
                subscribed.update(new)
            if task is None and subscribed:
                task = asyncio.create_task(reader())
            await ws.send_text(json.dumps({"channel": "_ack", "data": sorted(subscribed)}))
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("ws error")
    finally:
        if task:
            task.cancel()
        try:
            await pubsub.aclose()
            await redis.aclose()
        except Exception:
            pass
