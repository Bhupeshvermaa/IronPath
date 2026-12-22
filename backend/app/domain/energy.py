"""Energy estimates and nutrition targets (spec v1.1 §1B).

Every number here is a v1 product default kept in RULES; values marked † in the spec
need dietitian sign-off before the pilot.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

from .progress import linear_slope_per_day
from .types import Estimate

RULES = {
    "bmr_range_pct": 0.10,
    "tdee_range_pct": 0.15,
    "adaptive_range_pct": 0.10,
    "adaptive_min_span_days": 14,
    "adaptive_min_intake_days": 10,
    "adaptive_min_weights": 8,
    "kcal_per_kg": 7700,
    # base activity factor by occupation; steps and sessions add small, capped amounts
    "occupation_pal": {"sedentary": 1.2, "light": 1.375, "moderate": 1.55, "heavy": 1.725},
    "floor_kcal": {"female": 1200, "male": 1500, "undisclosed": 1350},  # †
    "goal_energy_pct": {  # midpoint of the spec range
        "fat_loss": -0.175, "recomposition": -0.05, "muscle_gain": 0.075,
        "strength": 0.0, "endurance": 0.0, "general_fitness": 0.0,
    },
    "max_deficit_pct": 0.25,
    "cautious_max_deficit_pct": 0.10,   # † a PAR-Q+ yes (also once cleared) or an active medical constraint
    "underweight_bmi": 18.5,            # † below it, never a deficit
    "protein_g_per_kg": {  # midpoint of the spec range
        "fat_loss": 1.9, "recomposition": 2.0, "muscle_gain": 1.8,
        "strength": 1.8, "endurance": 1.4, "general_fitness": 1.4,
    },
    "protein_range_g_per_kg": {  # the spec's range: what a user may choose
        "fat_loss": (1.6, 2.2), "recomposition": (1.8, 2.2), "muscle_gain": (1.6, 2.0),
        "strength": (1.6, 2.0), "endurance": (1.2, 1.6), "general_fitness": (1.2, 1.6),
    },
    "max_surplus_pct": 0.10,            # † the most above the TDEE estimate a user may choose
    "fat_min_g_per_kg": 0.6,
    "fat_min_pct_kcal": 0.20,
    "fat_default_pct_kcal": 0.25,
    "fat_max_pct_kcal": 0.40,           # † the most fat a user may choose
    "reference_bmi_cutoff": 30.0,  # †
    "reference_bmi": 27.0,          # †
}


def _round_to(x: float, step: int) -> int:
    return int(step * round(x / step))


def bmr_mifflin(weight_kg: float, height_cm: float, age: int, sex_for_energy: str) -> Estimate:
    base = 10 * weight_kg + 6.25 * height_cm - 5 * age
    male, female = base + 5, base - 161
    pct = RULES["bmr_range_pct"]
    inputs = {"weight_kg": weight_kg, "height_cm": height_cm, "age": age, "sex_for_energy": sex_for_energy}
    if sex_for_energy == "male":
        v = male
        return Estimate(v, v * (1 - pct), v * (1 + pct), "kcal/day", "mifflin_st_jeor", inputs=inputs)
    if sex_for_energy == "female":
        v = female
        return Estimate(v, v * (1 - pct), v * (1 + pct), "kcal/day", "mifflin_st_jeor", inputs=inputs)
    # undisclosed: mean of both equations, range spans both (wider)
    v = (male + female) / 2
    return Estimate(v, female * (1 - pct), male * (1 + pct), "kcal/day", "mifflin_st_jeor_mean", inputs=inputs)


def activity_factor(occupation: str, avg_steps: int | None, sessions_per_week: int) -> float:
    pal = RULES["occupation_pal"][occupation]
    if avg_steps is not None and avg_steps > 5000:
        pal += min(0.15, 0.05 * ((avg_steps - 5000) // 3000))
    pal += min(0.15, 0.025 * sessions_per_week)
    return round(pal, 3)


def tdee_formula(bmr: Estimate, pal: float) -> Estimate:
    v = bmr.value * pal
    pct = RULES["tdee_range_pct"]
    low = min(bmr.low * pal, v * (1 - pct))
    high = max(bmr.high * pal, v * (1 + pct))
    return Estimate(v, low, high, "kcal/day", "tdee_formula", inputs={"bmr": bmr.value, "pal": pal})


@dataclass(frozen=True)
class RecompSignals:
    weight_rate_pct_per_week: float | None
    waist_change_cm_3wk: float | None
    compound_strength_rising: bool


def recomposition_guard(goal_type: str, s: RecompSignals) -> bool:
    """True when calorie cuts must be blocked (spec §1B, recomposition guard)."""
    if goal_type != "recomposition" or s.weight_rate_pct_per_week is None:
        return False
    flat = abs(s.weight_rate_pct_per_week) <= 0.25
    waist_down = s.waist_change_cm_3wk is not None and s.waist_change_cm_3wk <= -1.0
    return flat and (waist_down or s.compound_strength_rising)


def tdee_adaptive(
    intake: list[tuple[date, float]],
    weights: list[tuple[date, float]],
    widen: bool = False,
) -> Estimate | None:
    """TDEE ≈ mean intake − (trend Δkg × 7,700) ÷ days. Weights must be one series.

    Returns None when the data minimums are not met. `widen` doubles the range
    (recomposition guard).
    """
    if len(weights) < RULES["adaptive_min_weights"] or len(intake) < RULES["adaptive_min_intake_days"]:
        return None
    days = sorted({d for d, _ in intake} | {d for d, _ in weights})
    span = (days[-1] - days[0]).days
    if span < RULES["adaptive_min_span_days"]:
        return None
    slope = linear_slope_per_day(weights)  # kg/day
    mean_intake = sum(k for _, k in intake) / len(intake)
    v = mean_intake - slope * RULES["kcal_per_kg"]
    pct = RULES["adaptive_range_pct"] * (2 if widen else 1)
    return Estimate(v, v * (1 - pct), v * (1 + pct), "kcal/day", "tdee_adaptive",
                    inputs={"mean_intake": round(mean_intake), "slope_kg_per_day": round(slope, 4),
                            "span_days": span, "widened": widen})


def pick_tdee(formula: Estimate, adaptive: Estimate | None) -> Estimate:
    """The adaptive estimate replaces the formula one only when its range is narrower."""
    if adaptive and (adaptive.high - adaptive.low) < (formula.high - formula.low):
        return adaptive
    return formula


def reference_weight(weight_kg: float, height_cm: float) -> float:
    h = height_cm / 100
    if weight_kg / (h * h) >= RULES["reference_bmi_cutoff"]:
        return RULES["reference_bmi"] * h * h
    return weight_kg


@dataclass(frozen=True)
class NutritionTargets:
    kcal: int
    protein_g: int | None     # all three macros, or none (migration 0023)
    fat_g: int | None
    carbs_g: int | None
    floor_applied: bool
    rationale: str


def max_deficit(weight_kg: float, height_cm: float, pregnant: bool = False, cautious: bool = False) -> float:
    """The largest deficit this user's health allows, as a share of the TDEE estimate."""
    if pregnant or weight_kg / (height_cm / 100) ** 2 < RULES["underweight_bmi"]:
        return 0.0
    return RULES["cautious_max_deficit_pct" if cautious else "max_deficit_pct"]


