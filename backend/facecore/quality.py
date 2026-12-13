"""Face quality measures shared by enrollment (strict) and the live engine (lenient)."""
from __future__ import annotations

from dataclasses import asdict, dataclass

import cv2
import numpy as np


@dataclass
class Quality:
    face_px: float        # face box width in source pixels
    det_score: float
    yaw: float            # 0 = frontal; ~0.5+ = profile
    blur: float           # variance of Laplacian on the aligned 112x112 grey crop
    brightness: float     # mean grey level of the crop (0..255)
    overexposed: float    # fraction of near-white pixels in the crop
    score: float          # combined 0..1, used to rank crops and for auto-enrich (>= 0.8)

    def as_dict(self) -> dict:
        return {k: round(float(v), 4) for k, v in asdict(self).items()}


def yaw_proxy(kps: np.ndarray) -> float:
    """|nose x - eye midpoint x| / inter-eye distance (rotation-normalised)."""
    kps = np.asarray(kps, np.float32)
    le, re, nose = kps[0], kps[1], kps[2]
    eye_vec = re - le
    dist = float(np.linalg.norm(eye_vec))
    if dist < 1e-3:
        return 1.0
    ux = eye_vec / dist
    mid = (le + re) / 2.0
    return float(abs(np.dot(nose - mid, ux)) / dist)


def blur_score(crop_bgr: np.ndarray) -> float:
    grey = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY) if crop_bgr.ndim == 3 else crop_bgr
    return float(cv2.Laplacian(grey, cv2.CV_64F).var())


def measure(box: np.ndarray, det_score: float, kps: np.ndarray, crop112: np.ndarray) -> Quality:
    w = float(box[2] - box[0])
    yaw = yaw_proxy(kps)
    blur = blur_score(crop112)
    grey = cv2.cvtColor(crop112, cv2.COLOR_BGR2GRAY)
    # Ignore the black warp border in the corners.
    centre = grey[16:96, 16:96]
    brightness = float(centre.mean())
    over = float((centre >= 245).mean())
    size_t = min(1.0, w / 112.0)
    yaw_t = max(0.0, 1.0 - yaw / 0.5)
    blur_t = min(1.0, blur / 150.0)
    light_t = 1.0 if 60 <= brightness <= 200 else 0.6
    score = (0.30 * float(det_score) + 0.25 * size_t + 0.25 * yaw_t + 0.20 * blur_t) * light_t
    return Quality(w, float(det_score), yaw, blur, brightness, over, float(min(1.0, score)))


def enrollment_problems(q: Quality, *, min_face_px: float = 112, min_det_score: float = 0.7,
                        max_yaw: float = 0.25, min_blur: float = 60) -> list[str]:
    """Human-readable reasons to reject an enrollment photo (empty = good)."""
    out: list[str] = []
    if q.face_px < min_face_px:
        out.append("move closer")
    if q.det_score < min_det_score:
        out.append("face not clear")
    if q.yaw > max_yaw:
        out.append("look straight at the camera")
    if q.blur < min_blur:
        out.append("too blurry")
    if q.brightness < 50:
        out.append("too dark")
    if q.brightness > 210 or q.overexposed > 0.25:
        out.append("too bright")
    return out


def live_ok(q: Quality, *, min_face_px: float = 60, min_det_score: float = 0.6,
            max_yaw: float = 0.35, min_blur: float = 40) -> bool:
    return (q.face_px >= min_face_px and q.det_score >= min_det_score and q.yaw <= max_yaw
            and q.blur >= min_blur)
