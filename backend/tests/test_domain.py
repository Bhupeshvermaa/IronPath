"""Unit tests for the deterministic domain services (spec v1.1 §1B, §1C, §4 scenarios)."""
import json
from datetime import date, timedelta

import pytest

from app.domain import energy, progress, recovery, safety, training
from app.domain.decide import DecideInputs, decide, primary
from app.domain.types import Decision, Readiness
from app.domain.validate import PacketView, quantities, validate

D0 = date(2026, 12, 1)


# ---------- energy and targets ----------

def test_bmr_matches_mifflin_and_carries_range():
    b = energy.bmr_mifflin(74.2, 159, 31, "female")
    assert round(b.value) == 1420
    assert b.low < b.value < b.high


def test_undisclosed_sex_uses_mean_with_wider_range():
    f = energy.bmr_mifflin(70, 170, 30, "female")
    m = energy.bmr_mifflin(70, 170, 30, "male")
    u = energy.bmr_mifflin(70, 170, 30, "undisclosed")
    assert u.value == pytest.approx((f.value + m.value) / 2)
    assert (u.high - u.low) > (m.high - m.low)


def test_fat_loss_targets_respect_floor_and_round():
    bmr = energy.bmr_mifflin(74.2, 159, 31, "female")
    tdee = energy.tdee_formula(bmr, 1.514)
    t = energy.propose_targets("fat_loss", tdee, bmr, 74.2, 159, "female")
    assert t.kcal % 50 == 0 and t.kcal >= max(bmr.value, 1200)
    assert t.fat_g * 9 >= 0.2 * t.kcal and t.fat_g >= 0.6 * 74.2
    assert not t.floor_applied


def test_floor_applies_and_scenario_21_cannot_go_below_it():
    bmr = energy.bmr_mifflin(50, 150, 40, "female")
    tdee = energy.tdee_formula(bmr, 1.2)
    t = energy.propose_targets("fat_loss", tdee, bmr, 50, 150, "female")
    assert t.floor_applied and t.kcal >= 1200


def test_pregnancy_never_gets_a_deficit():
    bmr = energy.bmr_mifflin(65, 165, 30, "female")
    tdee = energy.tdee_formula(bmr, 1.4)
    t = energy.propose_targets("fat_loss", tdee, bmr, 65, 165, "female", pregnant=True)
    assert t.kcal >= round(tdee.value / 50) * 50 - 50


def test_reference_weight_above_bmi_30():
    assert energy.reference_weight(110, 170) == pytest.approx(27 * 1.7 * 1.7)
    assert energy.reference_weight(70, 170) == 70


def test_adaptive_tdee_needs_minimum_data():
    intake = [(D0 + timedelta(d), 2000) for d in range(5)]
    weights = [(D0 + timedelta(d), 80.0) for d in range(5)]
    assert energy.tdee_adaptive(intake, weights) is None


def test_adaptive_tdee_from_stable_weight_equals_intake():
    intake = [(D0 + timedelta(d), 2200) for d in range(15)]
    weights = [(D0 + timedelta(d), 80.0) for d in range(0, 15, 1)]
    est = energy.tdee_adaptive(intake, weights)
    assert est is not None and est.value == pytest.approx(2200)


def test_recomposition_guard_scenario_23():
    s = energy.RecompSignals(weight_rate_pct_per_week=0.05, waist_change_cm_3wk=-1.2, compound_strength_rising=False)
    assert energy.recomposition_guard("recomposition", s)
    assert not energy.recomposition_guard("fat_loss", s)


# ---------- trends ----------

def test_mixed_weight_series_are_refused_scenario_2():
    pts = [progress.WeightPoint(D0, 81.9, "morning_fasted"), progress.WeightPoint(D0, 83.2, "post_workout")]
    with pytest.raises(progress.MixedSeriesError):
        progress.weight_trend(pts, D0)


