"""Training readiness (spec v1.1 §1B readiness rules)."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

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


def of_day(rec: dict[str, Any], volume_drop_streak: int = 0) -> ReadinessResult:
    """Readiness from what was told on one day (retrieve.today_recovery): the one way chat, the logger and the dashboard get it."""
    return readiness(RecoveryInputs(
        sleep_hours=float(rec["sleep_hours"]) if rec.get("sleep_hours") is not None else None,
        sleep_fragmented=rec.get("sleep_fragmented"), energy=rec.get("energy"), stress=rec.get("stress"),
        max_soreness_planned_muscles=rec.get("max_soreness"), volume_drop_streak=volume_drop_streak))


def low_but_not_counted(rec: dict[str, Any]) -> bool:
    """Something low was told that the rules do not count by itself: poor or broken sleep, or high stress with enough hours.
    The level stays green, but nobody may then be told that nothing suggests an easier day."""
    quality, stress = rec.get("sleep_quality"), rec.get("stress")
    return bool(rec.get("sleep_fragmented")) or (quality is not None and quality <= 2) or (stress is not None and stress >= 4)


def recovery_day_suggested(last_levels: list[Readiness]) -> bool:
    """Two yellow days in a row suggest a recovery day."""
    return len(last_levels) >= 2 and all(l is Readiness.YELLOW for l in last_levels[:2])


def flag_weekly_review(levels_7d: list[Readiness]) -> bool:
    return sum(1 for l in levels_7d if l is Readiness.YELLOW) >= 3


# † Energy, stress and sleep quality are stored from 1 to 5, but people often score them out of 10 (decided 21 Dec 2026).
# The rounding needs expert sign-off: it decides which days are lighter (energy 4/10 is 2/5, stress 7/10 is 4/5).
_WORDS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten".split())}
_N = r"(?:\d+(?:\.\d+)?|" + "|".join(_WORDS) + ")"
_TOLD = re.compile(rf"(?<![\w.])({_N})\b(?!\.\d)(?:\s*(?:/|out of|of)\s*({_N})\b)?"
                   r"(?!\s*-?\s*(?:h|hrs?|hours?|mins?|minutes?|days?|times|kgs?|reps?|sets?)\b)")
_SCALE_OF_TEN = re.compile(r"scale (?:of|from) (?:(?:0|1|zero|one)\s*(?:-|to)\s*)?(?:10|ten)\b|"
                           r"\b(?:(?:0|1)\s*(?:-|to)\s*)?(?:10|ten)[- ](?:point )?scale\b")
_FIELD_WORDS = {"energy": r"\benerg", "stress": r"\bstress", "sleep_quality": r"\b(?:sle(?:ep|pt)|quality)"}
_CLAUSE = re.compile(r"[,;!?\n]|\.(?!\d)|\b(?:and|but)\b")


def to_five(field: str, value: Any, text: str) -> int | None:
    """S2's score as 1 to 5: halved and rounded up when the user gave it out of 10, or when it is 6 to 10. The scale
    is read beside the number in the user's words, first in the part that names this field. None: no such score, or
    two scales that cannot be told apart, so the coach asks."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        n = float(value)
    except ValueError:
        return None
    if not n.is_integer() or not 1 <= n <= 10:
        return None
    low = text.lower()
    default = 10 if _SCALE_OF_TEN.search(low) else None
    low = _SCALE_OF_TEN.sub(" ", low)

    def told(part: str) -> list[tuple[float, float | None]]:
        return [(float(_WORDS.get(a, a)), float(_WORDS.get(b, b)) if b else default) for a, b in _TOLD.findall(part)]

    named = [t for c in _CLAUSE.split(low) if re.search(_FIELD_WORDS[field], c) for t in told(c)]
    scales = {scale for a, scale in (named or told(low)) if a == n}
    if len(scales) > 1:
        return None
    scale = scales.pop() if scales else None                # not in the text: S2 converted it, or read words
    if scale not in (None, 5, 10) or (scale == 5 and n > 5):
        return None
    return math.ceil(n / 2) if scale == 10 or n > 5 else int(n)
