"""The day's food total (meal logger slice 2; decided 22 Dec 2026): estimates from the foods table, what they leave out, and
what is left of today's target. Pure functions and no model. Nothing here is stored: it is worked out on each read, so an
edited meal never leaves an old figure behind.

Every figure is a range. A food with no values, or a meal told in chat with no foods, is listed as uncounted and never
taken as 0: the total is then a "so far", and what is left is only an "up to".
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .validate import supportive_numbers

# † How far an estimate may be off, by how the amount is known. For the dietitian's review.
RULES = {"range_pct": {"g": 10, "portion": 20, "assumed": 30, "dish": 30}}
NUTRIENTS = ("kcal", "protein_g", "carbs_g", "fat_g")       # no fibre: three foods have no value, and no target uses it
OIL_NOTE = "Oil, ghee or butter added in cooking isn't counted yet, so the real total may be higher."
PARTIAL_NOTE = "Some of what you logged can't be counted, so the real total may be higher."
UNCOUNTED_NOTE = "What you logged can't be counted yet, so there is no total for this day."
EMPTY_NOTE = "Nothing is logged for this day yet."
_NAMES = {"kcal": "kcal", "protein_g": "g of protein", "carbs_g": "g of carbs", "fat_g": "g of fat"}


@dataclass(frozen=True)
class Range:
    value: float
    low: float
    high: float


def range_pct(unit: str, assumed: bool, kind: str) -> int:
    """The widest that applies: a guess, or a mixed dish whose recipe is unknown, is wider than any measuring."""
    p = RULES["range_pct"]
    return max(p[unit], p["assumed"] if assumed else 0, p["dish"] if kind == "dish" else 0)


def total(foods: Iterable[Mapping[str, Any]]) -> dict[str, Range]:
    """foods: {per_100g, grams, unit, assumed, kind}. Lows and highs are added up as they are: the foods may all be off the
    same way."""
    sums = {n: [0.0, 0.0, 0.0] for n in NUTRIENTS}
    for f in foods:
        off = range_pct(f["unit"], f["assumed"], f["kind"]) / 100
        for n in NUTRIENTS:
            v = float(f["per_100g"][n]) * f["grams"] / 100
            for i, x in enumerate((v, v * (1 - off), v * (1 + off))):
                sums[n][i] += x
    return {n: Range(*s) for n, s in sums.items()}


def _down(x: float) -> int:
    return math.floor(round(x, 6))


def _up(x: float) -> int:
    return math.ceil(round(x, 6))


def shown(r: Range) -> dict[str, int]:
    """Whole numbers, with the range rounded outwards so it never claims more than it knows."""
    return {"value": round(r.value), "low": _down(r.low), "high": _up(r.high)}


def left(nutrient: str, target: int, eaten: Range, partial: bool) -> dict[str, Any]:
    """What is left of a target, in figures and in one plain line. Below zero is said as a fact, never as a fault. With
    something uncounted only the most that can be left is known."""
    value, low, high = round(target - eaten.value), _down(target - eaten.high), _up(target - eaten.low)
    what, about = _NAMES[nutrient], high if partial else value
    if about > 0:
        text = f"{'Up to about' if partial else 'About'} {about:,} {what} left"
    elif about < 0:
        text = f"{'At least about' if partial else 'About'} {-about:,} {what} above today's target"
    else:
        text = "Around today's target" if nutrient == "kcal" else f"Around today's target for {what.removeprefix('g of ')}"
    return {"value": None if partial else value, "low": None if partial else low, "high": high, "text": text}


_BARE_FIGURE = re.compile(r"\b\d[\d,]{2,}\b(?!\s*(?:g|gm|gms|grams?|ml)\b)", re.I)


def without_figures(text: str | None, instead: str) -> str | None:
    """The user's own words for supportive mode: "500 kcal shake" is replaced whole, "2 rotis" stays."""
    return instead if text and (supportive_numbers(text) or _BARE_FIGURE.search(text)) else text