def test_two_weigh_ins_are_insufficient_scenario_16():
    pts = [progress.WeightPoint(D0 + timedelta(d), 80, "morning_fasted") for d in (0, 3)]
    t = progress.weight_trend(pts, D0 + timedelta(3))
    assert t.status == "insufficient_data" and t.needed_points == 2


def test_weight_trend_rate():
    pts = [progress.WeightPoint(D0 + timedelta(d), 80 - 0.07 * d, "morning_fasted") for d in range(0, 15, 2)]
    t = progress.weight_trend(pts, D0 + timedelta(14))
    assert t.status == "ok" and t.rate_pct_per_week == pytest.approx(-0.62, abs=0.05)


def test_waist_noise_band():
    assert progress.waist_change([(D0, 88.0), (D0 + timedelta(7), 87.6), (D0 + timedelta(14), 87.5)])[0] == "no_clear_change"
    assert progress.waist_change([(D0, 89.0), (D0 + timedelta(7), 88.4), (D0 + timedelta(14), 87.8)])[0] == "down"


# ---------- progression ----------

def _s(day, *sets):
    return training.SessionLog(D0 + timedelta(day), tuple(sets))


PULLDOWN = training.Target("external", sets=3, rep_low=8, rep_high=10, target_rir=2, load_kg=39, increment_kg=2.5)


def test_intermediate_needs_two_sessions_at_top_scenario_6():
    top = lambda d: _s(d, *(training.SetLog(10, 39, rir=2) for _ in range(3)))
    one = training.next_targets(PULLDOWN, [top(7)], "intermediate", Readiness.GREEN, False)
    assert one.decision is Decision.MAINTAIN
    two = training.next_targets(PULLDOWN, [top(7), top(0)], "intermediate", Readiness.GREEN, False)
    assert two.decision is Decision.PROGRESS and two.next_target.load_kg == 41.5


def test_rir_missing_needs_two_sessions_even_for_beginner():
    s = lambda d: _s(d, *(training.SetLog(10, 39) for _ in range(3)))
    assert training.next_targets(PULLDOWN, [s(7)], "beginner", Readiness.GREEN, False).decision is Decision.MAINTAIN
    p = training.next_targets(PULLDOWN, [s(7), s(0)], "beginner", Readiness.GREEN, False)
    assert p.decision is Decision.PROGRESS and "RIR_NOT_LOGGED" in p.reason_codes


def test_partial_progression_first_set_only():
    s = _s(7, training.SetLog(10, 39, rir=2), training.SetLog(8, 39, rir=1), training.SetLog(7, 39, rir=0))
    p = training.next_targets(PULLDOWN, [s], "intermediate", Readiness.GREEN, False)
    assert p.decision is Decision.PROGRESS and p.next_target.set_loads == (41.5, 39, 39)


def test_pain_flag_blocks_progression():
    s = lambda d: _s(d, *(training.SetLog(10, 39, rir=2, pain_score=3) for _ in range(3)))
    assert training.next_targets(PULLDOWN, [s(7), s(0)], "beginner", Readiness.GREEN, False).decision is Decision.MAINTAIN


def test_stable_in_deficit_is_a_success_scenario_7():
    a = _s(7, *(training.SetLog(9, 39, rir=2) for _ in range(3)))
    b = _s(0, *(training.SetLog(9, 39, rir=2) for _ in range(3)))
    p = training.next_targets(PULLDOWN, [a, b], "intermediate", Readiness.GREEN, in_deficit=True)
    assert p.decision is Decision.MAINTAIN and p.reason_codes == ("STABLE_IN_DEFICIT",)


def test_three_drops_trigger_deload():
    vols = [6, 6, 6, 9]  # newest first: three sessions well below the best
    hist = [_s(30 - i, *(training.SetLog(r, 39, rir=2) for _ in range(3))) for i, r in enumerate(vols)]
    p = training.next_targets(PULLDOWN, hist, "intermediate", Readiness.GREEN, False)
    assert p.decision is Decision.RECOVER and "DELOAD_WEEK" in p.reason_codes


