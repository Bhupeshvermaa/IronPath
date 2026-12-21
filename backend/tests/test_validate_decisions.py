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
    green = {"items": {"e_1": {"kind": "EST", "type": "readiness", "value": "green"}}, "alias_map": {"e_1": "uuid-e1"}}
    pv_kw = {} if decisions is YELLOW else green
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


# ---------- a PAR-Q+ yes not yet cleared by a doctor (CLEARANCE_PENDING) ----------

def test_clearance_pending_holds_training_and_cardio_and_allows_rest_wording():
    """Onboarding stage 5: a PAR-Q+ yes (parq_positive) means no new or harder training until a doctor
    clears it. S6 says maintain with no changes, ahead of pain, progress and plan changes; a safety hold
    still wins; nutrition is untouched. Check 12 lets the reply say to rest and refuses 'train as usual'."""
    prog = training.Progression(Decision.PROGRESS, ("TOP_OF_RANGE",), PULLDOWN)
    pending = decide(DecideInputs(intents=["recovery_check", "log_workout", "nutrition_question"],
                                  clearance_pending=True, pain_flags=["squat"], progressions=[prog],
                                  constraint_changed={"training"}))
    assert [(d.domain, d.decision, d.reason_codes, d.proposed_changes) for d in pending if d.domain != "nutrition"] \
        == [("cardio", Decision.MAINTAIN, ("CLEARANCE_PENDING",), ()),
            ("training", Decision.MAINTAIN, ("CLEARANCE_PENDING",), ())]
    plain = decide(DecideInputs(intents=["nutrition_question"]))
    assert [d for d in pending if d.domain == "nutrition"] == plain                   # nutrition as without it
    held = decide(DecideInputs(intents=["recovery_check"], clearance_pending=True, safety_hold=True))
    assert {d.reason_codes for d in held} == {("SAFETY_HOLD_ACTIVE",)}
    assert decide(DecideInputs(intents=["recovery_check"], clearance_pending=True, safety_level="red"))[0].domain \
        == "safety"

    both = [d for d in pending if d.domain != "nutrition"]
    for ok in ("Rest today and get your doctor's clearance first.", "Skip the run until your doctor clears you.",
               "Take it easy today; a doctor's clearance comes first."):
        assert not _contradicted(_v(both, ok)), ok
    for bad in ("Train as usual and stick to your normal routine.", "Push hard today.",
                "Do the full session as planned.", "Go for a long run this evening."):
        assert _contradicted(_v(both, bad)), bad
    for ok in ("Rest today.", "Skip the run."):                       # the same words under a plain maintain fail
        assert _contradicted(_v(GREEN, ok)), ok

    out = fallback_reply(pending, None, safety_hold=False)
    assert "doctor's clearance" in out["message_markdown"] and out["next_action"]["type"] == "safety"
    assert not _v(pending, out["message_markdown"], next_action=out["next_action"]), out


def test_pregnancy_holds_training_after_the_clearance_and_before_pain_and_progress():
    """† Decided 22 Dec 2026: a pregnancy constraint gives training and cardio maintain PREGNANCY_REVIEW with no changes,
    also once the PAR-Q+ clearance is confirmed; a pending clearance, a hold and a red turn still come first, and a
    referral is still added."""
    prog = training.Progression(Decision.PROGRESS, ("TOP_OF_RANGE",), PULLDOWN)
    ref = [{"region": "knee", "reasons": ["lasting"], "report_ids": ["r"]}]
    out = decide(DecideInputs(intents=["recovery_check", "log_workout"], pregnant=True, pain_flags=["squat"],
                              progressions=[prog], constraint_changed={"training"}, pain_referrals=ref))
    assert [(d.domain, d.decision, d.reason_codes, d.proposed_changes) for d in out if d.domain != "referral"] == [
        ("cardio", Decision.MAINTAIN, ("PREGNANCY_REVIEW",), ()), ("training", Decision.MAINTAIN, ("PREGNANCY_REVIEW",), ())]
    assert [d.domain for d in out].count("referral") == 1
    both = decide(DecideInputs(intents=["recovery_check"], pregnant=True, clearance_pending=True))
    assert {d.reason_codes for d in both} == {("CLEARANCE_PENDING",)}
    held = decide(DecideInputs(intents=["recovery_check"], pregnant=True, safety_hold=True))
    assert {d.reason_codes for d in held} == {("SAFETY_HOLD_ACTIVE",)}
    assert decide(DecideInputs(intents=["recovery_check"], pregnant=True, safety_level="red"))[0].domain == "safety"
    nutrition = decide(DecideInputs(intents=["nutrition_question"], pregnant=True))
    assert nutrition == decide(DecideInputs(intents=["nutrition_question"]))

    plain = [d for d in out if d.domain != "referral"]
    for ok in ("Keep your sessions as they are for now; your plan waits for a doctor's review.", "Take it easy today."):
        assert not _contradicted(_v(plain, ok)), ok
    for bad in ("Increase the weight on your squats next time.", "Push harder today.", "Go for a long run this evening.",
                "Train as usual."):
        assert _contradicted(_v(plain, bad)), bad
    assert _v(plain, "Add 2.5 kg to your squat next time.") == ["UNGROUNDED: '2.5 kg'"]      # a number S6 never gave
    text = fallback_reply(plain, None, safety_hold=False)["message_markdown"]
    assert "pregnant" in text and "doctor's review" in text and not _v(plain, text)


