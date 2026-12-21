"""Onboarding stage 6, the starting point: BMR, TDEE and proposed nutrition targets (spec §1B, §3 Screen 1).

Pure rules; api/plan_routes.py reads the facts and stores the result. POST stores what assess() returns and GET
compares the stored rows with assess() on today's facts, so a figure those facts no longer support is never shown.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Literal

from . import energy
from .foods import MEDICAL_CONSTRAINTS
from .types import Estimate

State = Literal["ready", "clearance_pending", "supportive"]

CLEARANCE_NOTE = ("Your health screen needs a doctor's clearance first. Once a doctor has cleared you to exercise, tell the "
                  "coach in chat and confirm the card. Then I can suggest targets and a plan.")
# † Says what chat says under prompt rule 17: no protein amount, and a doctor or dietitian first.
MEDICAL_NOTE = ("Check this with your doctor or a registered dietitian before you follow it. Because of what you told me "
                "about your health, I don't suggest protein, fat or carb amounts: ask them what is right for you.")
SUPPORTIVE_NOTE = "I'm not showing any numbers for food right now. Regular meals and snacks matter most."
REVIEW_NOTE = ("Something about your health has changed since you started, so I'm not showing your food targets. Please ask "
               "your doctor or a registered dietitian what is right for you.")
OUTDATED_NOTE = "Something you told me has changed since these were worked out. Send your answers again to update them."


@dataclass(frozen=True)
class Facts:
    goal_type: str
    weight_kg: float
    height_cm: float
    age: int
    sex_for_energy: str
    occupation_activity: str
    avg_steps: int | None
    training_days: int
    medical: frozenset[str] = frozenset()     # active MEDICAL_CONSTRAINTS types
    parq_yes: bool = False                    # any PAR-Q+ yes, also once a doctor has cleared it
    clearance_pending: bool = False
    supportive: bool = False


@dataclass(frozen=True)
class Assessment:
    state: State
    bmr: Estimate | None = None
    tdee: Estimate | None = None
    targets: energy.NutritionTargets | None = None
    notes: tuple[str, ...] = ()


def _whole(e: Estimate) -> Estimate:
    return dataclasses.replace(e, value=round(e.value), low=round(e.low), high=round(e.high))


def assess(f: Facts) -> Assessment:
    if f.supportive:
        return Assessment("supportive", notes=(SUPPORTIVE_NOTE,))
    bmr = _whole(energy.bmr_mifflin(f.weight_kg, f.height_cm, f.age, f.sex_for_energy))
    pal = energy.activity_factor(f.occupation_activity, f.avg_steps, f.training_days)
    tdee = _whole(energy.tdee_formula(bmr, pal))
    if f.clearance_pending:
        return Assessment("clearance_pending", bmr, tdee, notes=(CLEARANCE_NOTE,))
    medical = bool(f.medical & MEDICAL_CONSTRAINTS)
    targets = energy.propose_targets(f.goal_type, tdee, bmr, f.weight_kg, f.height_cm, f.sex_for_energy,
                                     macros=not medical, **_health(f))
    return Assessment("ready", bmr, tdee, targets, (MEDICAL_NOTE,) if medical else ())


def _health(f: Facts) -> dict[str, bool]:
    return {"pregnant": "pregnancy" in f.medical, "cautious": f.parq_yes or bool(f.medical & MEDICAL_CONSTRAINTS)}


def max_deficit(f: Facts) -> float:
    return energy.max_deficit(f.weight_kg, f.height_cm, **_health(f))


def adjust(f: Facts, a: Assessment, kcal: int, protein_g: int | None = None, fat_g: int | None = None) -> energy.NutritionTargets:
    """The user's own figures, or energy.OutOfRange. `a` is assess(f) and holds targets."""
    return energy.adjust_targets(f.goal_type, a.tdee, a.bmr, f.weight_kg, f.height_cm, f.sex_for_energy, a.targets, kcal,
                                 protein_g, fat_g, **_health(f))


def still_fits(f: Facts | None, kcal: int, allowed_then: float) -> Literal["yes", "calories_only", "no"]:
    """Whether a started target may still be shown on today's facts. allowed_then: max_deficit() when it was worked out.
    Only a health change counts (a stricter limit, a pending clearance, a medical constraint): a new weight does not
    take a running target away, the weekly review does that. Unreadable facts: no."""
    if f is None or f.supportive or f.clearance_pending:
        return "no"
    a = assess(f)
    if max_deficit(f) < allowed_then and kcal < energy.lowest_kcal(a.tdee, a.bmr, f.sex_for_energy, max_deficit(f)):
        return "no"
    return "calories_only" if f.medical & MEDICAL_CONSTRAINTS else "yes"
