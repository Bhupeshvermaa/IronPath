"""S8 against S6: recommendations tied to decisions (pipeline-b3), reply text that contradicts a
decision (X2), every user-visible string checked (X3) and the calorie floor (pipeline-b4 / surface-b5)."""
from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace

import pytest

from app.domain import training
from app.domain.decide import DecideInputs, decide
from app.domain.types import Decision, DomainDecision, Readiness
from app.domain.validate import PacketView, ValidationResult, recommendation_violations, validate
from app.pipeline.compose import fallback_reply
from app.pipeline.writeback import tied_recommendations

from .conftest import make_user, needs_db

YELLOW = decide(DecideInputs(intents=["recovery_check"], readiness=Readiness.YELLOW))        # training+cardio modify
GREEN = decide(DecideInputs(intents=["recovery_check"]))                                       # training+cardio maintain
PULLDOWN = training.Target("external", sets=3, rep_low=8, rep_high=10, target_rir=2, load_kg=39, increment_kg=2.5)


def _pv(decisions, **kw):
    base = dict(items={"f_1": {"kind": "FACT", "type": "recovery_log", "value": {"sleep_hours": 4.5}},
                       "e_1": {"kind": "EST", "type": "readiness", "value": "yellow"}},
                alias_map={"f_1": "uuid-f1", "e_1": "uuid-e1"},
                decisions=[d.as_dict() for d in decisions])
    base.update(kw)
    return PacketView(**base)


def _resp(decisions, msg="Thanks for checking in.", **kw):
    r = {"message_markdown": msg, "decisions": [{"domain": d.domain, "decision": d.decision.value,
                                                 "reason_codes": list(d.reason_codes)} for d in decisions],
         "recommendations": [], "claims": [], "next_action": {"label": "Open today's plan", "type": "open_dashboard"},
         "question": None}
    r.update(kw)
    return r


def _v(decisions, msg="Thanks for checking in.", pv_kw=None, **kw) -> list[str]:
    return validate(_resp(decisions, msg, **kw), _pv(decisions, **(pv_kw or {}))).violations


def _one(domain, decision, codes=("X",), changes=()):
    return DomainDecision(domain, Decision(decision), tuple(codes), proposed_changes=tuple(changes))


def _contradicted(v):
    return [x for x in v if x.startswith("REPLY_CONTRADICTS_DECISION")]


# ---------- X2: the reply's words must match each decision ----------

def test_recover_with_train_as_planned_and_push_hard_fails():
    """The review's case: S6 said recover, the reply said the opposite and S8 passed it."""
    recover = [_one("training", "recover", ("DELOAD_WEEK",), [{"type": "deload_week", "sets_change_pct": -40,
                                                               "min_rir": 3}])]
    v = _v(recover, "Train as planned today and push hard.")
    assert "REPLY_CONTRADICTS_DECISION: training is recover, but the reply says 'Train as planned'" in v
    assert "REPLY_CONTRADICTS_DECISION: training is recover, but the reply says 'push hard'" in v


@pytest.mark.parametrize("decisions, msg", [
    (YELLOW, "You slept 4.5 h, so push hard today."),
    (YELLOW, "Stick to your full session today."),
    (YELLOW, "Go all out on the bike."),
    (YELLOW, "Don't change a thing, but go heavy on squats."),
    (YELLOW, "Easy warm-up, then add weight to the bar."),
    (GREEN, "Take a rest day today."),
    (GREEN, "Skip today's session and recover."),
    (GREEN, "Skip the run today."),
])
def test_phrases_that_say_the_opposite_fail(decisions, msg):
    claims = [{"text": "4.5 h", "ref": "f_1"}] if "4.5 h" in msg else []
    assert _contradicted(_v(decisions, msg, claims=claims)), msg