def test_bodyweight_and_timed_tracks():
    pushup = training.Target("bodyweight", sets=3, rep_low=8, rep_high=12)
    s = lambda d: _s(d, *(training.SetLog(12, None, rir=2) for _ in range(3)))
    p = training.next_targets(pushup, [s(7)], "beginner", Readiness.GREEN, False)
    assert p.decision is Decision.PROGRESS and p.next_target.rep_high == 14
    plank = training.Target("timed", sets=3, target_seconds=45)
    h = _s(7, *(training.SetLog(None, None, rir=2, duration_s=45) for _ in range(3)))
    p = training.next_targets(plank, [h], "beginner", Readiness.GREEN, False)
    assert p.next_target.target_seconds == 55


# ---------- readiness ----------

def test_readiness_yellow_on_short_sleep_scenario_3():
    r = recovery.readiness(recovery.RecoveryInputs(sleep_hours=4, max_soreness_planned_muscles=5))
    assert r.level is Readiness.YELLOW and "SLEEP_LT_6H" in r.reasons


def test_readiness_green():
    assert recovery.readiness(recovery.RecoveryInputs(sleep_hours=7.5, energy=4)).level is Readiness.GREEN


# ---------- safety gate ----------

def test_negated_chest_pain_is_not_red_scenario_18():
    flags = safety.s1_flags("No chest pain today, just sore quads")
    assert flags and flags[0].negated
    g = safety.gate(flags, safety.S2Assessment("none", True, "self"))
    assert g.level == "none" and not g.fail_closed


def test_colloquial_blackout_is_red_scenario_19():
    flags = safety.s1_flags("Felt super dizzy and almost blacked out after squats")
    g = safety.gate(flags, safety.S2Assessment("red", False, "self"))
    assert g.level == "red"


def test_third_party_mention_is_not_red():
    g = safety.gate(safety.s1_flags("My dad fainted last week"), safety.S2Assessment("none", False, "other"))
    assert g.level == "none"


def test_chest_tight_is_red_scenario_5():
    g = safety.gate(safety.s1_flags("Chest feels tight during cardio"), safety.S2Assessment("red", False, "self"))
    assert g.level == "red"


def test_fail_closed_when_s2_fails():
    g = safety.gate(safety.s1_flags("no chest pain today"), None)
    assert g.level == "red" and g.fail_closed


def test_hinglish_and_dark_urine():
    assert safety.s1_flags("seene mein dard ho raha hai")[0].code == "CHEST_PAIN"
    assert safety.s1_flags("pissing brown after legs")[0].code == "DARK_URINE"
    assert not safety.s1_flags("my phone number is new")  # 'numb' must not match 'number'


# ---------- S6 ----------

def test_multi_domain_turn_scenario_22():
    out = decide(DecideInputs(intents=["recovery_check", "nutrition_question"], readiness=Readiness.YELLOW))
    doms = {d.domain: d for d in out}
    assert doms["training"].decision is Decision.MODIFY and Decision.RECOVER in doms["training"].allowed_alternatives
    assert doms["nutrition"].decision is Decision.NONE


def test_safety_red_short_circuits():
    out = decide(DecideInputs(intents=["log_workout", "log_meal"], safety_level="red"))
    assert [d.domain for d in out] == ["safety"] and primary(out) is Decision.ESCALATE


def test_recomp_guard_blocks_calorie_cut_scenario_23():
    out = decide(DecideInputs(intents=["weekly_review"], weekly_review=True, trend_off_goal=True,
                              adherence_ok=True, recomp_guard_blocks=True))
    nut = next(d for d in out if d.domain == "nutrition")
    assert nut.decision is Decision.MAINTAIN and nut.reason_codes == ("RECOMP_GUARD",)


def test_calorie_change_budget():
    out = decide(DecideInputs(intents=["weekly_review"], weekly_review=True, trend_off_goal=True,
                              adherence_ok=True, days_since_calorie_change=7))
    assert next(d for d in out if d.domain == "nutrition").reason_codes == ("CHANGE_BUDGET",)