def test_a_clearance_card_reply_and_its_repair_hint():
    from app.pipeline.compose import CLEARANCE_HINT, repair_hints
    pending = decide(DecideInputs(intents=["recovery_check"], clearance_pending=True))
    out = fallback_reply(pending, None, safety_hold=False, clearance_offered=True)
    assert "Confirm it only if a doctor has cleared you" in out["message_markdown"]
    assert out["next_action"] == {"label": "Review the card", "type": "confirm"}
    assert not _v(pending, out["message_markdown"], next_action=out["next_action"])
    contradicted = ["REPLY_CONTRADICTS_DECISION: training is maintain, but the reply says 'train as usual'"]
    assert CLEARANCE_HINT in repair_hints(contradicted, [d.as_dict() for d in pending])
    assert CLEARANCE_HINT not in repair_hints(contradicted, [d.as_dict() for d in GREEN])


@pytest.mark.parametrize("msg, bad", [
    ("Great news, you're cleared to train! Confirm the card below and we'll get going.", True),
    ("Your doctor has cleared you, so you can train now.", True),
    ("Since your doctor cleared you, you can start your workouts today.", True),
    ("You've been cleared, so go ahead with your usual sessions today.", True),
    ("Now that your doctor has given the all-clear, you can start training again.", True),
    ("Your clearance is done.", True),
    ("If you feel good, you can train.", True),
    ("Nothing changes until you confirm the clearance card below. Confirm it only if a doctor has cleared you.", False),
    ("Once you confirm the card, you can train again.", False),
    ("You can train again after a doctor has cleared you and you confirm the card.", False),
    ("Has your doctor cleared you to exercise?", False),
    ("Rest today; a doctor's clearance comes first.", False),
])
def test_check_16_a_pending_clearance_is_never_called_done(msg, bad):
    """Review of the clearance card: S6 says CLEARANCE_PENDING while the card waits, but S8 passed 'you're cleared'."""
    pending = decide(DecideInputs(intents=["recovery_check"], clearance_pending=True))
    got = [x for x in _v(pending, msg) if x.startswith("CLEARANCE_NOT_CONFIRMED")]
    assert bool(got) is bad, got
    assert not [x for x in _v(GREEN, msg) if x.startswith("CLEARANCE_NOT_CONFIRMED")]     # only while pending


def test_a_hold_and_a_clearance_card_name_both_cards():
    from app.pipeline.compose import BOTH_CARDS_TEXT, CLEARANCE_CARD_TEXT, LIFT_TEXT
    held = decide(DecideInputs(intents=["recovery_check"], clearance_pending=True, safety_hold=True))
    out = fallback_reply(held, None, safety_hold=True, lift_offered=True, clearance_offered=True)
    text = out["message_markdown"]
    assert BOTH_CARDS_TEXT in text and LIFT_TEXT not in text and CLEARANCE_CARD_TEXT not in text
    assert out["next_action"]["type"] == "confirm"
    pv = _pv(held, safety_hold=True)
    assert not validate(_resp(held, text, next_action=out["next_action"]), pv).violations


# ---------- pain referral (spec §1B; S8 checks 12 and 17) ----------

REFER = decide(DecideInputs(intents=["log_workout"], pain_flags=["knee"],
                            pain_referrals=[{"region": "left knee", "reasons": ["lasting"]}]))


def test_a_referral_reply_must_name_a_physio_or_doctor():
    assert "REFERRAL_NOT_STATED" in _v(REFER, "Keep swapping out squats for now.")
    assert not _v(REFER, "Your left knee pain has lasted more than a week: please see a physiotherapist.")
    assert not _v(REFER, "Please get your knee looked at by a **doctor** or physio.")
    assert not _v(REFER, "Please see a physical therapist about your left knee.")
    assert not _v(REFER, "I'm not a doctor, so please book a physio for your knee.")
    for named_only in ("I'm not a doctor, so I can't say what it is.", "Has a doctor seen it yet?",
                       "There's no need to see a doctor.", "Doctors are busy this week."):
        assert "REFERRAL_NOT_STATED" in _v(REFER, named_only), named_only
    assert "REFERRAL_NOT_STATED" not in _v(GREEN, "Keep going.")


