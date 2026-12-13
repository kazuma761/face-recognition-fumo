"""Files under DATA_DIR: faces/, crops/, snapshots/, live_crops/, unknown/. The DB stores paths
relative to DATA_DIR; they are served only through the authenticated /media route."""
from __future__ import annotations

import shutil
from pathlib import Path

import cv2
import numpy as np

from ..config import get_config

SUBDIRS = ("faces", "crops", "snapshots", "live_crops", "unknown", "imports")


def root() -> Path:
    p = get_config().data_path
    for s in SUBDIRS:
        (p / s).mkdir(parents=True, exist_ok=True)
    return p


def abs_path(rel: str) -> Path:
    base = root().resolve()
    p = (base / rel).resolve()
    if base != p and base not in p.parents:
        raise ValueError("path escapes DATA_DIR")
    return p


def save_jpeg(rel: str, img: np.ndarray, quality: int = 90) -> str:
    p = abs_path(rel)
    p.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ValueError("JPEG encode failed")
    p.write_bytes(buf.tobytes())
    return rel


def save_png(rel: str, img: np.ndarray) -> str:
    p = abs_path(rel)
    p.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise ValueError("PNG encode failed")
    p.write_bytes(buf.tobytes())
    return rel


def read_image(rel: str) -> np.ndarray | None:
    p = abs_path(rel)
    if not p.is_file():
        return None
    return cv2.imread(str(p), cv2.IMREAD_COLOR)


def delete(rel: str | None) -> None:
    if not rel:
        return
    try:
        abs_path(rel).unlink(missing_ok=True)
    except ValueError:
        pass


def delete_tree(rel: str) -> None:
    try:
        shutil.rmtree(abs_path(rel), ignore_errors=True)
    except ValueError:
        pass


def media_url(rel: str | None) -> str | None:
    return f"/media/{rel}" if rel else None


def disk_usage() -> dict:
    out = {}
    base = root()
    for s in SUBDIRS:
        total = 0
        n = 0
        for f in (base / s).rglob("*"):
            if f.is_file():
                total += f.stat().st_size
                n += 1
        out[s] = {"bytes": total, "files": n}
    du = shutil.disk_usage(base)
    out["_disk"] = {"total": du.total, "used": du.used, "free": du.free}
    return out
