import threading

from engine.scheduler import Job, Scheduler


def J(track, q, cam=1):
    return Job(track, cam, q, payload=f"{track}:{q}")


def test_round_robin_first_embeddings_before_second():
    s = Scheduler()
    for q in (0.9, 0.8, 0.7):
        s.put(J("A", q))
    s.put(J("B", 0.5))
    s.put(J("C", 0.4))
    order = [s.get().track_key for _ in range(5)]
    # A gets its 1st, then B and C get their 1st before A gets a 2nd
    assert order[:3] == ["A", "B", "C"]
    assert order[3:] == ["A", "A"]


def test_best_crop_first_within_track():
    s = Scheduler()
    for q in (0.3, 0.9, 0.6):
        s.put(J("A", q))
    assert [s.get().quality for _ in range(3)] == [0.9, 0.6, 0.3]


def test_per_track_cap():
    s = Scheduler(default_cap=3)
    accepted = [s.put(J("A", q)) for q in (0.5, 0.6, 0.7, 0.4)]
    assert accepted == [True, True, True, False]       # worse than the worst waiting: dropped
    assert s.put(J("A", 0.95))                          # better: replaces the worst
    got = [s.get().quality for _ in range(3)]
    assert got == [0.95, 0.7, 0.6]
    assert s.get() is None
    assert not s.put(J("A", 0.99))                     # served == cap


def test_close_drops_waiting_and_rejects_new():
    s = Scheduler()
    for q in (0.5, 0.6):
        s.put(J("A", q))
    assert s.close("A") == 2
    assert not s.put(J("A", 0.9))
    assert s.get() is None


def test_shed_never_drops_a_tracks_first_crop():
    s = Scheduler(max_queue=5, default_cap=10)
    for q in (0.9, 0.8, 0.7, 0.6):
        s.put(J("A", q))
    s.get()                                             # A served once
    for t in "BCDEFG":
        s.put(J(t, 0.5))
    # over the limit: A's extra crops go first; every new track keeps its first crop
    waiting = {t.key: len(t.items) for t in s._tracks.values()}
    for t in "BCDEFG":
        assert waiting[t] == 1
    assert waiting["A"] < 3
    assert s.dropped > 0


def test_ended_track_crops_still_served():
    s = Scheduler()
    s.put(J("A", 0.5))
    s.forget("nonexistent")
    assert s.get().track_key == "A"


def test_get_batch_respects_round_robin():
    s = Scheduler()
    for t in "ABC":
        for q in (0.9, 0.8):
            s.put(J(t, q))
    batch = s.get_batch(4)
    assert [j.track_key for j in batch] == ["A", "B", "C", "A"]


def test_blocking_get_wakes_on_put():
    s = Scheduler()
    out = []
    th = threading.Thread(target=lambda: out.append(s.get(timeout=2)))
    th.start()
    s.put(J("A", 0.5))
    th.join(3)
    assert out and out[0].track_key == "A"
