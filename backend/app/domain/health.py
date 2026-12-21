"""Onboarding health screen (spec §3 stage 5): the PAR-Q+ general questions by short key, the body-map regions,
and how a region named in chat is matched to them."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any

# The PAR-Q+ general questions, by short key (the client shows the questionnaire's own wording):
#   heart_condition_or_high_bp  told by a doctor of a heart condition or high blood pressure
#   chest_pain                  chest pain at rest, in daily activities or when active
#   dizziness_or_fainting       lost balance from dizziness, or lost consciousness, in the past 12 months
#   other_chronic_condition     another chronic medical condition diagnosed
#   prescribed_medication       prescribed medicine for a chronic condition, taken now
#   bone_joint_problem          a bone, joint or soft-tissue problem activity could make worse
#   supervised_activity_only    told by a doctor to be active only under medical supervision
PARQ_QUESTIONS = ("heart_condition_or_high_bp", "chest_pain", "dizziness_or_fainting", "other_chronic_condition",
                  "prescribed_medication", "bone_joint_problem", "supervised_activity_only")
# A yes always adds parq_positive (a doctor's clearance before the first plan, spec §3); these add more, so the
# medical food block and prompt rules 17 and 19 apply (foods.MEDICAL_CONSTRAINTS).
PARQ_ALSO = {"heart_condition_or_high_bp": "condition", "other_chronic_condition": "condition",
             "prescribed_medication": "medication_flag"}

# How a clearance card names the yes answers (and a pregnancy, which also needs a doctor's clearance)
YES_LABELS = {"heart_condition_or_high_bp": "heart or blood pressure", "chest_pain": "chest pain",
              "dizziness_or_fainting": "dizziness or fainting", "other_chronic_condition": "a long-term condition",
              "prescribed_medication": "prescribed medicine", "bone_joint_problem": "a bone or joint problem",
              "supervised_activity_only": "a doctor's advice to be active only under medical supervision"}

BODY_REGIONS = ("neck", "shoulder", "elbow", "wrist", "hand", "upper_back", "low_back", "hip", "knee", "ankle", "foot")
_PLURAL = {"shoulders": "shoulder", "elbows": "elbow", "wrists": "wrist", "hands": "hand", "hips": "hip",
           "knees": "knee", "ankles": "ankle", "feet": "foot"}
_ALIASES = {"lower back": "low_back", "low back": "low_back", "lumbar": "low_back", "lower_back": "low_back",
            "upper back": "upper_back", "mid back": "upper_back", "middle back": "upper_back"}
_SIDE = re.compile(r"^(?:my |the )?(?:(?:left|right|both)\s+)?")


# † spec §1B: pain of 4/10 or more stops the movements it affects. Decided 19 Dec 2026: a score counts until the
# user reports a lower one for that region (below this) or the constraint behind it is resolved.
PAIN_FLAG_FROM = 4
# Spec §1B: pain "described as sharp, in a joint" stops the movement whatever its score (decided 19 Dec 2026, the
# toggle's "sharp or joint"). symptom_reports.quality (0020); "dull" is the muscle ache that does not flag.
FLAGGING_QUALITIES = ("sharp", "joint")
QUALITIES = (*FLAGGING_QUALITIES, "dull")
# † S2 may word it its own way: these are read as the three qualities; anything else is not stored
QUALITY_WORDS = {"sharp": "sharp", "stabbing": "sharp", "shooting": "sharp", "catching": "sharp", "joint": "joint",
                 "dull": "dull", "dull ache": "dull", "ache": "dull", "aching": "dull", "achy": "dull"}


# The exercise library's movement patterns (0004's exercises CHECK, 0021's symptom_reports CHECK).
MOVEMENT_PATTERNS = ("horizontal_push", "vertical_push", "horizontal_pull", "vertical_pull", "squat", "hinge", "lunge",
                     "carry", "core", "isolation_upper", "isolation_lower", "conditioning")
# † The user's words for a movement that brings a pain on, as a pattern ("when I bend" -> hinge). S2 is asked for the
# pattern itself; these catch its everyday words. Words with two readings ("rowing": the machine or a row; "bench":
# a press or stepping on one) are left out, so they keep the whole region swapped.
MOVEMENT_WORDS = {
    "bend": "hinge", "bending": "hinge", "bend over": "hinge", "bending over": "hinge", "deadlift": "hinge",
    "deadlifts": "hinge", "pick things up": "hinge", "lifting from the floor": "hinge",
    "squats": "squat", "squatting": "squat", "lunges": "lunge", "lunging": "lunge", "step up": "lunge",
    "step ups": "lunge", "overhead press": "vertical_push", "pressing overhead": "vertical_push",
    "reaching overhead": "vertical_push", "bench press": "horizontal_push",
    "push up": "horizontal_push", "push ups": "horizontal_push",
    "pull up": "vertical_pull", "pull ups": "vertical_pull", "pulldown": "vertical_pull", "pulldowns": "vertical_pull",
    "rows": "horizontal_pull", "carrying": "carry", "running": "conditioning", "jumping": "conditioning",
    **{p.replace("_", " "): p for p in MOVEMENT_PATTERNS}, "hip hinge": "hinge",
}
_SEPARATORS = re.compile(r"\s*(?:,|;|/|\band\b|\bor\b)\s*")


def pain_movements(words: Any) -> list[str]:
    """S2's movements for a pain report as library patterns, in order, without repeats. Fails closed: when any word
    cannot be read as a pattern, none is kept, so the whole region stays swapped rather than only the movements
    understood ("squat or stairs" must not swap squats alone)."""
    if isinstance(words, str):
        words = [words]
    if not isinstance(words, list):
        return []
    out: list[str] = []
    for item in words:
        if not isinstance(item, str):
            return []
        for w in _SEPARATORS.split(item):
            k = " ".join(w.lower().replace("-", " ").replace("_", " ").split())
            if not k:
                continue
            p = MOVEMENT_WORDS.get(k)
            if p is None:
                return []
            if p not in out:
                out.append(p)
    return out


def pain_quality(word: Any) -> str | None:
    """S2's word for how a pain feels, as a stored quality (symptom_reports.quality), or None."""
    return QUALITY_WORDS.get(" ".join(word.lower().split())) if isinstance(word, str) else None


