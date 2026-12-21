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


def test_many_weigh_ins_on_one_day_are_not_a_trend():
    pts = [progress.WeightPoint(D0, 80 + i / 10, "morning_fasted") for i in range(5)]
    t = progress.weight_trend(pts, D0)
    assert (t.status, t.points, t.needed_points, t.span_days) == ("insufficient_data", 5, 0, 0)


def test_series_pick_prefers_morning_weights():
    assert progress.pick_series({"post_workout": [(D0, 80.0)] * 6, "morning_fasted": [(D0, 79.0)]}) == "morning_fasted"
    assert progress.pick_series({"post_workout": [(D0, 80.0)], "evening": [(D0, 81.0)]}) == "post_workout"
    assert progress.pick_series({"evening": [(D0, 81.0)]}) is None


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
    ("red", ("S2_SEVERE_PAIN",), True, True),           # a 9/10 in this message's words: its own hold
    ("red", ("S2_RED", "S2_SEVERE_PAIN"), True, True),
    ("red", ("S2_SEVERE_PAIN",), False, True),
    ("red", ("S1_CHEST_PAIN",), True, True),            # S1 red, live or fail-closed, always adds one
    ("red", ("S1_CHEST_PAIN", "S1_NUMBNESS"), True, True),
    ("caution", ("S2_CAUTION",), False, False),
    ("none", (), True, False),
])
def test_which_red_turns_add_a_hold(level, reasons, held, adds):
    from app.domain.safety import GateResult, adds_hold
    assert adds_hold(GateResult(level, False, reasons), held) is adds


# ---------- pain lasts until a lower score or a resolve (decided 19 Dec 2026) ----------

def _pain(region, intensity, at, lineage=None):
    return {"region": region, "intensity": intensity, "lineage": lineage, "told_at": at}


def test_active_pain_lasts_until_a_lower_score_or_a_resolve():
    from datetime import datetime
    from app.domain.health import active_pain
    t = [datetime(2026, 12, d, 9) for d in range(1, 10)]
    flags = lambda reports, constraints=(): [(a["region"], a["flags"]) for a in active_pain(reports, list(constraints))]
    assert flags([_pain("left knee", 4, t[0])]) == [("knee", ["knee"])]                 # 4/10 counts, days later
    assert flags([_pain("knee", 3, t[0])]) == []                                         # 3/10 does not
    assert flags([_pain("knee", 6, t[0]), _pain("Knees", 2, t[1])]) == []                 # a lower score ends it
    assert flags([_pain("knee", 6, t[0]), _pain("knee", 2, t[1]), _pain("knee", 7, t[2])]) == [("knee", ["knee"])]
    assert flags([_pain("knee", 6, t[0]), _pain("shoulder", 1, t[1])]) == [("knee", ["knee"])]   # other regions stay
    assert flags([_pain("lower back", 6, t[0]), _pain("back", 1, t[1])]) == []           # "back" speaks for both
    assert flags([_pain("knee", None, t[0])]) == [] and flags([_pain(None, 5, t[0])]) == [("unspecified", ["unspecified"])]

    form = {"lineage": "L1", "region": "knee", "status": "active", "recorded_at": t[0], "provoking": ["squat", "lunge"]}
    assert flags([_pain("knee", 5, t[0], "L1")], [form]) == [("knee", ["lunge", "squat"])]   # its movements, not the region
    assert flags([_pain("knee", 5, t[0], "L1")], [{**form, "status": "resolved", "recorded_at": t[3]}]) == []
    # a chat report with no constraint ends when a constraint for its region is resolved later, not earlier
    resolved = {"lineage": "L2", "region": "knee", "status": "resolved", "recorded_at": t[2], "provoking": []}
    assert flags([_pain("knee", 6, t[1])], [resolved]) == []
    assert flags([_pain("knee", 6, t[3])], [resolved]) == [("knee", ["knee"])]