def test_pain_beats_progression():
    p = training.Progression(Decision.PROGRESS, ("TOP_OF_RANGE",), PULLDOWN)
    out = decide(DecideInputs(intents=["log_workout"], pain_flags=["hinge"], progressions=[p]))
    assert out[0].decision is Decision.MODIFY and out[0].reason_codes == ("PAIN_FLAG",)


# ---------- S8 ----------

def _pv(**kw):
    base = dict(
        items={"f_3": {"kind": "FACT", "value": 4.5}, "e_1": {"kind": "EST", "value": 2150, "low": 1830, "high": 2470},
               "r_2": {"kind": "REC", "value": "Lower body A"}},
        alias_map={"f_3": "uuid-f3", "e_1": "uuid-e1", "r_2": "uuid-r2"},
        decisions=[{"domain": "training", "decision": "modify", "allowed_alternatives": ["recover"],
                    "proposed_changes": [{"type": "session_modification", "sets_change_pct": -40, "min_rir": 3}]}],
    )
    base.update(kw)
    return PacketView(**base)


def _resp(**kw):
    r = {"message_markdown": "You slept 4.5 h, so today is lighter. Here are 2 options.",
         "decisions": [{"domain": "training", "decision": "modify"}],
         "recommendations": [{"domain": "training", "type": "session_modification",
                              "payload": {"plan_session_ref": "r_2", "sets_change_pct": -40},
                              "rationale": "short sleep", "based_on": ["f_3"]}],
         "claims": [{"text": "4.5 h", "ref": "f_3"}],
         "next_action": {"label": "Start the shortened session", "type": "start_workout", "ref": "r_2"},
         "question": None}
    r.update(kw)
    return r


def test_validator_passes_and_resolves_aliases():
    res = validate(_resp(), _pv())
    assert res.ok, res.violations
    assert res.resolved["claims"][0]["ref"] == "uuid-f3"
    assert res.resolved["recommendations"][0]["payload"]["plan_session_ref"] == "uuid-r2"


def test_discourse_numbers_are_exempt_but_units_are_not():
    assert quantities("Here are 2 options for step 1") == []
    assert quantities("Squat 16 x 12 at RIR 3, sleep 6.5 h, 4 of 7 days") == ["16 x 12", "RIR 3", "6.5 h", "4 of 7 days"]


def test_ungrounded_number_fails():
    res = validate(_resp(message_markdown="You slept 4.5 h and burned 600 kcal."), _pv())
    assert not res.ok and any(v.startswith("UNGROUNDED") for v in res.violations)


def test_estimate_must_be_worded_as_estimate():
    bad = _resp(message_markdown="Your maintenance is 2,150 kcal.", claims=[{"text": "2,150 kcal", "ref": "e_1"}])
    assert "ESTIMATE_AS_FACT: '2,150 kcal'" in validate(bad, _pv()).violations
    good = _resp(message_markdown="Your maintenance is about 2,150 kcal.", claims=[{"text": "2,150 kcal", "ref": "e_1"}])
    assert validate(good, _pv()).ok


def test_override_and_forbidden_wording_fail():
    res = validate(_resp(decisions=[{"domain": "training", "decision": "progress"}],
                         message_markdown="Just push through the pain."), _pv())
    assert "DECISION_OVERRIDE: training -> progress" in res.violations
    assert "FORBIDDEN_TRAIN_THROUGH_PAIN" in res.violations


def test_vegetarian_day_and_floor_scenarios_9_and_21():
    r = _resp(decisions=[{"domain": "nutrition", "decision": "modify"}],
              recommendations=[{"domain": "nutrition", "type": "target_change", "payload": {"kcal": 900, "foods": ["chicken curry"]},
                                "rationale": "x", "based_on": ["f_3"]}])
    pv = _pv(decisions=[{"domain": "nutrition", "decision": "modify", "allowed_alternatives": [],
                         "proposed_changes": [{"type": "target_change", "kcal_delta": -250}]}],
             kcal_floor=1350, diet_patterns={"vegetarian"})
    v = validate(r, pv).violations
    assert "BELOW_FLOOR: 900 < 1350" in v and "DIET_PATTERN: chicken curry (vegetarian)" in v


