import numpy as np

from facecore.align import ARCFACE_DST, norm_crop
from facecore.quality import blur_score, live_ok, measure, yaw_proxy


def test_yaw_proxy_frontal_and_turned():
    assert yaw_proxy(ARCFACE_DST) < 0.05
    turned = ARCFACE_DST.copy()
    turned[2, 0] += 20
    assert yaw_proxy(turned) > 0.5


def test_blur_sharp_vs_flat():
    rng = np.random.default_rng(1)
    sharp = rng.integers(0, 255, (112, 112, 3), dtype=np.uint8)
    flat = np.full((112, 112, 3), 128, np.uint8)
    assert blur_score(sharp) > 1000 > blur_score(flat)


def test_measure_and_live_gate():
    rng = np.random.default_rng(2)
    img = rng.integers(60, 200, (400, 400, 3), dtype=np.uint8)
    kps = ARCFACE_DST * 1.5 + 100
    crop = norm_crop(img, kps)
    assert crop.shape == (112, 112, 3)
    q = measure(np.array([90, 90, 260, 280], np.float32), 0.9, kps, crop)
    assert 0 <= q.score <= 1 and q.face_px == 170
    assert live_ok(q)
    small = measure(np.array([0, 0, 40, 40], np.float32), 0.9, kps, crop)
    assert not live_ok(small)