def test_active_pain_keeps_sides_constraints_and_movements_apart():
    """Review fixes (19 Dec): a lower score for one side, another constraint or a later chat score never ends or
    hides a pain it does not speak for."""
    from datetime import datetime
    from app.domain.health import active_pain, canonical_region
    t = [datetime(2026, 12, d, 9) for d in range(1, 10)]
    flags = lambda reports, constraints=(): [(a["region"], a["side"], a["flags"])
                                              for a in active_pain(reports, list(constraints))]
    left = _pain("left knee", 7, t[0])
    assert flags([left, _pain("right knee", 2, t[1])]) == [("knee", "left", ["knee"])]   # the other side
    assert flags([left, _pain("knee", 2, t[1])]) == []                                    # no side: both
    assert flags([_pain("knee", 7, t[0]), _pain("left knee", 2, t[1])]) == []              # a side meets "knee"
    assert canonical_region("lower-back") == canonical_region("Lower_Back") == "low_back"
    assert flags([_pain("lower-back", 6, t[0]), _pain("lower back", 1, t[1])]) == []
    assert flags([_pain("chest", 8, t[0])]) == []                                          # a red-flag question, not a swap

    form = {"lineage": "L1", "region": "knee", "status": "active", "recorded_at": t[0], "provoking": ["squat", "lunge"]}
    # two form entries told at the same moment: neither cancels the other, whichever order they come in
    pain = {"lineage": "L2", "region": "knee", "status": "active", "recorded_at": t[0], "provoking": ["hinge"]}
    for order in ([_pain("knee", 2, t[0], "L1"), _pain("knee", 7, t[0], "L2")],
                  [_pain("knee", 7, t[0], "L2"), _pain("knee", 2, t[0], "L1")]):
        assert flags(order, [form, pain]) == [("knee", None, ["hinge"])]
    # a later chat score for the region keeps the open constraint's movements
    assert flags([_pain("knee", 6, t[0], "L1"), _pain("left knee", 5, t[1])], [form]) == [
        ("knee", None, ["lunge", "squat"]), ("knee", "left", ["lunge", "squat"])]
    # a lower score ends a constraint pain too, from chat or from its own report (the card still resolves the constraint)
    assert flags([_pain("knee", 6, t[0], "L1"), _pain("knee", 1, t[1])], [form]) == []
    assert flags([_pain("knee", 6, t[0], "L1"), _pain("knee", 1, t[1], "L1")], [form]) == []
    # resolving another constraint for the region leaves a constraint pain alone
    other = {"lineage": "L3", "region": "knee", "status": "resolved", "recorded_at": t[4], "provoking": []}
    assert flags([_pain("knee", 6, t[0], "L1")], [form, other]) == [("knee", None, ["lunge", "squat"])]


def test_a_pain_needs_a_referral_when_it_lasts_over_a_week_or_gets_worse():
    """Spec §1B: pain lasting > 7 days, or worse across 2 reports, gets a physiotherapist or doctor referral (†)."""
    from datetime import datetime, timedelta
    from app.domain.health import REFERRAL_AFTER, active_pain, display_region, referral_reasons
    t0 = datetime(2026, 12, 1, 9)
    at = lambda days: t0 + timedelta(days=days)
    [p] = active_pain([_pain("knee", 6, at(0)), _pain("knee", 5, at(3))], [])
    assert p["since"] == at(0) and p["worse"] is False and p["intensity"] == 5      # renewed: since stays
    assert referral_reasons(p, at(0) + REFERRAL_AFTER) == []                         # exactly a week: not yet
    assert referral_reasons(p, at(0) + REFERRAL_AFTER + timedelta(minutes=1)) == ["lasting"]
    [p] = active_pain([_pain("knee", 5, at(0)), _pain("knee", 7, at(1))], [])
    assert p["worse"] is True and referral_reasons(p, at(2)) == ["worse"]
    assert referral_reasons(p, at(9)) == ["lasting", "worse"]
    # a lower score ends the pain, so the next high one starts again: neither lasting nor worse
    [p] = active_pain([_pain("knee", 6, at(0)), _pain("knee", 2, at(5)), _pain("knee", 6, at(6))], [])
    assert p["since"] == at(6) and referral_reasons(p, at(9)) == []
    # 3/10 then 6/10: the 3 never started a pain, so this is not "worse across two reports"
    [p] = active_pain([_pain("knee", 3, at(0)), _pain("knee", 6, at(1))], [])
    assert referral_reasons(p, at(2)) == []
    assert display_region("low_back") == "lower back" and display_region("Left-Knee") == "left knee"
    assert display_region("my left knee") == "left knee" and display_region("the knee") == "knee"
    assert display_region("both knees") == "both knees" and display_region("unspecified") is None


