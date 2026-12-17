"""Double progression and the no-external-load tracks (spec v1.1 §1B)."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date

from .types import Decision, Readiness

RULES = {
    "bodyweight_rep_ceiling": 20,
    "timed_ceiling_s": 90,
    "timed_step_s": 10,
    "rir_missing_sessions": 2,
    "deficit_stable_pct": 5.0,
    "drop_pct": 10.0,
    "comparable_window_days": 21,
    "comparable_overlap": 0.6,
    "volume_bands": {"beginner": (6, 10), "intermediate": (10, 16), "advanced": (12, 20)},
}


@dataclass(frozen=True)
class SetLog:
    reps: int | None
    load_kg: float | None = None
    rir: int | None = None
    duration_s: int | None = None
    pain_score: int | None = None
    is_warmup: bool = False
    completed: bool = True


@dataclass(frozen=True)
class SessionLog:
    day: date
    sets: tuple[SetLog, ...]

    @property
    def working(self) -> list[SetLog]:
        return [s for s in self.sets if not s.is_warmup and s.completed]


@dataclass(frozen=True)
class Target:
    load_type: str                 # external | bodyweight | timed | band
    sets: int
    rep_low: int | None = None
    rep_high: int | None = None
    target_rir: int = 2
    load_kg: float | None = None
    increment_kg: float | None = None
    target_seconds: int | None = None
    set_loads: tuple[float, ...] | None = None   # per-set load after a partial progression


@dataclass(frozen=True)
class Progression:
    decision: Decision
    reason_codes: tuple[str, ...]
    next_target: Target


def volume_load(s: SessionLog) -> float:
    return sum((x.load_kg or 0) * (x.reps or 0) for x in s.working)


def is_comparable(a_exercises: set[str], b_exercises: set[str], a_day: date, b_day: date,
                  same_template: bool) -> bool:
    if abs((a_day - b_day).days) > RULES["comparable_window_days"]:
        return False
    if same_template:
        return True
    union = a_exercises | b_exercises
    return bool(union) and len(a_exercises & b_exercises) / len(union) >= RULES["comparable_overlap"]


def _hit_top(target: Target, s: SessionLog, need_rir: bool) -> bool:
    w = s.working
    if len(w) < target.sets or any((x.pain_score or 0) > 0 for x in w):
        return False
    if target.load_type == "timed":
        return all((x.duration_s or 0) >= (target.target_seconds or 0) for x in w[: target.sets])
    ok_reps = all((x.reps or 0) >= (target.rep_high or 0) for x in w[: target.sets])
    if not need_rir:
        return ok_reps
    return ok_reps and all(x.rir is not None and x.rir >= target.target_rir for x in w[: target.sets])


def next_targets(target: Target, history: list[SessionLog], experience: str,
                 readiness: Readiness, in_deficit: bool) -> Progression:
    """`history` is comparable sessions for this exercise, newest first."""
    if not history:
        return Progression(Decision.MAINTAIN, ("NO_HISTORY",), target)
    last = history[0]
    if readiness is not Readiness.GREEN:
        return Progression(Decision.MAINTAIN, ("READINESS_NOT_GREEN",), target)
    if any((x.pain_score or 0) > 0 for x in last.working):
        return Progression(Decision.MAINTAIN, ("PAIN_FLAG",), target)

    rir_logged = all(x.rir is not None for x in last.working)
    if rir_logged:
        needed = 1 if experience == "beginner" else 2
    else:
        needed = RULES["rir_missing_sessions"]
    recent = history[:needed]
    if len(recent) == needed and all(_hit_top(target, s, need_rir=rir_logged) for s in recent):
        return _progress(target, "RIR_NOT_LOGGED" if not rir_logged else "TOP_OF_RANGE")

    # partial: only the first working set reached the top
    w = last.working
    if (target.load_type == "external" and len(w) >= 2 and (w[0].reps or 0) >= (target.rep_high or 0)
            and any((x.reps or 0) < (target.rep_high or 0) for x in w[1:])
            and (not rir_logged or (w[0].rir or 0) >= target.target_rir)):
        inc = target.increment_kg or 2.5
        base = target.load_kg or w[0].load_kg or 0
        loads = (base + inc,) + tuple(base for _ in range(target.sets - 1))
        return Progression(Decision.PROGRESS, ("FIRST_SET_AT_TOP",), replace(target, set_loads=loads))

    drops = volume_drop_streak(history)
    if drops >= 3:
        deload = replace(target, sets=max(1, round(target.sets * 0.6)), target_rir=max(target.target_rir, 3))
        return Progression(Decision.RECOVER, ("VOLUME_DOWN_3_SESSIONS", "DELOAD_WEEK"), deload)
    if drops == 2:
        return Progression(Decision.MAINTAIN, ("VOLUME_DOWN_2_SESSIONS",), target)
    if in_deficit and len(history) >= 2 and volume_load(history[1]) > 0:
        change = (volume_load(last) - volume_load(history[1])) / volume_load(history[1]) * 100
        if abs(change) <= RULES["deficit_stable_pct"]:
            return Progression(Decision.MAINTAIN, ("STABLE_IN_DEFICIT",), target)
    return Progression(Decision.MAINTAIN, ("ADD_ONE_REP_WEAKEST_SET",), target)


def volume_drop_streak(history: list[SessionLog]) -> int:
    """Consecutive newest sessions whose volume load is ≥ 10% below the best before them."""
    streak = 0
    for i, s in enumerate(history):
        older = history[i + 1:]
        best = max((volume_load(x) for x in older), default=0)
        if best > 0 and volume_load(s) <= best * (1 - RULES["drop_pct"] / 100):
            streak += 1
        else:
            break
    return streak


def _progress(t: Target, reason: str) -> Progression:
    if t.load_type == "external":
        nt = replace(t, load_kg=(t.load_kg or 0) + (t.increment_kg or 2.5), rep_high=t.rep_high,
                     set_loads=None)
        return Progression(Decision.PROGRESS, (reason, "ADD_INCREMENT"), nt)
    if t.load_type == "timed":
        if (t.target_seconds or 0) >= RULES["timed_ceiling_s"]:
            return Progression(Decision.PROGRESS, (reason, "NEXT_VARIATION"), t)
        nt = replace(t, target_seconds=min(RULES["timed_ceiling_s"], (t.target_seconds or 0) + RULES["timed_step_s"]))
        return Progression(Decision.PROGRESS, (reason, "ADD_SECONDS"), nt)
    # bodyweight and band: raise the rep ceiling, then move to the next variation
    if (t.rep_high or 0) >= RULES["bodyweight_rep_ceiling"]:
        return Progression(Decision.PROGRESS, (reason, "NEXT_VARIATION"), t)
    nt = replace(t, rep_high=min(RULES["bodyweight_rep_ceiling"], (t.rep_high or 0) + 2))
    return Progression(Decision.PROGRESS, (reason, "RAISE_REP_CEILING"), nt)


def weekly_hard_sets(sets_by_muscle_primary: dict[str, int], sets_by_muscle_secondary: dict[str, int]) -> dict[str, float]:
    muscles = set(sets_by_muscle_primary) | set(sets_by_muscle_secondary)
    return {m: sets_by_muscle_primary.get(m, 0) + 0.5 * sets_by_muscle_secondary.get(m, 0) for m in muscles}
