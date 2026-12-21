"""The exercise library's fixed words and the filter every exercise choice goes through (migration 0024).

`location = 'gym'` stores no equipment fact, so available_kit() gives a gym its kit here. Everything fails closed: an
unknown place, equipment word, level or pain region never makes an exercise available.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from .health import BODY_REGIONS, MOVEMENT_PATTERNS, canonical_region

# exercises.equipment and the stage 3 checklist. 0024's CHECK holds the same list (tests/test_exercise_library.py).
EQUIPMENT = ("none", "dumbbell", "dumbbells", "bench", "barbell", "rack", "box", "backpack", "band", "pull_up_bar",
             "cable_machine", "leg_curl_machine", "calf_raise_machine", "leg_press_machine", "chest_press_machine",
             "shoulder_press_machine", "row_machine")
GYM_KIT = frozenset(EQUIPMENT) - {"none", "backpack"}
PAIN_TAGS = {f"{r}_pain" for r in BODY_REGIONS}       # † which exercise carries which tag: a physiotherapist's review
LEVELS = ("beginner", "intermediate", "advanced")
_WORDS = {"bands": "band", "resistance band": "band", "resistance bands": "band", "pull up bar": "pull_up_bar",
          "pullup bar": "pull_up_bar", "chin up bar": "pull_up_bar", "backpacks": "backpack", "benches": "bench",
          "barbells": "barbell", "squat rack": "rack", "bodyweight": "none", "nothing": "none",
          **{e.replace("_", " "): e for e in EQUIPMENT}}
_PLACES = {"gym": "gym", "the gym": "gym", "a gym": "gym", "at the gym": "gym", "full gym": "gym", "commercial gym": "gym",
           "gym access": "gym", "gym membership": "gym", "home": "home", "at home": "home", "home gym": "home", "both": "both",
           "gym and home": "both", "home and gym": "both"}


def _plain(told: Any) -> list[str]:
    """The words of an answer (one string or a list), in lower case; anything else in it is an empty word."""
    words = [told] if isinstance(told, str) else told if isinstance(told, (list, tuple)) else ()
    return [" ".join(w.lower().replace("-", " ").replace("_", " ").split()) if isinstance(w, str) else "" for w in words]


def place(told: Any) -> str | None:
    """gym, home or both; None when any word is something else ("park"), so the coach asks instead of guessing."""
    found = {_PLACES.get(w) for w in _plain(told)}
    if not found or None in found:
        return None
    return found.pop() if len(found) == 1 else "both"


@dataclass(frozen=True)
class Exercise:
    name: str
    pattern: str
    equipment: frozenset[str]
    level: str
    tags: frozenset[str]
    primary: frozenset[str]
    secondary: frozenset[str]
    key: str = ""
    load_type: str = ""                  # external | bodyweight | timed | band
    id: Any = None


SELECT = ("SELECT id, library_key, load_type, name, movement_pattern, equipment, level, contraindication_tags, primary_muscles, secondary_muscles "
          "FROM exercises ORDER BY name")


def from_row(r: Any) -> Exercise:
    return Exercise(r["name"], r["movement_pattern"], frozenset(r["equipment"]), r["level"],
                    frozenset(r["contraindication_tags"]), frozenset(r["primary_muscles"]), frozenset(r["secondary_muscles"]),
                    r["library_key"], r["load_type"], r["id"])


def home_kit(told: Any) -> list[str]:
    """Home equipment in the library's words, sorted. A pair of dumbbells also serves one-dumbbell exercises. A word the
    library does not have is kept as said (it is the user's fact); available_kit() ignores it. A place ("gym") is no
    equipment and is left out."""
    out = {_WORDS.get(w, w) for w in _plain(told) if w and w not in _PLACES}
    if "dumbbells" in out:
        out.add("dumbbell")
    return sorted(out - {"none"}) or (["none"] if out else [])


def available_kit(location: Any, equipment: Any) -> frozenset[str]:
    """What the user can train with. Only `gym` and `both` give a gym's kit; `both` adds the home kit to it."""
    home = frozenset(home_kit(equipment)) & (frozenset(EQUIPMENT) - {"none"})
    if location == "gym":
        return GYM_KIT
    return GYM_KIT | home if location == "both" else home


def allowed(rows: Iterable[Exercise], kit: Iterable[str], level: Any, pain: Iterable[str]) -> list[Exercise]:
    """The exercises this user may be given. `pain` is S5's pain_flags: a movement pattern the user said brings the pain
    on takes out that pattern, a body region takes out every exercise with its tag, and a region no tag covers
    ("shin") takes out everything, because nothing is known to be safe for it."""
    kit = frozenset(kit) | {"none"}
    levels = LEVELS[:LEVELS.index(level) + 1] if level in LEVELS else LEVELS[:1]
    pain = list(pain)
    patterns = {p for p in pain if p in MOVEMENT_PATTERNS}
    tags = {f"{canonical_region(p)}_pain" for p in pain if p not in patterns}
    if tags - PAIN_TAGS:
        return []
    return [r for r in rows if r.equipment <= kit and r.level in levels and r.pattern not in patterns and not r.tags & tags]