def lowest_kcal(tdee: Estimate, bmr: Estimate, sex_for_energy: str, most: float) -> float:
    """No target is under this: the floor, or the largest deficit (`most`, from max_deficit), whichever is higher."""
    return max(bmr.value, RULES["floor_kcal"][sex_for_energy], tdee.value * (1 - most))


def _protein(goal_type: str, weight_kg: float, height_cm: float) -> int:
    return _round_to(RULES["protein_g_per_kg"][goal_type] * reference_weight(weight_kg, height_cm), 5)


def _fat(kcal: float, weight_kg: float) -> int:
    return _round_to(max(RULES["fat_min_g_per_kg"] * weight_kg, RULES["fat_min_pct_kcal"] * kcal / 9,
                         RULES["fat_default_pct_kcal"] * kcal / 9), 5)


def _carbs(kcal: float, protein: int, fat: int) -> int:
    return max(0, _round_to((kcal - protein * 4 - fat * 9) / 4, 5))


class OutOfRange(ValueError):
    """A figure the user chose that is outside what is allowed, with the range (carbs: high is None)."""
    def __init__(self, field: str, low: int, high: int | None):
        super().__init__(field)
        self.field, self.low, self.high = field, low, high


def adjust_targets(goal_type: str, tdee: Estimate, bmr: Estimate, weight_kg: float, height_cm: float, sex_for_energy: str,
                   suggested: NutritionTargets, kcal: int, protein_g: int | None = None, fat_g: int | None = None,
                   pregnant: bool = False, cautious: bool = False) -> NutritionTargets:
    """The targets with the user's own figures, inside the limits, or OutOfRange. Never rounded or moved: a figure is
    taken as given or refused. What they leave out is worked out as in propose_targets, carbs always. The coach's own
    figures always pass (they are rounded to 5 g). `suggested` without macros: calories only, so neither may be given."""
    low = math.ceil(lowest_kcal(tdee, bmr, sex_for_energy, max_deficit(weight_kg, height_cm, pregnant, cautious)))
    high = max(math.floor(tdee.value * (1 + RULES["max_surplus_pct"])), suggested.kcal)
    if not low <= kcal <= high:
        raise OutOfRange("kcal", low, high)
    rationale = f"You chose this yourself. I suggested about {suggested.kcal} kcal."
    if suggested.protein_g is None:
        if protein_g is not None or fat_g is not None:
            raise ValueError("calories only")
        return NutritionTargets(kcal, None, None, None, False, rationale)
    ref = reference_weight(weight_kg, height_cm)
    protein, fat = _protein(goal_type, weight_kg, height_cm), _fat(kcal, weight_kg)
    if protein_g is not None:
        least, most = (RULES["protein_range_g_per_kg"][goal_type][i] * ref for i in (0, 1))
        least, most = min(math.ceil(least), protein), max(math.floor(most), protein)
        if not least <= protein_g <= most:
            raise OutOfRange("protein_g", least, most)
        protein = protein_g
    if fat_g is not None:
        least = min(math.ceil(max(RULES["fat_min_g_per_kg"] * weight_kg, RULES["fat_min_pct_kcal"] * kcal / 9)), fat)
        most = max(math.floor(RULES["fat_max_pct_kcal"] * kcal / 9), fat)
        if not least <= fat_g <= most:
            raise OutOfRange("fat_g", least, most)
        fat = fat_g
    if protein * 4 + fat * 9 > kcal:
        raise OutOfRange("carbs_g", 0, None)
    return NutritionTargets(kcal, protein, fat, _carbs(kcal, protein, fat), False, rationale)


