"""Double progression and the no-external-load tracks (spec v1.1 §1B)."""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import date
from typing import Iterable

from .library import Exercise, allowed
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

KG_PER_LB = 0.45359237
# The smallest step each kind of equipment has, in the unit it is marked in. Barbell: a pair of the
# smallest plates. Dumbbell: one size up, per dumbbell. Stack: one slab.
LOAD_STEPS = {
    ("barbell", "kg"): 2.5, ("barbell", "lb"): 5.0,
    ("dumbbell", "kg"): 2.5, ("dumbbell", "lb"): 5.0,
    ("stack", "kg"): 5.0, ("stack", "lb"): 10.0,
    ("pack", "kg"): 1.0, ("pack", "lb"): 2.5,
}


@dataclass(frozen=True)
class SetLog:
    reps: int | None
    load_kg: float | None = None       # total: both dumbbells together
    rir: int | None = None
    duration_s: int | None = None
    pain_score: int | None = None
    is_warmup: bool = False
    completed: bool = True
    slab: int | None = None            # a stack marked with numbers only: its weight is unknown

    @property
    def load(self) -> float | None:
        """The slab number on a numbers-only stack, else kg. Compare only sets marked the same way."""
        return self.slab if self.slab is not None else self.load_kg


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
    load_kg: float | None = None       # total: both dumbbells together
    increment_kg: float | None = None  # per dumbbell when load_mode is dumbbell
    target_seconds: int | None = None
    set_loads: tuple[float, ...] | None = None   # per-set load after a partial progression (slabs if load_unit is slab)
    load_mode: str | None = None       # barbell | dumbbell | stack | pack
    implements: int = 1                # dumbbells held: fixed by the exercise
    load_unit: str = "kg"              # how the equipment is marked: kg | lb | slab
    slab: int | None = None            # the target when load_unit is slab (load_kg is then None)

    @property
    def load(self) -> float | None:
        return self.slab if self.load_unit == "slab" else self.load_kg


@dataclass(frozen=True)
class Progression:
    decision: Decision
    reason_codes: tuple[str, ...]
    next_target: Target


def next_load(t: Target, base_kg: float) -> float:
    """On a numbers-only stack: the next slab. Otherwise the next load above base_kg that the user can pick: the one nearest to base + increment on the
    equipment's own steps. Without a load_mode, plain base + increment."""
    if t.load_unit == "slab":
        return int(base_kg) + 1
    inc = t.increment_kg or 2.5
    step = LOAD_STEPS.get((t.load_mode or "", t.load_unit))
    if step is None:
        return base_kg + inc
    n = t.implements if t.load_mode == "dumbbell" else 1
    per_unit = KG_PER_LB if t.load_unit == "lb" else 1.0
    now, want = base_kg / n / per_unit, (base_kg / n + inc) / per_unit      # in the marked unit, per dumbbell
    pick = math.floor(want / step + 0.5) * step
    while pick <= now + 0.05:                   # 0.05: lb loads are stored in kg, rounded to 2 decimals
        pick += step
    return round(pick * per_unit * n, 2)


def volume_load(s: SessionLog) -> float:
    return sum((x.load or 0) * (x.reps or 0) for x in s.working)


def is_comparable(a_exercises: set[str], b_exercises: set[str], a_day: date, b_day: date,
                  same_template: bool) -> bool:
    if abs((a_day - b_day).days) > RULES["comparable_window_days"]:
        return False
    if same_template:
        return True
    union = a_exercises | b_exercises
    return bool(union) and len(a_exercises & b_exercises) / len(union) >= RULES["comparable_overlap"]


def _at_target_load(target: Target, sets: list[SetLog]) -> bool:
    """Every set used at least the coach's weight (or slab). True when the plan names none. 0.05: lb loads
    are stored in kg, rounded."""
    return target.load is None or all((x.load or 0) >= target.load - 0.05 for x in sets)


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


def topped(target: Target, s: SessionLog) -> bool:
    """Every set reached the top of the range at the target's weight. For the wording only: whether that earns a step is
    next_targets' decision (some levels need it twice)."""
    return target.load_type != "timed" and _hit_top(target, s, need_rir=False) and _at_target_load(target, s.working[: target.sets])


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
        if target.load_type == "external":
            # "Under coach": full reps at a lighter weight do not earn a heavier target. "Over coach": the
            # next step starts from what they lifted in every set, not from the old target.
            if not all(_at_target_load(target, s.working[: target.sets]) for s in recent):
                return Progression(Decision.MAINTAIN, ("BELOW_TARGET_LOAD",), target)
            lifted = min((x.load or 0) for x in last.working[: target.sets])
        else:
            lifted = None
        return _progress(target, "RIR_NOT_LOGGED" if not rir_logged else "TOP_OF_RANGE", lifted)

    # partial: only the first working set reached the top
    w = last.working
    if (target.load_type == "external" and len(w) >= 2 and (w[0].reps or 0) >= (target.rep_high or 0)
            and any((x.reps or 0) < (target.rep_high or 0) for x in w[1:])
            and (not rir_logged or (w[0].rir or 0) >= target.target_rir) and _at_target_load(target, w[:1])):
        base = target.load or w[0].load or 0
        loads = (next_load(target, max(base, w[0].load or 0)),) + tuple(base for _ in range(target.sets - 1))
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