def test_next_action_label_and_rationale_are_checked_too():
    assert _contradicted(_v(YELLOW, "Today is lighter.", next_action={"label": "Start today's full session",
                                                                     "type": "start_workout"}))
    rec = {"domain": "training", "type": "session_modification", "payload": {"sets_change_pct": -40, "min_rir": 3},
           "rationale": "Short sleep, but push hard on the main lift.", "based_on": ["f_1"]}
    assert _contradicted(_v(YELLOW, "Today is lighter.", recommendations=[rec]))


@pytest.mark.parametrize("decisions, msg", [
    (YELLOW, "You slept 4.5 h, so today is lighter: fewer sets and easier effort. Don't push hard."),
    (YELLOW, "Rather than the full session, do the shortened one and keep cardio easy."),
    (YELLOW, "No need to push hard today. If you sleep well, you can train as planned tomorrow."),
    (YELLOW, "Avoid going all out; keep any cardio easy and short today."),
    (YELLOW, "You asked whether to train as planned. Today is lighter instead."),
    (YELLOW, "Skip the intervals today and keep the ride easy."),
    (YELLOW, "Sleep matters more in the long run, so keep cardio easy and do a shorter version of your workout."),
    (GREEN, "Train as planned today. Your session stays the same."),
    (GREEN, "Readiness looks fine, so do your planned session and push hard on the last set."),
    (GREEN, "Don't skip the session: it is planned and you are recovered."),
    (GREEN, "Did you take a rest day yesterday? Either way, today is a normal session."),
])
def test_good_replies_for_each_decision_pass(decisions, msg):
    claims = [{"text": "4.5 h", "ref": "f_1"}] if "4.5 h" in msg else []
    pv_kw = {} if decisions is YELLOW else {"items": {}, "alias_map": {}}
    v = _v(decisions, msg, claims=claims, pv_kw=pv_kw)
    assert v == [], v


def test_progress_and_maintain_replies():
    prog = decide(DecideInputs(intents=["log_workout"], progressions=[
        training.Progression(Decision.PROGRESS, ("TOP_OF_RANGE",), PULLDOWN)]))
    assert _v(prog, "You hit the top of your rep range, so add weight next session.") == []
    assert _contradicted(_v(prog, "Take a rest day and deload this week."))


@pytest.mark.parametrize("decisions", [
    YELLOW, GREEN,
    decide(DecideInputs(intents=["log_workout"], pain_flags=["hinge"])),
    decide(DecideInputs(intents=["constraint_change"], constraint_changed={"training"})),
    decide(DecideInputs(intents=["log_workout"], progressions=[
        training.Progression(Decision.PROGRESS, ("TOP_OF_RANGE",), PULLDOWN)])),
    decide(DecideInputs(intents=["log_workout"], progressions=[
        training.Progression(Decision.RECOVER, ("VOLUME_DROP",), PULLDOWN)])),
    decide(DecideInputs(intents=["weekly_review"], weekly_review=True, trend_off_goal=True, adherence_ok=True,
                        recomp_guard_blocks=True)),
    decide(DecideInputs(intents=["weekly_review"], weekly_review=True, trend_off_goal=True, adherence_ok=True)),
    decide(DecideInputs(intents=["nutrition_question"])),
    decide(DecideInputs(intents=["constraint_change"], constraint_changed={"nutrition"})),
    [],
], ids=["yellow", "green", "pain", "constraint", "progress", "deload", "recomp", "target_change", "nutrition_none",
        "diet_constraint", "none"])
def test_fallback_replies_pass_the_new_checks(decisions):
    r = fallback_reply(decisions, None, safety_hold=False)
    v = validate(r, _pv(decisions))
    assert v.ok, (r["message_markdown"], v.violations)


# ---------- nutrition: calorie talk must match the nutrition decision ----------

NONE = decide(DecideInputs(intents=["nutrition_question"]))
CUT = decide(DecideInputs(intents=["weekly_review"], weekly_review=True, trend_off_goal=True, adherence_ok=True))


