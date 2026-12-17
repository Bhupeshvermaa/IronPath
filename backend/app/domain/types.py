"""Shared value types for the deterministic domain services (spec v1.1 §1B)."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Decision(str, Enum):
    PROGRESS = "progress"
    MAINTAIN = "maintain"
    MODIFY = "modify"
    RECOVER = "recover"
    ESCALATE = "escalate"
    NONE = "none"


class Readiness(str, Enum):
    GREEN = "green"
    YELLOW = "yellow"
    RED = "red"


@dataclass(frozen=True)
class Estimate:
    """An unmeasured value. Always carries a range and the method that produced it."""

    value: float
    low: float
    high: float
    unit: str
    method: str
    method_version: str = "1"
    inputs: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not (self.low <= self.value <= self.high):
            raise ValueError(f"estimate {self.method}: value outside its range")


@dataclass(frozen=True)
class DomainDecision:
    domain: str
    decision: Decision
    reason_codes: tuple[str, ...]
    allowed_alternatives: tuple[Decision, ...] = ()
    proposed_changes: tuple[dict[str, Any], ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "decision": self.decision.value,
            "allowed_alternatives": [d.value for d in self.allowed_alternatives],
            "reason_codes": list(self.reason_codes),
            "proposed_changes": list(self.proposed_changes),
        }
