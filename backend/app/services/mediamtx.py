"""MediaMTX control API (v3). Paths are created by the API only: cam<id> and cam<id>_sub.

Routes used (MediaMTX >= 1.0): POST /v3/config/paths/add/{name}, PATCH /v3/config/paths/patch/{name},
DELETE /v3/config/paths/delete/{name}, GET /v3/config/paths/get/{name}, GET /v3/paths/list.
"""
from __future__ import annotations

import logging

import httpx

from ..config import get_config

log = logging.getLogger("app.mediamtx")


class MediaMTXError(RuntimeError):
    pass


def main_path(camera_id: int) -> str:
    return f"cam{camera_id}"


def sub_path(camera_id: int) -> str:
    return f"cam{camera_id}_sub"


def _client() -> httpx.Client:
    return httpx.Client(base_url=get_config().mediamtx_api, timeout=5.0)


def _check(r: httpx.Response, what: str) -> None:
    if r.status_code >= 400:
        try:
            msg = r.json().get("error", r.text)
        except Exception:
            msg = r.text
        raise MediaMTXError(f"MediaMTX refused {what}: {r.status_code} {msg}")


def path_conf(source_url: str) -> dict:
    return {"source": source_url, "sourceOnDemand": False, "rtspTransport": "tcp"}


def upsert_path(name: str, source_url: str) -> None:
    with _client() as c:
        r = c.get(f"/v3/config/paths/get/{name}")
        if r.status_code == 200:
            _check(c.patch(f"/v3/config/paths/patch/{name}", json=path_conf(source_url)), f"patch {name}")
        else:
            _check(c.post(f"/v3/config/paths/add/{name}", json=path_conf(source_url)), f"add {name}")


def delete_path(name: str, missing_ok: bool = True) -> None:
    with _client() as c:
        r = c.delete(f"/v3/config/paths/delete/{name}")
        if r.status_code == 404 and missing_ok:
            return
        _check(r, f"delete {name}")


def list_paths() -> list[dict]:
    with _client() as c:
        r = c.get("/v3/paths/list", params={"itemsPerPage": 1000})
        _check(r, "list paths")
        return r.json().get("items", [])


def path_names() -> set[str]:
    return {p.get("name") for p in list_paths()}


def sync_camera(camera_id: int, main_url: str, sub_url: str | None, enabled: bool) -> None:
    """Make MediaMTX match the camera row (called after insert/update)."""
    if not enabled:
        delete_path(main_path(camera_id))
        delete_path(sub_path(camera_id))
        return
    upsert_path(main_path(camera_id), main_url)
    if sub_url:
        upsert_path(sub_path(camera_id), sub_url)
    else:
        delete_path(sub_path(camera_id))


def remove_camera(camera_id: int) -> None:
    delete_path(main_path(camera_id))
    delete_path(sub_path(camera_id))


def relay_url(camera_id: int, sub: bool = False) -> str:
    """RTSP URL of the relayed stream, with the engine's credentials (from .env)."""
    cfg = get_config()
    base = cfg.mediamtx_rtsp.rstrip("/")
    scheme, rest = base.split("://", 1)
    name = sub_path(camera_id) if sub else main_path(camera_id)
    return f"{scheme}://engine:{cfg.engine_media_token}@{rest}/{name}"


def healthy() -> bool:
    try:
        list_paths()
        return True
    except Exception:
        return False
