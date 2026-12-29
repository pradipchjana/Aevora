from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal

Severity = Literal["none", "low", "medium", "high", "critical"]
EvaluationStatus = Literal["pass", "warning", "needs_repair", "failed"]


@dataclass
class Check:
    name: str
    passed: bool
    severity: Severity = "none"
    reason: str | None = None
    evidence: dict = field(default_factory=dict)
    category: str | None = None
    repair_action: str | None = None
    automatic: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Failure:
    failure_id: str
    category: str
    severity: Severity
    description: str
    evidence: dict
    scene_id: str | None = None
    asset_id: str | None = None
    suggested_action: str | None = None
    automatic: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class EvaluationResult:
    evaluation_id: str
    project_id: str
    input_hash: str
    status: EvaluationStatus
    score: int
    checks: list[Check]
    failures: list[Failure]
    created_at: str | None = None
    cached: bool = False

    def to_dict(self) -> dict:
        return {
            "evaluation_id": self.evaluation_id,
            "project_id": self.project_id,
            "input_hash": self.input_hash,
            "status": self.status,
            "score": self.score,
            "checks": [item.to_dict() for item in self.checks],
            "failures": [item.to_dict() for item in self.failures],
            "created_at": self.created_at,
            "cached": self.cached,
        }


@dataclass
class RepairAction:
    failure_id: str
    action: str
    scene_id: str | None
    asset_id: str | None
    permitted: bool
    reason: str

    def to_dict(self) -> dict:
        return asdict(self)
