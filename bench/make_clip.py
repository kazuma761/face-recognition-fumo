"""Render a synthetic test clip: people (faces from insightface's sample photo) walk past a static
background one at a time, with quiet gaps (motion idle). Writes, under bench/clips/:
  sim_main.mp4 (1920x1080) and sim_sub.mp4 (1280x720), H.264, 10 fps, keyframe every 0.5 s,
  sim_truth.json: which sample person is on screen when.
Only for pipeline/load tests (identical source photos give unrealistically high scores);
accuracy is measured on real reviewed clips (bench/gt).

  python bench/make_clip.py [--seconds 60] [--fps 10]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import av
import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from facecore.analyze import FaceAnalyzer  # noqa: E402
from facecore.models import model_path  # noqa: E402

OUT = ROOT / "bench" / "clips"


def heads() -> list[np.ndarray]:
    img = cv2.imread(str(model_path("sample_t1")))
    fa = FaceAnalyzer([], "det_10g", threads=2)
    faces = sorted((f for f in fa.faces(img, embed=False) if f.quality.yaw <= 0.2), key=lambda f: f.box[0])
    h, w = img.shape[:2]
    out = []
    for f in faces:
        x1, y1, x2, y2 = f.box
        s = max(x2 - x1, y2 - y1)
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        a, b = int(max(0, cx - s * 0.9)), int(max(0, cy - s * 1.1))
        c, d = int(min(w, cx + s * 0.9)), int(min(h, cy + s * 1.3))
        out.append(img[b:d, a:c].copy())
    return out


def background(w: int, h: int) -> np.ndarray:
    y = np.linspace(0, 1, h, dtype=np.float32)[:, None]
    bg = np.zeros((h, w, 3), np.float32)
    bg[..., 0] = 90 + 50 * y
    bg[..., 1] = 95 + 45 * y
    bg[..., 2] = 100 + 40 * y
    bg = bg.astype(np.uint8)
    cv2.rectangle(bg, (int(w * .05), int(h * .15)), (int(w * .25), int(h * .9)), (60, 70, 80), -1)       # door
    cv2.rectangle(bg, (int(w * .7), int(h * .1)), (int(w * .95), int(h * .45)), (150, 160, 170), -1)     # window
    cv2.line(bg, (0, int(h * .9)), (w, int(h * .9)), (40, 40, 40), 3)
    return bg


def paste(frame: np.ndarray, head: np.ndarray, cx: float, cy: float, height: int) -> None:
    k = height / head.shape[0]
    im = cv2.resize(head, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
    hh, ww = im.shape[:2]
    mask = np.zeros((hh, ww), np.float32)
    cv2.ellipse(mask, (ww // 2, hh // 2), (int(ww * .48), int(hh * .49)), 0, 0, 360, 1.0, -1)
    mask = cv2.GaussianBlur(mask, (0, 0), max(1, ww * .03))[..., None]
    x0, y0 = int(cx - ww / 2), int(cy - hh / 2)
    H, W = frame.shape[:2]
    xa, ya, xb, yb = max(0, x0), max(0, y0), min(W, x0 + ww), min(H, y0 + hh)
    if xb <= xa or yb <= ya:
        return
    roi = frame[ya:yb, xa:xb].astype(np.float32)
    src = im[ya - y0:yb - y0, xa - x0:xb - x0].astype(np.float32)
    m = mask[ya - y0:yb - y0, xa - x0:xb - x0]
    frame[ya:yb, xa:xb] = (src * m + roi * (1 - m)).astype(np.uint8)


def schedule(seconds: float, n_people: int) -> list[dict]:
    """A pass every 7.5 s: 4.5 s walking through, 3 s empty."""
    passes, t, i = [], 1.0, 0
    order = [0, 1, 2, 3, 1, 0, 3, 2]
    while t + 4.5 < seconds:
        passes.append({"person": order[i % len(order)] % n_people, "t_start": t, "t_end": t + 4.5,
                       "direction": 1 if i % 2 == 0 else -1})
        t += 7.5
        i += 1
    return passes


def render(seconds: float, fps: int) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    hs = heads()
    passes = schedule(seconds, len(hs))
    targets = {"main": (1920, 1080), "sub": (1280, 720)}
    outs = {}
    for name, (w, h) in targets.items():
        c = av.open(str(OUT / f"sim_{name}.mp4"), "w")
        s = c.add_stream("libx264", rate=fps)
        s.width, s.height, s.pix_fmt = w, h, "yuv420p"
        s.codec_context.gop_size = max(1, fps // 2)           # keyframe every 0.5 s
        s.codec_context.max_b_frames = 0
        s.codec_context.options = {"preset": "veryfast", "tune": "zerolatency", "crf": "23",
                     "x264-params": f"keyint={max(1, fps // 2)}:min-keyint={max(1, fps // 2)}:scenecut=0"}
        outs[name] = (c, s)
    bg = background(1920, 1080)
    n = int(seconds * fps)
    for i in range(n):
        t = i / fps
        frame = bg.copy()
        for p in passes:
            if p["t_start"] <= t <= p["t_end"]:
                u = (t - p["t_start"]) / (p["t_end"] - p["t_start"])
                x = 1920 * (0.15 + 0.7 * (u if p["direction"] > 0 else 1 - u))
                height = int(330 + 120 * np.sin(np.pi * u))     # comes closer, then leaves
                paste(frame, hs[p["person"]], x, 520 + 20 * np.sin(6 * np.pi * u), height)
        for name, (w, h) in targets.items():
            img = frame if (w, h) == (1920, 1080) else cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA)
            vf = av.VideoFrame.from_ndarray(img, format="bgr24")
            c, s = outs[name]
            for pkt in s.encode(vf):
                c.mux(pkt)
    for c, s in outs.values():
        for pkt in s.encode():
            c.mux(pkt)
        c.close()
    truth = {"seconds": seconds, "fps": fps, "people": len(hs), "passes": passes}
    (OUT / "sim_truth.json").write_text(json.dumps(truth, indent=2))
    for p in range(len(hs)):
        cv2.imwrite(str(OUT / f"person{p}.jpg"), cv2.resize(hs[p], None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC))
    print(f"wrote {OUT}: {len(passes)} passes of {len(hs)} people, {n} frames")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--fps", type=int, default=10)
    a = ap.parse_args()
    render(a.seconds, a.fps)