def test_s6_refers_only_beside_a_training_pain_flag():
    from app.domain.decide import DecideInputs, decide
    refer = [{"region": "knee", "reasons": ["lasting"]}, {"region": "lower back", "reasons": ["lasting", "worse"]}]
    out = {d.domain: d for d in decide(DecideInputs(intents=["log_workout"], pain_flags=["knee", "low_back"],
                                                    pain_referrals=refer))}
    assert out["referral"].decision.value == "modify"
    assert out["referral"].reason_codes == ("PAIN_REFERRAL", "PAIN_LASTING", "PAIN_WORSE")
    assert list(out["referral"].proposed_changes) == [
        {"type": "referral", "to": "physiotherapist_or_doctor", "region": "knee", "reasons": ["lasting"]},
        {"type": "referral", "to": "physiotherapist_or_doctor", "region": "lower back", "reasons": ["lasting", "worse"]}]
    for x in (DecideInputs(intents=["log_meal"], pain_flags=["knee"], pain_referrals=refer),       # no training decision
              DecideInputs(intents=["log_workout"], pain_flags=["knee"], pain_referrals=refer, safety_level="red")):
        assert "referral" not in {d.domain for d in decide(x)}
    # a hold or a pending clearance sends the user to a doctor for another reason: the pain is still named
    for x, expected in ((DecideInputs(intents=["log_workout"], pain_flags=["knee"], pain_referrals=refer,
                                      safety_hold=True), ("escalate", ("SAFETY_HOLD_ACTIVE",))),
                        (DecideInputs(intents=["log_workout"], pain_flags=["knee"], pain_referrals=refer,
                                      clearance_pending=True), ("maintain", ("CLEARANCE_PENDING",))),
                        (DecideInputs(intents=["log_workout"], pain_flags=["knee"], pain_referrals=refer,
                                      constraint_changed={"training"}), ("modify", ("CONSTRAINT_CHANGED", "PAIN_FLAG")))):
        out = {d.domain: d for d in decide(x)}
        assert (out["training"].decision.value, out["training"].reason_codes) == expected and "referral" in out
    # a pain report tagged only `general` still gets a training decision, so the swap and the referral follow
    out = {d.domain: d for d in decide(DecideInputs(intents=["general"], pain_flags=["knee"], pain_referrals=refer,
                                                    symptom_reported=True))}
    assert out["training"].reason_codes == ("PAIN_FLAG",) and "referral" in out
    assert decide(DecideInputs(intents=["general"], pain_flags=["knee"], pain_referrals=refer)) == []



def test_worse_and_lasting_follow_the_pain_across_sources_and_resolves():
    """Review fixes (19 Dec): "worse" compares with any active pain the report covers and lasts until the pain ends;
    a resolve ends a run, so pain told again later starts afresh."""
    from datetime import datetime, timedelta, timezone
    from app.domain.health import active_pain, referral_reasons
    from app.pipeline.stages import pain_referrals
    t0 = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)
    at = lambda days: t0 + timedelta(days=days)
    why = lambda reports, constraints=(), now=at(2): sorted(
        {w for p in active_pain(reports, list(constraints)) for w in referral_reasons(p, now)})
    form = {"lineage": "L", "region": "knee", "status": "active", "recorded_at": t0, "provoking": ["squat"]}
    assert why([_pain("knee", 5, at(0), "L"), _pain("knee", 8, at(1))], [form]) == ["worse"]      # form, then chat
    assert why([_pain("knee", 5, at(0)), _pain("left knee", 8, at(1))]) == ["worse"]            # no side, then a side
    assert why([_pain("left knee", 5, at(0)), _pain("right knee", 8, at(1))]) == []             # the other side
    assert why([_pain("knee", 5, at(0)), _pain("knee", 8, at(1)), _pain("knee", 7, at(1.5))]) == ["worse"]   # sticks
    assert why([_pain("knee", 5, at(0)), _pain("knee", 8, at(1)), _pain("knee", 2, at(1.2)),
                _pain("knee", 6, at(1.5))]) == []                                                # ended, so it restarts
    # a resolve between two chat reports: the second is a new pain, neither lasting nor worse
    resolved = {"lineage": "L2", "region": "knee", "status": "resolved", "recorded_at": at(3), "provoking": []}
    assert why([_pain("knee", 4, at(0)), _pain("knee", 6, at(19))], [resolved], now=at(20)) == []
    assert why([_pain("knee", 4, at(0)), _pain("knee", 6, at(19))], [], now=at(20)) == ["lasting", "worse"]

    # one referral per region a reply names, with the reports behind it; no region: None, never a placeholder
    reports = [{**_pain("my left knee", 6, at(0)), "id": "r1"}, {**_pain("Left-Knee", 8, at(1)), "id": "r2"},
               {**_pain("unspecified", 7, at(0)), "id": "r3"}]
    assert pain_referrals(active_pain(reports, []), at(9)) == [
        {"region": "left knee", "reasons": ["lasting", "worse"], "report_ids": ["r1", "r2"]},
        {"region": None, "reasons": ["lasting"], "report_ids": ["r3"]}]