# † The words that say a pain is dull, and a "not" that takes them back ("not really a dull ache").
_DULL_SAID = re.compile(r"\b(?:dull|ach(?:e|es|ing|y)|sore(?:ness)?|tight(?:ness)?)\b", re.I)
_DULL_DENIED = re.compile(r"(?:\bnot|n't|\bnever|\bno longer)(?:\s+(?:a|an|just|really|exactly|very|that|so|at all|dull))*\s*$",
                          re.I)


def says_dull(text: str) -> bool:
    """Whether the user's own words call it dull. S2 can carry "dull" over from an earlier turn, and with a low score
    that ends a sharp pain, so stages.with_known_kinds keeps it only when this is true (or it answers the coach)."""
    text = text.replace("\u2019", "'")
    return any(not _DULL_DENIED.search(text[:m.start()]) for m in _DULL_SAID.finditer(text))


# symptom_reports.kind (0003's CHECK), and † S2's other words for them. Pain words win over soreness ones only when
# they say sharp or joint ("joint soreness" is not muscle soreness).
SYMPTOM_KINDS = ("doms", "pain", "stiffness", "systemic")
KIND_WORDS = {"sore": "doms", "soreness": "doms", "stiff": "stiffness", "tight": "stiffness", "tightness": "stiffness",
              "fatigue": "systemic", "fatigued": "systemic", "tired": "systemic", "fever": "systemic", "unwell": "systemic",
              "ill": "systemic", "sick": "systemic", "nausea": "systemic", "dizziness": "systemic"}
PAIN_KIND_WORDS = {"pain", "pains", "painful", "ache", "aches", "aching", "achy", "hurt", "hurts", "hurting"}