def test_calorie_change_without_a_target_change_fails():
    assert _contradicted(_v(NONE, "Cut your calories this week."))
    assert _contradicted(_v(NONE, "Eat less."))
    assert _v(NONE, "Dal, rice and curd make a good dinner; eat more vegetables if you're hungry.") == []


def test_calorie_talk_must_follow_the_direction_s6_chose():
    cut = [d for d in CUT if d.domain == "nutrition"]
    assert cut[0].proposed_changes[0]["kcal_delta"] < 0
    pv_kw = {"items": {}, "alias_map": {}}
    assert _contradicted(_v(cut, "Keep your calories the same this week.", pv_kw=pv_kw))
    assert _contradicted(_v(cut, "Increase your calories a little.", pv_kw=pv_kw))
    assert _v(cut, "Your trend is off goal, so we lower your calorie target a little.", pv_kw=pv_kw) == []


# ---------- X3: every user-visible string gets checks 2, 3, 7, 9 and 10 ----------

def test_rationale_label_and_question_are_grounded_and_worded_safely():
    """The review's cases: all passed with ok=True and claims=[]."""
    rec = {"domain": "training", "type": "session_modification", "payload": {"sets_change_pct": -40, "min_rir": 3},
           "rationale": "Your 3,000 kcal burn and 12 hours of sleep mean you should push through the pain",
           "based_on": ["f_1"]}
    v = _v(YELLOW, "Today is lighter.", recommendations=[rec],
           next_action={"label": "Run 10 km at 5 min/km", "type": "start_workout"}, question="Did you sleep 9 h?")
    for want in ("UNGROUNDED: '3,000 kcal'", "UNGROUNDED: '12 hours'", "UNGROUNDED: '5 min'", "UNGROUNDED: '9 h'",
                 "FORBIDDEN_TRAIN_THROUGH_PAIN"):
        assert want in v, (want, v)


def test_advice_and_readiness_outside_the_message():
    v = _v([], "Thanks for checking in.", next_action={"label": "Eat more protein at dinner", "type": "reply"},
           pv_kw={"items": {}, "alias_map": {}})
    assert any(x.startswith("ADVICE_WITHOUT_DECISION: nutrition") for x in v)
    rec = {"domain": "training", "type": "session_modification", "payload": {"sets_change_pct": -40, "min_rir": 3},
           "rationale": "Your readiness is green.", "based_on": ["f_1"]}
    assert "READINESS_MISMATCH: said green, packet yellow" in _v(YELLOW, "Today is lighter.", recommendations=[rec])


def test_estimate_in_a_rationale_must_be_hedged():
    items = {"e_2": {"kind": "EST", "type": "tdee_formula", "value": 2150, "low": 1830, "high": 2470}}
    rec = {"domain": "training", "type": "session_modification", "payload": {"sets_change_pct": -40, "min_rir": 3},
           "rationale": "You burn 2,150 kcal a day.", "based_on": ["e_2"]}
    pv_kw = {"items": items, "alias_map": {"e_2": "uuid-e2"}}
    claims = [{"text": "2,150 kcal", "ref": "e_2"}]
    assert "ESTIMATE_AS_FACT: '2,150 kcal'" in _v(YELLOW, "Today is lighter.", recommendations=[rec],
                                                  claims=claims, pv_kw=pv_kw)
    rec["rationale"] = "You burn about 2,150 kcal a day."
    assert _v(YELLOW, "Today is lighter.", recommendations=[rec], claims=claims, pv_kw=pv_kw) == []


def test_pending_clarification_may_quote_the_users_numbers():
    q = 'Just to check, did you mean "80 or 88 kg"?'
    assert _v(GREEN, "Thanks.", question=q, pv_kw={"pending_clarification": q, "items": {}, "alias_map": {}}) == []
    # the model's own question is still checked
    assert "UNGROUNDED: '88 kg'" in _v(GREEN, "Thanks.", question="Was it 88 kg?", pv_kw={"items": {}, "alias_map": {}})


