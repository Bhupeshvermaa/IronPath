"""Diet patterns and food exclusions, in the words an Indian user would use.

A pattern rules out food groups. "Vegetarian" follows Indian usage: no eggs. "Eggetarian" is
vegetarian plus eggs. Word lists cover common English and Hinglish names; they are a safety net
behind the prompt, not a food database.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

PATTERN_EXCLUDES: dict[str, frozenset[str]] = {
    "non_vegetarian": frozenset(),
    "pescatarian": frozenset({"meat"}),
    "eggetarian": frozenset({"meat", "fish"}),
    "vegetarian": frozenset({"meat", "fish", "egg"}),
    "vegan": frozenset({"meat", "fish", "egg", "dairy"}),
    "jain": frozenset({"meat", "fish", "egg", "root"}),
}
GROUP_WORDS: dict[str, frozenset[str]] = {
    "meat": frozenset("chicken mutton lamb beef pork meat meats turkey duck bacon ham keema gosht murgh".split()),
    "fish": frozenset("fish prawn prawns shrimp shrimps tuna salmon crab rohu hilsa pomfret surmai machli seafood".split()),
    "egg": frozenset("egg eggs anda ande omelette omelettes omelet omelets".split()),
    "dairy": frozenset("milk curd dahi paneer ghee butter buttermilk cheese whey lassi chaas raita yogurt yoghurt cream khoya".split()),
    "root": frozenset("onion onions pyaz garlic lehsun potato potatoes aloo ginger adrak carrot carrots gajar radish mooli beetroot turnip".split()),
}
# "egg-free cake", "soya keema", "almond milk": the named food is not in it.
_NOT_THE_FOOD = re.compile(
    r"\b[a-z]+[- ]free\b|\b(?:soya?|veg|vegetable|vegetarian|vegan|plant[- ]based|mock|jackfruit|mushroom) "
    r"(?:keema|meat|chicken|fish|eggs?|omelettes?|omelets?)\b"
    r"|\b(?:soya?|almond|oat|coconut|rice|cashew) (?:milk|yogh?urt|curd|cream)\b|\b(?:peanut|almond|cashew|nut) butter\b", re.I)

WEEKDAYS = {n: i for i, names in enumerate(
    ("monday mon", "tuesday tue tues", "wednesday wed", "thursday thu thur thurs", "friday fri", "saturday sat",
     "sunday sun"), start=1) for n in names.split()}
RULE_TYPES = {"pattern", "weekday_pattern", "exclude_food", "allergy", "intolerance", "like", "dislike"}
STRICTNESS = {"medical", "strict", "preference"}


def parse_pattern(text: Any) -> str | None:
    """The pattern a word or short phrase names, or None."""
    t = re.sub(r"[\s_-]+", " ", str(text or "")).strip().lower()
    if not t:
        return None
    if re.search(r"\bnon ?veg", t):
        return "non_vegetarian"
    if "vegan" in t:
        return "vegan"
    if re.search(r"\bjain\b", t):
        return "jain"
    if "pesc" in t:
        return "pescatarian"
    if "eggless" in t or re.search(r"\b(?:no|without) eggs?\b", t):
        return "vegetarian" if "veg" in t else None
    if "eggetarian" in t or "eggitarian" in t or re.search(r"\bovo\b", t) or ("egg" in t and "veg" in t):
        return "eggetarian"
    return "vegetarian" if re.search(r"\bveg(?:gie|etarian)?\b", t) else None


def _weekdays(raw: Any) -> list[int]:
    out: set[int] = set()
    for d in raw if isinstance(raw, (list, tuple)) else [raw]:
        n = WEEKDAYS.get(str(d).strip().lower())
        if n is None and str(d).strip().isdigit():
            n = int(str(d))
        if n is None or not 1 <= n <= 7:
            return []                   # never guess: a missed day would let the food through
        out.add(n)
    return sorted(out)


def normalise_rule(payload: dict[str, Any]) -> dict[str, Any] | None:
    """A diet_rules payload in the stored shape, or None when it cannot be read (ask the user again).
    Shapes: {"pattern"}, {"pattern","weekdays":[1..7]}, {"food"} or {"foods":[...]}."""
    kind, raw = payload.get("rule_type"), payload.get("value")
    val = raw if isinstance(raw, dict) else {}
    if kind not in RULE_TYPES:
        return None
    if kind in ("pattern", "weekday_pattern"):
        pattern = parse_pattern(val.get("pattern") if val else raw)
        if pattern is None:
            return None
        value: dict[str, Any] = {"pattern": pattern}
        if kind == "weekday_pattern" or val.get("weekdays"):
            kind, days = "weekday_pattern", _weekdays(val.get("weekdays"))
            if not days:
                return None
            value["weekdays"] = days
    else:
        foods = val.get("foods") or val.get("food") if val else raw
        foods = [str(f).strip() for f in (foods if isinstance(foods, (list, tuple)) else [foods]) if f and str(f).strip()]
        if not foods:
            return None
        value = {"food": foods[0]} if len(foods) == 1 else {"foods": foods}
    out = {**payload, "rule_type": kind, "value": value}
    if out.get("strictness") not in STRICTNESS:
        out["strictness"] = ("medical" if kind in ("allergy", "intolerance")
                             else "preference" if kind in ("like", "dislike") else "strict")
    return out


def rule_foods(value: dict[str, Any]) -> list[str]:
    foods = value.get("foods") or ([value["food"]] if value.get("food") else [])
    return [str(f).lower() for f in foods]


def pattern_conflict(food: str, patterns: Iterable[str]) -> str | None:
    """The first pattern this food breaks, or None."""
    words = set(re.findall(r"[a-z]+", _NOT_THE_FOOD.sub(" ", food.lower())))
    for p in sorted(patterns):
        if any(words & GROUP_WORDS[g] for g in PATTERN_EXCLUDES.get(p, ())):
            return p
    return None


def is_excluded(food: str, excluded: Iterable[str]) -> bool:
    """Singular and plural match ("peanuts" rules out "peanut chutney"). Short names match whole words
    only, so "egg" does not rule out "veggie wrap". No "X-free" exemption: this covers allergies."""
    f = food.lower()
    for x in excluded:
        stem = re.sub(r"(?<=[^s])s$", "", x.strip().lower())
        if stem and re.search(rf"\b{re.escape(stem)}(?:s|es)?\b" if len(stem) < 4 else re.escape(stem), f):
            return True
    return False
