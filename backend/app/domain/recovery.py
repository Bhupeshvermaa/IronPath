"""Training readiness (spec v1.1 §1B readiness rules)."""
from __future__ import annotations

from dataclasses import dataclass

from .types import Readiness


@dataclass(frozen=True)
class RecoveryInputs:
    sleep_hours: float | None = None
    sleep_fragmented: bool | None = None
    energy: int | None = None                      # 1–5
    stress: int | None = None                      # 1–5
    max_soreness_planned_muscles: int | None = None  # 0–10, DOMS in muscles planned today
    volume_drop_streak: int = 0
    safety_red: bool = False


@dataclass(frozen=True)
class ReadinessResult:
    level: Readiness
    reasons: tuple[str, ...]

    def as_estimate_json(self) -> dict:
        return {"level": self.level.value, "reasons": list(self.reasons)}


def readiness(x: RecoveryInputs) -> ReadinessResult:
    if x.safety_red:
        return ReadinessResult(Readiness.RED, ("SAFETY_RED",))
    reasons: list[str] = []
    if x.sleep_hours is not None:
        if x.sleep_hours < 6:
            reasons.append("SLEEP_LT_6H")
        elif x.sleep_fragmented and x.sleep_hours < 7:
            reasons.append("FRAGMENTED_SLEEP_LT_7H")
    if x.energy is not None and x.energy <= 2:
        reasons.append("LOW_ENERGY")
    if x.max_soreness_planned_muscles is not None and x.max_soreness_planned_muscles >= 6:
        reasons.append("SORE_PLANNED_MUSCLE")
    if x.stress is not None and x.stress >= 4 and x.sleep_hours is not None and x.sleep_hours < 7:
        reasons.append("HIGH_STRESS_SHORT_SLEEP")
    if x.volume_drop_streak >= 2:
        reasons.append("VOLUME_DOWN_2_SESSIONS")
    if reasons:
        return ReadinessResult(Readiness.YELLOW, tuple(reasons))
    return ReadinessResult(Readiness.GREEN, ())


def recovery_day_suggested(last_levels: list[Readiness]) -> bool:
    """Two yellow days in a row suggest a recovery day."""
    return len(last_levels) >= 2 and all(l is Readiness.YELLOW for l in last_levels[:2])


def flag_weekly_review(levels_7d: list[Readiness]) -> bool:
    return sum(1 for l in levels_7d if l is Readiness.YELLOW) >= 3