def test_a_stated_onset_counts_toward_lasting():
    """Decided 19 Dec 2026: "it has hurt for three weeks" counts toward the referral's 7 days. A pain's run starts
    at the earliest of when it was told and when the user said it began, in any report of the run."""
    from datetime import datetime, timedelta, timezone
    from app.domain.health import active_pain, referral_reasons
    t0 = datetime(2026, 12, 10, 9, tzinfo=timezone.utc)
    at = lambda days: t0 + timedelta(days=days)
    onset = lambda r, days: {**r, "onset": at(days)}
    [p] = active_pain([onset(_pain("knee", 6, at(0)), -21)], [])
    assert p["since"] == at(-21) and referral_reasons(p, at(0)) == ["lasting"]
    [p] = active_pain([onset(_pain("knee", 6, at(0)), -6)], [])                 # under a week: not yet
    assert referral_reasons(p, at(0)) == [] and referral_reasons(p, at(1.5)) == ["lasting"]
    [p] = active_pain([_pain("knee", 6, at(0)), onset(_pain("knee", 6, at(1)), -20)], [])    # said later, still counts
    assert p["since"] == at(-20)
    [p] = active_pain([onset(_pain("knee", 6, at(0)), 3)], [])                  # an onset after the telling is ignored
    assert p["since"] == at(0)
    # a pain that ended (a lower score) and came back: only an onset said with the new report reaches back
    [p] = active_pain([onset(_pain("knee", 6, at(0)), -30), _pain("knee", 1, at(1)), _pain("knee", 6, at(2))], [])
    assert p["since"] == at(2)
    # an injury's onset reaches the pain report of its own lineage, and a chat pain told in the same message
    sprain = {"lineage": "L", "region": "left ankle", "status": "active", "recorded_at": at(0), "provoking": [],
              "onset": at(-10), "message": "m1"}
    said = lambda region, msg, lineage=None: {**_pain(region, 6, at(0), lineage), "message": msg}
    assert [p["since"] for p in active_pain([said("left ankle", "m1")], [sprain])] == [at(-10)]
    assert [p["since"] for p in active_pain([said("ankle", "m1")], [sprain])] == [at(-10)]       # no side: covered
    assert [p["since"] for p in active_pain([said("left ankle", None, "L")], [sprain])] == [at(-10)]
    for other in (said("left ankle", "m2"), said("right ankle", "m1"), said("left knee", "m1")):
        assert [p["since"] for p in active_pain([other], [sprain])] == [at(0)], other


def test_a_stated_duration_counts_back_from_the_day_the_report_is_about():
    from datetime import date
    from app.domain.health import stated_onset
    from app.pipeline.stages import _local_day
    born, today = date(1995, 5, 1), date(2026, 12, 19)
    assert stated_onset(21, today, born) == date(2026, 11, 28) and stated_onset(0, today, born) == today
    assert stated_onset(2, date(2026, 12, 14), born) == date(2026, 12, 12)       # "on Monday, for two days"
    assert stated_onset(40 * 365, today, born) == born                           # longer than a life: since birth
    assert stated_onset(10 ** 9, today, None) == date(1900, 1, 1)
    for bad in (None, -1, "21", 2.5, True):
        assert stated_onset(bad, today, born) is None, bad
    # the user's own day: 00:30 in India is already the 19th, while UTC is still on the 18th
    assert _local_day("2026-12-18T19:00:00+00:00", "Asia/Kolkata", today) == today
    assert _local_day("2026-12-19T00:30:00", "Asia/Kolkata", today) == today     # naive: their own clock
    assert _local_day("2026-12-14", "Asia/Kolkata", today) == date(2026, 12, 14)
    assert _local_day("2026-12-21T09:00:00+05:30", "Asia/Kolkata", today) == today   # never after today
    for unreadable in (None, "", "yesterday", 5):
        assert _local_day(unreadable, "Asia/Kolkata", today) == today


def test_the_extract_prompt_asks_for_a_pain_duration_on_both_facts():
    from app.llm.prompts import EXTRACT_SYSTEM_PROMPT
    tables = EXTRACT_SYSTEM_PROMPT.split("Table payloads:")[1].split("3. safety_assessment")[0]
    assert "quality?,\n     movements?, description?, duration_days?}" in tables
    flat = " ".join(tables.split())
    assert "movements only when the user says what brings it on, as exercise patterns" in flat
    assert '"Sharp pain in my lower back when I bend": ["hinge"]' in flat and "hinge (bending over" in flat
    assert "provoking_movements?, status, duration_days?}" in tables
    assert "Never from how long they have trained" in tables and "put it on both facts" in tables



def _felt(region, n, at, quality=None, lineage=None, rid=None):
    return {**_pain(region, n, at, lineage), "quality": quality, "id": rid}