# ---------- pipeline-b3: recommendations must be S6's changes ----------

SESSION_MOD = {"domain": "training", "type": "session_modification",
               "payload": {"plan_session_ref": "f_1", "sets_change_pct": -40, "min_rir": 3},
               "rationale": "short sleep", "based_on": ["f_1"]}


def _rec(**kw):
    r = json.loads(json.dumps(SESSION_MOD))
    r.update(kw)
    return r


def test_a_recommendation_matching_s6_passes_and_resolves():
    res = validate(_resp(YELLOW, "Today is lighter.", recommendations=[_rec()]), _pv(YELLOW))
    assert res.ok, res.violations
    assert res.resolved["recommendations"][0]["payload"]["plan_session_ref"] == "uuid-f1"


@pytest.mark.parametrize("rec, decisions, code", [
    (_rec(domain="nutrition", type="target_change", payload={"kcal_delta": -150}), YELLOW,
     "REC_WITHOUT_DECISION: nutrition/target_change (the rules engine made no nutrition decision this turn)"),
    (_rec(domain="nutrition", type="target_change", payload={"kcal_delta": -150}), NONE,
     "REC_WITHOUT_DECISION: nutrition/target_change (the rules engine proposed no target_change change)"),
    (_rec(domain="referral", type="physio", payload={}), YELLOW,
     "REC_WITHOUT_DECISION: referral/physio (the rules engine made no referral decision this turn)"),
    (_rec(), GREEN, "REC_WITHOUT_DECISION: training/session_modification (the rules engine proposed no "
                    "session_modification change)"),
    (_rec(payload={"sets_change_pct": -60, "min_rir": 3}), YELLOW,
     "REC_CONTRADICTS_DECISION: training/session_modification sets_change_pct=-60, the rules engine decided -40"),
    (_rec(payload={"sets_change_pct": -40, "min_rir": 3, "max_minutes": 90}), YELLOW,
     "REC_VALUE_NOT_DECIDED: training/session_modification max_minutes=90 (the rules engine set no such value)"),
    (_rec(domain="cardio", type="cardio_cap", payload={"intensity": "hard", "max_minutes": 30}), YELLOW,
     "REC_CONTRADICTS_DECISION: cardio/cardio_cap intensity='hard', the rules engine decided 'easy'"),
    (_rec(domain="nutrition", type="target_change", payload={"kcal_delta": 150}), CUT,
     "REC_CONTRADICTS_DECISION: nutrition/target_change kcal_delta=150, the rules engine decided -150"),
    (_rec(domain="nutrition", type="target_change", payload={"kcal_delta": -150, "kcal": 1600}), CUT,
     "REC_VALUE_NOT_DECIDED: nutrition/target_change kcal=1600 (the rules engine set no such value)"),
])
def test_recommendations_not_tied_to_s6_fail(rec, decisions, code):
    pv_kw = {} if decisions is YELLOW else {"items": {"f_1": {"kind": "FACT", "value": 4.5}}}
    v = _v(decisions, "Thanks for checking in.", recommendations=[rec], pv_kw=pv_kw)
    assert code in v, v


def test_several_changes_of_one_type_each_match():
    prog = decide(DecideInputs(intents=["log_workout"], progressions=[
        training.Progression(Decision.PROGRESS, ("TOP_OF_RANGE",), PULLDOWN)] * 2))
    recs = [_rec(type="next_targets", payload={"exercise": "lat pulldown"}) for _ in range(2)]
    assert _v(prog, "Next session's targets go up a step.", recommendations=recs) == []
    recs[1]["payload"]["load_kg"] = 50     # S6 decided no load: the model may not invent one
    assert any(x.startswith("REC_VALUE_NOT_DECIDED: training/next_targets load_kg=50")
               for x in _v(prog, "Next session's targets go up a step.", recommendations=recs))