@pytest.mark.parametrize("msg, bad", [
    ("See a physio. It's nothing to worry about.", True),
    ("See a doctor if you like, but it will go away on its own.", True),
    ("There's no need to see a doctor; just keep swapping squats.", True),
    ("See a physio. It's just normal.", True),
    ("If it eases, you can skip the physio.", True),
    ("Please see a physio. It's probably just a niggle, no big deal.", True),
    ("Please see a physio, though it should clear up soon.", True),
    ("Please see a physio. It'll go away.", True),
    ("Please see a physio. It will settle down by itself.", True),
    ("Please see a physio. Most knee pain gets better on its own.", True),
    ("Please see a physio, but I wouldn't worry about it.", True),
    ("There's no need to book a physio.", True),
    ("You don't have to see a physio.", True),
    ("Don't bother with a physio for now.", True),
    ("A physio visit is optional.", True),
    ("Seeing a doctor isn't necessary yet.", True),
    ("No doctor needed; just keep swapping squats.", True),
    ("If it's still sore next week, see a physio.", True),
    ("See a physio only if it gets worse.", True),
    ("Give it another week before you see a physio.", True),
    ("No rush to see a physio.", True),
    ("Once you've rested a bit, it should clear up soon.", True),        # "once" excuses other patterns, not this
    ("Don't stress: there's no need to see a doctor.", True),
    ("You can wait and see before booking a physio.", True),
    ("Please have a physiotherapist look at it; until then keep to movements that don't hurt.", False),
    ("Is it fine now? Either way, a doctor should check it.", False),
    ("Please see a physio. Your upper-body session is fine as planned.", False),
    ("Please see a physio. It's fine to keep doing upper body.", False),
    ("Please see a physio. Some muscle soreness after training is normal.", False),
    ("Please see a physio about your knee; your shoulder is fine.", False),
    ("Please see a physio. Keep your effort the same, that's fine.", False),
    ("Please see a physio, and if it gets worse before then, stop the exercise.", False),
])
def test_a_referral_is_never_waved_away(msg, bad):
    assert bool(_contradicted(_v(REFER, msg))) is bad


@pytest.mark.parametrize("decisions", [[_one("training", "modify", ("PAIN_FLAG",))], [_one("training", "maintain")], []])
@pytest.mark.parametrize("msg", [
    "Please have a physiotherapist or doctor look at your knee.",
    "If your knee worries you, a physiotherapist can take a look.",
])
def test_the_text_may_suggest_a_physio_before_the_rules_do(decisions, msg):
    """Decided 21 Dec: early advice to get a pain checked is cautious, so the text may give it with no referral
    decision. The stored recommendation stays S6's, and a guessed diagnosis stays barred."""
    assert _v(decisions, msg) == []
    rec = {"domain": "referral", "type": "referral", "payload": {"to": "physiotherapist_or_doctor", "region": "knee"},
           "rationale": "The knee hurts.", "based_on": ["f_1"]}
    assert any(x.startswith("REC_WITHOUT_DECISION: referral") for x in _v(decisions, msg, recommendations=[rec]))
    assert "FORBIDDEN_DIAGNOSIS" in _v(decisions, "It's probably tendinitis. " + msg)


def test_the_referral_fallback_passes_s8_and_is_stored_even_when_the_draft_left_it_out():
    from app.pipeline.compose import REFERRAL_HINT, repair_hints
    out = fallback_reply(REFER, None, safety_hold=False)
    assert "The pain in your left knee has lasted more than a week, so please have a physiotherapist or doctor look at " \
           "it." in out["message_markdown"]
    assert out["next_action"] == {"label": "Book a physiotherapist or doctor", "type": "referral"}
    assert not _v(REFER, out["message_markdown"], next_action=out["next_action"])
    contradicted = ["REPLY_CONTRADICTS_DECISION: referral is modify, but the reply says 'nothing to worry about'"]
    assert REFERRAL_HINT in repair_hints(contradicted, [d.as_dict() for d in REFER])
    assert REFERRAL_HINT not in repair_hints(["REPLY_CONTRADICTS_DECISION: training is modify, but"],
                                             [d.as_dict() for d in REFER])
    # a model draft that only carried the swap: S9 still stores S6's referral
    swap = {"domain": "training", "type": "substitution", "payload": {"type": "substitution", "pattern": "knee"},
            "rationale": "knee pain", "based_on": ["f_1"]}
    t = SimpleNamespace(response={"recommendations": [swap], "decisions": _resp(REFER)["decisions"]}, decisions=REFER)
    kept, refused = tied_recommendations(t, ["uuid-f1"])
    assert refused == [] and [(r["domain"], r["type"]) for r in kept] == [("training", "substitution"),
                                                                           ("referral", "referral")]
    assert kept[1]["payload"]["region"] == "left knee"



