"""Similarity alignment of a face to the ArcFace 112x112 template (same as insightface norm_crop)."""
from __future__ import annotations

import cv2
import numpy as np

ARCFACE_DST = np.array(
    [[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366], [41.5493, 92.3655],
     [70.7299, 92.2041]], dtype=np.float32)


def umeyama(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """2x3 similarity transform (rotation, uniform scale, translation) mapping src -> dst.
    Same estimator as skimage.transform.SimilarityTransform used by insightface."""
    src = np.asarray(src, np.float64)
    dst = np.asarray(dst, np.float64)
    n, m = src.shape
    src_mean, dst_mean = src.mean(0), dst.mean(0)
    src_d, dst_d = src - src_mean, dst - dst_mean
    A = dst_d.T @ src_d / n
    d = np.ones((m,), np.float64)
    if np.linalg.det(A) < 0:
        d[m - 1] = -1
    T = np.eye(m + 1, dtype=np.float64)
    U, S, V = np.linalg.svd(A)
    rank = np.linalg.matrix_rank(A)
    if rank == 0:
        return np.full((2, 3), np.nan)
    if rank == m - 1:
        if np.linalg.det(U) * np.linalg.det(V) > 0:
            T[:m, :m] = U @ V
        else:
            s = d[m - 1]
            d[m - 1] = -1
            T[:m, :m] = U @ np.diag(d) @ V
            d[m - 1] = s
    else:
        T[:m, :m] = U @ np.diag(d) @ V
    scale = 1.0 / src_d.var(0).sum() * (S @ d)
    T[:m, m] = dst_mean - scale * (T[:m, :m] @ src_mean.T)
    T[:m, :m] *= scale
    return T[:2, :]


def estimate_norm(kps: np.ndarray, image_size: int = 112) -> np.ndarray:
    assert kps.shape == (5, 2)
    ratio = float(image_size) / 112.0
    dst = ARCFACE_DST * ratio
    return umeyama(kps, dst).astype(np.float32)


def norm_crop(img: np.ndarray, kps: np.ndarray, image_size: int = 112) -> np.ndarray:
    M = estimate_norm(np.asarray(kps, np.float32), image_size)
    return cv2.warpAffine(img, M, (image_size, image_size), borderValue=0.0)
