from engine.decision import Thresholds, TrackEvidence
from engine.gallery import Match

TH = Thresholds(0.60, 0.45, 0.05)


def M(emp, s, second=0.2):
    return Match(emp, s, "other", second, [])


def test_single_strong_embedding_identifies():
    ev = TrackEvidence()
    ev.add(M("a", 0.62))
    v = ev.evaluate(TH)
    assert v.decision == "recognized" and v.employee_id == "a" and v.rule == "single" and v.embeds_used == 1


def test_two_agreeing_embeddings_identify():
    ev = TrackEvidence()
    ev.add(M("a", 0.50, 0.30))
    assert ev.evaluate(TH) is None
    ev.add(M("a", 0.47, 0.35))
    v = ev.evaluate(TH)
    assert v.decision == "recognized" and v.rule == "mean" and abs(v.score - 0.485) < 1e-6


def test_two_agreeing_but_no_lead_is_not_enough():
    ev = TrackEvidence()
    ev.add(M("a", 0.50, 0.48))
    ev.add(M("a", 0.49, 0.47))
    assert ev.evaluate(TH) is None


def test_disagreeing_embeddings_do_not_identify():
    ev = TrackEvidence()
    ev.add(M("a", 0.55))
    ev.add(M("b", 0.55))
    assert ev.evaluate(TH) is None
    v = ev.final(TH, "cap")
    assert v.decision == "unknown" and v.employee_id is None and v.embeds_used == 2 and v.rule == "cap"


def test_low_mean_is_unknown():
    ev = TrackEvidence()
    for s in (0.40, 0.42, 0.41):
        ev.add(M("a", s))
    assert ev.evaluate(TH) is None
    assert ev.final(TH, "ended").decision == "unknown"