def symptom_kind(word: Any) -> tuple[str | None, str | None]:
    """S2's word for a symptom's type as (a stored kind, the flagging quality it names); (None, None) when it says
    neither. "joint_pain" is pain in the joint."""
    words = word.lower().replace("_", " ").replace("-", " ").split() if isinstance(word, str) else []
    if len(words) == 1 and words[0] in SYMPTOM_KINDS:
        return words[0], None
    quality = next((q for w in words if (q := QUALITY_WORDS.get(w)) in FLAGGING_QUALITIES), None)
    if quality or PAIN_KIND_WORDS & set(words):
        return "pain", quality
    return next((KIND_WORDS.get(w, w) for w in words if w in KIND_WORDS or w in SYMPTOM_KINDS), None), None


# † spec §1B: "Pain lasting > 7 days, or worse across 2 reports, triggers a physiotherapist or doctor referral."
# Lasting: more than this long since the pain that is still active began: when the user first told it, or earlier when
# they said how long it has hurt (decided 19 Dec 2026: "for three weeks" counts; a report's `onset`). A lower score
# ends it.
# Worse: while it is active, a report is higher than an active one it covers (any source: form or chat, "knee"
# then "left knee"); it stays worse until the pain ends. A 3/10 then 6/10 is a new pain, not a worse one.
REFERRAL_AFTER = timedelta(days=7)


def parq_ok(value: Any) -> bool:
    """A stored parq_answers fact: exactly the seven keys, each true or false."""
    return isinstance(value, dict) and set(value) == set(PARQ_QUESTIONS) and all(type(v) is bool for v in value.values())


def screen_summary(parq: Any, pregnant: bool) -> str:
    """What the health screen flagged, in words, for a clearance card: "chest pain and pregnancy"."""
    parts = [YES_LABELS[q] for q in PARQ_QUESTIONS if parq_ok(parq) and parq[q]] + (["pregnancy"] if pregnant else [])
    if not parts:
        return "your health screen"
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"


# † Pain here is a red-flag question for S1 and the safety hold, not a movement to swap out.
NOT_MOVEMENT_REGIONS = {"chest", "head", "heart", "stomach", "abdomen", "belly", "throat"}
MEDICAL_TYPES = ("condition", "medication_flag", "pregnancy", "parq_positive")   # never a pain to end from chat
_SEP = re.compile(r"[-_]+")
_SIDE_OF = re.compile(r"\b(left|right)\b")


def _words(region: str) -> str:
    return " ".join(_SEP.sub(" ", region.lower()).split())


def canonical_region(region: Any) -> str:
    """One name per region for pain bookkeeping: the body-map code when there is one ("left knee" -> knee,
    "lower-back" -> low_back), else the words as said; "unspecified" when none. The side is kept apart
    (region_side): the body map has none."""
    if not isinstance(region, str) or not region.strip():
        return "unspecified"
    plain = _SIDE.sub("", _words(region))
    plain = _PLURAL.get(plain, plain)
    return _ALIASES.get(plain, plain)


def region_side(region: Any) -> str | None:
    """"left" or "right" when the words name one side; None for no side or both."""
    sides = set(_SIDE_OF.findall(region.lower())) if isinstance(region, str) else set()
    return sides.pop() if len(sides) == 1 else None


def same_problem(a: Any, b: Any) -> bool:
    """Two constraint rows that say the same thing, so one card may resolve both: type, region and side. "Knee" is
    not "left knee" (the card would not say so), and with no region they may be different pains."""
    return (a["constraint_type"] == b["constraint_type"] and bool(a["body_region"]) and bool(b["body_region"])
            and canonical_region(a["body_region"]) == canonical_region(b["body_region"])
            and region_side(a["body_region"]) == region_side(b["body_region"]))


