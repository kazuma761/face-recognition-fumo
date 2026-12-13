"""Face detectors: SCRFD (det_10g / det_2.5g / det_500m) and YuNet.

SCRFD sessions are built by :mod:`facecore.device` and handed to insightface's own ``SCRFD`` class
through its ``session=`` argument (insightface 0.7.3 ignores sess_options passed any other way).
Where insightface is not installed (it has no Windows wheel), a vendored copy of the same
pre/post-processing is used, so results are identical.

All detectors return a :class:`Detections` with boxes [N,4] (x1,y1,x2,y2 in input pixels),
scores [N] and 5 face points [N,5,2] in ArcFace order (image-left eye, image-right eye, nose,
image-left mouth corner, image-right mouth corner).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .device import DeviceConfig, make_session
from .models import model_path

try:  # Linux / test box: use insightface's class, as the spec asks.
    from insightface.model_zoo.scrfd import SCRFD as _InsightSCRFD  # type: ignore

    HAVE_INSIGHTFACE = True
except Exception:  # pragma: no cover - Windows dev laptops
    _InsightSCRFD = None
    HAVE_INSIGHTFACE = False


@dataclass
class Detections:
    boxes: np.ndarray   # float32 [N,4]
    scores: np.ndarray  # float32 [N]
    kps: np.ndarray     # float32 [N,5,2]

    def __len__(self) -> int:
        return int(self.boxes.shape[0])

    @staticmethod
    def empty() -> "Detections":
        return Detections(np.zeros((0, 4), np.float32), np.zeros((0,), np.float32),
                          np.zeros((0, 5, 2), np.float32))

    def offset(self, dx: float, dy: float, scale: float = 1.0) -> "Detections":
        """Map from a crop/resized image back to the original: p * scale + (dx, dy)."""
        b = self.boxes * scale
        b[:, [0, 2]] += dx
        b[:, [1, 3]] += dy
        k = self.kps * scale
        k[:, :, 0] += dx
        k[:, :, 1] += dy
        return Detections(b.astype(np.float32), self.scores, k.astype(np.float32))

    def select(self, idx) -> "Detections":
        return Detections(self.boxes[idx], self.scores[idx], self.kps[idx])


# ---------------------------------------------------------------------- vendored SCRFD


def _distance2bbox(points: np.ndarray, distance: np.ndarray) -> np.ndarray:
    x1 = points[:, 0] - distance[:, 0]
    y1 = points[:, 1] - distance[:, 1]
    x2 = points[:, 0] + distance[:, 2]
    y2 = points[:, 1] + distance[:, 3]
    return np.stack([x1, y1, x2, y2], axis=-1)


def _distance2kps(points: np.ndarray, distance: np.ndarray) -> np.ndarray:
    preds = []
    for i in range(0, distance.shape[1], 2):
        px = points[:, i % 2] + distance[:, i]
        py = points[:, i % 2 + 1] + distance[:, i + 1]
        preds.append(px)
        preds.append(py)
    return np.stack(preds, axis=-1)


def nms(dets: np.ndarray, thresh: float) -> list[int]:
    x1, y1, x2, y2, scores = dets[:, 0], dets[:, 1], dets[:, 2], dets[:, 3], dets[:, 4]
    areas = (x2 - x1 + 1) * (y2 - y1 + 1)
    order = scores.argsort()[::-1]
    keep: list[int] = []
    while order.size > 0:
        i = order[0]
        keep.append(int(i))
        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        w = np.maximum(0.0, xx2 - xx1 + 1)
        h = np.maximum(0.0, yy2 - yy1 + 1)
        inter = w * h
        ovr = inter / (areas[i] + areas[order[1:]] - inter)
        order = order[np.where(ovr <= thresh)[0] + 1]
    return keep


class _VendoredSCRFD:
    """Same maths as insightface 0.7.3 model_zoo/scrfd.py (MIT), trimmed to what we use."""

    def __init__(self, model_file: str | None = None, session=None):
        self.model_file = model_file
        self.session = session
        self.taskname = "detection"
        self.center_cache: dict = {}
        self.nms_thresh = 0.4
        self.det_thresh = 0.5
        inp = self.session.get_inputs()[0]
        shape = inp.shape
        self.input_size = None if isinstance(shape[2], str) or shape[2] is None else tuple(shape[2:4][::-1])
        self.input_name = inp.name
        outs = self.session.get_outputs()
        self.output_names = [o.name for o in outs]
        self.input_mean, self.input_std = 127.5, 128.0
        self.use_kps, self._num_anchors = False, 1
        n = len(outs)
        if n == 6:
            self.fmc, self._feat_stride_fpn, self._num_anchors = 3, [8, 16, 32], 2
        elif n == 9:
            self.fmc, self._feat_stride_fpn, self._num_anchors, self.use_kps = 3, [8, 16, 32], 2, True
        elif n == 10:
            self.fmc, self._feat_stride_fpn = 5, [8, 16, 32, 64, 128]
        elif n == 15:
            self.fmc, self._feat_stride_fpn, self.use_kps = 5, [8, 16, 32, 64, 128], True
        else:
            raise ValueError(f"unexpected SCRFD outputs: {n}")

    def prepare(self, ctx_id: int = 0, **kwargs) -> None:
        if kwargs.get("nms_thresh") is not None:
            self.nms_thresh = kwargs["nms_thresh"]
        if kwargs.get("det_thresh") is not None:
            self.det_thresh = kwargs["det_thresh"]
        if kwargs.get("input_size") is not None and self.input_size is None:
            self.input_size = kwargs["input_size"]

    def forward(self, img: np.ndarray, threshold: float):
        scores_list, bboxes_list, kpss_list = [], [], []
        input_size = tuple(img.shape[0:2][::-1])
        blob = cv2.dnn.blobFromImage(img, 1.0 / self.input_std, input_size,
                                     (self.input_mean, self.input_mean, self.input_mean), swapRB=True)
        net_outs = self.session.run(self.output_names, {self.input_name: blob})
        ih, iw = blob.shape[2], blob.shape[3]
        fmc = self.fmc
        for idx, stride in enumerate(self._feat_stride_fpn):
            scores = net_outs[idx].reshape(-1, 1)
            bbox_preds = net_outs[idx + fmc].reshape(-1, 4) * stride
            kps_preds = net_outs[idx + fmc * 2].reshape(-1, 10) * stride if self.use_kps else None
            h, w = ih // stride, iw // stride
            key = (h, w, stride)
            centers = self.center_cache.get(key)
            if centers is None:
                centers = np.stack(np.mgrid[:h, :w][::-1], axis=-1).astype(np.float32)
                centers = (centers * stride).reshape((-1, 2))
                if self._num_anchors > 1:
                    centers = np.stack([centers] * self._num_anchors, axis=1).reshape((-1, 2))
                if len(self.center_cache) < 100:
                    self.center_cache[key] = centers
            pos = np.where(scores >= threshold)[0]
            bboxes = _distance2bbox(centers, bbox_preds)
            scores_list.append(scores[pos])
            bboxes_list.append(bboxes[pos])
            if self.use_kps:
                kpss = _distance2kps(centers, kps_preds).reshape((-1, 5, 2))
                kpss_list.append(kpss[pos])
        return scores_list, bboxes_list, kpss_list

    def detect(self, img: np.ndarray, input_size=None, max_num: int = 0, metric: str = "default"):
        input_size = input_size or self.input_size
        im_ratio = float(img.shape[0]) / img.shape[1]
        model_ratio = float(input_size[1]) / input_size[0]
        if im_ratio > model_ratio:
            new_h = input_size[1]
            new_w = int(new_h / im_ratio)
        else:
            new_w = input_size[0]
            new_h = int(new_w * im_ratio)
        det_scale = float(new_h) / img.shape[0]
        resized = cv2.resize(img, (new_w, new_h))
        det_img = np.zeros((input_size[1], input_size[0], 3), dtype=np.uint8)
        det_img[:new_h, :new_w, :] = resized
        scores_list, bboxes_list, kpss_list = self.forward(det_img, self.det_thresh)
        scores = np.vstack(scores_list)
        order = scores.ravel().argsort()[::-1]
        bboxes = np.vstack(bboxes_list) / det_scale
        pre_det = np.hstack((bboxes, scores)).astype(np.float32, copy=False)[order, :]
        keep = nms(pre_det, self.nms_thresh)
        det = pre_det[keep, :]
        kpss = None
        if self.use_kps:
            kpss = (np.vstack(kpss_list) / det_scale)[order, :, :][keep, :, :]
        if max_num > 0 and det.shape[0] > max_num:
            area = (det[:, 2] - det[:, 0]) * (det[:, 3] - det[:, 1])
            bindex = np.argsort(area)[::-1][:max_num]
            det = det[bindex, :]
            if kpss is not None:
                kpss = kpss[bindex, :]
        return det, kpss


# ---------------------------------------------------------------------- public detectors


class SCRFDDetector:
    """SCRFD on a session we built ourselves. ``detect(img_bgr)`` -> Detections."""

    def __init__(self, name: str, cfg: DeviceConfig, input_size: int = 640, det_thresh: float = 0.5,
                 threads: int | None = None, session=None):
        self.name = name
        self.input_size = (input_size, input_size)
        path = model_path(name)
        self.session = session or make_session(path, cfg, intra_threads=threads, name=name)
        cls = _InsightSCRFD if HAVE_INSIGHTFACE else _VendoredSCRFD
        self.impl = cls(model_file=str(path), session=self.session)
        # ctx_id=0: insightface's prepare() resets providers to CPU when ctx_id < 0; we never want
        # it to touch the providers we chose.
        self.impl.prepare(0, input_size=self.input_size, det_thresh=det_thresh, nms_thresh=0.4)
        self.backend = "insightface" if HAVE_INSIGHTFACE else "vendored"

    @property
    def det_thresh(self) -> float:
        return float(self.impl.det_thresh)

    @det_thresh.setter
    def det_thresh(self, v: float) -> None:
        self.impl.det_thresh = float(v)

    def detect(self, img: np.ndarray, max_num: int = 0, input_size: int | None = None) -> Detections:
        size = (input_size, input_size) if input_size else self.input_size
        det, kps = self.impl.detect(img, input_size=size, max_num=max_num)
        if det is None or len(det) == 0:
            return Detections.empty()
        if kps is None:
            kps = np.zeros((det.shape[0], 5, 2), np.float32)
        return Detections(det[:, :4].astype(np.float32), det[:, 4].astype(np.float32),
                          kps.astype(np.float32))

    def detect_batch(self, imgs: list[np.ndarray]) -> list[Detections]:
        """SCRFD exports from insightface fold the batch dimension into the outputs, so batching
        across cameras is not possible with these ONNX files: run one frame at a time."""
        return [self.detect(im) for im in imgs]


class YuNetDetector:
    """OpenCV YuNet (alternative CPU detector). Runs in OpenCV DNN, not ONNX Runtime."""

    def __init__(self, cfg: DeviceConfig | None = None, input_size: int = 640, det_thresh: float = 0.6,
                 threads: int | None = None):
        self.name = "yunet"
        self.backend = "opencv"
        self.input_size = input_size
        if threads:
            cv2.setNumThreads(int(threads))
        self.det = cv2.FaceDetectorYN.create(str(model_path("yunet")), "", (input_size, input_size),
                                            det_thresh, 0.3, 5000)
        self._thresh = det_thresh

    @property
    def det_thresh(self) -> float:
        return self._thresh

    @det_thresh.setter
    def det_thresh(self, v: float) -> None:
        self._thresh = float(v)
        self.det.setScoreThreshold(float(v))

    def detect(self, img: np.ndarray, max_num: int = 0, input_size: int | None = None) -> Detections:
        h, w = img.shape[:2]
        size = input_size or self.input_size
        scale = min(size / w, size / h, 1.0)
        im = cv2.resize(img, (int(w * scale), int(h * scale))) if scale < 1.0 else img
        self.det.setInputSize((im.shape[1], im.shape[0]))
        _, faces = self.det.detect(im)
        if faces is None or len(faces) == 0:
            return Detections.empty()
        faces = faces.astype(np.float32)
        boxes = np.stack([faces[:, 0], faces[:, 1], faces[:, 0] + faces[:, 2],
                          faces[:, 1] + faces[:, 3]], axis=1)
        kps = faces[:, 4:14].reshape(-1, 5, 2)
        d = Detections(boxes, faces[:, 14], kps)
        if scale < 1.0:
            d = d.offset(0, 0, 1.0 / scale)
        if max_num and len(d) > max_num:
            d = d.select(np.argsort(-d.scores)[:max_num])
        return d


def make_detector(name: str, cfg: DeviceConfig, input_size: int = 640, det_thresh: float = 0.5,
                  threads: int | None = None):
    if name == "yunet":
        return YuNetDetector(cfg, input_size, det_thresh, threads)
    return SCRFDDetector(name, cfg, input_size, det_thresh, threads)


def roi_crop(img: np.ndarray, roi: list[list[float]] | None, pad: float = 0.05):
    """Bounding rectangle of a 0..1 polygon ROI, padded. Returns (crop, dx, dy)."""
    if not roi or len(roi) < 3:
        return img, 0, 0
    h, w = img.shape[:2]
    pts = np.asarray(roi, np.float32)
    x1 = max(0, int((pts[:, 0].min() - pad) * w))
    y1 = max(0, int((pts[:, 1].min() - pad) * h))
    x2 = min(w, int((pts[:, 0].max() + pad) * w))
    y2 = min(h, int((pts[:, 1].max() + pad) * h))
    if x2 - x1 < 32 or y2 - y1 < 32:
        return img, 0, 0
    return img[y1:y2, x1:x2], x1, y1


def load_image(path: str | Path) -> np.ndarray:
    img = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"cannot read image {path}")
    return img