def _progress(t: Target, reason: str, lifted: float | None = None) -> Progression:
    """lifted: the lightest working load of the last session; it counts when the plan names no load or a
    lower one."""
    if t.load_type == "external":
        load = next_load(t, max(t.load or 0, lifted or 0))
        nt = replace(t, set_loads=None, **({"slab": load} if t.load_unit == "slab" else {"load_kg": load}))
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


def substitute(exercise: Exercise, rows: Iterable[Exercise], kit: Iterable[str], level: str, pain: Iterable[str],
               limit: int = 3) -> list[Exercise]:
    """Spec §1A: the same movement pattern, only what the user can do (library.allowed), most shared muscles first (a
    main muscle counts twice). Empty when nothing is safe: the exercise is then left out, never kept."""
    def shared(r: Exercise) -> int:
        return 2 * len(r.primary & exercise.primary) + len(r.secondary & exercise.secondary)
    found = [r for r in allowed(rows, kit, level, pain) if r.pattern == exercise.pattern and r.name != exercise.name]
    return sorted(found, key=lambda r: (-shared(r), r.name))[:limit]


# ---------- the logger's next target (workout logger slice 3, decided 22 Dec 2026) ----------
CAUTIOUS_MIN_RIR = 3          # † a PAR-Q+ yes (also once cleared) or a medical constraint: reps left at least this
NOT_GREEN_MIN_RIR = 3         # S6's lighter day (decide.RULES["yellow_min_rir"])
YELLOW_SETS_PCT = -40         # S6's lighter day (decide.RULES["yellow_sets_change_pct"])


def _lightest(s: SessionLog, sets: int) -> float | None:
    loads = [x.load for x in s.working[:sets] if x.load is not None]
    return min(loads) if loads else None


def logged_target(plan: Target, sessions: list[SessionLog], experience: str,
                  in_deficit: bool) -> tuple[Progression, Target]:
    """The coach's next target from finished sessions only (oldest first), and the target the newest one was given.
    Each session is judged against the target it was given, which comes from the ones before it: the plan's, with the
    weight first used when the plan names none. Only the weight, the rep ceiling and the seconds carry from one session to
    the next; sets and reps left are always the plan's. With no session: the plan's target and no weight (never guessed)."""
    if not sessions:
        return Progression(Decision.MAINTAIN, ("NO_HISTORY",), plan), plan
    faced = plan
    p = Progression(Decision.MAINTAIN, ("NO_HISTORY",), plan)
    for i, s in enumerate(sessions):
        if i:
            nt = p.next_target
            faced = replace(plan, load_kg=nt.load_kg, slab=nt.slab, rep_high=nt.rep_high, target_seconds=nt.target_seconds)
        p = next_targets(faced, sessions[i::-1], experience, Readiness.GREEN, in_deficit)
        if p.next_target.load is None and plan.load_mode is not None:      # no weight named yet: the one they used
            used = _lightest(s, plan.sets)
            if used is not None:
                p = replace(p, next_target=replace(
                    p.next_target, **({"slab": int(used)} if plan.load_unit == "slab" else {"load_kg": used})))
    return p, faced


def held_target(p: Progression, faced: Target, last: SessionLog | None, *, readiness: Readiness,
                cautious: bool) -> Progression:
    """What today's state allows of a logged target: it can only hold or lower one, never raise it.
    Readiness not green: no step up, at least 3 reps left; yellow also takes 40% of the sets off (S6's lighter day).
    cautious (†): the smallest step only, never a first-set jump, at least 3 reps left."""
    t = p.next_target
    kept = faced                         # the weight stays: the coach's, else the one used last time
    if faced.load is None and faced.load_mode is not None and last is not None and (used := _lightest(last, faced.sets)) is not None:
        kept = replace(faced, **({"slab": int(used)} if faced.load_unit == "slab" else {"load_kg": used}))
    if readiness is not Readiness.GREEN:
        if p.decision is Decision.PROGRESS:
            p, t = Progression(Decision.MAINTAIN, ("READINESS_NOT_GREEN",), kept), kept
        t = replace(t, target_rir=max(t.target_rir, NOT_GREEN_MIN_RIR))
        if readiness is Readiness.YELLOW:
            t = replace(t, sets=min(t.sets, max(1, round(faced.sets * (1 + YELLOW_SETS_PCT / 100)))))
        return replace(p, next_target=t)
    if not cautious:
        return p
    if p.decision is Decision.PROGRESS and t.set_loads is not None:           # a first-set jump
        p, t = Progression(Decision.MAINTAIN, ("CAUTIOUS",), kept), kept
    elif p.decision is Decision.PROGRESS and "ADD_INCREMENT" in p.reason_codes and last is not None:
        base = max(faced.load or 0, _lightest(last, faced.sets) or 0)
        step = next_load(replace(faced, increment_kg=1e-6), base) if LOAD_STEPS.get((faced.load_mode or "", faced.load_unit)) \
            or faced.load_unit == "slab" else t.load
        t = replace(t, **({"slab": int(step)} if t.load_unit == "slab" else {"load_kg": step}))
        p = replace(p, reason_codes=(*p.reason_codes, "CAUTIOUS"))
    return replace(p, next_target=replace(t, target_rir=max(t.target_rir, CAUTIOUS_MIN_RIR)))