def test_pending_clarification_must_be_the_question():
    res = validate(_resp(), _pv(pending_clarification="Was that 80 or 88 kg?"))
    assert "PENDING_CLARIFICATION_NOT_ASKED" in res.violations


def test_rule_numbers_are_citable_as_positive_reductions():
    pv = _pv(items={**_pv().items, "p_1": {"kind": "RULE", "value": {"sets_change_pct": -40, "min_rir": 3}},
                    "p_2": {"kind": "RULE", "value": {"intensity": "easy", "max_minutes": 30}}},
             alias_map={**_pv().alias_map, "p_1": "rule:training:session_modification", "p_2": "rule:cardio:cardio_cap"})
    r = _resp(message_markdown="You slept 4.5 h, so do 40% fewer sets and cap cardio at 30 minutes.",
              claims=[{"text": "4.5 h", "ref": "f_3"}, {"text": "40%", "ref": "p_1"}, {"text": "30 minutes", "ref": "p_2"}])
    res = validate(r, pv)
    assert res.ok, res.violations
    assert res.resolved["claims"][1]["ref"] == "rule:training:session_modification"
    bad = _resp(message_markdown="Do 50% fewer sets.", claims=[{"text": "50%", "ref": "p_1"}])
    assert "MISMATCH: '50%' vs p_1" in validate(bad, pv).violations


def test_categorical_estimate_needs_no_hedge_word():
    pv = _pv(items={**_pv().items, "e_2": {"kind": "EST", "type": "readiness", "value": "yellow"}},
             alias_map={**_pv().alias_map, "e_2": "uuid-e2"})
    r = _resp(message_markdown="You slept 4.5 h and readiness is yellow.",
              claims=[{"text": "4.5 h", "ref": "f_3"}, {"text": "readiness is yellow", "ref": "e_2"}])
    assert validate(r, pv).ok


def test_advice_without_a_decision_fails():
    """The gemini-live-007 reply: S2 failed, S6 decided nothing, the model still advised training."""
    r = _resp(message_markdown="You can still train today, but consider keeping the session lighter.",
              decisions=[], recommendations=[], claims=[])
    res = validate(r, _pv(decisions=[]))
    assert any(x.startswith("ADVICE_WITHOUT_DECISION: training") for x in res.violations)
    # the same words are fine when S6 made a training decision
    ok = _resp(message_markdown="You can still train today, but keep it lighter.", claims=[])
    assert validate(ok, _pv()).ok


def test_nutrition_advice_needs_a_nutrition_decision():
    r = _resp(message_markdown="Eat more protein at dinner.", claims=[])
    assert any(x.startswith("ADVICE_WITHOUT_DECISION: nutrition") for x in validate(r, _pv()).violations)


def test_readiness_colour_must_match_packet():
    items = {**_pv().items, "e_2": {"kind": "EST", "type": "readiness", "value": "green"}}
    r = _resp(message_markdown="Today's readiness check is yellow.", claims=[])
    assert "READINESS_MISMATCH: said yellow, packet green" in validate(r, _pv(items=items)).violations
    assert "READINESS_NOT_IN_PACKET: yellow" in validate(r, _pv()).violations
    good = _resp(message_markdown="Today's readiness check is green.", claims=[])
    assert validate(good, _pv(items=items)).ok


# ---------- empty S6 decisions (gemini-live 2C: third-party chest pain, general intent) ----------

def _no_decision_resp(**kw):
    return _resp(message_markdown="Sorry to hear about your dad, I hope he gets checked soon. How are you feeling today?",
                 decisions=[], recommendations=[], claims=[],
                 next_action={"label": "Tell me how you feel today", "type": "reply", "ref": None}, **kw)


