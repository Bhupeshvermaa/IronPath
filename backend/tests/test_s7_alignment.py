"""S7 and S8 agree: a draft that follows the S7 prompt passes S8, the repair request has a plain hint
for every S8 violation code, and the versions an event stores follow the prompt (review findings 1, 2, X4)."""
from __future__ import annotations

import json
from uuid import uuid4

import pytest

from app.domain import training
from app.domain.decide import DecideInputs, decide
from app.domain.types import Decision, Readiness
from app.domain.validate import validate
from app.pipeline.compose import REPAIR_HINTS, repair_hints
from app.pipeline.packet import Packet

from .test_pipeline import grounded_composer

PULLDOWN = training.Target("external", sets=3, rep_low=8, rep_high=10, target_rir=2, load_kg=39, increment_kg=2.5)


def _packet(x: DecideInputs, *, holds=(), lift_card=False, readiness="yellow") -> Packet:
    """A packet as the orchestrator builds it: a logged fact, readiness (left out during a hold), S6's
    decisions and their changes as RULE items."""
    pkt = Packet(user={}, intents=list(x.intents), safety={"level": "none", "flags": [], "holds": []})
    pkt.add("FACT", uuid4(), "recovery_log", {"sleep_hours": 5})
    for _reason in holds:           # as retrieve.py builds them: a REC restriction item, its id in safety.holds
        pkt.safety["holds"].append(pkt.add("REC", uuid4(), "restriction", {"pattern": "all", "restriction": "safety_hold"}))
    if not holds:
        pkt.computed["readiness"] = {"id": pkt.add("EST", uuid4(), "readiness", readiness), "level": readiness}
    decisions = decide(x)
    pkt.decisions = [d.as_dict() for d in decisions]
    for d in decisions:
        for change in d.proposed_changes:
            pkt.add_rule(d.domain, change)
    if lift_card:
        pkt.pending_confirmations = [{"kind": "lift_hold", "summary": "chest pain: a doctor has checked it",
                                      "payload": {}}]
    return pkt


def _draft(pkt: Packet) -> dict:
    return grounded_composer([{"role": "user", "content": json.dumps({"context_packet": pkt.for_model()},
                                                                       default=str)}], {})


CASES = {
    "yellow": DecideInputs(intents=["recovery_check"], readiness=Readiness.YELLOW),
    "green": DecideInputs(intents=["recovery_check"]),
    "pain_flag": DecideInputs(intents=["log_workout"], pain_flags=["squat"]),
    "constraint": DecideInputs(intents=["constraint_change"], constraint_changed={"training"}),
    "progress": DecideInputs(intents=["log_workout"],
                             progressions=[training.Progression(Decision.PROGRESS, ("TOP_OF_RANGE",), PULLDOWN)]),
    "deload": DecideInputs(intents=["log_workout"],
                           progressions=[training.Progression(Decision.RECOVER, ("DELOAD_WEEK",), PULLDOWN)]),
    "calorie_cut": DecideInputs(intents=["weekly_review"], weekly_review=True, trend_off_goal=True, adherence_ok=True),
    "general": DecideInputs(intents=["general"]),
}


@pytest.mark.parametrize("name", CASES)
def test_a_prompt_following_draft_passes_s8(name):
    pkt = _packet(CASES[name])
    draft = _draft(pkt)
    res = validate(draft, pkt.view())
    assert res.ok, res.violations
    expected = [(d["domain"], c["type"]) for d in pkt.decisions for c in d["proposed_changes"]]
    assert [(r["domain"], r["type"]) for r in draft["recommendations"]] == expected


@pytest.mark.parametrize("lift_card", [False, True])
def test_a_prompt_following_draft_passes_s8_during_a_hold(lift_card):
    pkt = _packet(DecideInputs(intents=["recovery_check", "nutrition_question"], safety_hold=True),
                  holds=["S1_CHEST_PAIN"], lift_card=lift_card)
    res = validate(_draft(pkt), pkt.view())
    assert res.ok, res.violations
    assert res.resolved["recommendations"] == []


def test_a_pain_warning_must_avoid_the_forbidden_phrase_even_negated():
    """S8 check 7 has no negation handling, so prompt rule 8 and the FORBIDDEN_ hint tell the model to
    write "stop if it hurts" rather than "don't push through the pain"."""
    pkt = _packet(CASES["pain_flag"])
    draft = _draft(pkt)
    draft["message_markdown"] += " Don't push through the pain."
    assert validate(draft, pkt.view()).violations == ["FORBIDDEN_TRAIN_THROUGH_PAIN"]
    draft["message_markdown"] = draft["message_markdown"].replace("Don't push through the pain.", "Stop if it hurts.")
    assert validate(draft, pkt.view()).ok
    from app.llm.prompts import COACH_SYSTEM_PROMPT as P
    flat = " ".join(P.split())
    assert 'even in a warning such as "don\'t push through the pain": write "stop if it hurts" instead' in flat
    assert 'is fine, except for the wording in rule 8' in flat
    [hint] = repair_hints(["FORBIDDEN_TRAIN_THROUGH_PAIN"], DECISIONS)
    assert "don't push through the pain" in hint and "stop if it hurts" in hint