def propose_targets(
    goal_type: str,
    tdee: Estimate,
    bmr: Estimate,
    weight_kg: float,
    height_cm: float,
    sex_for_energy: str,
    pregnant: bool = False,
    cautious: bool = False,
    macros: bool = True,
) -> NutritionTargets:
    """`pregnant`: maintenance only. `cautious`: a smaller largest deficit. `macros=False`: calories only."""
    pct = RULES["goal_energy_pct"][goal_type]
    most = max_deficit(weight_kg, height_cm, pregnant, cautious)
    pct = 0.0 if pregnant else max(pct, -most)
    floor = max(bmr.value, RULES["floor_kcal"][sex_for_energy])
    wanted = tdee.value * (1 + pct)
    floor_applied = wanted < floor or _round_to(wanted, 50) < floor      # the floor changed the figure
    # Rounding to 50 never goes under the floor or past the largest deficit: it rounds up instead.
    least = lowest_kcal(tdee, bmr, sex_for_energy, most)
    kcal = _round_to(max(wanted, floor), 50)
    if kcal < least:
        kcal = 50 * math.ceil(least / 50)
    if pct == 0:            # maintenance is never under the estimate: a pregnancy told later allows no deficit at all
        kcal = max(kcal, 50 * math.ceil(tdee.value / 50))

    rationale = (f"Based on your estimated daily energy use of about {tdee.value:.0f} kcal "
                 f"(between {tdee.low:.0f} and {tdee.high:.0f}) and your goal.")
    if floor_applied:
        rationale += " Raised to the lowest amount I suggest for you."
    if not macros:
        return NutritionTargets(kcal, None, None, None, floor_applied, rationale)

    ref = reference_weight(weight_kg, height_cm)
    per_kg = RULES["protein_g_per_kg"][goal_type]
    protein, fat = _protein(goal_type, weight_kg, height_cm), _fat(kcal, weight_kg)
    return NutritionTargets(kcal, protein, fat, _carbs(kcal, protein, fat), floor_applied,
                            f"{rationale} Protein is {per_kg:g} g per kg of {ref:.0f} kg.")