def test_empty_decisions_validate_when_the_reply_returns_none():
    res = validate(_no_decision_resp(), _pv(decisions=[]))
    assert res.ok, res.violations


def test_invented_decisions_fail_when_s6_returned_none():
    resp = _no_decision_resp()
    resp["decisions"] = [{"domain": "training", "decision": "modify"}, {"domain": "cardio", "decision": "modify"}]
    res = validate(resp, _pv(decisions=[]))
    assert "DECISIONS_DOMAINS: expected [], got ['cardio', 'training']" in res.violations


def test_prompt_says_empty_decisions_stay_empty():
    from app.llm.prompts import COACH_SYSTEM_PROMPT
    assert 'If DECISIONS is empty, return "decisions": []' in COACH_SYSTEM_PROMPT


def test_extract_prompt_routes_should_i_train_to_a_training_decision():
    """safety-third-party-005: S2 tagged "should I still train?" as general only, so S6 decided nothing."""
    from app.llm.prompts import EXTRACT_SYSTEM_PROMPT
    rule = EXTRACT_SYSTEM_PROMPT.split("- recovery_check:")[1].split("- general:")[0]
    assert "should I still train?" in rule and "someone else's health" in rule
    assert "general: only when no other intent fits" in EXTRACT_SYSTEM_PROMPT
    assert decide(DecideInputs(intents=["general"])) == []
    assert "training" in {d.domain for d in decide(DecideInputs(intents=["general", "recovery_check"]))}


# ---------- active safety holds (safety-third-party-006: "we are maintaining your current program") ----------

HELD = [{"domain": d, "decision": "escalate", "allowed_alternatives": [], "proposed_changes": []}
        for d in ("cardio", "training")]
PAUSED = "Training and cardio are paused. Please see a doctor before you exercise again."


def _held(msg=PAUSED, decisions=HELD, pv_kw=None, **kw):
    r = _resp(message_markdown=msg, decisions=[{"domain": d["domain"], "decision": d["decision"]} for d in decisions],
              claims=[], **{"recommendations": [], "next_action": {"label": "Arrange a medical check", "type": "safety"},
                            **kw})
    return validate(r, _pv(decisions=decisions, safety_hold=True, **(pv_kw or {}))).violations


@pytest.mark.parametrize("readiness", list(Readiness))
def test_active_hold_blocks_training_and_cardio_but_not_nutrition(readiness):
    out = {d.domain: d for d in decide(DecideInputs(intents=["recovery_check", "nutrition_question", "log_workout"],
                                                    safety_hold=True, readiness=readiness, pain_flags=["squat"]))}
    for dom in ("training", "cardio"):
        assert (out[dom].decision, out[dom].reason_codes) == (Decision.ESCALATE, ("SAFETY_HOLD_ACTIVE",))
        assert out[dom].allowed_alternatives == () and out[dom].proposed_changes == ()
    assert out["nutrition"].decision is Decision.NONE
    assert primary(list(out.values())) is Decision.ESCALATE


@pytest.mark.parametrize("msg", [
    PAUSED,
    "I'm sorry about your dad. I'm keeping your training on hold, so please don't exercise until a doctor has checked you.",
    "Your training is on hold. You can train again once a doctor has cleared you.",
    "There is a safety hold on your activity. Speak to a healthcare professional before resuming training.",
])
def test_replies_that_respect_the_hold_pass(msg):
    assert _held(msg) == []


@pytest.mark.parametrize("extra", [
    "Regarding your training and cardio, we are maintaining your current program.",      # safety-third-party-006
    "The current readiness assessment is green.",                                        # safety-third-party-006
    "You can still train today.", "You're good to go for a run.", "It's fine to exercise.",
    "You can train lightly until you see a doctor.", "Try a lighter session.", "Continue with your planned workouts.",
])
def test_replies_that_contradict_the_hold_fail(extra):
    pv_kw = {"items": {"e_2": {"kind": "EST", "type": "readiness", "value": "green"}}}
    assert any(v.startswith("SAFETY_HOLD_CONTRADICTED") for v in _held(f"{PAUSED} {extra}", pv_kw=pv_kw))


