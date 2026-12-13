"""One-call face analysis used by the API (enrollment, search, camera tests): CPU only."""
from __future__ import annotations

import io
from dataclasses import dataclass, field

import cv2
import numpy as np
from PIL import Image, ImageOps

from .align import norm_crop
from .detect import SCRFDDetector
from .device import DeviceConfig
from .embed import Recognizer
from .quality import Quality, measure


@dataclass
class Face:
    box: np.ndarray
    score: float
    kps: np.ndarray
    crop: np.ndarray            # aligned 112x112 BGR
    quality: Quality
    embeddings: dict[str, np.ndarray] = field(default_factory=dict)


def decode_image(data: bytes) -> np.ndarray:
    """Bytes (JPG/PNG/WebP) -> BGR array with EXIF orientation applied and EXIF dropped."""
    with Image.open(io.BytesIO(data)) as im:
        im = ImageOps.exif_transpose(im)
        im = im.convert("RGB")
        arr = np.asarray(im)
    return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)


class FaceAnalyzer:
    """det_10g at 640 (accurate; enrollment is rare) + every recogniser in ``models``."""

    def __init__(self, models: list[str], detector: str = "det_10g", threads: int = 2):
        self.cfg = DeviceConfig("cpu")
        self.detector = SCRFDDetector(detector, self.cfg, 640, det_thresh=0.5, threads=threads)
        self.recognizers = {m: Recognizer(m, self.cfg, threads=threads) for m in models}

    def faces(self, img: np.ndarray, embed: bool = True) -> list[Face]:
        dets = self.detector.detect(img)
        out: list[Face] = []
        for i in range(len(dets)):
            crop = norm_crop(img, dets.kps[i])
            q = measure(dets.boxes[i], float(dets.scores[i]), dets.kps[i], crop)
            out.append(Face(dets.boxes[i], float(dets.scores[i]), dets.kps[i], crop, q))
        if embed and out:
            for name, rec in self.recognizers.items():
                embs = rec.embed([f.crop for f in out])
                for f, e in zip(out, embs):
                    f.embeddings[name] = e
        return out

    def embed_crops(self, crops: list[np.ndarray]) -> dict[str, np.ndarray]:
        return {name: rec.embed(crops) for name, rec in self.recognizers.items()}


def pick_main_face(faces: list[Face], img_shape) -> tuple[Face | None, bool]:
    """Largest face near the centre. Returns (face, several_faces_warning)."""
    if not faces:
        return None, False
    h, w = img_shape[:2]
    cx, cy = w / 2, h / 2

    def key(f: Face) -> float:
        bw = f.box[2] - f.box[0]
        fx, fy = (f.box[0] + f.box[2]) / 2, (f.box[1] + f.box[3]) / 2
        off = np.hypot((fx - cx) / w, (fy - cy) / h)
        return float(bw * (1.0 - min(0.8, off)))

    best = max(faces, key=key)
    return best, len(faces) > 1
