"""S6: the rules engine, run once per triggered domain (spec v1.1 §1B decision precedence).

Each domain walks the precedence table and stops at its first match. Only safety red
short-circuits every domain. An active safety hold from an earlier turn stops training and
cardio before any other rule; nutrition is still decided.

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
    return sorted(out)


def decide(x: DecideInputs) -> list[DomainDecision]:
    if x.safety_level == "red":
        return [DomainDecision("safety", Decision.ESCALATE, ("SAFETY_RED",),
                               proposed_changes=({"type": "safety_hold"},))]
    out: list[DomainDecision] = []
    for d in _domains(x):
        if x.safety_hold and d in HOLD_DOMAINS:
            out.append(DomainDecision(d, Decision.ESCALATE, (HOLD_REASON,)))
        elif d == "training":
            out.append(_training(x))
        elif d == "nutrition":
            out.append(_nutrition(x))
        elif d == "cardio":
            out.append(_cardio(x))
    return out


def _training(x: DecideInputs) -> DomainDecision:
    if x.pain_flags:
        return DomainDecision("training", Decision.MODIFY, ("PAIN_FLAG",),
                              proposed_changes=tuple({"type": "substitution", "pattern": p} for p in x.pain_flags))
    if "training" in x.constraint_changed:
        return DomainDecision("training", Decision.MODIFY, ("CONSTRAINT_CHANGED",),
                              proposed_changes=({"type": "plan_change", "keep_goal": True},))
    if x.readiness is Readiness.YELLOW:
        return DomainDecision("training", Decision.MODIFY, ("READINESS_YELLOW",), (Decision.RECOVER,),
                              ({"type": "session_modification", "sets_change_pct": RULES["yellow_sets_change_pct"],
                                "min_rir": RULES["yellow_min_rir"]},))
    prog = [p for p in x.progressions if p.decision is Decision.PROGRESS]
    if prog:
        return DomainDecision("training", Decision.PROGRESS, tuple(sorted({c for p in prog for c in p.reason_codes})),
                              (Decision.MAINTAIN,),
                              tuple({"type": "next_targets"} for _ in prog))
    recover = [p for p in x.progressions if p.decision is Decision.RECOVER]
    if recover:
        return DomainDecision("training", Decision.RECOVER, ("DELOAD_WEEK",), (Decision.MODIFY,),
                              ({"type": "deload_week", "sets_change_pct": -40, "min_rir": 3},))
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