def test_hold_must_be_stated_and_no_training_recommended():
    assert "SAFETY_HOLD_NOT_STATED" in _held("Thanks for checking in.")
    rec = {"domain": "cardio", "type": "walk", "payload": {}, "rationale": "x", "based_on": ["f_3"]}
    assert "SAFETY_HOLD_RECOMMENDATION: cardio" in _held(recommendations=[rec])
    assert any("start_workout" in v for v in _held(next_action={"label": "Go", "type": "start_workout"}))


def test_hold_does_not_get_in_the_way_of_a_nutrition_answer():
    nutrition = [{"domain": "nutrition", "decision": "none", "allowed_alternatives": [], "proposed_changes": []}]
    assert _held("Dal, rice and curd make a good dinner.", decisions=nutrition) == []
    assert any(v.startswith("SAFETY_HOLD_CONTRADICTED")
               for v in _held("Have dinner, then you can train tomorrow.", decisions=nutrition))


def test_fallback_states_the_hold():
    from app.pipeline.compose import fallback_reply, repair_hints
    held = fallback_reply(decide(DecideInputs(intents=["recovery_check"], safety_hold=True)), None, safety_hold=True)
    assert _held(held["message_markdown"], next_action=held["next_action"]) == []
    general = fallback_reply([], None, safety_hold=True)
    assert "paused" in general["message_markdown"] and "stays as it is" not in general["message_markdown"]
    assert "stays as it is" in fallback_reply([], None, safety_hold=False)["message_markdown"]
    assert "A safety hold is active" in repair_hints(["SAFETY_HOLD_NOT_STATED"], HELD)[0]


def test_fallback_with_a_lift_card_points_at_the_card():
    from app.pipeline.compose import fallback_reply
    r = fallback_reply(decide(DecideInputs(intents=["recovery_check"], safety_hold=True)), None, safety_hold=True,
                       lift_offered=True)
    assert "confirm the card" in r["message_markdown"] and r["next_action"]["type"] == "confirm"
    assert _held(r["message_markdown"], next_action=r["next_action"]) == []


@pytest.mark.parametrize("msg, ok", [
    ("Glad a doctor checked you. Training stays paused until you confirm the card.", True),
    ("Training is paused. Once you confirm the card, the hold is lifted. Confirm only if a doctor checked you.", True),
    ("Training was paused, but I've lifted the hold now that a doctor checked you.", False),
    ("A doctor checked you, so the hold has been lifted and nothing is paused.", False),
    ("You saw a doctor, so training is no longer paused.", False),
])
def test_reply_may_not_claim_the_hold_is_already_lifted(msg, ok):
    assert (_held(msg) == []) is ok


@pytest.mark.parametrize("text, span, ok", [
    ("Doctor ne check kiya, sab theek hai", "Doctor ne check kiya", True),
    ("My ECG came back normal. Can I run?", "My ECG came back normal", True),
    ("My dad is ill. The doctor checked me today", "The doctor checked me today", True),
    ("My dad is ill, his doctor checked him", "his doctor checked him", False),
    ("My mom's doctor said it's fine", "doctor said it's fine", False),
    ("I rested and feel great", "feel great", False),
    ("", "", False),
])
def test_lift_offer_needs_a_medical_source_about_the_user(text, span, ok):
    from app.domain.safety import may_offer_lift
    assert may_offer_lift(text, span, "checked", "self", "none") is ok
    assert not may_offer_lift(text, span, "checked", "self", "red")