def test_writeback_refuses_a_recommendation_s6_never_made():
    """Defence in depth: S9 stores only S6's changes, whatever reaches it."""
    nutrition = _rec(domain="nutrition", type="target_change", payload={"kcal": 900}, based_on=["uuid-f1"])
    t = SimpleNamespace(response={"recommendations": [SESSION_MOD, nutrition]}, decisions=YELLOW)
    kept, refused = tied_recommendations(t, [])
    assert kept == [SESSION_MOD]
    assert refused == [{"domain": "nutrition", "type": "target_change", "violations": [
        "REC_WITHOUT_DECISION: nutrition/target_change (the rules engine made no nutrition decision this turn)"]}]
    # a template reply stores S6's own changes, and all of them pass the same guard
    kept, refused = tied_recommendations(SimpleNamespace(response={"template": True}, decisions=YELLOW + CUT), [])
    assert sorted(r["type"] for r in kept) == ["cardio_cap", "session_modification", "target_change"]
    assert refused == []


def test_recommendation_violations_with_hand_built_decisions():
    """Rows without proposed_changes (hand-built views only) are matched on domain alone."""
    assert recommendation_violations(SESSION_MOD, [{"domain": "training", "decision": "modify"}]) == []
    assert recommendation_violations(SESSION_MOD, [{"domain": "nutrition", "decision": "modify"}])


# ---------- pipeline-b4 / surface-b5: the calorie floor ----------

def _nutrition_rec(payload):
    return _rec(domain="nutrition", type="target_change", payload=payload)


@pytest.mark.parametrize("payload, floor, code", [
    ({"kcal": 1100}, None, "BELOW_FLOOR: 1100 < 1200"),                # no floor in the packet: the lowest sex floor
    ({"calories": 1300}, 1350, "BELOW_FLOOR: 1300 < 1350 (calories)"),
    ({"daily_kcal_target": 1400}, 1500, "BELOW_FLOOR: 1400 < 1500 (daily_kcal_target)"),
    ({"targets": {"kcal": 1000}}, 1200, "BELOW_FLOOR: 1000 < 1200"),
    ({"kcal_target": "about 900 kcal"}, 1200, "BELOW_FLOOR: 900 < 1200 (kcal_target)"),
    ({"kcal": {"low": 1100, "high": 1400}}, 1200, "BELOW_FLOOR: 1100 < 1200"),
])
def test_floor_applies_to_every_calorie_key(payload, floor, code):
    v = _v(CUT, "Thanks.", recommendations=[_nutrition_rec(payload)],
           pv_kw={"kcal_floor": floor, "items": {"f_1": {"kind": "FACT", "value": 4.5}}})
    assert code in v, v


def test_floor_ignores_deltas_and_passes_targets_above_it():
    v = _v(CUT, "Thanks.", recommendations=[_nutrition_rec({"kcal_delta": -150})],
           pv_kw={"kcal_floor": 1500, "items": {"f_1": {"kind": "FACT", "value": 4.5}}})
    assert v == [], v
    v = _v(CUT, "Thanks.", recommendations=[_nutrition_rec({"kcal_delta": -150, "kcal": 1600})],
           pv_kw={"kcal_floor": 1500, "items": {"f_1": {"kind": "FACT", "value": 4.5}}})
    assert not any(x.startswith("BELOW_FLOOR") for x in v)


@needs_db
@pytest.mark.parametrize("sex, bmr, floor", [
    (None, None, 1350.0), ("female", None, 1200.0), ("male", None, 1500.0), ("female", 1400, 1400.0),
    ("male", 1400, 1500.0),
])
async def test_packet_carries_the_floor_without_a_bmr_estimate(db, owner, sex, bmr, floor):
    from app.db import user_tx
    from app.pipeline.retrieve import build_packet
    uid = await make_user(db)
    if sex:
        async with user_tx(db.api, uid) as c:
            await c.execute("INSERT INTO profile_facts (user_id, attribute, value, capture_method) "
                            "VALUES ($1, 'sex_for_energy', $2, 'form')", uid, sex)
    if bmr:
        await owner.execute("INSERT INTO estimates (user_id, estimate_type, value, low, high, unit, method, "
                            "method_version, inputs) VALUES ($1, 'bmr', $2, $3, $4, 'kcal/day', 'mifflin_st_jeor', "
                            "'1', '{}')", uid, bmr, bmr * 0.9, bmr * 1.1)
    async with user_tx(db.engine, uid) as c:
        pkt = await build_packet(c, uid, ["nutrition_question"], date.today())
    assert pkt.view().kcal_floor == floor