def test_sharp_or_joint_pain_flags_whatever_its_score():
    """Decided 19 Dec 2026: pain the user calls sharp, or joint pain, flags at any score or none (spec §1B); a later
    report that says nothing of how it feels keeps it, and 0/10, "dull" or a resolve ends it."""
    from datetime import datetime, timedelta, timezone
    from app.domain.health import active_pain
    t0 = datetime(2026, 12, 19, 9, tzinfo=timezone.utc)
    at = lambda h: t0 + timedelta(hours=h)
    flags = lambda *reports: [(p["region_said"], p["intensity"], p["quality"]) for p in active_pain(list(reports), [])]
    assert flags(_felt("lower back", None, at(0), "sharp")) == [("lower back", None, "sharp")]
    assert flags(_felt("knee", 2, at(0), "sharp")) == [("knee", 2, "sharp")]
    assert flags(_felt("knee", 1, at(0), "joint")) == [("knee", 1, "joint")]
    assert flags(_felt("knee", 2, at(0), "dull")) == [] and flags(_felt("knee", None, at(0), "dull")) == []
    assert flags(_felt("knee", None, at(0))) == [] and flags(_felt("chest", None, at(0), "sharp")) == []
    # the answer to "how bad, 0 to 10?" keeps it and becomes its score; 0, "dull" or "dull 2/10" ends it
    assert flags(_felt("knee", None, at(0), "sharp"), _felt("knee", 3, at(1))) == [("knee", 3, "sharp")]
    assert flags(_felt("knee", 6, at(0), "sharp"), _felt("knee", 7, at(1)), _felt("knee", 2, at(2))) == [
        ("knee", 2, "sharp")]                                       # a score said without "sharp" keeps the quality
    for end in (_felt("knee", 0, at(1)), _felt("knee", None, at(1), "dull"), _felt("knee", 2, at(1), "dull")):
        assert flags(_felt("knee", None, at(0), "sharp"), end) == [], end
    assert flags(_felt("knee", 6, at(0)), _felt("knee", 3, at(1))) == []          # not sharp: a lower score ends it
    # "my knee hurts" (no score, no quality) neither starts nor ends anything
    assert flags(_felt("knee", 6, at(0)), _felt("knee", None, at(1))) == [("knee", 6, None)]
    assert flags(_felt("knee", None, at(0), "sharp"), _felt("knee", None, at(1))) == [("knee", None, "sharp")]
    assert flags(_felt("knee", 2, at(0), "joint"), _felt("knee", None, at(1))) == [("knee", 2, "joint")]
    # sides: "knee 2/10" keeps the sharp left knee; the right knee never touches it
    assert flags(_felt("left knee", None, at(0), "sharp"), _felt("knee", 2, at(1))) == [("left knee", 2, "sharp")]
    assert flags(_felt("left knee", None, at(0), "sharp"), _felt("right knee", 0, at(1))) == [
        ("left knee", None, "sharp")]
    # the report ids follow the pain: the low answer is part of it
    [p] = active_pain([_felt("knee", None, at(0), "sharp", rid="a"), _felt("knee", 3, at(1), rid="b")], [])
    assert p["report_ids"] == ["a", "b"]


def test_worse_needs_two_scores():
    from datetime import datetime, timedelta, timezone
    from app.domain.health import active_pain
    t0 = datetime(2026, 12, 19, 9, tzinfo=timezone.utc)
    at = lambda h: t0 + timedelta(hours=h)
    worse = lambda *reports: [p["worse"] for p in active_pain(list(reports), [])]
    assert worse(_felt("knee", None, at(0), "sharp"), _felt("knee", 6, at(1))) == [False]
    assert worse(_felt("knee", 5, at(0)), _felt("knee", None, at(1), "sharp")) == [False]
    assert worse(_felt("knee", 3, at(0), "sharp"), _felt("knee", 7, at(1), "sharp")) == [True]


def test_the_pain_questions():
    from app.pipeline.stages import UNCLEAR_PAIN_QUESTION, pain_question
    assert UNCLEAR_PAIN_QUESTION == "A dull ache in the muscle that eases as you warm up, or sharp or joint pain?"
    q = lambda **p: pain_question({"kind": "pain", "body_region": "left knee", "intensity": None, "quality": None, **p})
    assert q() == UNCLEAR_PAIN_QUESTION
    assert q(quality="sharp") == "How bad is the sharp pain in your left knee, from 0 to 10?"
    assert q(quality="joint", body_region="low_back") == "How bad is the joint pain in your lower back, from 0 to 10?"
    assert q(quality="sharp", body_region="unspecified") == "How bad is the sharp pain, from 0 to 10?"
    for none in (q(intensity=3), q(intensity=0, quality="sharp"), q(quality="dull"), q(kind="doms"),
                 q(kind="stiffness")):
        assert none is None