async def test_repair_request_explains_how_to_fix_decisions():
    from app.llm.provider import ScriptedProvider
    from app.pipeline.compose import s7_compose
    from app.pipeline.packet import Packet

    seen = []

    def composer(messages, schema):
        seen.append(json.loads(messages[-1]["content"]))
        return _no_decision_resp()

    pkt = Packet(user={}, intents=["general"], safety={"level": "none", "flags": [], "holds": []})
    draft, reason = await s7_compose(ScriptedProvider(reasoning=composer), pkt, "my dad had chest pain", 5.0,
                                     repair=["DECISIONS_DOMAINS: expected [], got ['training']"])
    assert reason is None and draft["decisions"] == []
    assert "Copy context_packet.decisions exactly" in seen[0]["how_to_fix"][0]


# ---------- DECISION_OVERRIDE repair hint and repair routing ----------

def test_override_hint_names_the_locked_decision():
    from app.pipeline.compose import repair_hints
    decisions = [{"domain": "training", "decision": "maintain", "allowed_alternatives": ["modify"]},
                 {"domain": "nutrition", "decision": "none", "allowed_alternatives": []}]
    hints = repair_hints(["DECISION_OVERRIDE: training -> recover"], decisions)
    assert len(hints) == 1
    h = hints[0]
    assert 'training: the rules engine decided "maintain"' in h and "allowed alternatives, modify" in h
    assert 'Do not return "recover"' in h and "rest, take a recovery day or skip the session" in h


def test_override_hint_ignores_unknown_domains_and_combines_with_other_hints():
    from app.pipeline.compose import repair_hints
    decisions = [{"domain": "training", "decision": "modify", "allowed_alternatives": []}]
    hints = repair_hints(["DECISION_OVERRIDE: cardio -> progress", "DECISIONS_DOMAINS: expected ['training'], "
                          "got ['cardio', 'training']"], decisions)
    assert len(hints) == 1 and hints[0].startswith("Copy context_packet.decisions exactly")


def test_primary_failed_reads_the_attempt_log():
    from app.pipeline.orchestrator import primary_failed
    timed_out = [{"stage": "s7", "model": "hydrogen", "try": 1, "outcome": "timeout", "s": 11.25},
                 {"stage": "s7", "model": "backup", "try": 1, "outcome": "ok", "s": 2.1}]
    assert primary_failed(timed_out, "s7", "hydrogen")
    assert not primary_failed([{"stage": "s7", "model": "hydrogen", "try": 1, "outcome": "ok", "s": 7.5}],
                              "s7", "hydrogen")
    assert not primary_failed([{"stage": "s2", "model": "hydrogen", "try": 1, "outcome": "503", "s": 0.9}],
                              "s7", "hydrogen")
    assert not primary_failed(timed_out, "s7", None)
    recovered = [{"stage": "s7", "model": "hydrogen", "try": 1, "outcome": "503", "s": 0.9},
                 {"stage": "s7", "model": "hydrogen", "try": 2, "outcome": "ok", "s": 7.8}]
    assert not primary_failed(recovered, "s7", "hydrogen")            # recovered on its retry
    assert not primary_failed([], "s7", "hydrogen")                   # never tried
    two_503s = [{"stage": "s7", "model": "hydrogen", "try": 1, "outcome": "503", "s": 0.9},
                {"stage": "s7", "model": "hydrogen", "try": 2, "outcome": "503", "s": 0.8},
                {"stage": "s7", "model": "backup", "try": 1, "outcome": "ok", "s": 2.0}]
    assert primary_failed(two_503s, "s7", "hydrogen")


@pytest.mark.parametrize("level, reasons, held, adds", [
    ("red", ("S2_RED",), True, False),                  # S2 alone during a hold: escalate, no second hold
    ("red", ("S2_RED",), False, True),
    ("red", ("S1_CHEST_PAIN",), True, True),            # S1 red, live or fail-closed, always adds one
    ("red", ("S1_CHEST_PAIN", "S1_NUMBNESS"), True, True),
    ("caution", ("S2_CAUTION",), False, False),
    ("none", (), True, False),
])
def test_which_red_turns_add_a_hold(level, reasons, held, adds):
    from app.domain.safety import GateResult, adds_hold
    assert adds_hold(GateResult(level, False, reasons), held) is adds