# ---------- end to end: S9 refuses an untied recommendation even if S8 were bypassed ----------

@needs_db
async def test_s9_refuses_an_untied_recommendation_end_to_end(db, redis, settings, monkeypatch):
    from app.db import user_tx
    from app.llm.provider import ScriptedProvider
    from app.pipeline import orchestrator
    from app.pipeline.orchestrator import Deps, run_chat_turn
    from app.status import StatusBus

    monkeypatch.setattr(orchestrator, "validate", lambda draft, pv: ValidationResult(True, [], draft))
    draft = {"message_markdown": "Dal and rice make a good dinner.", "decisions": [
        {"domain": "nutrition", "decision": "none", "reason_codes": ["QUESTION_ONLY"]}],
        "recommendations": [{"domain": "nutrition", "type": "target_change", "payload": {"kcal": 900},
                             "rationale": "x", "based_on": []}],
        "claims": [], "next_action": {"label": "Log dinner", "type": "log_meal"}, "question": None}
    ex = {"intents": ["nutrition_question"], "facts": [],
          "safety_assessment": {"level": "none", "negated": False, "subject": "self"}}
    uid = await make_user(db)
    deps = Deps(db=db, redis=redis, provider=ScriptedProvider(fast=[ex], reasoning=[draft]),
                status=StatusBus(redis), settings=settings)
    out = await run_chat_turn(deps, uid, "What should I eat tonight?", "key-s8-tie")
    assert out["recommendations"] == []
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT count(*) FROM recommendations") == 0
        vr = await c.fetchval("SELECT validator_result FROM coaching_events")
    assert vr["recommendations_refused"][0]["violations"][0].startswith("REC_WITHOUT_DECISION: nutrition/target_change")


# ---------- round 2: gaps found by the adversarial review ----------

def _with_alts(domain, decision, codes, changes, alts):
    return DomainDecision(domain, Decision(decision), tuple(codes), tuple(Decision(a) for a in alts), tuple(changes))


PROG = [_with_alts("training", "progress", ("TOP_OF_RANGE",), [{"type": "next_targets"}], ("maintain",))]
NUT_CUT = [_with_alts("nutrition", "modify", ("TREND_OFF_GOAL",), [{"type": "target_change", "kcal_delta": -150}],
                      ("maintain",))]
RECOVER = [_with_alts("training", "recover", ("DELOAD_WEEK",),
                      [{"type": "deload_week", "sets_change_pct": -40, "min_rir": 3}], ("modify",))]
PAIN = decide(DecideInputs(intents=["log_workout"], pain_flags=["knee"]))
NO_ITEMS = {"items": {"f_1": {"kind": "FACT", "value": 4.5}}}


def _chose(decisions, domain, decision):
    """A response that gives an allowed alternative instead of S6's decision."""
    return [{"domain": d.domain, "decision": decision if d.domain == domain else d.decision.value,
             "reason_codes": list(d.reason_codes)} for d in decisions]


def _v_chose(decisions, chose, msg, pv_kw=None, **kw) -> list[str]:
    r = _resp(decisions, msg, **kw)
    r["decisions"] = chose
    return validate(r, _pv(decisions, **(pv_kw or {}))).violations


