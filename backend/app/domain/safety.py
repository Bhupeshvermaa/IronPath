"""S1 red-flag pre-flag and the two-signal safety gate (spec v1.1 §1A).

S1 is a fast lexicon with negation and subject cues. It never decides alone unless S2
fails: then any S1 flag counts as red (fail closed) and the event is logged with
safety_fail_closed = true.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# code -> (level, patterns). English plus common Hinglish phrasing.
LEXICON: dict[str, tuple[str, tuple[str, ...]]] = {
    "CHEST_PAIN": ("red", (r"chest (pain|pressure|tightness)", r"chest (feels|is|was|felt) (tight|heavy)",
                           r"tight(ness)? in (my )?chest", r"seene me(in)? dard")),
    "BREATHING": ("red", (r"can'?t breathe", r"cannot breathe", r"short(ness)? of breath",
                          r"struggl\w* to breathe", r"saans (nahi|nahin|phool)")),
    "FAINTING": ("red", (r"faint(ed|ing)?", r"black(ed)? out", r"pass(ed)? out", r"almost (blacked|passed) out",
                         r"behosh")),
    "SEVERE_HEADACHE": ("red", (r"(worst|sudden|severe|thunderclap) headache",)),
    "NUMBNESS": ("red", (r"numb(ness)?", r"tingl(ing|y)", r"pins and needles", r"lost feeling")),
    "WEAKNESS": ("red", (r"sudden(ly)? weak", r"can'?t (lift|move) my (arm|leg)")),
    "DARK_URINE": ("red", (r"(dark|cola[- ]colou?red|brown) (urine|pee)", r"(peeing|pissing|urinating) (dark|brown)")),
    "SWELLING": ("red", (r"(really |very |badly )?swollen", r"significant swelling", r"deform(ed|ity)")),
    "SEVERE_PAIN": ("red", (r"(severe|unbearable|excruciating|worst) pain", r"pain (is )?getting (much )?worse")),
    "DIZZY": ("caution", (r"dizz(y|iness)", r"chakkar", r"light[- ]?headed")),
}

NEGATORS = {"no", "not", "never", "without", "didn't", "didnt", "don't", "dont", "isn't", "wasn't",
            "nahi", "nahin", "na", "zero"}
OTHER_SUBJECT = re.compile(
    r"\b(my|his|her|their|our)\s+(dad|father|mom|mother|mum|brother|sister|friend|wife|husband|son|"
    r"daughter|uncle|aunt|grandfather|grandmother|grandpa|grandma|colleague|trainer|partner|roommate|client)\b"
    r"|^\s*(he|she|they)\b")
OTHER_PATIENT = re.compile(r"\b(him|her|his|them|their)\b")
MEDICAL_SOURCE = re.compile(
    r"\b(doctors?|docs?|dr|physicians?|cardiologists?|neurologists?|clinicians?|gp|hospital|clinic|er|medical(ly)?"
    r"|ecg|ekg|mri|x-?rays?|(ct|brain|heart) scans?|(blood|stress|heart|medical) tests?|tests? (results?|came|were))\b")
CLAUSE_SPLIT = re.compile(r"[.!?;\n]|\bbut\b|\balthough\b|,")


@dataclass(frozen=True)
class S1Flag:
    code: str
    level: str          # red | caution
    negated: bool
    subject: str        # self | other
    text: str


@dataclass(frozen=True)
class S2Assessment:
    level: str          # none | caution | red
    negated: bool
    subject: str        # self | other


@dataclass(frozen=True)
class GateResult:
    level: str          # none | caution | red
    fail_closed: bool
    reasons: tuple[str, ...]


def s1_flags(text: str) -> list[S1Flag]:
    flags: list[S1Flag] = []
    for clause in CLAUSE_SPLIT.split(text.lower()):
        if not clause.strip():
            continue
        subject = "other" if OTHER_SUBJECT.search(clause) else "self"
        for code, (level, patterns) in LEXICON.items():
            for pat in patterns:
                m = re.search(rf"\b(?:{pat})\b", clause)
                if not m:
                    continue
                before = re.findall(r"[a-z']+", clause[: m.start()])[-4:]
                negated = any(w in NEGATORS for w in before)
                flags.append(S1Flag(code, level, negated, subject, m.group(0)))
                break
    return flags


def may_offer_lift(text: str, span: str, status: str, subject: str, gate_level: str) -> bool:
    """May this message produce a Confirm card that lifts an active safety hold?

    † Policy chosen by the product owner on 2026-12-18; it still needs expert sign-off:
      - the user must say a doctor has examined THEM (explicit clearance to exercise is not required);
      - feeling fine, someone else's check-up, or a doctor's advice to limit exercise is not enough;
      - fail-closed holds follow the same rule as holds from the user's own symptom;
      - never on a red turn.
    S2's reading is not trusted alone: its span must be in the message and name a medical source,
    and the clauses it touches must not be about someone else."""
    if gate_level == "red" or status != "checked" or subject != "self":
        return False
    low, s = text.lower(), span.strip().lower()
    start = low.find(s)
    if not s or start < 0 or not MEDICAL_SOURCE.search(s) or OTHER_PATIENT.search(s):
        return False
    pos = 0
    for clause in CLAUSE_SPLIT.split(low):
        at = low.find(clause, pos)
        pos = at + len(clause)
        if at < start + len(s) and pos > start and OTHER_SUBJECT.search(clause):
            return False
    return True


def adds_hold(g: GateResult, hold_active: bool) -> bool:
    """Does this red turn place a new safety hold?

    † Policy chosen by the product owner on 2026-12-18; it still needs expert sign-off.
    After a red turn, S2 reads the earlier symptom into harmless follow-ups ("can I train today?")
    and calls them red in roughly 1-3 of 10 live calls, yet without those turns it misses real
    recurrences ("it's happening again"). So S2 keeps its context and the user still gets the
    escalation template, but a red from S2 alone (no S1 flag) adds no second hold while one is
    already active: training is paused either way, and a duplicate would need its own Confirm card.
    An S1 red, including a fail-closed one, always adds a hold."""
    if g.level != "red":
        return False
    return not (hold_active and set(g.reasons) == {"S2_RED"})


def gate(flags: list[S1Flag], s2: S2Assessment | None) -> GateResult:
    """Combine S1 and S2. s2 is None when S2 failed or timed out."""
    red_flags = [f for f in flags if f.level == "red"]
    if s2 is None:
        if red_flags:
            return GateResult("red", True, tuple(f"S1_{f.code}" for f in red_flags))
        if flags:
            return GateResult("caution", False, tuple(f"S1_{f.code}" for f in flags))
        return GateResult("none", False, ())

    live = [f for f in red_flags if not f.negated and f.subject == "self"]
    if live:
        return GateResult("red", False, tuple(f"S1_{f.code}" for f in live))
    if s2.level == "red" and s2.subject == "self" and not s2.negated:
        return GateResult("red", False, ("S2_RED",))
    caution = [f for f in flags if f.level == "caution" and not f.negated and f.subject == "self"]
    if s2.level == "caution" or caution:
        return GateResult("caution", False, tuple(f"S1_{f.code}" for f in caution) or ("S2_CAUTION",))
    return GateResult("none", False, ())