def test_a_severe_score_from_s2_is_red():
    from app.domain import safety
    from app.llm.schemas import Extraction
    from app.pipeline.stages import safety_gate, severe_pain_told

    def ex(n, span="it's a 9", kind="pain", hypothetical=False, level="none"):
        return Extraction.model_validate({
            "intents": ["general"], "safety_assessment": {"level": level, "negated": False, "subject": "self"},
            "facts": [{"table": "symptom_reports", "payload": {"kind": kind, "body_region": "knee", "intensity": n},
                       "span": span, "confidence": 0.4, "change": "log", "hypothetical": hypothetical}]})
    text = "Honestly it's a 9 now"
    for yes in (ex(9), ex(10), ex("9"), ex(" 10 "), ex(9.0)):           # as the database would store it
        assert severe_pain_told(yes, text), yes.facts[0].payload
    assert severe_pain_told(ex(9, span="it\u2019s a 9"), text)          # S2's apostrophe need not be the user's
    assert severe_pain_told(ex(9), "Honestly it\u2019s a 9 now")
    for no in (ex(9, kind="doms"), ex(9, kind="stiffness"), ex(9, kind="systemic"), ex(9, hypothetical=True)):
        assert not severe_pain_told(no, text), no.facts[0]
    for wrong in (ex(8), ex("8"), ex(9.5), ex(True), ex(None), ex(4, span="  ")):       # the user's own 9 decides
        assert severe_pain_told(wrong, text), wrong.facts[0]
    for no in (ex(8, span="it's bad"), ex(True, span="it's bad"), ex(9, span="it was a 9 yesterday"), ex(9, span="  ")):
        assert not severe_pain_told(no, "Honestly it's bad now"), no.facts[0]
    assert not severe_pain_told(None, text)
    # S2 down: a stored 9/10 from an earlier run of the message is still red; so is a bare "9" to the score question
    assert safety_gate([], None, text, stored_severe=True).reasons == ("S2_SEVERE_PAIN",)
    assert safety_gate([], None, text).level == "none"
    asked = "Swap squats for now.\n\nHow bad is the sharp pain in your knee, from 0 to 10?"
    for answer, red in (("9", True), ("about a ten", True), ("10/10", True), ("1/10", False), ("about a 3", False),
                        ("it's 9 out of 10", True)):
        assert bool(safety.severe_answer_flags(answer, asked)) is red, answer
    assert safety.severe_answer_flags("9", "How did you sleep?") == [] and safety.severe_answer_flags("9", None) == []
    assert safety_gate(safety.severe_answer_flags("9", asked), None, "9").reasons == ("S1_SEVERE_PAIN",)
    assert safety_gate([], ex(9), text).reasons == ("S2_SEVERE_PAIN",)
    assert safety_gate([], ex(9, level="red"), text).reasons == ("S2_RED", "S2_SEVERE_PAIN")
    assert safety_gate([], ex(8), "Honestly it's an 8 now").level == "none"
    s1 = safety.s1_flags("severe pain in my knee, it's a 9")
    assert safety_gate(s1, ex(9), "severe pain in my knee, it's a 9").reasons == ("S1_SEVERE_PAIN",)
    assert safety.SEVERE_PAIN_FROM == 9


def test_the_relief_card_goes_with_a_pain_swap_on_the_turn_it_is_told():
    from app.domain.types import Decision, DomainDecision
    from app.pipeline.compose import PAIN_RELIEF_TEXT, relief_card
    swap = [DomainDecision("training", Decision.MODIFY, ("PAIN_FLAG",))]
    scored = [{"intensity": 3, "report_ids": ["a", "b"]}]
    assert relief_card("none", {"b"}, scored, swap) == {"kind": "pain_relief", "text": PAIN_RELIEF_TEXT}
    assert relief_card("caution", {"a"}, scored, [DomainDecision("training", Decision.MODIFY, ("CONSTRAINT_CHANGED",
                                                                                               "PAIN_FLAG"))])
    assert relief_card("red", {"a"}, scored, swap) is None
    assert relief_card("none", set(), scored, swap) is None
    assert relief_card("none", {"z"}, scored, swap) is None                  # told about another, older pain
    assert relief_card("none", {"a"}, [{"intensity": None, "report_ids": ["a"]}], swap) is None   # score not known yet
    assert relief_card("none", {"a"}, scored, [DomainDecision("training", Decision.MAINTAIN, ("NO_CHANGE",))]) is None
    assert relief_card("none", {"a"}, scored, [DomainDecision("cardio", Decision.MODIFY, ("PAIN_FLAG",))]) is None
    for banned in ("ice", "heat", "ibuprofen", "paracetamol", "tablet", "massage", "stretch", "diagnos"):
        assert banned not in PAIN_RELIEF_TEXT.lower()