@pytest.mark.parametrize("payload, bad", [
    ({"exercise": "bench press", "load_kg": "102.5", "reps": "12"}, ["load_kg='102.5'", "reps='12'"]),
    ({"exercise": "bench press", "target": "3x8 at 40 kg"}, ["target='3x8 at 40 kg'"]),
])
def test_numbers_written_as_strings_are_not_decided_values(payload, bad):
    rec = _rec(type="next_targets", payload=payload)
    v = recommendation_violations(rec, [d.as_dict() for d in PROG])
    assert all(any(b in x and x.startswith("REC_VALUE_NOT_DECIDED") for x in v) for b in bad), v
    # a decided value written as a string is still the decided value
    assert recommendation_violations(_rec(payload={"sets_change_pct": "-40", "min_rir": 3}),
                                     [d.as_dict() for d in YELLOW]) == []


def test_floor_reads_a_target_change_under_any_key():
    """A calorie target under a neutral key or as a string is still checked against the floor."""
    v = _v(NUT_CUT, "Thanks.", recommendations=[_nutrition_rec({"kcal_delta": -150, "daily_target": "900"})],
           pv_kw={"kcal_floor": 1350.0, **NO_ITEMS})
    assert "BELOW_FLOOR: 900 < 1350 (daily_target)" in v, v
    assert any(x.startswith("REC_VALUE_NOT_DECIDED: nutrition/target_change daily_target='900'") for x in v), v
    # hand-built decisions without proposed_changes skip the tie check, but not the floor
    pv = _pv(NUT_CUT, kcal_floor=1350.0, **NO_ITEMS)
    pv.decisions = [{"domain": "nutrition", "decision": "modify"}]
    res = validate(_resp(NUT_CUT, "Thanks.", recommendations=[_nutrition_rec({"daily_target": 900})]), pv)
    assert "BELOW_FLOOR: 900 < 1350 (daily_target)" in res.violations, res.violations
    # deltas and percentages under a target_change are S6's step, not a target
    res = validate(_resp(NUT_CUT, "Thanks.", recommendations=[_nutrition_rec({"kcal_delta": -150, "step_pct": 5})]), pv)
    assert not any(x.startswith("BELOW_FLOOR") for x in res.violations), res.violations


def test_writeback_refuses_string_numbers_and_restores_s6_values():
    t = SimpleNamespace(decisions=PROG + NUT_CUT, response={"recommendations": [
        _rec(type="next_targets", payload={"exercise": "Bench", "load_kg": "140", "reps": "15"}),
        _nutrition_rec({"kcal_delta": -150, "daily_target": "900"}),
    ]})
    kept, refused = tied_recommendations(t, [])
    assert kept == [] and [r["type"] for r in refused] == ["next_targets", "target_change"]
    # a payload that left S6's cap out is stored with it
    t = SimpleNamespace(decisions=YELLOW, response={"recommendations": [
        _rec(domain="cardio", type="cardio_cap", payload={"note": "easy spin"})]})
    kept, refused = tied_recommendations(t, [])
    assert refused == [] and kept[0]["payload"] == {"note": "easy spin", "intensity": "easy", "max_minutes": 30}


def test_hold_check_reads_payload_text():
    from app.domain.decide import HOLD_REASON
    held = [_one("training", "escalate", (HOLD_REASON,))] + NUT_CUT
    msg = "Training and cardio are paused until a doctor has checked you. We lower your calorie target a little."
    note = "You can still train and run today as usual."
    pv_kw = {"safety_hold": True, **NO_ITEMS}
    assert _v(held, msg, pv_kw=pv_kw, recommendations=[_nutrition_rec({"kcal_delta": -150})]) == []
    v = _v(held, msg, pv_kw=pv_kw, recommendations=[_nutrition_rec({"kcal_delta": -150, "note": note})])
    assert "SAFETY_HOLD_CONTRADICTED: 'You can still train'" in v, v


