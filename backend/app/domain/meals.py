"""The meal logger's rules (slice 1, 0031; decided 22 Dec 2026): finding a food, amounts, diet notes, and what a note or a
custom food name may mean. Pure functions and no model. No calorie or macro figure is worked out here.

A note or name is never read as a fact. It is read for danger only: the S1 lexicon, a possible 9 or 10 beside a pain, and
the strong eating cues, as a workout note is (workout_routes.note_checks). A food name is also read as "I take <name>", as
onboarding reads a supplement, so "laxative tea" counts. A medicine's name alone ("Dulcolax") does not: it can be
prescribed, so it changes nothing and the user is pointed to chat.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Mapping

from . import allergens, eating, health, safety, supplements
from . import foods
from .diet import PATTERN_EXCLUDES, pattern_conflict, rule_foods
from .nutrition_day import without_figures

# † The largest amounts one food in a meal may have. For the dietitian's review.
RULES = {"max_grams": 3000, "max_portions": 20, "max_count": 50, "max_items": 30}
# What a food that is not in the table may be counted in. A list, so no free text is stored as a unit.
CUSTOM_UNITS = ("g", "ml", "piece", "slice", "katori", "bowl", "plate", "glass", "cup", "tablespoon", "teaspoon", "handful",
                "scoop", "packet")
# Columns of food_logs that only the meal routes write: chat's S3 drops them from a payload.
PHONE_ONLY = {"idempotency_key", "notes_enc", "saved_meal_id", "copied_from_log_id"}
PRIVATE_FOOD = "a food the user added"          # stands in for a name that is stored encrypted
PRIVATE_MEAL = "a saved meal"


def largest(unit: str) -> int:
    return RULES["max_grams"] if unit in ("g", "ml") else RULES["max_portions"] if unit == "portion" else RULES["max_count"]


# ---------- finding a food ----------
def _words(text: str) -> list[str]:
    return re.findall(r"[a-z]+", text.lower())


def search(rows: Iterable[Mapping[str, Any]], q: str) -> list[Mapping[str, Any]]:
    """Every word typed must begin a word of the food's name or of one alias. A whole alias comes first ("dal"), then an
    alias that begins with what was typed, then the rest, by name. No query: all of them, by name."""
    typed = _words(q)
    ordered = sorted(rows, key=lambda r: r["name"])
    if not q.strip():
        return ordered
    if not typed:
        return []                               # digits or another script: the table has neither
    said, found = " ".join(typed), []
    for r in ordered:
        names = [" ".join(_words(n)) for n in (r["name"], *r["aliases"])]
        if any(all(any(w.startswith(t) for w in n.split()) for t in typed) for n in names):
            rank = 0 if said in names else 1 if any(n.startswith(said) for n in names) else 2
            found.append((rank, r))
    return [r for _, r in sorted(found, key=lambda x: x[0])]


def named(rows: Iterable[Mapping[str, Any]], q: str) -> list[Mapping[str, Any]]:
    """The foods of a whole meal typed at once ("2 roti boiled chicken and dal"), in the order they were typed. For when
    search() finds nothing: it reads what was typed as one food."""
    rows = list(rows)
    known = {w for r in rows for a in r["aliases"] for w in _words(a)}
    said = " ".join(w[:-1] if w not in known and w.endswith("s") and w[:-1] in known else w for w in _words(q))

    def place(r: Mapping[str, Any]) -> int:
        return min(m.start() for a in r["aliases"] if (m := re.search(rf"\b{re.escape(a.lower())}\b", said)))
    return sorted(foods.named_in(said, rows), key=place)


# ---------- diet notes ----------
def diet_notes(items: Iterable[Mapping[str, Any]], rules: Iterable[Mapping[str, Any]], weekday: int,
               supportive: bool = False) -> list[dict[str, str]]:
    """What the user's own diet rules say about a logged meal: a quiet note, never a refusal. items: {name, food}, where
    food is the foods row or None for one the user typed. weekday: the meal's own day. In supportive mode only allergies
    are noted: a remark on breaking a diet is the wording that mode avoids."""
    allergies: set[str] = set()
    avoided: set[str] = set()
    always: set[str] = set()
    that_day: set[str] = set()
    for r in rules:
        v = r["value"] if isinstance(r["value"], dict) else {}
        kind = r["rule_type"]
        if kind in ("allergy", "intolerance") or (kind == "exclude_food" and r["strictness"] == "medical"):
            allergies.update(rule_foods(v))
        elif kind == "exclude_food":
            avoided.update(rule_foods(v))
        elif kind == "pattern" and v.get("pattern") in PATTERN_EXCLUDES:
            always.add(v["pattern"])
        elif kind == "weekday_pattern" and v.get("pattern") in PATTERN_EXCLUDES and weekday in v.get("weekdays", []):
            that_day.add(v["pattern"])
    out: list[dict[str, str]] = []

    def add(kind: str, name: str, text: str) -> None:
        note = {"kind": kind, "food": name, "text": text}
        if note not in out:
            out.append(note)

    for it in items:
        name, food = it["name"], it["food"]
        words = " | ".join([food["name"], *food["aliases"], *food["contains"]]) if food else name
        hit = sorted(a for a in allergies if allergens.names_food(words, a))
        for a in hit:
            add("allergy", name, f"{name} may not suit you: you told us {a} is an allergy or intolerance.")
        if allergies and not hit and (food is None or food["kind"] == "dish"):
            add("unchecked", name, f"We can't check every ingredient in {name}, so check it for {_and(sorted(allergies))}.")
        if supportive:
            continue
        for a in sorted(avoided - allergies):
            if allergens.names_food(words, a, family=False):
                add("avoided", name, f"{name}: you told us you avoid {a}.")
        broken = _breaks(food, name, always)
        if broken:
            add("diet", name, f"{name} isn't part of the {broken.replace('_', '-')} diet you told us about.")
        elif broken := _breaks(food, name, that_day):
            add("diet_day", name, f"{name} isn't part of the {broken.replace('_', '-')} diet you keep on this day.")
    return out


def _breaks(food: Mapping[str, Any] | None, name: str, patterns: set[str]) -> str | None:
    if food is None:
        return pattern_conflict(name, patterns)
    return next((p for p in sorted(patterns) if set(food["food_groups"]) & PATTERN_EXCLUDES[p]), None)


def _and(words: list[str]) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


# ---------- notes and food names ----------
# † Word lists: a row in tests/test_meal_logger.py for every change.
_MEDICINE = re.compile(
    r"\b(?:dulcolax|dulcoflex|senokot|ex-?lax|bisacodyl|lactulose|duphalac|softovac|cremaffin|pet ?saffa|naturolax|furosemide"
    r"|frusemide|lasix|torsemide|torasemide|dytor|spironolactone|aldactone|hydrochlorothiazide|hctz)\b", re.I)
# A body part that is on the plate, not the user's: "10 finger chips" is no 10 out of 10.
_FOOD_PART = re.compile(
    r"\b(?:finger chips|lady'?s?[- ]?fingers?|(?:fish|chicken|paneer|cheese) fingers?|leg pieces?"
    r"|(?:chicken|mutton|lamb|goat|crab|frog) (?:legs?|breasts?|thighs?|necks?|shoulders?|hearts?)(?: pieces?)?|sharp cheddar)\b", re.I)
_HURTS = re.compile(r"\b(?:pain\w*|hurt\w*|ach(?:e|es|ed|ing|y)|(?:head|stomach|tummy|back)aches?|sore\w*|injur\w*|sharp)\b", re.I)


def _red(text: str, name: bool) -> list[str]:
    codes = [f"S1_{f.code}" for f in safety.s1_flags(text) if f.level == "red" and not f.negated and f.subject == "self"]
    own = _FOOD_PART.sub(" ", text)
    if (_HURTS.search(own) or (not name and health.names_body_part(own))) and safety.could_be_severe(own):
        codes.append("MEAL_SEVERE_PAIN")
    return codes


def _eating(text: str) -> tuple[str, ...]:
    gate = eating.ed_gate(eating.ed_cues(text), None, s2_failed=True)       # strong cues only: there is no S2 here
    return gate.codes if gate.signal else ()


def checks(notes: str | None, names: Iterable[str] = ()) -> tuple[str | None, tuple[str, ...]]:
    """(the hold a note or custom food names add, the eating codes they signal)."""
    red: list[str] = _red(notes, name=False) if notes else []
    ed: list[str] = list(_eating(notes)) if notes else []
    for n in names:
        red += _red(n, name=True)
        ed += [*_eating(n), *_eating(f"I take {_MEDICINE.sub(' ', n)}")]
    codes = sorted(dict.fromkeys(red), key=lambda c: c == "MEAL_SEVERE_PAIN")
    return ",".join(["MEAL", *codes]) if codes else None, tuple(dict.fromkeys(ed))


def private(name: str) -> bool:
    """A custom food name that is stored only encrypted: one the checks flag, or a laxative, diuretic or weight-control
    product. Chat and "based on" never see it."""
    return checks(None, [name]) != (None, ()) or supplements.weight_control(name)


# ---------- saved meals ----------
def saved_name(row: Mapping[str, Any], cipher: Any) -> str:
    """A saved meal's name for its owner. saved_meals has no encrypted column, so a flagged name is kept as ciphertext in
    items ({name_enc, foods: [{food_id, food_name or food_name_enc, quantity, unit, quantity_provenance}]}) and the name
    column holds PRIVATE_MEAL."""
    blob = row["items"]["name_enc"]
    return cipher.decrypt(blob.encode()) if blob and cipher is not None else row["name"]


# ---------- a phone meal in words ----------
def _num(x: Any) -> str:
    return f"{float(x):g}"


def in_words(items: Iterable[Mapping[str, Any]], names_only: bool = False) -> str:
    """The foods of a phone meal as one line, for the packet and "based on". An assumed amount is left out, because a
    FACT may not carry a guess, and so is every amount in supportive mode."""
    out = []
    for i in items:
        name, amount = i["food_name"] or PRIVATE_FOOD, None
        if i["quantity"] is not None and i["quantity_provenance"] == "user_fact" and not names_only:
            unit, n = i["unit"], _num(i["quantity"])
            if unit == "portion":
                label = (i.get("household_units") or {}).get("label", "portion")
                amount = f"{n} x {re.sub(r'^1 ', '', label)}"
            else:
                amount = f"{n} {unit}"
        out.append(f"{name}: {amount}" if amount else name)
    return "; ".join(out)


def saved_in_words(row: Mapping[str, Any], supportive: bool) -> dict[str, Any]:
    """A saved_meals row for "based on": its foods as a line, without items, where the encrypted names are."""
    foods = [{**f, "food_name": _plain(f["food_name"], PRIVATE_FOOD, supportive)} for f in row["items"]["foods"]]
    return {**{k: v for k, v in row.items() if k != "items"}, "name": _plain(row["name"], PRIVATE_MEAL, supportive),
            "foods": in_words(foods, names_only=supportive)}


def _plain(text: str | None, instead: str, supportive: bool) -> str | None:
    return without_figures(text, instead) if supportive else text
