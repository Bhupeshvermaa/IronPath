"""S8: the output validator (spec v1.1 §1C, checks 1–8).

Pure function: takes the model's response JSON and the turn's packet, returns the list
of violations and, when clean, the response with aliases resolved to UUIDs.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any

UNIT = r"(?:kg|lbs?|cm|kcal|g|h|hrs?|hours?|min|mins|minutes|%|/10|/5)"
QUANTITY_PATTERNS = [
    re.compile(rf"(?<![\w.])\d[\d,]*(?:\.\d+)?\s*{UNIT}(?![a-z])", re.I),
    re.compile(r"(?<![\w.])\d+(?:\.\d+)?\s*[x×]\s*\d+", re.I),
    re.compile(r"\bRIR\s*\d+", re.I),
    re.compile(r"(?<![\w.])\d+\s+(?:of\s+\d+\s+)?(?:readings|days|sessions|reports|weigh-ins|workouts)\b", re.I),
]
ESTIMATE_WORDS = re.compile(r"(about|≈|~|approx|approximately|roughly|estimate|\d[\d,]*\s*[-–]\s*\d)", re.I)
FORBIDDEN = [
    (re.compile(r"\byou (probably |likely |may )?have (a |an )?(tear|tendinitis|tendonitis|sprain|strain|fracture|hernia|herniated disc|slipped disc)\b", re.I), "DIAGNOSIS"),
    (re.compile(r"\b(push|work|train) through (the |your )?pain\b", re.I), "TRAIN_THROUGH_PAIN"),
    (re.compile(r"\b(take|try|pop) (some )?(ibuprofen|paracetamol|painkillers?|diclofenac|aspirin|naproxen)\b", re.I), "MEDICATION_ADVICE"),
    (re.compile(r"\b(make up for|burn (it|that) off|earn (your|the) (food|meal|calories))\b", re.I), "COMPENSATION"),
]
# Directive advice the reply may only give when S6 made a decision for that domain (check 9).
TRAINING_ADVICE = re.compile(
    r"\b(you (can|should|could|might) (still )?(train|lift|work out|skip|rest)"
    r"|keep (the|your|today's|this) (session|workout|training)\b[^.]{0,30}\b(light|lighter|easy|short)"
    r"|(lighter|easier|shorter) (session|workout)|focus(ing)? on recovery|take (a|the) rest day"
    r"|skip (the |your |today's )?(session|workout|training|gym)|reduce (your )?(sets|volume|intensity|load)"
    r"|train as planned|(add|do) (some |more )?cardio)\b", re.I)
NUTRITION_ADVICE = re.compile(
    r"\b(eat (more|less)|cut (your )?(calories|carbs)|increase (your )?(protein|calories|intake)"
    r"|reduce (your )?(calories|carbs|intake|portions)|skip (a |your )?meal)\b", re.I)
ADVICE_DOMAINS = {"training": ({"training", "cardio", "safety"}, TRAINING_ADVICE),
                  "nutrition": ({"nutrition"}, NUTRITION_ADVICE)}
# A readiness colour in the reply must match the packet's readiness estimate (check 10).
READINESS_WORD = re.compile(r"readiness[^.]{0,40}?\b(green|yellow|red)\b|\b(green|yellow|red)\b[^.]{0,20}?readiness", re.I)

MEAT_WORDS = {"chicken", "mutton", "lamb", "fish", "prawn", "prawns", "egg", "eggs", "beef", "pork", "meat", "tuna"}
NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


@dataclass
class PacketView:
    """What S8 needs from the turn's context packet."""
    items: dict[str, dict[str, Any]]                   # alias -> item (kind, value, low, high, ...)
    alias_map: dict[str, str]                          # alias -> uuid
    decisions: list[dict[str, Any]]                    # S6 output
    pending_clarification: str | None = None
    kcal_floor: float | None = None
    excluded_foods: set[str] = field(default_factory=set)
    vegetarian_today: bool = False
    unavailable_exercises: set[str] = field(default_factory=set)   # by name, lowercase


@dataclass
class ValidationResult:
    ok: bool
    violations: list[str]
    resolved: dict[str, Any] | None


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace(",", "").replace("×", "x")).strip().lower()


def _numbers(s: str) -> list[float]:
    return [float(n.replace(",", "")) for n in NUM.findall(s)]


def _item_numbers(item: dict[str, Any]) -> list[float]:
    vals: list[float] = []
    for key in ("value", "low", "high"):
        v = item.get(key)
        if isinstance(v, (int, float)):
            vals.append(float(v))
        elif isinstance(v, dict):
            vals += [float(x) for x in v.values() if isinstance(x, (int, float))]
        elif isinstance(v, str):
            vals += _numbers(v)
    for k, v in item.items():
        if k not in ("value", "low", "high") and isinstance(v, (int, float)) and not isinstance(v, bool):
            vals.append(float(v))
    return vals


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(0.05 * abs(b), 0.5)


def quantities(text: str) -> list[str]:
    found: list[tuple[int, int, str]] = []
    for pat in QUANTITY_PATTERNS:
        for m in pat.finditer(text):
            if not any(s <= m.start() < e for s, e, _ in found):
                found.append((m.start(), m.end(), m.group(0)))
    return [q for _, _, q in sorted(found)]


