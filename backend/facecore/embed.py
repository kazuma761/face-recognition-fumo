"""ArcFace recognisers (w600k_r50, w600k_mbf) on sessions we built ourselves.

With insightface installed, its ``ArcFaceONNX`` class is used through ``session=``; otherwise a
vendored equivalent (same normalisation: (x - 127.5) / 127.5, RGB). Output: L2-normalised
float32 [N, 512].
"""
from __future__ import annotations

import threading

import cv2
import numpy as np

from .device import DeviceConfig, make_session
from .models import model_path

try:
    from insightface.model_zoo.arcface_onnx import ArcFaceONNX as _InsightArcFace  # type: ignore

    HAVE_INSIGHTFACE = True
except Exception:  # pragma: no cover
    _InsightArcFace = None
    HAVE_INSIGHTFACE = False


class _VendoredArcFace:
    def __init__(self, model_file: str, session):
        self.model_file = model_file
        self.session = session
        self.input_mean, self.input_std = 127.5, 127.5   # w600k_* models
        inp = session.get_inputs()[0]
        self.input_name = inp.name
        self.input_shape = inp.shape
        self.input_size = tuple(inp.shape[2:4][::-1])
        self.output_names = [o.name for o in session.get_outputs()]

    def prepare(self, ctx_id: int = 0, **kwargs) -> None:
        return None

    def get_feat(self, imgs):
        if not isinstance(imgs, list):
            imgs = [imgs]
        blob = cv2.dnn.blobFromImages(imgs, 1.0 / self.input_std, self.input_size,
                                      (self.input_mean,) * 3, swapRB=True)
        return self.session.run(self.output_names, {self.input_name: blob})[0]


class Recognizer:
    def __init__(self, name: str, cfg: DeviceConfig, threads: int | None = None, session=None,
                 max_batch: int = 32):
        self.name = name
        path = model_path(name)
        self.session = session or make_session(path, cfg, intra_threads=threads, name=name)
        if HAVE_INSIGHTFACE:
            self.impl = _InsightArcFace(model_file=str(path), session=self.session)
            self.impl.prepare(0)
        else:
            self.impl = _VendoredArcFace(str(path), self.session)
        self.backend = "insightface" if HAVE_INSIGHTFACE else "vendored"
        b = self.session.get_inputs()[0].shape[0]
        self.max_batch = max_batch if not isinstance(b, int) else max(1, min(b, max_batch))
        self._lock = threading.Lock()

    def embed(self, crops: list[np.ndarray] | np.ndarray) -> np.ndarray:
        """Aligned 112x112 BGR crops -> L2-normalised [N,512] float32."""
        if isinstance(crops, np.ndarray) and crops.ndim == 3:
            crops = [crops]
        crops = list(crops)
        if not crops:
            return np.zeros((0, 512), np.float32)
        out = []
        for i in range(0, len(crops), self.max_batch):
            feats = np.asarray(self.impl.get_feat(crops[i:i + self.max_batch]), np.float32)
            out.append(feats.reshape(len(crops[i:i + self.max_batch]), -1))
        emb = np.concatenate(out, axis=0)
        return l2n(emb)


def l2n(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, np.float32)
    n = np.linalg.norm(x, axis=-1, keepdims=True)
    return x / np.maximum(n, 1e-12)