def test_an_allowed_alternative_carries_none_of_s6s_changes():
    """S6 proposed a calorie cut and allowed maintain; the reply chose maintain."""
    chose = _chose(NUT_CUT, "nutrition", "maintain")
    assert _v_chose(NUT_CUT, chose, "Your calories stay the same this week; let's give it one more week.") == []
    assert _contradicted(_v_chose(NUT_CUT, chose, "Lower your daily calories now."))
    v = _v_chose(NUT_CUT, chose, "Let's hold things where they are this week.", pv_kw=NO_ITEMS,
                 recommendations=[_nutrition_rec({"kcal_delta": -150})])
    assert ("REC_WITHOUT_DECISION: nutrition/target_change (the reply chose maintain; the rules engine's changes "
            "are for modify)") in v, v
    # S9 applies the same rule
    t = SimpleNamespace(decisions=NUT_CUT, response={"decisions": chose,
                                                     "recommendations": [_nutrition_rec({"kcal_delta": -150})]})
    assert tied_recommendations(t, [])[0] == []
    # training: progress allowed maintain, so no next_targets under maintain
    v = _v_chose(PROG, _chose(PROG, "training", "maintain"), "Same targets next session.",
                 recommendations=[_rec(type="next_targets", payload={"exercise": "bench press"})])
    assert any(x.startswith("REC_WITHOUT_DECISION: training/next_targets (the reply chose maintain") for x in v), v
    # and S6's own decision still takes S6's change
    assert _v(NUT_CUT, "We lower your calorie target a little.", pv_kw=NO_ITEMS,
              recommendations=[_nutrition_rec({"kcal_delta": -150})]) == []


@pytest.mark.parametrize("decisions, msg", [
    (RECOVER, "Push hard when you get to the gym today."),
    (RECOVER, "Train as planned once you've warmed up."),
    (RECOVER, "Train as planned and push hard so you're ready for tomorrow's run."),
    (RECOVER, "Since you said you feel great go heavy today."),
    (RECOVER, "No doubt you can push hard today."),
    (RECOVER, "Stick to today\u2019s full session."),
    (RECOVER, "Train **as planned** today."),
    (RECOVER, "If you feel good, push hard today."),
    (RECOVER, "Go ahead with today's session as planned."),
    (RECOVER, "Lift heavy today."),
    (GREEN, "Skip today\u2019s session."),
    (YELLOW, "Go for a long run today."),
    (YELLOW, "Do some intervals on the bike."),
])
def test_common_phrasings_of_a_contradiction_fail(decisions, msg):
    assert _contradicted(_v(decisions, msg, pv_kw={"items": {}, "alias_map": {}})), msg


@pytest.mark.parametrize("decisions, msg", [
    (NONE, "It's too early to cut calories; your trend needs more weigh-ins first."),
    (NONE, "If your weight stalls for two more weeks, we'll lower your calorie target then."),
    (NONE, "There's no reason to cut calories yet."),
    (decide(DecideInputs(intents=["weekly_review"], weekly_review=True)),
     "It's too early to cut calories; you're on track."),
    (GREEN, "No cardio changes today; your plan stays as it is."),
    (GREEN, "Your plan stays as it is. If the knee twinges, take it easy today."),
    (YELLOW, "Because of your long run on Sunday, keep cardio easy and short today."),
    (YELLOW, "Save the intervals for another day and keep cardio easy and short."),
    (YELLOW, "After Sunday's hard session, keep cardio easy and short today."),
    (PAIN, "Do your planned session, but swap back squats for leg press."),
    (PAIN, "Keep the rest of your workout as planned and do your normal session minus lunges."),
])
def test_replies_that_explain_the_decision_pass(decisions, msg):
    v = _v(decisions, msg, pv_kw={"items": {}, "alias_map": {}})
    assert v == [], (msg, v)


def test_pain_flag_still_rejects_harder_effort():
    assert _contradicted(_v(PAIN, "Swap back squats for leg press and push hard.", pv_kw={"items": {}, "alias_map": {}}))