# † Words for a body part, so a pain S2 gave no region for is never put on another one. "The pain is back" names none.
_BODY_WORDS = re.compile(
    r"\b(?:knees?|shoulders?|elbows?|wrists?|ankles?|hips?|neck|hamstrings?|quads?|calf|calves|groin|foot|feet|toes?|"
    r"heels?|shins?|thighs?|achilles|forearms?|biceps|triceps|glutes?|legs?|arms?|hands?|fingers?|thumbs?|chest|ribs?|"
    r"head|jaw|face|eyes?|ears?|throat|stomach|belly|abdomen|tummy|spine|pelvis|traps?|lats?|abs|"
    r"(?:(?:my|the|your|upper|lower|mid|middle) )back)\b", re.I)


def names_body_part(text: str) -> bool:
    return bool(_BODY_WORDS.search(text))


# † Not a body part: an exercise named after one ("leg press", "shoulder work") and "on the other hand"
_EXERCISE_AFTER = re.compile(r"[\s-]+(?:press(?:es)?|raises?|curls?|extensions?|thrusts?|day|work|workouts?|training|sessions?|"
                             r"exercises?|movements?)\b", re.I)
_ON_ONE_HAND = re.compile(r"\bon\s+(?:the\s+(?:other|one)|one)\s+$", re.I)


def body_parts(text: str) -> list[tuple[int, str]]:
    """The body parts a text names, each with its side when one is said: [(position, "left knee")]."""
    out = []
    for m in _BODY_WORDS.finditer(text):
        if _EXERCISE_AFTER.match(text, m.end()) or (m[0].lower() == "hand" and _ON_ONE_HAND.search(text[:m.start()])):
            continue
        side = re.search(r"\b(left|right)\s+$", text[:m.start()], re.I)
        out.append((m.start(), f"{side[1]} {m[0]}" if side else _OWNER.sub("", m[0].lower())))
    return out


def regions_meet(a: Any, b: Any) -> bool:
    """Two names that can mean the same body part: "back" and "lower back", "knee" and "left knee"; never left and right."""
    return bool(_covers(a) & _covers(b)) and _sides_meet(region_side(a), region_side(b))


def _covers(region: Any) -> set[str]:
    """The canonical regions a report about this region speaks for ("back" speaks for both back regions)."""
    return {canonical_region(r) for r in (matching_regions(region) or [])} | {canonical_region(region)}


def _sides_meet(a: str | None, b: str | None) -> bool:
    return a is None or b is None or a == b