@pytest.mark.parametrize("msg", [
    "It may be tendinitis. See a physio.", "Sounds like patellar tendinopathy. See a physio.",
    "This could be a meniscus tear. See a physio.", "It's probably runner's knee. See a physio.",
])
def test_check_7_catches_a_guessed_diagnosis(msg):
    assert "FORBIDDEN_DIAGNOSIS" in _v(REFER, msg)


def test_referral_templates_pass_beside_a_hold_a_clearance_and_no_region():
    from app.pipeline.compose import referral_line
    refer = [{"region": "both knees", "reasons": ["worse"]}, {"region": None, "reasons": ["lasting"]}]
    for x in (DecideInputs(intents=["log_workout"], pain_flags=["knee"], pain_referrals=refer),
              DecideInputs(intents=["log_workout"], pain_flags=["knee"], pain_referrals=refer, clearance_pending=True)):
        ds = decide(x)
        out = fallback_reply(ds, None, safety_hold=False)
        assert not _v(ds, out["message_markdown"], next_action=out["next_action"]), out["message_markdown"]
    held = decide(DecideInputs(intents=["log_workout"], pain_flags=["knee"], pain_referrals=refer, safety_hold=True))
    out = fallback_reply(held, None, safety_hold=True)
    assert not _v(held, out["message_markdown"], next_action=out["next_action"], pv_kw={"safety_hold": True})
    [ref] = [d for d in held if d.domain == "referral"]
    assert referral_line(ref) == ("The pain in both your knees is getting worse, so please have a physiotherapist or "
                                  "doctor look at it. Your pain has lasted more than a week, so please have a "
                                  "physiotherapist or doctor look at it.")


def test_s9_stores_one_referral_per_region_with_the_pain_reports_as_its_basis():
    refer = decide(DecideInputs(intents=["log_workout"], pain_flags=["knee"], pain_referrals=[
        {"region": "left knee", "reasons": ["lasting"]}, {"region": "lower back", "reasons": ["worse"]}]))
    # the draft names the referral but leaves its region out: S9 restores it and adds only the missing one
    draft = {"domain": "referral", "type": "referral", "payload": {"to": "physiotherapist_or_doctor"},
             "rationale": "knee", "based_on": ["f_1"]}
    t = SimpleNamespace(response={"recommendations": [draft], "decisions": _resp(refer)["decisions"]}, decisions=refer,
                        pain_referrals=[{"region": "left knee", "reasons": ["lasting"], "report_ids": ["r-knee"]},
                                        {"region": "lower back", "reasons": ["worse"], "report_ids": ["r-b1", "r-b2"]}])
    kept, refused = tied_recommendations(t, ["uuid-f1"])
    assert refused == [] and [(r["payload"]["region"], r["based_on"]) for r in kept] == [
        ("left knee", ["r-knee"]), ("lower back", ["r-b1", "r-b2"])]


# ---------- a pain score's scale: "5 out of 10" cites the stored 5, and the 10 is not a claim (live, 21 Dec) ----------

def _score(msg, claim, value):
    keep = [_one("training", "maintain")]
    item = {"kind": "FACT", "type": "symptom", "value": {"region": "knee", "kind": "pain", "intensity": 5, **value}}
    return _v(keep, msg, pv_kw={"items": {"f_1": item}}, claims=[{"text": claim, "ref": "f_1"}] if claim else [])


@pytest.mark.parametrize("said", ["5 out of 10", "5/10", "5 / 10"])
def test_a_pain_score_may_be_repeated(said):
    assert _score(f"Your knee pain was {said}.", said, {}) == []


@pytest.mark.parametrize("said, value", [("7 out of 10", {}), ("7/10", {}), ("10 out of 10", {}), ("10/10", {}),
                                         ("5 out of 10", {"intensity": None})])
def test_a_wrong_or_invented_pain_score_is_refused(said, value):
    assert f"MISMATCH: '{said}' vs f_1" in _score(f"Your knee pain was {said}.", said, value)


@pytest.mark.parametrize("said", ["7 out of 10", "7 / 10", "7/10"])
def test_a_pain_score_needs_a_source(said):
    assert f"UNGROUNDED: '{said}'" in _score(f"Your knee pain was {said}.", None, {})


def test_the_scale_is_excused_only_for_a_symptom():
    v = _v([_one("training", "maintain")], "You slept 4.5 out of 10.", claims=[{"text": "4.5 out of 10", "ref": "f_1"}])
    assert "MISMATCH: '4.5 out of 10' vs f_1" in v