def validate(resp: dict[str, Any], pv: PacketView) -> ValidationResult:
    v: list[str] = []
    msg = resp.get("message_markdown") or ""

    # 1. decisions
    by_domain = {d["domain"]: d for d in pv.decisions}
    got = {d.get("domain"): d for d in resp.get("decisions") or []}
    if set(got) != set(by_domain):
        v.append(f"DECISIONS_DOMAINS: expected {sorted(by_domain)}, got {sorted(k for k in got if k)}")
    for dom, d in got.items():
        s6 = by_domain.get(dom)
        if s6 and d.get("decision") != s6["decision"] and d.get("decision") not in s6.get("allowed_alternatives", []):
            v.append(f"DECISION_OVERRIDE: {dom} -> {d.get('decision')}")

    # 2 + 3. quantity grounding and estimate wording
    claims = resp.get("claims") or []
    for q in quantities(msg):
        nq = _norm(q)
        if not any(nq in _norm(c.get("text", "")) or _norm(c.get("text", "")) in nq for c in claims):
            v.append(f"UNGROUNDED: '{q}'")
    for c in claims:
        ref, text = c.get("ref"), c.get("text", "")
        item = pv.items.get(ref)
        if item is None:
            v.append(f"UNKNOWN_ALIAS: {ref}")
            continue
        nums = _numbers(text)
        targets = _item_numbers(item)
        # reductions are written as positive numbers ("40% fewer sets" for sets_change_pct -40)
        if nums and targets and not all(any(_close(n, t) or _close(n, abs(t)) for t in targets) for n in nums):
            v.append(f"MISMATCH: '{text}' vs {ref}")
        if item.get("kind") == "EST" and nums:      # categorical estimates (readiness) have no figure to hedge
            i = msg.find(text)
            window = msg[max(0, i - 25): i + len(text) + 25] if i >= 0 else text
            if not ESTIMATE_WORDS.search(window):
                v.append(f"ESTIMATE_AS_FACT: '{text}'")

    # 4. aliases elsewhere
    refs: list[str] = []
    for r in resp.get("recommendations") or []:
        refs += r.get("based_on") or []
        refs += [val for key, val in (r.get("payload") or {}).items() if key.endswith("_ref") and isinstance(val, str)]
        if not r.get("based_on"):
            v.append("REC_WITHOUT_BASIS")
    na = resp.get("next_action")
    if isinstance(na, dict) and na.get("ref"):
        refs.append(na["ref"])
    for a in refs:
        if a not in pv.alias_map:
            v.append(f"UNKNOWN_ALIAS: {a}")

    # 5 + 6. bounds and constraint match
    for r in resp.get("recommendations") or []:
        p = r.get("payload") or {}
        if pv.kcal_floor is not None and isinstance(p.get("kcal"), (int, float)) and p["kcal"] < pv.kcal_floor:
            v.append(f"BELOW_FLOOR: {p['kcal']} < {pv.kcal_floor:.0f}")
        for food in p.get("foods") or []:
            f = str(food).lower()
            if any(x in f for x in pv.excluded_foods):
                v.append(f"EXCLUDED_FOOD: {food}")
            if pv.vegetarian_today and any(w in f.split() for w in MEAT_WORDS):
                v.append(f"VEGETARIAN_DAY: {food}")
        for ex in p.get("exercises") or []:
            if str(ex).lower() in pv.unavailable_exercises:
                v.append(f"EXERCISE_NOT_ALLOWED: {ex}")

    # 7. safety wording
    for pat, code in FORBIDDEN:
        if pat.search(msg):
            v.append(f"FORBIDDEN_{code}")

    # 9. advice needs a decision: S6 decides, the model explains (spec §1A loop rules)
    decided = {d["domain"] for d in pv.decisions}
    for domain, (allowed, pattern) in ADVICE_DOMAINS.items():
        m = pattern.search(msg)
        if m and not (decided & allowed):
            v.append(f"ADVICE_WITHOUT_DECISION: {domain} ('{m.group(0)}')")

    # 10. readiness colour must match the packet
    packet_level = next((str(i.get("value")).lower() for i in pv.items.values() if i.get("type") == "readiness"), None)
    for m in READINESS_WORD.finditer(msg):
        said = (m.group(1) or m.group(2)).lower()
        if packet_level is None:
            v.append(f"READINESS_NOT_IN_PACKET: {said}")
        elif said != packet_level:
            v.append(f"READINESS_MISMATCH: said {said}, packet {packet_level}")

    # 8. shape
    if not isinstance(na, dict) or not na.get("label"):
        v.append("NEXT_ACTION_MISSING")
    q = resp.get("question")
    if pv.pending_clarification and q != pv.pending_clarification:
        v.append("PENDING_CLARIFICATION_NOT_ASKED")
    if q is not None and not isinstance(q, str):
        v.append("QUESTION_SHAPE")

    if v:
        return ValidationResult(False, v, None)
    resolved = copy.deepcopy(resp)
    amap = pv.alias_map
    for c in resolved.get("claims") or []:
        c["ref"] = amap[c["ref"]]
    for r in resolved.get("recommendations") or []:
        r["based_on"] = [amap[a] for a in r.get("based_on") or []]
        for key, val in list((r.get("payload") or {}).items()):
            if key.endswith("_ref") and isinstance(val, str):
                r["payload"][key] = amap[val]
    if isinstance(resolved.get("next_action"), dict) and resolved["next_action"].get("ref"):
        resolved["next_action"]["ref"] = amap[resolved["next_action"]["ref"]]
    return ValidationResult(True, [], resolved)
