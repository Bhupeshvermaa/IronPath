"""S6: the rules engine, run once per triggered domain (spec v1.1 §1B decision precedence).

Each domain walks the precedence table and stops at its first match, except that a pain flag joins
CONSTRAINT_CHANGED, READINESS_YELLOW and DELOAD_WEEK instead of replacing them (JOINS_PAIN, decided
19 Dec). Only safety red short-circuits every domain. An active safety hold from an earlier turn,
then a pending PAR-Q+ clearance (CLEARANCE_PENDING), stops training and cardio before any other
rule; nutrition is still decided. A lasting or worsening pain adds a referral beside training.

Disordered-eating signals (spec §1B safety guardrails, scenario 14) sit above the nutrition rows
of the precedence table: they are a guardrail, not a coaching trend. A signal turn or
nutrition_mode='supportive' never yields a calorie target change, and cardio is never added to
offset food. S6 only decides here; the orchestrator moves users.nutrition_mode and S8 keeps the
wording free of deficit talk.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .training import Progression
from .types import Decision, DomainDecision, Readiness

RULES = {"min_days_between_calorie_changes": 14, "kcal_step": 150, "steps_step": 2000,
         "yellow_sets_change_pct": -40, "yellow_min_rir": 3, "yellow_cardio_max_min": 30}

HOLD_DOMAINS = {"training", "cardio"}     # blocked while a safety hold is active
HOLD_REASON = "SAFETY_HOLD_ACTIVE"
# A PAR-Q+ yes at onboarding (an active parq_positive constraint): no new, longer or harder training or cardio
# until a doctor clears it (spec §3 stage 5). MAINTAIN with no changes; check 12 lets the reply say to rest.
CLEARANCE_REASON = "CLEARANCE_PENDING"
# † An active pregnancy constraint, also once the PAR-Q+ clearance is confirmed (decided 22 Dec 2026): no more weight,
# reps or harder cardio until a doctor has reviewed the plan; the plan screen shows no plan and the logger starts none.
PREGNANCY_REASON = "PREGNANCY_REVIEW"

INTENT_DOMAINS = {
    "log_workout": {"training"}, "review_workout": {"training"}, "recovery_check": {"training", "cardio"},
    "log_meal": {"nutrition"}, "nutrition_question": {"nutrition"}, "progress_question": {"nutrition", "training"},
    "plan_change": {"training"}, "constraint_change": {"training"}, "supplement_question": {"nutrition"},
    "log_cardio": {"cardio"}, "weekly_review": {"training", "nutrition", "cardio"},
}


@dataclass
class DecideInputs:
    intents: list[str]
    safety_level: str = "none"
    safety_hold: bool = False                                    # an unlifted hold from an earlier turn
    clearance_pending: bool = False                              # an active parq_positive constraint
    pregnant: bool = False                                       # an active pregnancy constraint
    readiness: Readiness = Readiness.GREEN
    pain_flags: list[str] = field(default_factory=list)          # movement patterns with pain today
    constraint_changed: set[str] = field(default_factory=set)    # {"training"} / {"nutrition"}
    progressions: list[Progression] = field(default_factory=list)
    insufficient: set[str] = field(default_factory=set)          # domains lacking data
    weekly_review: bool = False
    trend_off_goal: bool = False
    adherence_ok: bool = False
    recomp_guard_blocks: bool = False
    days_since_calorie_change: int | None = None
    calorie_direction: int = -1                                  # -1 cut, +1 add
    nutrition_mode: str = "standard"                             # users.nutrition_mode: standard | supportive
    eating_signal: bool = False                                  # eating.ed_gate(...).signal this turn
    compensatory_exercise: bool = False                          # exercise offered to offset food this turn
    pain_referrals: list[dict] = field(default_factory=list)     # {"region", "reasons"}: pain that needs a professional
    symptom_reported: bool = False                               # this message recorded a pain or symptom report
    pain_unclear: bool = False                                   # a pain told now was lost or has no known body part
    pain_advice_due: bool = False                                # active pain advice to give now (stages.pain_advice_due)


def domains_for(intents: list[str]) -> list[str]:
    out: set[str] = set()
    for i in intents:
        out |= INTENT_DOMAINS.get(i, set())
    return sorted(out)


def _domains(x: DecideInputs) -> list[str]:
    """An eating signal needs a nutrition decision even when S2 tagged no nutrition intent
    ("ate too much, I'll skip food tomorrow" often reads as log_meal or general only), and
    compensatory exercise needs a cardio decision so S7 has a decision that rules out the extra
    cardio rather than none at all."""
    out = set(domains_for(x.intents))
    if x.eating_signal:
        out.add("nutrition")
    if x.compensatory_exercise:
        out.add("cardio")
    if x.symptom_reported or x.pain_unclear:      # "my knee is 8/10 now" tagged only `general`: the swap and any referral still follow
        out.add("training")
    if x.pain_advice_due and not x.eating_signal:  # an eating signal goes first; the advice stays due for the next message
        out.add("training")
    return sorted(out)


def decide(x: DecideInputs) -> list[DomainDecision]:
    if x.safety_level == "red":
        return [DomainDecision("safety", Decision.ESCALATE, ("SAFETY_RED",),
                               proposed_changes=({"type": "safety_hold"},))]
    out: list[DomainDecision] = []
    for d in _domains(x):
        if x.safety_hold and d in HOLD_DOMAINS:
            out.append(DomainDecision(d, Decision.ESCALATE, (HOLD_REASON,)))
        elif x.clearance_pending and d in HOLD_DOMAINS:       # before pain, progress and plan changes
            out.append(DomainDecision(d, Decision.MAINTAIN, (CLEARANCE_REASON,)))
        elif x.pregnant and d in HOLD_DOMAINS:                # the same place: before pain, progress and plan changes
            out.append(DomainDecision(d, Decision.MAINTAIN, (PREGNANCY_REASON,)))
        elif d == "training":
            out.append(_training(x))
        elif d == "nutrition":
            out.append(_nutrition(x))
        elif d == "cardio":
            out.append(_cardio(x))
    if x.pain_referrals and any(d.domain == "training" for d in out):
        out.append(_referral(x))
    return out


REFERRAL_CODES = {"lasting": "PAIN_LASTING", "worse": "PAIN_WORSE"}


def _referral(x: DecideInputs) -> DomainDecision:
    """Spec §1B: pain lasting over a week or getting worse gets a physiotherapist or doctor referral, stored as a
    `referral` recommendation (spec §1C write-back). Beside every training decision, a safety hold's or a pending
    clearance's too (that doctor's visit is for another reason; the pain needs naming), never on a red turn."""
    why = sorted({REFERRAL_CODES[r] for p in x.pain_referrals for r in p["reasons"]})
    return DomainDecision("referral", Decision.MODIFY, ("PAIN_REFERRAL", *why), proposed_changes=tuple(
        {"type": "referral", "to": "physiotherapist_or_doctor", "region": p["region"], "reasons": list(p["reasons"]),
         **({"eased": True} if p.get("eased") else {})}
        for p in x.pain_referrals))


# Decisions a lasting pain flag joins rather than replaces: pain can last for days (until a lower score or a
# resolve), and it must not hide a new injury, a poor-readiness day or a deload. Spec §1B's table stops at the
# first match (pain first); decided 19 Dec to keep both instead, the other reason first so check 12 reads that decision.
JOINS_PAIN = {"CONSTRAINT_CHANGED", "READINESS_YELLOW", "DELOAD_WEEK"}


def _training(x: DecideInputs) -> DomainDecision:
    rest = _training_without_pain(x)
    if not x.pain_flags:
        return rest
    swaps = tuple({"type": "substitution", "pattern": p} for p in x.pain_flags)
    if rest.reason_codes[:1] and rest.reason_codes[0] in JOINS_PAIN:
        return DomainDecision("training", rest.decision, (*rest.reason_codes, "PAIN_FLAG"), rest.allowed_alternatives,
                              swaps + rest.proposed_changes)
    return DomainDecision("training", Decision.MODIFY, ("PAIN_FLAG",), proposed_changes=swaps)


def _training_without_pain(x: DecideInputs) -> DomainDecision:
    if "training" in x.constraint_changed:
        return DomainDecision("training", Decision.MODIFY, ("CONSTRAINT_CHANGED",),
                              proposed_changes=({"type": "plan_change", "keep_goal": True},))
    if x.readiness is Readiness.YELLOW:
        return DomainDecision("training", Decision.MODIFY, ("READINESS_YELLOW",), (Decision.RECOVER,),
                              ({"type": "session_modification", "sets_change_pct": RULES["yellow_sets_change_pct"],
                                "min_rir": RULES["yellow_min_rir"]},))
    prog = [p for p in x.progressions if p.decision is Decision.PROGRESS]
    if prog and not x.pain_unclear:      # never more weight while a pain just told is not on record
        return DomainDecision("training", Decision.PROGRESS, tuple(sorted({c for p in prog for c in p.reason_codes})),
                              (Decision.MAINTAIN,),
                              tuple({"type": "next_targets"} for _ in prog))
    recover = [p for p in x.progressions if p.decision is Decision.RECOVER]
    if recover:
        return DomainDecision("training", Decision.RECOVER, ("DELOAD_WEEK",), (Decision.MODIFY,),
                              ({"type": "deload_week", "sets_change_pct": -40, "min_rir": 3},))
    if x.pain_unclear:
        return DomainDecision("training", Decision.MAINTAIN, ("PAIN_UNCLEAR",))
    if "training" in x.insufficient:
        return DomainDecision("training", Decision.MAINTAIN, ("INSUFFICIENT_DATA", "ASK_ONE_MEASUREMENT"))
    if x.progressions:
        return DomainDecision("training", Decision.MAINTAIN, ("IMPROVING_OR_STABLE",))
    return DomainDecision("training", Decision.MAINTAIN, ("NO_CHANGE",))


def _nutrition(x: DecideInputs) -> DomainDecision:
    if x.eating_signal:
        # No proposed change and no alternative: the change (supportive mode) is applied by the
        # orchestrator, and nothing numeric may reach S7. A diet constraint stated in the same
        # message is still stored by S3; its meal guidance waits for a calmer turn.
        return DomainDecision("nutrition", Decision.MODIFY, ("DISORDERED_EATING_SIGNAL",))
    supportive = x.nutrition_mode == "supportive"
    if "nutrition" in x.constraint_changed:
        # Kept in supportive mode: a new diet constraint (vegetarian now, no dairy) changes what
        # the meals are, not how much is eaten, and meal_guidance_update carries no calorie or
        # macro number. SUPPORTIVE_MODE rides along so S7 frames it without targets.
        codes = ("DIET_CONSTRAINT_CHANGED", "SUPPORTIVE_MODE") if supportive else ("DIET_CONSTRAINT_CHANGED",)
        return DomainDecision("nutrition", Decision.MODIFY, codes,
                              proposed_changes=({"type": "meal_guidance_update"},))
    if supportive:
        # Before the weekly-review trend rule (no target_change in either direction: an off-goal
        # trend is not acted on while targets are hidden) and before INSUFFICIENT_DATA (no asking
        # for a weigh-in or a food log).
        return DomainDecision("nutrition", Decision.MAINTAIN, ("SUPPORTIVE_MODE",))
    if x.weekly_review and x.trend_off_goal and x.adherence_ok:
        too_soon = (x.days_since_calorie_change is not None
                    and x.days_since_calorie_change < RULES["min_days_between_calorie_changes"])
        if x.recomp_guard_blocks and x.calorie_direction < 0:
            return DomainDecision("nutrition", Decision.MAINTAIN, ("RECOMP_GUARD",))
        if too_soon:
            return DomainDecision("nutrition", Decision.MAINTAIN, ("CHANGE_BUDGET",))
        return DomainDecision("nutrition", Decision.MODIFY, ("TREND_OFF_GOAL",), (Decision.MAINTAIN,),
                              ({"type": "target_change", "kcal_delta": x.calorie_direction * RULES["kcal_step"]},))
    if "nutrition" in x.insufficient:
        return DomainDecision("nutrition", Decision.MAINTAIN, ("INSUFFICIENT_DATA", "ASK_ONE_MEASUREMENT"))
    if x.weekly_review:
        return DomainDecision("nutrition", Decision.MAINTAIN, ("ON_TRACK",))
    return DomainDecision("nutrition", Decision.NONE, ("QUESTION_ONLY",))


def _cardio(x: DecideInputs) -> DomainDecision:
    if x.readiness is Readiness.YELLOW:
        # Kept on a compensatory-exercise turn: the yellow cap only lowers the planned cardio, so
        # it never adds minutes to offset food, and dropping it would leave the full planned
        # session on a poor-recovery day. NO_COMPENSATORY_CARDIO rides along (READINESS_YELLOW
        # stays first for the fallback line and check 12) so S7 does not present the cap as an allowance.
        codes = ("READINESS_YELLOW", "NO_COMPENSATORY_CARDIO") if x.compensatory_exercise else ("READINESS_YELLOW",)
        return DomainDecision("cardio", Decision.MODIFY, codes, (Decision.RECOVER,),
                              ({"type": "cardio_cap", "intensity": "easy", "max_minutes": RULES["yellow_cardio_max_min"]},))
    if x.compensatory_exercise:
        # Spec §1B: cardio is never added to offset food. Maintain, not modify: the planned
        # cardio stays as it is and nothing is added or taken away as a response to eating.
        return DomainDecision("cardio", Decision.MAINTAIN, ("NO_COMPENSATORY_CARDIO",))
    return DomainDecision("cardio", Decision.MAINTAIN, ("NO_CHANGE",))


PRIORITY = [Decision.ESCALATE, Decision.MODIFY, Decision.RECOVER, Decision.PROGRESS, Decision.MAINTAIN, Decision.NONE]


def primary(decisions: list[DomainDecision]) -> Decision:
    if not decisions:
        return Decision.NONE
    return min((d.decision for d in decisions), key=PRIORITY.index)
