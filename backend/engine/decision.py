"""Per-track decision.

Identified when one embedding scores >= accept_single, or two embeddings agree on the same
employee (both rank them first) with mean >= accept_mean and a lead >= min_margin over the next
employee. Unknown when the per-track cap is reached (or the track ended and every crop was used)
with no accept. Thresholds come from settings (reloaded on settings_changed)."""
from __future__ import annotations

from dataclasses import dataclass, field

from .gallery import Match


@dataclass
class Thresholds:
    accept_single: float = 0.60
    accept_mean: float = 0.45
    min_margin: float = 0.05


@dataclass
class Verdict:
    decision: str             # "recognized" | "unknown"
    employee_id: str | None
    score: float
    embeds_used: int
    rule: str                 # "single" | "mean" | "cap" | "ended"


@dataclass
class TrackEvidence:
    matches: list[Match] = field(default_factory=list)

    def add(self, m: Match) -> None:
        self.matches.append(m)

    @property
    def n(self) -> int:
        return len(self.matches)

    def best_score(self) -> float:
        return max((m.score for m in self.matches), default=0.0)

    def evaluate(self, th: Thresholds) -> Verdict | None:
        if not self.matches:
            return None
        # Rule 1: one strong embedding.
        best = max(self.matches, key=lambda m: m.score)
        if best.employee_id and best.score >= th.accept_single:
            return Verdict("recognized", best.employee_id, best.score, self.n, "single")
        # Rule 2: two (or more) embeddings agree on the same employee.
        votes: dict[str, list[Match]] = {}
        for m in self.matches:
            if m.employee_id:
                votes.setdefault(m.employee_id, []).append(m)
        cands = []
        for emp, ms in votes.items():
            if len(ms) < 2:
                continue
            mean = sum(m.score for m in ms) / len(ms)
            lead = sum(m.score - m.second_score for m in ms) / len(ms)
            if mean >= th.accept_mean and lead >= th.min_margin:
                cands.append((mean, emp))
        if cands:
            mean, emp = max(cands)
            return Verdict("recognized", emp, mean, self.n, "mean")
        return None

    def final(self, th: Thresholds, reason: str) -> Verdict:
        v = self.evaluate(th)
        if v is not None:
            return v
        return Verdict("unknown", None, self.best_score(), self.n, reason)