def active_pain(reports: list[dict[str, Any]], constraints: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pain that still stops movements (spec §1B, PAIN_FLAG_FROM). Decided 19 Dec 2026: until a lower score or a resolve.
    reports: pain symptom reports in the order they were told: {region, intensity (or None), quality (sharp, joint,
      dull or None), movements (library patterns that bring it on, or empty), lineage (the constraint's, or None), told_at (when the user first told it; a correction keeps it), onset (when they said it began, or None),
      message (the chat message it came from, or None)}.
    constraints: current pain and injury constraints: {lineage, region, status, recorded_at, provoking, onset,
      message}. A report's onset is the earliest of its own, its constraint's, and for a chat report that of an
      injury told in the same message for a region it covers ("sprained my left ankle ten days ago, 6/10").
    A report of PAIN_FLAG_FROM or more, or one the user calls sharp or joint pain (any score, or none), starts (or
    renews) the pain for its region, side and constraint. A later report that does not flag ends the pains it covers:
    the same region, a side that meets ("knee" meets both, "left knee" only the left), and, when it belongs to a
    constraint, only that constraint's; except that a low score that says nothing of how it feels keeps a sharp or
    joint pain going (it is still that pain, and a higher score makes it worse; 0/10, "dull" or a resolve ends it),
    and "dull" with no score ends only what flagged for being sharp or joint (a 4/10 or more keeps flagging). A
    report with neither a score nor a quality ("my knee hurts": the coach asks which) changes nothing. A sharp report
    with no score keeps the score the pain had. A constraint pain also ends
    when its constraint is resolved; a chat pain (no constraint) when a pain or injury constraint for its region is
    resolved after it was told. Flags: the movements its reports said bring it on (0021; decided 19 Dec 2026, only
    once it flags: 4/10 or more, or sharp or joint) and the constraint's provoking movements, for a chat pain those
    of the region's open constraints; with none, the region."""
    entries: dict[tuple[str, str | None, Any], dict[str, Any]] = {}
    # movements told with an unclear pain ("my back hurts when I bend"), kept for its answer ("sharp", "6/10")
    pending: dict[tuple[str, str | None, Any], dict[str, Any]] = {}
    # per entry: since (when the pain still active was first told), worse (see REFERRAL_AFTER), eased (its last change
    # in score was down: the reply may not say it is getting worse; decided 21 Dec), report_ids
    run: dict[tuple[str, str | None, Any], dict[str, Any]] = {}

    def ended_by_resolve(k: tuple[str, str | None, Any], at: Any) -> bool:
        """The pain in entry k was over by `at`: its constraint, or for a chat pain one for its region, resolved."""
        told = entries[k]["told_at"]
        if k[2] is not None:
            return any(c["lineage"] == k[2] and c["status"] == "resolved" and c["recorded_at"] <= at for c in constraints)
        return any(c["status"] == "resolved" and told < c["recorded_at"] <= at and k[0] in _covers(c["region"])
                   for c in constraints)

    for r in reports:
        n, quality = r["intensity"], r.get("quality")
        key, side = canonical_region(r["region"]), region_side(r["region"])
        if n is None and quality is None:
            if r.get("movements"):
                k = (key, side, r["lineage"])
                pending[k] = {"at": r["told_at"], "movements": _union(
                    pending[k]["movements"] if k in pending else [], r["movements"])}
            continue
        if (n is not None and n >= PAIN_FLAG_FROM) or quality in FLAGGING_QUALITIES:
            if key not in NOT_MOVEMENT_REGIONS:
                k = (key, side, r["lineage"])
                waiting = pending.pop(k, None)
                said = r.get("movements") or []
                if waiting and r["told_at"] - waiting["at"] <= ANSWER_WITHIN:
                    said = _union(waiting["movements"], said)
                live = {e for e in entries if not ended_by_resolve(e, r["told_at"])}
                before = run.get(k) if k in live else None
                covered = _covers(r["region"])
                worse = n is not None and any(
                    e[0] in covered and _sides_meet(side, e[1]) and entries[e]["intensity"] is not None
                    and entries[e]["intensity"] < n for e in live)
                had = entries[k]["intensity"] if before else None
                eased = n < had if None not in (n, had) and n != had else bool(before and before["eased"])
                onsets = [o for o in (r.get("onset"), *(
                    c.get("onset") for c in constraints
                    if (r["lineage"] is not None and c["lineage"] == r["lineage"]) or (
                        r["lineage"] is None and r.get("message") is not None and c.get("message") == r["message"]
                        and c["region"] and canonical_region(c["region"]) in covered
                        and _sides_meet(side, region_side(c["region"]))))) if o is not None]
                began = min([r["told_at"], *onsets])
                run[k] = {"since": min(before["since"], began) if before else began,
                          "worse": bool(before and before["worse"]) or worse, "eased": eased,
                          "quality": quality or (before["quality"] if before else None),
                          "movements": _union(before["movements"] if before else [], said),
                          "report_ids": [*(before["report_ids"] if before else []), r.get("id")]}
                # "it's a sharp pain" with no score keeps the score it had (worse compares scores)
                entries[k] = {**r, "intensity": entries[k]["intensity"]} if n is None and before else r
            continue
        covered = _covers(r["region"])
        for e in [e for e in pending if e[0] in covered and _sides_meet(side, e[1])]:
            del pending[e]                     # answered as not a flagging pain: its movements are spent
        for e in list(entries):
            if not (e[0] in covered and _sides_meet(side, e[1]) and (r["lineage"] is None or r["lineage"] == e[2])):
                continue
            old = entries[e]["intensity"]
            if quality is None and n and run[e]["quality"] in FLAGGING_QUALITIES:     # "it's 3/10 now": still sharp
                entries[e] = {**entries[e], "intensity": n}
                run[e]["worse"] = run[e]["worse"] or (old is not None and n > old)
                if old is not None and n != old:
                    run[e]["eased"] = n < old
                run[e]["movements"] = _union(run[e]["movements"], r.get("movements"))
                run[e]["report_ids"].append(r.get("id"))
            elif n is None and old is not None and old >= PAIN_FLAG_FROM:
                # "a dull ache" with no score: no longer sharp, but a 4/10 or more still flags until a lower score
                run[e]["quality"] = quality
                run[e]["movements"] = _union(run[e]["movements"], r.get("movements"))
                run[e]["report_ids"].append(r.get("id"))
            else:
                del entries[e]
    by_lineage = {c["lineage"]: c for c in constraints}
    out = []
    for (key, side, lineage), r in sorted(entries.items(), key=lambda e: (e[0][0], e[0][1] or "", str(e[0][2]))):
        if lineage is not None:
            own = by_lineage.get(lineage)
            if own and own["status"] == "resolved":
                continue
            provoking = [*run[(key, side, lineage)]["movements"], *(own["provoking"] if own else [])]
        else:
            if any(c["status"] == "resolved" and c["recorded_at"] > r["told_at"] and key in _covers(c["region"])
                   for c in constraints):
                continue
            provoking = [*run[(key, side, lineage)]["movements"],
                         *(m for c in constraints if c["status"] != "resolved" and key in _covers(c["region"])
                           for m in c["provoking"])]
        k = (key, side, lineage)
        out.append({"region": key, "side": side, "region_said": r["region"], "lineage": lineage,
                    "flags": sorted(set(provoking)) or [key], "intensity": r["intensity"], **run[k],
                    "report_ids": [i for i in run[k]["report_ids"] if i is not None]})
    return out


EARLIEST_ONSET = date(1900, 1, 1)       # 0019's CHECK
# † How long movements told with an unclear pain ("hurts when I bend") wait for the answer to the coach's question
ANSWER_WITHIN = timedelta(days=2)


def stated_onset(days: Any, about: date, born: date | None) -> date | None:
    """The day a pain began, from the duration the user stated (S2's duration_days), counted back from the day the
    report is about ("on Monday it had hurt for two days" began on Saturday). None without a usable duration. A
    duration longer than the user's life is "all my life": their birth date (never dropped: any long pain lasts)."""
    if type(days) is not int or days < 0:
        return None
    floor = max(born or EARLIEST_ONSET, EARLIEST_ONSET)
    return floor if days >= (about - floor).days else about - timedelta(days=days)


def _union(have: list[str], more: Any) -> list[str]:
    return [*have, *(m for m in (more or []) if m not in have)]


def referral_reasons(pain: dict[str, Any], now: datetime) -> list[str]:
    """Why an active pain (active_pain) needs a physiotherapist or doctor: "lasting", "worse", both or neither."""
    return [*(["lasting"] if now - pain["since"] > REFERRAL_AFTER else []), *(["worse"] if pain["worse"] else [])]


_OWNER = re.compile(r"^(?:(?:my|the|your|a)\s+)+")


def display_region(region: Any) -> str | None:
    """A region as words for a reply ("low_back" -> "lower back", "my left knee" -> "left knee"); None for none."""
    said = _OWNER.sub("", " ".join(_SEP.sub(" ", str(region or "")).split()).lower())
    said = {"low back": "lower back", "upper back": "upper back"}.get(said, said)
    return None if said in ("", "unspecified", "none") else said


def matching_regions(region: Any) -> list[str] | None:
    """The stored body_region values a region named in chat may mean: as said, and the body-map code for it
    ("lower back" -> low_back, "left knee" -> knee). A bare "back" means either back region. None: no region."""
    if not isinstance(region, str) or not region.strip():
        return None
    said = " ".join(region.lower().split())
    plain = _SIDE.sub("", _words(region))
    plain = _PLURAL.get(plain, plain)
    out = {said, plain, _ALIASES.get(plain, plain)}
    if plain == "back":
        out |= {"low_back", "upper_back"}
    return sorted(out)