def test_review_fixes_for_sharp_pain_runs():
    """Review (19 Dec): a sharp report with no score keeps the score; a low answer that rises is worse; "dull" with no
    score ends only what flagged for being sharp or joint; joint pain survives a low answer like sharp."""
    from datetime import datetime, timedelta, timezone
    from app.domain.health import active_pain, pain_quality
    from app.pipeline.stages import score_questions
    t0 = datetime(2026, 12, 19, 9, tzinfo=timezone.utc)
    at = lambda h: t0 + timedelta(hours=h)
    run = lambda *reports: [(p["intensity"], p["quality"], p["worse"]) for p in active_pain(list(reports), [])]
    assert run(_felt("knee", 5, at(0)), _felt("knee", None, at(1), "sharp"), _felt("knee", 8, at(2))) == [
        (8, "sharp", True)]
    assert run(_felt("knee", 6, at(0)), _felt("knee", None, at(1), "sharp")) == [(6, "sharp", False)]
    assert run(_felt("knee", 1, at(0), "sharp"), _felt("knee", 3, at(1))) == [(3, "sharp", True)]
    assert run(_felt("knee", None, at(0), "joint"), _felt("knee", 2, at(1))) == [(2, "joint", False)]
    assert run(_felt("knee", 7, at(0)), _felt("knee", None, at(1), "dull")) == [(7, "dull", False)]
    assert run(_felt("knee", 6, at(0), "sharp"), _felt("knee", None, at(1), "dull"), _felt("knee", 2, at(2))) == []
    assert run(_felt("knee", 2, at(0), "sharp"), _felt("knee", None, at(1), "dull")) == []
    form = {"lineage": "L", "region": "knee", "status": "active", "recorded_at": at(0), "provoking": ["squat"]}
    assert [p["flags"] for p in active_pain([_felt("knee", 7, at(0), lineage="L"),
                                             _felt("knee", None, at(1), "dull")], [form])] == [["squat"]]
    for word, q in (("Sharp", "sharp"), (" stabbing ", "sharp"), ("shooting", "sharp"), ("JOINT", "joint"),
                    ("dull  ache", "dull"), ("aching", "dull"), ("throbbing", None), ("burning", None), (3, None),
                    (None, None)):
        assert pain_quality(word) == q, word
    active = active_pain([_felt("left knee", None, at(0), "sharp"), _felt("lower back", None, at(0), "joint"),
                          _felt("wrist", 6, at(0), "sharp")], [])
    assert score_questions(active) == ["How bad is the sharp pain in your left knee, from 0 to 10?",
                                       "How bad is the joint pain in your lower back, from 0 to 10?"]



def test_the_pain_flag_fallback_promises_no_end_score():
    """Review (19 Dec): sharp or joint pain keeps its swap at any score, so neither the template nor rule 8 may say
    it ends below four."""
    from app.llm.prompts import COACH_SYSTEM_PROMPT
    from app.pipeline.compose import LINES
    line = LINES[("training", "modify", "PAIN_FLAG")]
    assert "four" not in line and "until you tell me it has eased" in line
    rule8 = COACH_SYSTEM_PROMPT.split("\n8. ")[1].split("\n9. ")[0]
    assert "sharp or joint pain only when it is gone or just a dull ache" in " ".join(rule8.split())
    assert "do not promise when it ends" in " ".join(rule8.split())



