import numpy as np

from engine.tracker import CropItem, IoUTracker, iou_matrix


def box(x, y, s=50):
    return np.array([x, y, x + s, y + s], np.float32)


def test_iou_matrix_basic():
    a = np.stack([box(0, 0), box(100, 100)])
    b = np.stack([box(0, 0), box(25, 0), box(300, 300)])
    m = iou_matrix(a, b)
    assert m.shape == (2, 3)
    assert abs(m[0, 0] - 1.0) < 1e-6
    assert abs(m[0, 1] - (25 * 50) / (50 * 50 * 2 - 25 * 50)) < 1e-6
    assert m[1, 2] == 0


def test_track_confirm_follow_and_expire():
    t = IoUTracker("1", iou_thresh=0.3, confirm_hits=2, max_age_s=1.5)
    a, ended = t.update(np.stack([box(10, 10)]), np.array([0.9]), now=100.0)
    assert len(a) == 1 and not a[0][1].confirmed and not ended
    key = a[0][1].key
    a, _ = t.update(np.stack([box(14, 12)]), np.array([0.9]), now=100.2)
    assert a[0][1].key == key and a[0][1].confirmed
    # a far-away detection starts a second track
    a, _ = t.update(np.stack([box(16, 12), box(400, 400)]), np.array([0.9, 0.8]), now=100.4)
    assert len({tr.key for _, tr in a}) == 2
    # nothing seen for > max_age: both end
    _, ended = t.update(np.zeros((0, 4), np.float32), np.zeros(0), now=102.5)
    assert {tr.key for tr in ended} >= {key}
    assert not t.tracks


def test_track_keys_are_unique_and_camera_scoped():
    t = IoUTracker(3)
    a, _ = t.update(np.stack([box(0, 0), box(200, 0)]), np.array([0.9, 0.9]), now=50.0)
    keys = [tr.key for _, tr in a]
    assert len(set(keys)) == 2 and all(k.startswith("3-") for k in keys)


def test_best_crops_keeps_top_k():
    t = IoUTracker(1, keep_crops=3)
    a, _ = t.update(np.stack([box(0, 0)]), np.array([0.9]), now=1.0)
    tr = a[0][1]
    kept = [tr.add_crop(CropItem(q, t.next_seq(), None, None, 0.0), 3) for q in (0.5, 0.2, 0.9, 0.1, 0.7)]
    assert kept == [True, True, True, False, True]
    assert sorted(c.quality for c in tr.best) == [0.5, 0.7, 0.9]
    assert [c.quality for c in tr.best_unsent()] == [0.9, 0.7, 0.5]


def test_fast_mover_keeps_one_track():
    """A face moving ~0.6 face-widths per frame (walking past at 5 fps) stays one track."""
    t = IoUTracker(1)
    keys = set()
    for i in range(10):
        a, _ = t.update(np.stack([box(100 + 60 * i, 200, 100)]), np.array([0.9]), now=10 + 0.2 * i)
        keys |= {tr.key for _, tr in a}
    assert len(keys) == 1 and len(t.tracks) == 1


def test_two_people_side_by_side_stay_separate():
    t = IoUTracker(1)
    keys = set()
    for i in range(6):
        a, _ = t.update(np.stack([box(100 + 20 * i, 200, 100), box(400 - 20 * i, 200, 100)]),
                        np.array([0.9, 0.9]), now=10 + 0.2 * i)
        keys |= {tr.key for _, tr in a}
    assert len(keys) == 2