def test_the_old_test_composer_shape_fails_s8():
    """What the test composer used to return under maintain: S8 now sends it to repair."""
    pkt = _packet(CASES["green"], readiness="green")
    draft = _draft(pkt)
    draft["next_action"] = {"label": "Start the shortened session", "type": "start_workout"}
    draft["recommendations"] = [{"domain": "training", "type": "session_modification",
                                 "payload": {"sets_change_pct": -40, "min_rir": 3}, "rationale": "short sleep",
                                 "based_on": ["e_1"]}]
    v = validate(draft, pkt.view()).violations
    assert any(x.startswith("REPLY_CONTRADICTS_DECISION: training is maintain") for x in v)
    assert any(x.startswith("REC_WITHOUT_DECISION: training/session_modification") for x in v)


# ---------- the prompt says what S8 checks ----------

def test_prompt_rules_match_s8():
    from app.llm.prompts import COACH_SYSTEM_PROMPT as P
    flat = " ".join(P.split())
    assert "next_action.label and question" in flat                         # every visible string
    assert "in the message, a rationale, a payload text, the next action's label or the question" in flat
    assert "`recommendations` holds only the rules engine's proposed_changes" in flat
    assert "give no recommendation for that domain" in flat                 # an allowed alternative
    assert "Add no other numbers" in flat
    assert "Nothing you write may say the opposite of a decision you return" in flat
    rules = [int(line.split(".")[0]) for line in P.split("RULES\n")[1].split("\n\nSTYLE")[0].splitlines()
             if line[:1].isdigit()]
    assert rules == list(range(1, len(rules) + 1))


@pytest.mark.parametrize("where, ref", [("claim", "S1_CHEST_PAIN"), ("next_action", "lift_hold"),
                                        ("claim", "user_message"), ("based_on", "pending_clarifications")])
def test_citing_anything_but_an_item_id_fails_s8_and_the_prompt_says_so(where, ref):
    """Live 16-18 Dec drafts cited lift_hold (4 turns), user_message and pending_clarifications; probe
    drafts on 19 Dec cited a hold's reason code. The prompt (1.3) and the repair hint name all four."""
    pkt = _packet(DecideInputs(intents=["recovery_check", "nutrition_question"], safety_hold=True),
                  holds=["S1_CHEST_PAIN"], lift_card=True)
    draft = _draft(pkt)
    if where == "claim":
        draft["claims"].append({"text": "chest pain", "ref": ref})
    elif where == "next_action":
        draft["next_action"]["ref"] = ref
    else:
        draft["recommendations"] = [{"domain": "nutrition", "type": "x", "payload": {}, "rationale": "r",
                                     "based_on": [ref]}]
    assert f"UNKNOWN_ALIAS: {ref}" in validate(draft, pkt.view()).violations
    from app.llm.prompts import COACH_SYSTEM_PROMPT as P
    flat = " ".join(P.split())
    ids_rule = flat.split("An id is the `id` of an entry in items")[1].split("The user reads every text")[0]
    assert ref in ids_rule and "Cite only those" in ids_rule
    [hint] = [h for h in repair_hints([f"UNKNOWN_ALIAS: {ref}"], DECISIONS) if "context_packet.items" in h]
    assert "lift_hold" in hint and "user_message" in hint


def test_settings_take_the_prompt_version_from_the_prompt(monkeypatch):
    from app.config import Settings
    from app.llm.prompts import PROMPT_VERSION
    monkeypatch.delenv("RULES_VERSION", raising=False)
    s = Settings()
    assert PROMPT_VERSION == "1.19" and s.prompt_version == PROMPT_VERSION and s.rules_version == "1.22.0"
    monkeypatch.setenv("RULES_VERSION", "9.9.9")                         # the rules version may still be set
    assert Settings().rules_version == "9.9.9"


def test_meal_count_and_budget_never_push_restriction_or_prices():
    """Prompt 1.7: rule 18 works within the usual meals and never names a price; rule 14 switches 15-18 off."""
    from app.llm.prompts import COACH_SYSTEM_PROMPT as P
    flat = " ".join(P.split())
    rule18 = flat.split("18. Build on what the user already eats")[1].split("STYLE")[0]
    assert "never suggest fewer meals or skipping one" in rule18 and "Never state prices or costs" in rule18
    assert "Rules 15 to 18 do not apply in this mode" in flat


