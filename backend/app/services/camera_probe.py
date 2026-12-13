"""Test an RTSP URL with PyAV: snapshot, resolution, codec, fps, keyframe interval, warnings."""
from __future__ import annotations

import base64
import logging
import time
from fractions import Fraction

import cv2

from ..security import mask_url

log = logging.getLogger("app.camera_probe")

OPEN_OPTS = {"rtsp_transport": "tcp", "timeout": "5000000", "stimeout": "5000000",
             "fflags": "nobuffer", "flags": "low_delay"}


def probe(url: str, seconds: float = 3.0, open_timeout: float = 5.0) -> dict:
    import av

    t0 = time.monotonic()
    try:
        container = av.open(url, options=OPEN_OPTS, timeout=(open_timeout, open_timeout))
    except Exception as e:
        return {"ok": False, "error": f"cannot open {mask_url(url)}: {mask_url(str(e))}"}
    try:
        vs = next((s for s in container.streams if s.type == "video"), None)
        if vs is None:
            return {"ok": False, "error": "no video stream"}
        vs.thread_type = "AUTO"
        codec = vs.codec_context.name
        frames = 0
        key_times: list[float] = []
        snapshot = None
        width = height = None
        first_ts = None
        last_ts = None
        start = time.monotonic()
        for packet in container.demux(vs):
            if packet.pts is not None and packet.time_base is not None:
                ts = float(packet.pts * packet.time_base)
                first_ts = ts if first_ts is None else first_ts
                last_ts = ts
                if packet.is_keyframe:
                    key_times.append(ts)
            for frame in packet.decode():
                frames += 1
                width, height = frame.width, frame.height
                if snapshot is None:
                    snapshot = frame.to_ndarray(format="bgr24")
            if time.monotonic() - start >= seconds and snapshot is not None:
                break
            if time.monotonic() - t0 > seconds + open_timeout + 3:
                break
        elapsed = time.monotonic() - start
        rate = vs.average_rate or vs.guessed_rate
        fps_declared = float(rate) if isinstance(rate, (Fraction, int, float)) and rate else None
        fps_measured = round(frames / elapsed, 2) if elapsed > 0 else None
        if last_ts is not None and first_ts is not None and last_ts > first_ts and frames > 1:
            fps_measured = round((frames - 1) / (last_ts - first_ts), 2)
        gop = None
        if len(key_times) >= 2:
            diffs = [b - a for a, b in zip(key_times, key_times[1:]) if b > a]
            gop = round(sum(diffs) / len(diffs), 2) if diffs else None
        snap_b64 = None
        if snapshot is not None:
            ok, buf = cv2.imencode(".jpg", snapshot, [cv2.IMWRITE_JPEG_QUALITY, 80])
            snap_b64 = base64.b64encode(buf.tobytes()).decode() if ok else None
        return {"ok": snapshot is not None, "codec": codec, "width": width, "height": height,
                "fps": fps_measured, "fps_declared": round(fps_declared, 2) if fps_declared else None,
                "keyframe_interval_s": gop, "keyframes_seen": len(key_times),
                "snapshot_jpeg_b64": snap_b64, "measured_s": round(elapsed, 2),
                "error": None if snapshot is not None else "no frame decoded"}
    except Exception as e:
        return {"ok": False, "error": mask_url(str(e))}
    finally:
        container.close()


def warnings_for(main: dict, sub: dict | None) -> list[str]:
    w: list[str] = []
    for label, r in (("main", main), ("sub", sub)):
        if not r or not r.get("ok"):
            continue
        if r.get("codec") in ("hevc", "h265"):
            w.append(f"{label} stream is H.265: costs about 1.5 to 2x more CPU to decode; switch to H.264 if the camera allows")
        gop = r.get("keyframe_interval_s")
        if gop and gop > 2:
            w.append(f"{label} keyframe interval {gop}s: set GOP to 0.5 to 1 s for the CPU profile")
        if label == "main" and r.get("keyframes_seen", 0) < 2:
            w.append("main stream: fewer than 2 keyframes in 3 s; the CPU profile needs keyframes every 0.5 to 1 s")
    if sub is None or not sub.get("ok"):
        w.append("no sub-stream: CPU profile will decode the main stream; expect higher CPU")
    elif (sub.get("width") or 0) < 640:
        w.append("sub-stream under 640 px wide: CPU profile will decode the main stream; expect higher CPU")
    return w
