"""The words of the dashboard's coach note (decided 24 Dec 2026). Every sentence is written here from stored values: the
model's own wording and reason codes are never sent. Which note is sent is decided in api/routes.py (_coach_note)."""
from __future__ import annotations

import re
from datetime import date
from itertools import groupby
from typing import Any

from .training import KG_PER_LB

NO_NEXT = "There are no targets for next time right now."      # whatever the cause: the banner and the session card say why
_PLAIN = re.compile(r"[a-z][a-z' -]{0,39}")


def _pain(region: str | None) -> str:
    """A body part as health.display_region words it ("left knee"); one that is no plain name is left out."""
    return f"{region} pain" if region and _PLAIN.fullmatch(region) else "pain"


def referral(pains: list[dict[str, Any]]) -> list[str]:
    """stages.pain_referrals: why each pain needs a professional. After a drop in score it is never "getting worse"."""
    out = []
    for p in pains:
        why = ["has lasted more than a week"] if "lasting" in p["reasons"] else []
        if "worse" in p["reasons"]:
            why.append("got worse at one point and hasn't gone away" if p.get("eased") else "is getting worse")
        out.append(f"Your {_pain(p['region'])} {' and '.join(why)}.")
    return [*out, f"See a physiotherapist or doctor about {'it' if len(pains) == 1 else 'them'}."]


def swap(regions: list[str | None]) -> list[str]:
    """One line for each painful body part. The part, not the movement: "exercise that hurts" covers both."""
    return list(dict.fromkeys(f"Swap any exercise that hurts your {r}." if r and _PLAIN.fullmatch(r) else "Swap any exercise that hurts."
                              for r in regions))


def easy_cardio(payload: Any) -> list[str] | None:
    """S6's cardio_cap; None for any other shape."""
    p = payload if isinstance(payload, dict) else {}
    m = p.get("max_minutes")
    if p.get("intensity") != "easy" or type(m) is not int or m <= 0:
        return None
    return [f"Keep cardio easy today, {m} minutes at most."]


def _count(n: float, one: str) -> str:
    return f"{n:g} {one}{'' if n == 1 else 's'}"


def session(sets: int, cardio_minutes: float, pains: list[tuple[str | None, int]], day: date, today: date) -> list[str]:
    """What was done, as facts: no praise, and never what was missed. pains: (body part, score) as logged in it."""
    done = [*([_count(sets, "set")] if sets else []), *([f"{_count(cardio_minutes, 'minute')} of cardio"] if cardio_minutes else [])]
    when = "today" if day == today else f"on {day:%A}, {day.day} {day:%B}"
    worst: dict[str, int] = {}
    for region, score in pains:
        if score:
            worst[_pain(region)] = max(score, worst.get(_pain(region), 0))
    return [f"You finished {' and '.join(done) or 'a session'} {when}.", *(f"You logged {p}, {n} out of 10." for p, n in worst.items())]


def _weight(n: float, unit: str, hands: int) -> str:
    """One weight as the equipment is marked. A slab's kg is unknown, so it is never given; two dumbbells are said both ways."""
    if unit == "slab":
        return f"slab {n:g}"
    kg = f" ({round(n * KG_PER_LB, 1):g} kg)" if unit == "lb" else ""
    return f"{round(n, 2):g} {unit}{kg}" + (f" in total, {round(n / hands, 2):g} {unit} in each hand" if hands > 1 else "")


def target(t: dict[str, Any], *, hands: int, per_side: bool) -> str:
    """A next target (workout_targets.next_target) as one finished line, so no client works out a figure. hands: the dumbbells
    held. No weight is named when none is known, and never a reason or the reps left."""
    unit, loads = t["load_unit"], t["set_loads"]
    one = t["stack_slab"] if unit == "slab" else t["load"]
    parts = []
    if loads and unit:
        first, *rest = [_weight(x, unit, hands) for x in loads[:2]]
        parts.append(f"{first} for the first set, then {rest[0]}" if rest else first)
    elif one is not None:
        parts.append(_weight(one, unit, hands))
    low, high = t["rep_low"], t["rep_high"]
    if t["target_seconds"] is not None:
        each = _count(t["target_seconds"], "second")
    else:
        each = _count(high, "rep") if low == high else f"{low} to {high} reps"
    return ", ".join([*parts, f"{_count(t['sets'], 'set')} of {each}{' on each side' if per_side else ''}"])


def effort(t: dict[str, Any]) -> str | None:
    """How hard a set may be. Nothing for an exercise held for time: it has no reps to leave."""
    if t["target_seconds"] is not None or t["target_rir"] is None:
        return None
    return f"Stop each set with about {_count(t['target_rir'], 'rep')} left in you."


def last_time(day: date, sets: list[dict[str, Any]], *, hands: int, per_side: bool) -> str | None:
    """The completed sets of the last comparable session (workout_routes._set_view) in one line; sets with the same weight
    are said together. None when no set was completed."""
    done = [s for s in sets if s["completed"]]
    parts = []
    for (unit, load, slab), same in groupby(done, key=lambda s: (s["load_unit"], s["load"], s["stack_slab"])):
        group = list(same)
        timed = group[0]["duration_seconds"] is not None
        n = [s["duration_seconds"] if timed else s["reps"] for s in group]
        said = " and ".join(x for x in (", ".join(f"{i}" for i in n[:-1]), _count(n[-1], "second" if timed else "rep")) if x)
        weight = _weight(slab if unit == "slab" else load, unit, hands) if unit else None
        parts.append((f"{weight} for " if weight else "") + said)
    if not parts:
        return None
    return f"Last time, {day:%A} {day.day} {day:%B}: {'; '.join(parts)}{' on each side' if per_side else ''}."
