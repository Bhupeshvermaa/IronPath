"""The first weekly plan (spec §1B, §3 Screen 1; onboarding stage 6, slice 3, decided 22 Dec 2026). Fixed rules, no model:
the same answers and library always give the same plan.

Exercises come only from library.allowed(), so equipment, level and pain are settled there; a movement with nothing left
is left out and said, never filled with something unsafe. Starting weights stay blank: they are the user's first sets.
Every number, template and order here is † (expert sign-off).
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any, Iterable

from .health import MOVEMENT_PATTERNS
from .library import Exercise, allowed
from .training import RULES as TRAINING_RULES
from .training import substitute

RULES = {
    "max_days": {"beginner": 4, "intermediate": 6, "advanced": 6},
    "sets": {"beginner": (3, 2), "intermediate": (4, 3), "advanced": (4, 3)},        # main, accessory
    "min_sets": 2,
    "rir": {"beginner": 3, "intermediate": 2, "advanced": 2},
    # goal: (reps, rest in s) for the main exercises; everything else is `accessory`
    "main": {"strength": ((5, 8), 150), "endurance": ((12, 15), 60), "general_fitness": ((10, 15), 60)},
    "main_default": ((8, 12), 90),
    "beginner_reps_from": 8,             # a beginner never starts with heavy low-rep sets
    "accessory": ((10, 15), 60),
    "timed_s": {"beginner": 20, "intermediate": 30, "advanced": 30},
    "warmup_min": 5, "changeover_s": 60, "rep_s": 4,
    "thin_session": 3,
}
MAIN = {"squat", "hinge", "lunge", "horizontal_push", "vertical_push", "horizontal_pull", "vertical_pull"}
RELATED = {"horizontal_push": "vertical_push", "vertical_push": "horizontal_push", "horizontal_pull": "vertical_pull",
           "vertical_pull": "horizontal_pull", "squat": "lunge", "lunge": "squat"}
MOVEMENT_NAMES = {
    "squat": "squats", "hinge": "hip hinges and deadlifts", "lunge": "lunges and step-ups", "horizontal_push": "chest presses and push-ups",
    "vertical_push": "overhead presses", "horizontal_pull": "rows", "vertical_pull": "pull-ups and pulldowns",
    "carry": "loaded carries", "core": "core exercises", "isolation_upper": "arm and shoulder exercises",
    "isolation_lower": "calf, hamstring and hip exercises", "conditioning": "conditioning"}

# Best first within a movement: what a user gets when more than one exercise fits. Every library_key once (tested).
ORDER = (
    "barbell_back_squat", "goblet_squat", "leg_press", "bodyweight_squat", "sit_to_stand",
    "romanian_deadlift_barbell", "romanian_deadlift_db", "db_hip_thrust", "glute_bridge",
    "reverse_lunge_db", "step_up_db", "reverse_lunge", "step_up_low_box",
    "barbell_bench_press", "dumbbell_bench_press", "machine_chest_press", "db_floor_press", "push_up", "incline_push_up",
    "seated_db_shoulder_press", "machine_shoulder_press", "backpack_overhead_press", "pike_push_up",
    "seated_cable_row", "chest_supported_db_row", "dumbbell_row", "chest_supported_machine_row", "db_bent_over_row",
    "backpack_row", "band_row", "lying_w_raise",
    "wide_grip_lat_pulldown", "pull_up", "band_pulldown",
    "farmers_carry", "backpack_carry",
    "plank", "dead_bug", "side_plank",
    "dumbbell_lateral_raise", "triceps_pushdown_rope", "dumbbell_curl", "face_pull", "band_pull_apart",
    "seated_leg_curl", "standing_calf_raise_machine", "standing_calf_raise", "side_lying_leg_raise")
LOADED_ENOUGH = {"pull_up"}           # bodyweight, but as good as a weight for those who may be given it
EASIER_FIRST = {"push_up": "incline_push_up"}         # a beginner starts with the easier one
# Counted for each arm, leg or side, so a set takes twice as long.
PER_SIDE = {"dumbbell_row", "reverse_lunge_db", "step_up_db", "reverse_lunge", "step_up_low_box", "side_plank",
            "side_lying_leg_raise", "dead_bug"}

# A slot is a movement, or a movement and the muscles wanted. The first ones matter most: a short session drops the last.
_PUSH_ARM, _PULL_ARM = ("isolation_upper", ("triceps", "side_delts")), ("isolation_upper", ("biceps", "rear_delts"))
TEMPLATES: dict[str, tuple[Any, ...]] = {
    "Full body A": ("squat", "horizontal_push", "horizontal_pull", "isolation_lower", "core"),
    "Full body B": ("hinge", "vertical_push", "vertical_pull", "isolation_upper", "core"),
    "Full body C": ("lunge", "horizontal_push", "horizontal_pull", "isolation_upper", "carry"),
    "Upper A": ("horizontal_push", "horizontal_pull", "vertical_push", "vertical_pull", _PUSH_ARM, _PULL_ARM),
    "Lower A": ("squat", "hinge", "isolation_lower", "core"),
    "Upper B": ("vertical_pull", "horizontal_push", "horizontal_pull", "vertical_push", _PULL_ARM, _PUSH_ARM),
    "Lower B": ("hinge", "lunge", "isolation_lower", "core", "carry"),
    "Push": ("horizontal_push", "vertical_push", "horizontal_push", _PUSH_ARM, "core"),
    "Pull": ("vertical_pull", "horizontal_pull", "horizontal_pull", _PULL_ARM, "carry"),
    "Legs": ("squat", "hinge", "lunge", "isolation_lower", "core"),
}
SPLITS: dict[int, tuple[str, tuple[tuple[int, str], ...]]] = {     # ISO weekday, session
    1: ("full_body", ((1, "Full body A"),)),
    2: ("full_body", ((1, "Full body A"), (4, "Full body B"))),
    3: ("full_body", ((1, "Full body A"), (3, "Full body B"), (5, "Full body C"))),
    4: ("upper_lower", ((1, "Upper A"), (2, "Lower A"), (4, "Upper B"), (6, "Lower B"))),
    5: ("upper_lower_push_pull_legs", ((1, "Upper A"), (2, "Lower A"), (4, "Push"), (5, "Pull"), (6, "Legs"))),
    6: ("push_pull_legs", ((1, "Push"), (2, "Pull"), (3, "Legs"), (4, "Push"), (5, "Pull"), (6, "Legs"))),
}
SPLIT_NAMES = {"full_body": "Full body", "upper_lower": "Upper/lower",
               "upper_lower_push_pull_legs": "Upper/lower and push/pull/legs", "push_pull_legs": "Push/pull/legs"}

BLOCKED_NOTES = {
    "on_hold": "Training is paused because of a symptom you told us about. Your plan comes after a doctor has checked it.",
    "clearance_pending": "Your answers to the health questions mean a doctor should clear you to exercise first. "
                         "Your plan comes after that.",
    "pregnancy": "We don't make training plans during pregnancy yet. Please ask your doctor or midwife which exercise suits you.",
    "no_safe_exercises": "We can't pick safe exercises for the pain or injury you told us about. "
                         "Please have a physiotherapist or doctor look at it first."}
OUTDATED_NOTE = "Something you told us has changed since this plan was made. Make it again to see the new one."


@dataclass(frozen=True)
class PlanFacts:
    goal_type: str
    level: str
    days: int
    minutes: int
    kit: frozenset[str]
    pain: frozenset[str] = frozenset()       # movement patterns or body regions to leave out
    blocked: str | None = None               # a key of BLOCKED_NOTES: no plan at all


@dataclass(frozen=True)
class Item:
    exercise: Exercise
    sets: int
    rep_low: int | None
    rep_high: int | None
    target_seconds: int | None
    target_rir: int
    rest_seconds: int
    substitutes: tuple[Exercise, ...]


@dataclass(frozen=True)
class Session:
    day_of_week: int
    name: str
    items: tuple[Item, ...]

    @property
    def est_minutes(self) -> int:
        return math.ceil(_seconds(self.items) / 60)


@dataclass(frozen=True)
class Plan:
    state: str                               # ready, or a key of BLOCKED_NOTES
    split_type: str = ""
    sessions: tuple[Session, ...] = ()
    left_out: tuple[dict[str, str], ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def rationale(self) -> str:
        n = len(self.sessions)
        return (f"{SPLIT_NAMES[self.split_type]}, {n} {'day' if n == 1 else 'days'} a week, up to "
                f"{max(s.est_minutes for s in self.sessions)} minutes a session. Built from your goal, experience, time, "
                "equipment and any pain you told us about.")

    @property
    def weekly_sets(self) -> dict[str, int]:
        """Sets a week for each main muscle."""
        c: Counter[str] = Counter()
        for i in (i for s in self.sessions for i in s.items):
            c.update({m: i.sets for m in i.exercise.primary})
        return dict(sorted(c.items()))


def _seconds(items: Iterable[Item]) -> int:
    total = RULES["warmup_min"] * 60
    for i in items:
        work = i.target_seconds or i.rep_high * RULES["rep_s"]
        total += i.sets * (work * (2 if i.exercise.key in PER_SIDE else 1) + i.rest_seconds) + RULES["changeover_s"]
    return total


def _rank(level: str) -> dict[str, float]:
    rank: dict[str, float] = {k: n for n, k in enumerate(ORDER)}
    if level == "beginner":
        rank |= {easier: rank[harder] - 0.5 for harder, easier in EASIER_FIRST.items()}
    return rank


def _unloaded(e: Exercise) -> bool:
    return e.pattern in MAIN and e.load_type != "external" and e.key not in LOADED_ENOUGH


def _swaps(e: Exercise, f: PlanFacts, rows: list[Exercise]) -> tuple[Exercise, ...]:
    """training.substitute, best first. An arm, shoulder or lower-leg exercise is swapped only for one with the same
    main muscle: they are one movement in the library, but a curl does not replace a triceps exercise."""
    found = substitute(e, rows, f.kit, f.level, f.pain, limit=len(rows))
    if e.pattern.startswith("isolation_"):
        found = [x for x in found if x.primary & e.primary]
    return tuple(found)


def _item(e: Exercise, f: PlanFacts, rows: list[Exercise]) -> Item:
    main = e.pattern in MAIN
    (low, high), rest = RULES["main"].get(f.goal_type, RULES["main_default"]) if main else RULES["accessory"]
    if f.level == "beginner" and low < RULES["beginner_reps_from"]:
        low, high = RULES["main_default"][0]
    if e.load_type != "external" and main:             # no weight to add yet: more reps, less rest
        (low, high), rest = RULES["accessory"]
    seconds = RULES["timed_s"][f.level] if e.load_type == "timed" else None
    return Item(e, RULES["sets"][f.level][0 if main else 1], None if seconds else low, None if seconds else high, seconds,
                RULES["rir"][f.level], rest, _swaps(e, f, rows))


def _fill(names: tuple[tuple[int, str], ...], f: PlanFacts, rows: list[Exercise],
          ok: list[Exercise]) -> tuple[list[Session], dict[str, bool]]:
    """The sessions before any trimming, and the movements with no exercise left (True: a related one took the place)."""
    rank, used = _rank(f.level), Counter()
    missing: dict[str, bool] = {}
    sessions = []
    for day, name in names:
        chosen: list[Exercise] = []
        for slot in TEMPLATES[name]:
            pattern, wanted = slot if isinstance(slot, tuple) else (slot, ())
            for p in (pattern, RELATED.get(pattern)):
                fits = [e for e in ok if e.pattern == p and e not in chosen]
                if fits:
                    # the wanted muscles, then a weight over a band or bodyweight, then one not used yet this week
                    e = min(fits, key=lambda e: (bool(wanted) and not e.primary & set(wanted), _unloaded(e), used[e.key], rank[e.key]))
                    chosen.append(e)
                    used[e.key] += 1
                    break
            if not any(e.pattern == pattern for e in ok):
                missing[pattern] = missing.get(pattern, False) or bool(fits)
        items = [_item(e, f, rows) for e in chosen]
        sessions.append(Session(day, name, tuple(
            replace(i, substitutes=tuple(s for s in i.substitutes if s not in chosen)[:3]) for i in items)))
    return sessions, missing


def _fit(s: Session, minutes: int) -> Session:
    """Sets come off the last exercises first, then whole exercises; one exercise always stays."""
    items = list(s.items)
    while _seconds(items) > minutes * 60:
        n = next((n for n in reversed(range(len(items))) if items[n].sets > RULES["min_sets"]), None)
        if n is not None:
            items[n] = replace(items[n], sets=items[n].sets - 1)
        elif len(items) > 1:
            items.pop()
        else:
            break
    return replace(s, items=tuple(items))


def _cap(sessions: list[Session], level: str) -> list[Session]:
    """No muscle above its weekly range (training.RULES): sets come off the end of the week, never under the minimum."""
    top = TRAINING_RULES["volume_bands"][level][1]
    week = [list(s.items) for s in sessions]
    while True:
        count: Counter[str] = Counter()
        for i in (i for items in week for i in items):
            count.update({m: i.sets for m in i.exercise.primary})
        over = {m for m, n in count.items() if n > top}
        spot = next(((d, n) for d in reversed(range(len(week))) for n in reversed(range(len(week[d])))
                     if week[d][n].exercise.primary & over and week[d][n].sets > RULES["min_sets"]), None)
        if spot is None:
            return [replace(s, items=tuple(items)) for s, items in zip(sessions, week)]
        d, n = spot
        week[d][n] = replace(week[d][n], sets=week[d][n].sets - 1)


def build(f: PlanFacts, rows: Iterable[Exercise]) -> Plan:
    if f.blocked:
        return Plan(f.blocked, notes=(BLOCKED_NOTES[f.blocked],))
    rows = list(rows)
    ok = allowed(rows, f.kit, f.level, f.pain)
    notes = []
    days = min(f.days, RULES["max_days"][f.level])
    if days < f.days:
        notes.append(f"You asked for {f.days} days a week. This plan has {days}, because your body needs rest days to recover"
                     + (" while you are starting out." if f.level == "beginner" else "."))
    split, names = SPLITS[days]
    sessions, missing = _fill(names, f, rows, ok)
    if days > 3 and any(len(s.items) < RULES["thin_session"] for s in sessions):
        # upper and lower days split what little is left: three full-body days share it better
        split, names = SPLITS[3]
        sessions, missing = _fill(names, f, rows, ok)
        notes.append("This plan has 3 full-body days, because too few exercises fit you to fill more.")
    sessions = _cap([_fit(s, f.minutes) for s in sessions if s.items], f.level)
    if not sessions:
        return Plan("no_safe_exercises", notes=(BLOCKED_NOTES["no_safe_exercises"],))
    if any(len(s.items) < RULES["thin_session"] for s in sessions):
        notes.append("Some sessions are short, because few exercises fit your time, equipment and any pain you told us about.")
    if any(s.est_minutes > f.minutes for s in sessions):
        notes.append("Some sessions run a little longer than you asked, because a warm-up and one exercise need the time.")
    without_pain = {e.pattern for e in allowed(rows, f.kit, f.level, ())}
    left_out = []
    for p in (p for p in MOVEMENT_PATTERNS if p in missing):
        reason = "pain" if p in without_pain else "equipment_or_level"
        why = ("because of the pain or injury you told us about" if reason == "pain" else
               "because no exercise fits your equipment and experience")
        left_out.append({"movement": p, "reason": reason,
                         "text": f"Left out: {MOVEMENT_NAMES[p]}, {why}."
                                 + (f" You get {MOVEMENT_NAMES[RELATED[p]]} instead." if missing[p] else "")})
    return Plan("ready", split, tuple(sessions), tuple(left_out), tuple(notes))
