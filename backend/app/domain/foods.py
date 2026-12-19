"""Which rows of the food table may reach the coach this turn, and in what shape.

Only foods that fit the user's diet rules today are offered, so a number the model cites always
belongs to a food the user can eat. Two ways in: the user named the food, or (for a nutrition question)
it is a good protein source. Pure functions; retrieve.py reads the table.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

from .diet import PATTERN_EXCLUDES, is_excluded

RULES = {
    "min_protein_energy_pct": 20,    # † EU 1924/2006 "high protein": at least 20% of energy from protein
    "max_named": 6, "max_suggested": 8,
}
# † While one of these is active, what to eat is a doctor's or dietitian's call: no foods are suggested.
MEDICAL_CONSTRAINTS = {"condition", "pregnancy", "medication_flag"}
SUGGESTED_CATEGORIES = ("pulse", "soy", "dairy", "egg", "poultry", "fish", "meat")


def named_in(text: str, rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Foods the text names, longest name first so "soya paneer" is tofu and not also paneer.
    A name shared by the cooked and dry rows picks the row that lists it."""
    rest, found = f" {re.sub(r'[^a-z]+', ' ', text.lower())} ", []
    names = sorted(((a.lower(), r) for r in rows for a in r["aliases"]), key=lambda x: (-len(x[0]), x[1]["name"]))
    for alias, r in names:
        if f" {alias} " in rest:
            rest = rest.replace(f" {alias} ", " | ")
            if r not in found:
                found.append(r)
    return found


def allowed(row: dict[str, Any], patterns: Iterable[str], excluded: Iterable[str], medical: bool = False) -> bool:
    """Fits today's diet patterns and every excluded food. `medical`: the user has an allergy or
    intolerance, so a mixed dish, whose full ingredients are not known, is never offered."""
    if any(set(row["food_groups"]) & PATTERN_EXCLUDES.get(p, frozenset()) for p in patterns):
        return False
    if medical and row["kind"] == "dish":
        return False
    words = " | ".join([row["name"], *row["aliases"], *row["contains"]])
    return not is_excluded(words, excluded)


def protein_energy_pct(row: dict[str, Any]) -> float:
    n = row["per_100g"]
    return 400 * n["protein_g"] / n["kcal"] if n.get("kcal") else 0.0


def suggestions(rows: Iterable[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """High-protein foods, one from each category in turn so the list is not eight dals."""
    by_cat: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        if r["kind"] == "ingredient" and protein_energy_pct(r) >= RULES["min_protein_energy_pct"]:
            by_cat.setdefault(r["category"], []).append(r)
    queues = [sorted(by_cat[c], key=lambda r: (-protein_energy_pct(r), r["name"])) for c in SUGGESTED_CATEGORIES if c in by_cat]
    out: list[dict[str, Any]] = []
    while len(out) < limit and any(queues):
        for q in queues:
            if q and len(out) < limit:
                out.append(q.pop(0))
    return out


def for_packet(rows: list[dict[str, Any]], text: str, patterns: Iterable[str], excluded: Iterable[str],
               medical: bool = False, suggest: bool = False) -> list[dict[str, Any]]:
    ok = [r for r in rows if allowed(r, patterns, excluded, medical)]
    named = named_in(text, ok)[:RULES["max_named"]]
    if suggest:
        named += suggestions([r for r in ok if r not in named], RULES["max_suggested"])
    return named


def packet_value(row: dict[str, Any]) -> dict[str, Any]:
    """Flat, so S8 can check every number the reply cites against it."""
    n, unit = row["per_100g"], row["household_units"] or {}
    out: dict[str, Any] = {"food": row["name"], "weight_is": row["state"], "per_g": 100, **n}
    if unit:
        out.update(portion=unit["label"], portion_g=unit["grams"])
        out.update({f"portion_{k}": round(n[k] * unit["grams"] / 100, 1) for k in ("kcal", "protein_g", "fibre_g") if k in n})
    if row.get("note"):
        out["note"] = row["note"]
    return out