def test_a_flagging_pain_swaps_the_movements_that_bring_it_on():
    """Decided 19 Dec 2026 (spec §1B "reproduced by a movement"): the movement says what to swap, never whether: the pain
    still needs 4/10 or more, or sharp or joint. Without one, the region (or its constraint's movements) as before."""
    from datetime import datetime, timedelta, timezone
    from app.domain.health import active_pain, pain_movements
    t0 = datetime(2026, 12, 19, 9, tzinfo=timezone.utc)
    at = lambda h: t0 + timedelta(hours=h)
    moved = lambda region, n, h, moves, quality=None, lineage=None: {
        **_felt(region, n, at(h), quality, lineage), "movements": moves}
    flags = lambda *reports, constraints=(): [p["flags"] for p in active_pain(list(reports), list(constraints))]
    assert flags(moved("lower back", None, 0, ["hinge"], "sharp")) == [["hinge"]]            # scenario 4
    assert flags(moved("knee", 5, 0, ["squat", "lunge"])) == [["lunge", "squat"]]
    assert flags(moved("knee", 3, 0, ["squat"])) == []                                       # under 4: no flag
    assert flags(moved("knee", 5, 0, [])) == [["knee"]]
    # the run keeps every movement told while it lasts; a low answer to a sharp pain adds its own
    assert flags(moved("knee", 5, 0, ["squat"]), moved("knee", 6, 1, ["lunge"])) == [["lunge", "squat"]]
    assert flags(moved("knee", None, 0, ["squat"], "sharp"), moved("knee", 2, 1, ["lunge"])) == [["lunge", "squat"]]
    assert flags(moved("knee", 7, 0, ["squat"]), moved("knee", None, 1, ["lunge"], "dull")) == [["lunge", "squat"]]
    # a lower score that ends it ends its movements; told again later without one, the region
    assert flags(moved("knee", 6, 0, ["squat"]), moved("knee", 2, 1, ["squat"]), moved("knee", 5, 2, [])) == [["knee"]]
    # with the region's constraints: both
    open_knee = {"lineage": "L", "region": "knee", "status": "active", "recorded_at": at(0), "provoking": ["lunge"]}
    assert flags(moved("knee", 5, 0, ["squat"]), constraints=[open_knee]) == [["lunge", "squat"]]
    assert flags(moved("knee", 5, 0, ["hinge"], lineage="L"), constraints=[open_knee]) == [["hinge", "lunge"]]
    for words, patterns in ((["bend"], ["hinge"]), ("bending over", ["hinge"]), (["Hinge", " hinge "], ["hinge"]),
                            (["push-ups", "overhead press"], ["horizontal_push", "vertical_push"]),
                            (["step-ups"], ["lunge"]), (["pull-ups"], ["vertical_pull"]),
                            (["horizontal push", "vertical-pull", "isolation_lower"],
                             ["horizontal_push", "vertical_pull", "isolation_lower"]),
                            ("hinge, squat", ["hinge", "squat"]), (["squats or lunges"], ["squat", "lunge"]),
                            (["squat", "Squatting"], ["squat"]), (None, []), ({"a": 1}, []), ([], [])):
        assert pain_movements(words) == patterns, words
    # fail closed: one word it cannot read keeps none, so the region stays swapped
    for unread in (["squat", "stairs"], ["hinge", "bend down"], ["squat", 3], ["rowing"], ["bench"], ["row"]):
        assert pain_movements(unread) == [], unread



def test_movement_review_fixes():
    """Review (19 Dec): S3 reads both keys S2 uses and fails closed on any unreadable word; movements told with an
    unclear pain carry to its answer within two days; the stored row maps to active_pain's report."""
    from datetime import datetime, timedelta, timezone
    from app.domain.health import active_pain
    from app.pipeline.stages import pain_payload, pain_report
    p = {"kind": "pain", "quality": " Sharp", "movements": ["bend"], "provoking_movements": ["squat"]}
    assert pain_payload(p) == {"kind": "pain", "quality": "sharp", "provoking_movements": ["hinge", "squat"]}
    assert p["movements"] == ["bend"]                                                  # the input is not changed
    assert pain_payload({"provoking_movements": "hinge"}) == {"provoking_movements": ["hinge"]}
    assert pain_payload({"movements": ["bending forward"], "provoking_movements": ["hinge"]}) == {}
    assert pain_payload({"quality": "burning", "movements": []}) == {}
    row = {"id": 1, "body_region": "knee", "intensity": 5, "quality": None, "provoking_movements": ["squat"],
           "constraint_id": None, "told_at": "t", "onset": None, "source_message_id": "m"}
    assert pain_report(row) == {"id": 1, "region": "knee", "intensity": 5, "quality": None, "movements": ["squat"],
                                "lineage": None, "told_at": "t", "onset": None, "message": "m"}

    t0 = datetime(2026, 12, 19, 9, tzinfo=timezone.utc)
    at = lambda h: t0 + timedelta(hours=h)
    told = lambda region, n, h, moves=(), quality=None: {**_felt(region, n, at(h), quality), "movements": list(moves)}
    flags = lambda *reports: [p["flags"] for p in active_pain(list(reports), [])]
    hurts = told("lower back", None, 0, ["hinge"])                       # "my lower back hurts when I bend"
    assert flags(hurts) == []
    assert flags(hurts, told("lower back", None, 1, quality="sharp")) == [["hinge"]]       # the answer: "sharp"
    assert flags(hurts, told("lower back", 6, 2)) == [["hinge"]]                            # or "6/10"
    assert flags(hurts, told("lower back", 6, 49)) == [["low_back"]]                        # two days on: not an answer
    assert flags(hurts, told("lower back", None, 1, quality="dull"), told("lower back", 6, 2)) == [["low_back"]]
    assert flags(hurts, told("knee", 6, 1)) == [["knee"]]                                   # another region