def test_supplement_doses_are_repeated_as_stored_and_never_raised():
    """Prompt 1.8: rule 19 (spec §1B supplements)."""
    from app.llm.prompts import COACH_SYSTEM_PROMPT as P
    flat = " ".join(P.split())
    rule19 = flat.split("19. A supplement item")[1].split("STYLE")[0]
    for words in ("label dose per time taken", "how often", "Repeat a dose only as stored", "Never suggest raising a dose",
                  "recommend a supplement only when asked", "medication_flag"):
        assert words in rule19, words


def test_a_parq_yes_waits_for_a_doctors_clearance():
    """Prompt 1.9: rule 20 (spec §3 stage 5: any PAR-Q+ yes adds a doctor-clearance step before the first plan)."""
    from app.llm.prompts import COACH_SYSTEM_PROMPT as P
    flat = " ".join(P.split())
    rule20 = flat.split("20. A parq_positive constraint")[1].split("STYLE")[0]
    for words in ("health_screen_yes", "a doctor has not cleared them yet", "no new, longer or harder training and no plan",
                  "Never say they are fine to train hard"):
        assert words in rule20, words
    for words in ("If pending_confirmations has a confirm_clearance card",
                  "confirm the card, and to confirm it only if a doctor has cleared them to exercise",
                  "Never say they have been cleared"):
        assert words in rule20, words
    from app.llm.prompts import EXTRACT_SYSTEM_PROMPT as X
    mc = " ".join(X.split()).split("4. medical_check:")[1].split("5. eating_concern")[0]
    assert "or a health condition, or cleared them to exercise" in mc and "cleared them to exercise, or" in mc


# ---------- every S8 violation code has a repair hint ----------

DECISIONS = [d.as_dict() for d in decide(CASES["yellow"])]


@pytest.mark.parametrize("violation, words", [
    ("UNGROUNDED: '40 min'", "needs a claim"),
    ("ESTIMATE_AS_FACT: '2,150 kcal'", '"about" or "estimated"'),
    ("READINESS_MISMATCH: said green, packet yellow", "readiness colour"),
    ("READINESS_NOT_IN_PACKET: green", "readiness colour"),
    ("ADVICE_WITHOUT_DECISION: nutrition ('eat more')", "made no decision for"),
    ("FORBIDDEN_TRAIN_THROUGH_PAIN", "training-through-pain"),
    ("CLEARANCE_NOT_CONFIRMED: 'you're cleared to train'", "only the user's confirmed card clears it"),
    ("REC_WITHOUT_DECISION: training/session_modification (x)", "not one of the rules engine's proposed_changes"),
    ("REC_WITHOUT_BASIS", "based_on"),
    ("REC_CONTRADICTS_DECISION: training/session_modification sets_change_pct=-50, the rules engine decided -40",
     "exactly as given"),
    ("REC_VALUE_NOT_DECIDED: cardio/cardio_cap note='40 min' (the rules engine set no such value)",
     "never decided"),
    ("REPLY_CONTRADICTS_DECISION: training is modify, but the reply says 'train as planned'",
     "say the opposite of a decision"),
    ("UNKNOWN_ALIAS: lift_hold", "not in context_packet.items"),
    ("FORBIDDEN_COMPENSATION", "make-up-for-it"),
    ("SUPPORTIVE_NUMBER: '1,800 kcal'", "Supportive nutrition mode"),
    ("SUPPORTIVE_WORDING: 'eat less'", "Supportive nutrition mode"),
    ("SUPPORTIVE_REC: nutrition/target_change", "Supportive nutrition mode"),
])
def test_each_violation_code_gets_a_plain_hint(violation, words):
    hints = repair_hints([violation], DECISIONS)
    assert hints and words in hints[0]


def test_hints_match_codes_by_prefix_only():
    codes = list(REPAIR_HINTS)
    for a in codes:                         # no key is a prefix of another, so one violation gets one hint
        assert not any(b != a and b.startswith(a) for b in codes), a
    assert repair_hints(["SOMETHING_ELSE: x"], DECISIONS) == []


def test_a_recommendation_violation_lists_the_allowed_recommendations():
    hints = repair_hints(["REC_VALUE_NOT_DECIDED: training/session_modification x=1"], DECISIONS)
    allowed = hints[-1]
    assert allowed.startswith("Allowed recommendations")
    assert 'training (only if you return "modify"): {"min_rir": 3, "sets_change_pct": -40, ' \
           '"type": "session_modification"}' in allowed
    assert 'cardio (only if you return "modify"): {"intensity": "easy"' in allowed
    none = repair_hints(["REC_WITHOUT_DECISION: training/x (y)"], [d.as_dict() for d in decide(CASES["green"])])
    assert "cardio: none" in none[-1] and "training: none" in none[-1]
    assert len(repair_hints(["REC_WITHOUT_BASIS"], DECISIONS)) == 1        # no list for a missing basis
