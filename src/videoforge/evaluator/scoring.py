from __future__ import annotations

from videoforge.evaluator.models import Check, EvaluationStatus

_PENALTY = {"none": 0, "low": 5, "medium": 15, "high": 30, "critical": 60}


def score_checks(checks: list[Check], threshold: int = 80) -> tuple[int, EvaluationStatus]:
    if not 0 <= threshold <= 100:
        raise ValueError("Quality threshold must be between 0 and 100")
    score = max(0, 100 - sum(_PENALTY[item.severity] for item in checks if not item.passed))
    if any(not item.passed and item.severity == "critical" for item in checks):
        return score, "failed"
    if score < threshold:
        return score, "needs_repair"
    if any(not item.passed for item in checks):
        return score, "warning"
    return score, "pass"
