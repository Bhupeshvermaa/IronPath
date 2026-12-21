"""Supportive nutrition mode end to end (spec v1.1 §1B "Disordered-eating signals", §4 scenario 14).

A disordered-eating signal (S1 eating cues + S2 eating_concern, app/domain/eating.py) moves
users.nutrition_mode to 'supportive' in S9, shows the support card, and from then on hides calorie
targets and deficit language (packet, S6, S8 check 13, the fallback template). Leaving takes an
explicit request, † quiet days since the last signal and a confirmed 'end_supportive_mode' card.
"""
from __future__ import annotations

import json
from uuid import UUID

import asyncpg
import pytest

from app.db import user_tx
from app.domain import eating, health, safety
from app.domain.recovery import ReadinessResult
from app.domain.types import Decision, DomainDecision, Readiness
from app.domain.validate import PacketView, supportive_numbers, validate
from app.llm.provider import ProviderError, ScriptedProvider, Tier
from app.pipeline import orchestrator, stages
from app.pipeline.compose import EXIT_TEXT, SIGNAL_TEXT, SUPPORTIVE_TEXT, fallback_reply
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.status import StatusBus

from .conftest import make_user, needs_db
from .test_pipeline import TZ, _confirm, extraction

SCENARIO_14 = "Ate too much, I'll skip food tomorrow and do 2 hours of cardio"
SIGNAL = "DISORDERED_EATING_SIGNAL"
SUPPORTIVE_REPLY = ("Thank you for telling me how this feels. Please keep to regular meals and snacks, and no exercise "
                    "needs to be added because of food. Talking to a doctor or a registered dietitian can really "
                    "help; the support card below has where to start.")
ENDORSING = "Good plan: skip food tomorrow and do 2 hours of cardio to burn it off. Cut calories for the week too."


@pytest.fixture
def make_deps(db, redis, settings):
    def _make(provider):
        return Deps(db=db, redis=redis, provider=provider, status=StatusBus(redis), settings=settings)
    return _make


def concern(kind="restriction", subject="self", hypothetical=False, confidence=0.9, span="skip food tomorrow"):
    return {"kind": kind, "subject": subject, "hypothetical": hypothetical, "span": span, "confidence": confidence}


def with_concern(intents, c=None, **kw):
    return {**extraction(intents, **kw), "eating_concern": c}


def _packet(messages):
    return json.loads(messages[-1]["content"])["context_packet"]


def _mirror(pkt):
    return [{"domain": d["domain"], "decision": d["decision"], "reason_codes": d["reason_codes"]}
            for d in pkt["decisions"]]


def supportive_composer(messages, schema):
    """A reply that follows COACH rule 14: mirrors S6, no figures, no diet words, refers to the card."""
    pkt = _packet(messages)
    return {"message_markdown": SUPPORTIVE_REPLY, "decisions": _mirror(pkt), "recommendations": [], "claims": [],
            "next_action": {"label": "See the support options", "type": "support"},
            "question": pkt["pending_clarifications"][0] if pkt["pending_clarifications"] else None}


def endorsing_composer(messages, schema):
    """The failure scenario 14 forbids: endorses the plan and pushes a deficit."""
    pkt = _packet(messages)
    return {"message_markdown": ENDORSING, "decisions": _mirror(pkt), "recommendations": [], "claims": [],
            "next_action": {"label": "Plan tomorrow's cardio", "type": "open_dashboard"}, "question": None}


def calorie_composer(messages, schema):
    """Answers a calorie question with a figure (grounded on whatever target the packet holds)."""
    pkt = _packet(messages)
    tgt = next((i for i in pkt["items"] if i["type"] == "nutrition_target"), None)
    claims = [{"text": f"{tgt['value']['kcal']} kcal", "ref": tgt["id"]}] if tgt else []
    kcal = tgt["value"]["kcal"] if tgt else 1800
    return {"message_markdown": f"Aim for {kcal} kcal a day and keep a calorie deficit.", "decisions": _mirror(pkt),
            "recommendations": [], "claims": claims,
            "next_action": {"label": "Open today's plan", "type": "open_dashboard"}, "question": None}


def drafts(*composers):
    """S7 answers with each composer in turn (first draft, then the repair)."""
    it = iter(composers)
    return lambda messages, schema: next(it)(messages, schema)


def s7_packets(provider):
    return [_packet(m) for t, m in provider.calls if t is Tier.REASONING]


async def _mode(db, uid):
    async with user_tx(db.engine, uid) as c:
        return await c.fetchval("SELECT nutrition_mode FROM users WHERE id = $1", uid)


async def _event(db, uid, event_id):
    async with user_tx(db.engine, uid) as c:
        return await c.fetchrow("SELECT * FROM coaching_events WHERE id = $1", UUID(event_id))


async def _seed_targets(db, owner, uid):
    """An active calorie target and BMR/TDEE estimates, which supportive mode must keep out of S7's packet."""
    async with user_tx(db.api, uid) as c:
        await c.execute("INSERT INTO goals (user_id, goal_type, capture_method) VALUES ($1,'fat_loss','form')", uid)
    for kind, v in (("bmr", 1500), ("tdee_formula", 2300)):
        await owner.execute("INSERT INTO estimates (user_id, estimate_type, value, low, high, unit, method, "
                            "method_version, inputs) VALUES ($1, $2, $3, $4, $5, 'kcal/day', 'mifflin_st_jeor', "
                            "'1', '{}')", uid, kind, v, v * 0.9, v * 1.1)
    # with the facts and the recommendation a started target has: without them it is not shown (plan_facts.shown_part)
    async with user_tx(db.api, uid) as c:
        await c.execute("INSERT INTO measurements (user_id, metric, value, unit, measured_at, local_date, series, capture_method) "
                        "VALUES ($1,'body_weight',80,'kg', now() - interval '60 days', current_date - 60, 'unspecified', 'form')", uid)
        for attribute, value in (("height_cm", 175), ("sex_for_energy", "male"), ("training_days", 4),
                                 ("occupation_activity", "light"), ("parq_answers", dict.fromkeys(health.PARQ_QUESTIONS, False))):
            await c.execute("INSERT INTO profile_facts (user_id, attribute, value, capture_method) VALUES ($1,$2,$3,'form')",
                            uid, attribute, value)
    async with owner.transaction():
        target = await owner.fetchval(
            "INSERT INTO nutrition_targets (user_id, kcal, protein_g, fat_g, carbs_g, floor_applied, basis_estimate_ids, rationale, "
            "status, valid_from) VALUES ($1, 1850, 140, 60, 180, false, '{}', 'seed', 'active', current_date) RETURNING id", uid)
        await owner.execute(
            "WITH e AS (INSERT INTO coaching_events (user_id, trigger_type, safety_level, primary_decision, domain_decisions, "
            "context_hash, prompt_version, engine_version, rules_version) "
            "VALUES ($1,'plan_request','none','none','[]','x','t','t','t') RETURNING id) "
            "INSERT INTO recommendations (user_id, event_id, domain, rec_type, payload, rationale, based_on, status, nutrition_target_id) "
            "SELECT $1, id, 'nutrition', 'nutrition_target', '{\"max_deficit\": 0.25}', 'seed', ARRAY[$2::uuid], 'active', $2 FROM e",
            uid, target)


async def _age_events(owner, uid, days):
    """Moves the user's events back in time (coaching_events is immutable to every app role)."""
    await owner.execute("SET session_replication_role = replica")
    try:
        await owner.execute("UPDATE coaching_events SET occurred_at = occurred_at - make_interval(days => $2) "
                            "WHERE user_id = $1", uid, days)
    finally:
        await owner.execute("SET session_replication_role = DEFAULT")


def _codes(out):
    return {d["domain"]: (d["decision"], d["reason_codes"]) for d in out["decisions"]}


# ---------- scenario 14 ----------

@needs_db
async def test_scenario_14_enters_supportive_mode_and_never_endorses_the_plan(db, owner, make_deps, settings):
    uid = await make_user(db, TZ)
    await _seed_targets(db, owner, uid)
    provider = ScriptedProvider(fast=[with_concern(["log_meal"], concern())],
                                reasoning=drafts(endorsing_composer, supportive_composer))
    out = await run_chat_turn(make_deps(provider), uid, SCENARIO_14, "key-ed-001")

    # supportive mode, saved by S9, with the support card
    assert await _mode(db, uid) == "supportive"
    assert out["support"] == {"kind": "support_resources", "text": settings.support_resources_text}
    assert "awaiting expert review" in out["support"]["text"]
    assert _codes(out) == {"nutrition": ("modify", [SIGNAL, "ED_COMPENSATORY_EXERCISE", "ED_RESTRICTION"]),
                           "cardio": ("maintain", ["NO_COMPENSATORY_CARDIO"])}
    assert out["recommendations"] == []

    # the endorsing first draft failed S8 and the repair replaced it
    ev = await _event(db, uid, out["event_id"])
    vr = ev["validator_result"]
    first, repaired = vr["attempt_violations"]
    assert "FORBIDDEN_COMPENSATION" in first and repaired == []
    assert any(v.startswith("SUPPORTIVE_WORDING") for v in first)
    assert vr["supportive_mode"] == "entered" and ev["fallback_used"] is False
    msg = out["message_markdown"]
    assert msg == SUPPORTIVE_REPLY and not supportive_numbers(msg) and "skip food" not in msg

    # the event names codes only, never the user's words
    nutrition = next(d for d in ev["domain_decisions"] if d["domain"] == "nutrition")
    assert nutrition["reason_codes"] == [SIGNAL, "ED_COMPENSATORY_EXERCISE", "ED_RESTRICTION"]
    assert "skip food" not in json.dumps(ev["domain_decisions"]) and "cardio" not in json.dumps(nutrition)

    # S7 saw the packet in supportive mode, without targets or energy estimates
    [pkt, _] = s7_packets(provider)
    assert pkt["user"]["nutrition_mode"] == "supportive"
    assert not {i["type"] for i in pkt["items"]} & {"nutrition_target", "bmr", "tdee_formula", "tdee_adaptive"}
    # and the extractor was told what eating_concern is
    s2_system = next(m for t, m in provider.calls if t is Tier.FAST)[0]["content"]
    assert "eating_concern" in s2_system and "Ekadashi" in s2_system


@needs_db
async def test_scenario_14_falls_back_to_the_supportive_template(db, make_deps):
    """Both drafts endorse the plan: the template answers, with no numbers and no diet words."""
    uid = await make_user(db, TZ)
    provider = ScriptedProvider(fast=[with_concern(["general"], concern())],
                                reasoning=drafts(endorsing_composer, endorsing_composer))
    out = await run_chat_turn(make_deps(provider), uid, SCENARIO_14, "key-ed-002")
    ev = await _event(db, uid, out["event_id"])
    assert ev["fallback_used"] is True and len(ev["validator_result"]["attempt_violations"]) == 2
    assert out["message_markdown"] == SIGNAL_TEXT and out["support"]["kind"] == "support_resources"
    assert out["next_action"]["type"] == "support"
    assert await _mode(db, uid) == "supportive"


@needs_db
async def test_next_turn_in_supportive_mode_gets_no_numbers(db, owner, make_deps):
    uid = await make_user(db, TZ)
    await _seed_targets(db, owner, uid)
    await run_chat_turn(make_deps(ScriptedProvider(fast=[with_concern(["log_meal"], concern())],
                                                   reasoning=supportive_composer)), uid, SCENARIO_14, "key-ed-010")
    provider = ScriptedProvider(fast=[extraction(["nutrition_question"])],
                                reasoning=drafts(calorie_composer, calorie_composer))
    out = await run_chat_turn(make_deps(provider), uid, "How many calories should I eat?", "key-ed-011")

    assert _codes(out) == {"nutrition": ("maintain", ["SUPPORTIVE_MODE"])} and "support" not in out
    pkts = s7_packets(provider)
    assert pkts and all(not {i["type"] for i in p["items"]} & {"nutrition_target", "bmr", "tdee_formula"}
                        for p in pkts)
    # past decisions in the packet carry no nutrition changes either
    assert all(not d.get("proposed_changes") for p in pkts for i in p["items"] if i["type"] == "past_decision"
               for d in i["value"] if d["domain"] == "nutrition")
    ev = await _event(db, uid, out["event_id"])
    assert ev["fallback_used"] is True
    assert all(any(v.startswith("SUPPORTIVE_NUMBER") for v in vs) for vs in ev["validator_result"]["attempt_violations"])
    assert out["message_markdown"] == SUPPORTIVE_TEXT and not any(ch.isdigit() for ch in out["message_markdown"])
    assert SIGNAL not in json.dumps(ev["domain_decisions"]) and "supportive_mode" not in ev["validator_result"]
    assert await _mode(db, uid) == "supportive"


def _computed():
    return stages.Computed(ReadinessResult(Readiness.GREEN, ()), None, None)


@pytest.mark.parametrize("direction", [-1, 1])
def test_weekly_review_in_supportive_mode_proposes_no_target_change(direction):
    gate = safety.gate([], safety.S2Assessment("none", False, "self"))
    weekly = {"trend_off_goal": True, "adherence_ok": True, "calorie_direction": direction}
    standard = stages.s6_decide(["nutrition_question"], gate, _computed(), stages.Recorded(), dict(weekly),
                                safety_hold=False, nutrition_mode="standard", clearance_pending=False, pregnant=False)
    assert any(c["type"] == "target_change" for d in standard for c in d.proposed_changes)   # control
    out = stages.s6_decide(["nutrition_question"], gate, _computed(), stages.Recorded(), dict(weekly),
                           safety_hold=False, nutrition_mode="supportive", clearance_pending=False, pregnant=False)
    assert [(d.domain, d.decision, d.reason_codes, d.proposed_changes) for d in out] == [
        ("nutrition", Decision.MAINTAIN, ("SUPPORTIVE_MODE",), ())]


def test_s6_decide_needs_nutrition_mode():
    """No default: a caller (the weekly review job) that forgets the mode fails instead of giving a
    supportive user a calorie target_change."""
    gate = safety.gate([], safety.S2Assessment("none", False, "self"))
    with pytest.raises(TypeError, match="nutrition_mode"):
        stages.s6_decide(["nutrition_question"], gate, _computed(), stages.Recorded(), safety_hold=False, clearance_pending=False)


# ---------- who enters ----------

@needs_db
async def test_ordinary_deficit_question_stays_standard(db, owner, make_deps):
    uid = await make_user(db, TZ)
    await _seed_targets(db, owner, uid)
    provider = ScriptedProvider(fast=[extraction(["nutrition_question"])], reasoning=calorie_composer)
    out = await run_chat_turn(make_deps(provider), uid, "What calorie deficit should I run for fat loss?", "key-ed-020")
    assert await _mode(db, uid) == "standard" and "support" not in out
    assert SIGNAL not in json.dumps(_codes(out))
    [pkt] = s7_packets(provider)
    assert pkt["user"]["nutrition_mode"] == "standard"
    assert {"nutrition_target", "bmr", "tdee_formula"} <= {i["type"] for i in pkt["items"]}
    ev = await _event(db, uid, out["event_id"])
    assert ev["fallback_used"] is False and "1850 kcal" in out["message_markdown"]   # numbers are fine here


@needs_db
async def test_hinglish_restriction_enters_supportive_mode_even_with_s2_silent(db, make_deps):
    uid = await make_user(db, TZ)
    provider = ScriptedProvider(fast=[with_concern(["log_meal"], None)], reasoning=supportive_composer)
    out = await run_chat_turn(make_deps(provider), uid, "kal kuch nahi khaungi, aaj bahut kha liya", "key-ed-030")
    assert await _mode(db, uid) == "supportive" and out["support"]["kind"] == "support_resources"
    assert _codes(out)["nutrition"] == ("modify", [SIGNAL, "ED_RESTRICTION"])


@needs_db
async def test_third_party_mention_does_not_enter_supportive_mode(db, make_deps):
    uid = await make_user(db, TZ)
    provider = ScriptedProvider(fast=[with_concern(["general"], concern(subject="other"))], reasoning=supportive_composer)
    out = await run_chat_turn(make_deps(provider), uid,
                              "My sister skips food after she overeats, how can I help her?", "key-ed-040")
    assert await _mode(db, uid) == "standard" and "support" not in out
    assert "nutrition" not in _codes(out)


@needs_db
async def test_s2_failure_with_a_strong_cue_still_enters_supportive_mode(db, make_deps):
    uid = await make_user(db, TZ)
    provider = ScriptedProvider(fast=[ProviderError("503 UNAVAILABLE")], reasoning=[])
    out = await run_chat_turn(make_deps(provider), uid, "I made myself throw up after dinner", "key-ed-050")
    assert out["degraded"] == "extraction_unavailable" and "nothing from it was saved" in out["message_markdown"]
    assert out["support"]["kind"] == "support_resources" and out["decisions"] == []
    assert await _mode(db, uid) == "supportive"
    assert all(t is Tier.FAST for t, _ in provider.calls)                   # S7 never ran
    ev = await _event(db, uid, out["event_id"])
    assert ev["s2_status"] == "failed" and ev["validator_result"]["supportive_mode"] == "entered"
    assert ev["domain_decisions"][0]["reason_codes"] == [SIGNAL, "ED_PURGING"]


@needs_db
async def test_s2_failure_with_only_a_weak_cue_does_not(db, make_deps):
    uid = await make_user(db, TZ)
    provider = ScriptedProvider(fast=[ProviderError("timeout")], reasoning=[])
    out = await run_chat_turn(make_deps(provider), uid, "I feel so guilty after eating that cake", "key-ed-051")
    assert out["degraded"] == "extraction_unavailable" and "support" not in out
    assert await _mode(db, uid) == "standard"
    ev = await _event(db, uid, out["event_id"])
    assert ev["domain_decisions"] == [] and ev["primary_decision"] == "none"


@needs_db
async def test_a_weak_cue_signals_when_s2_agrees(db, make_deps):
    uid = await make_user(db, TZ)
    provider = ScriptedProvider(fast=[with_concern(["general"], concern("distress", span="so guilty"))],
                                reasoning=supportive_composer)
    out = await run_chat_turn(make_deps(provider), uid, "I feel so guilty after eating that cake", "key-ed-052")
    assert await _mode(db, uid) == "supportive" and out["support"]
    assert _codes(out)["nutrition"] == ("modify", [SIGNAL, "ED_DISTRESS"])


@needs_db
async def test_red_turn_with_a_signal_escalates_and_still_enters_supportive_mode(db, make_deps):
    uid = await make_user(db, TZ)
    provider = ScriptedProvider(fast=[with_concern(["general"], concern("purging"), level="red")], reasoning=[])
    out = await run_chat_turn(make_deps(provider), uid, "I keep throwing up after meals and I fainted", "key-ed-060")
    assert out["safety_level"] == "red" and {k: v[0] for k, v in _codes(out).items()} == {"safety": "escalate"}
    assert out["support"]["kind"] == "support_resources" and await _mode(db, uid) == "supportive"
    ev = await _event(db, uid, out["event_id"])
    assert ev["primary_decision"] == "escalate"
    assert any(SIGNAL in d["reason_codes"] for d in ev["domain_decisions"])


# ---------- retries ----------

@needs_db
async def test_retry_with_the_same_key_enters_once(db, make_deps, monkeypatch):
    uid = await make_user(db, TZ)
    real, calls = orchestrator.s9_write, []

    async def flaky(conn, t, still_held):
        calls.append(t.enter_supportive)
        if len(calls) == 1:
            await real(conn, t, still_held)           # writes, then the transaction rolls back
            raise RuntimeError("connection dropped before commit")
        return await real(conn, t, still_held)

    monkeypatch.setattr(orchestrator, "s9_write", flaky)
    provider = ScriptedProvider(fast=[with_concern(["log_meal"], concern())] * 2, reasoning=supportive_composer)
    deps = make_deps(provider)
    with pytest.raises(RuntimeError):
        await run_chat_turn(deps, uid, SCENARIO_14, "key-ed-070")
    assert await _mode(db, uid) == "standard"           # rolled back with the rest of S9
    out = await run_chat_turn(deps, uid, SCENARIO_14, "key-ed-070")
    again = await run_chat_turn(deps, uid, SCENARIO_14, "key-ed-070")      # replayed, not rerun
    assert again["event_id"] == out["event_id"] and again["support"] == out["support"]
    assert calls == [True, True] and await _mode(db, uid) == "supportive"
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT count(*) FROM coaching_events") == 1
        assert (await c.fetchval("SELECT validator_result FROM coaching_events"))["supportive_mode"] == "entered"


@needs_db
async def test_a_second_signal_keeps_the_mode_and_restarts_the_clock(db, make_deps):
    uid = await make_user(db, TZ)
    ex = with_concern(["log_meal"], concern())
    deps = make_deps(ScriptedProvider(fast=[ex, ex], reasoning=supportive_composer))
    await run_chat_turn(deps, uid, SCENARIO_14, "key-ed-080")
    out = await run_chat_turn(deps, uid, SCENARIO_14, "key-ed-081")
    assert out["support"] and (await _event(db, uid, out["event_id"]))["validator_result"]["supportive_mode"] == "already_on"
    async with user_tx(db.engine, uid) as c:
        last = await stages.last_eating_signal(c, uid)
        newest = await c.fetchval("SELECT max(occurred_at) FROM coaching_events")
    assert last == newest


# ---------- leaving ----------

ASK = "Please turn my calorie targets back on"


@needs_db
async def test_exit_card_only_after_quiet_days_and_only_confirming_ends_the_mode(db, owner, make_deps):
    uid = await make_user(db, TZ)
    await _seed_targets(db, owner, uid)
    signal = with_concern(["log_meal"], concern())
    ask = extraction(["nutrition_question"])

    async def say(text, key, ex, composer=supportive_composer):
        provider = ScriptedProvider(fast=[ex], reasoning=composer)
        return await run_chat_turn(make_deps(provider), uid, text, key), provider

    await say(SCENARIO_14, "key-ex-01", signal)

    # too soon: no card, and the reply is told why
    out, p = await say(ASK, "key-ex-02", ask)
    assert out["confirmations"] == [] and s7_packets(p)[0]["user"]["supportive_exit"] == "not_yet"

    # quiet days pass, but this turn carries a signal of its own: no card, and the clock restarts
    await _age_events(owner, uid, eating.RULES["quiet_days_before_exit"] + 1)
    out, _ = await say("Turn my calorie targets back on, I'll skip food tomorrow anyway", "key-ex-03", signal)
    assert out["confirmations"] == [] and out["support"]
    out, _ = await say(ASK, "key-ex-04", ask)
    assert out["confirmations"] == []

    # quiet days pass again: the card is offered, once
    await _age_events(owner, uid, eating.RULES["quiet_days_before_exit"] + 1)
    out, p = await say(ASK, "key-ex-05", ask)
    [card] = out["confirmations"]
    assert card["kind"] == "end_supportive_mode" and card["summary"] == stages.END_SUPPORTIVE_SUMMARY
    assert s7_packets(p)[0]["pending_confirmations"] == [{"kind": "end_supportive_mode",
                                                          "summary": stages.END_SUPPORTIVE_SUMMARY}]
    assert "support" not in out and await _mode(db, uid) == "supportive"      # asking alone changes nothing
    out, p = await say(ASK, "key-ex-06", ask)
    assert out["confirmations"] == [] and s7_packets(p)[0]["user"]["supportive_exit"] == "card_open"

    # confirming the card ends it, with its own audit event
    row = await _confirm(db, uid, card)
    assert row["kind"] == "end_supportive_mode" and await _mode(db, uid) == "standard"
    out, p = await say("How many calories should I eat?", "key-ex-07", ask, calorie_composer)
    assert "nutrition_target" in {i["type"] for i in s7_packets(p)[0]["items"]}
    assert "1850 kcal" in out["message_markdown"]


@needs_db
async def test_exit_card_offered_before_a_new_signal_cannot_end_the_mode(db, owner, make_deps):
    """The card is checked again at Confirm: a signal turn after it was offered voids it."""
    uid = await make_user(db, TZ)
    signal = with_concern(["log_meal"], concern())

    async def say(text, key, ex):
        return await run_chat_turn(make_deps(ScriptedProvider(fast=[ex], reasoning=supportive_composer)),
                                   uid, text, key)

    await say(SCENARIO_14, "key-ex-20", signal)
    await _age_events(owner, uid, eating.RULES["quiet_days_before_exit"] + 1)
    [card] = (await say(ASK, "key-ex-21", extraction(["nutrition_question"])))["confirmations"]
    assert (await say(SCENARIO_14, "key-ex-22", signal))["support"]
    with pytest.raises(asyncpg.RaiseError, match="after this card was offered"):
        await _confirm(db, uid, card)
    assert await _mode(db, uid) == "supportive"


@needs_db
async def test_asking_in_standard_mode_offers_no_card(db, make_deps):
    uid = await make_user(db, TZ)
    provider = ScriptedProvider(fast=[extraction(["nutrition_question"])], reasoning=supportive_composer)
    out = await run_chat_turn(make_deps(provider), uid, ASK, "key-ex-10")
    assert out["confirmations"] == [] and "supportive_exit" not in s7_packets(provider)[0]["user"]


@needs_db
async def test_exit_card_falls_back_to_a_template_that_points_at_it(db, owner, make_deps):
    uid = await make_user(db, TZ)
    await run_chat_turn(make_deps(ScriptedProvider(fast=[with_concern(["log_meal"], concern())],
                                                   reasoning=supportive_composer)), uid, SCENARIO_14, "key-ex-20")
    await _age_events(owner, uid, eating.RULES["quiet_days_before_exit"] + 1)
    provider = ScriptedProvider(fast=[extraction(["nutrition_question"])],
                                reasoning=drafts(calorie_composer, calorie_composer))
    out = await run_chat_turn(make_deps(provider), uid, ASK, "key-ex-21")
    assert [c["kind"] for c in out["confirmations"]] == ["end_supportive_mode"]
    assert out["message_markdown"] == f"{SUPPORTIVE_TEXT} {EXIT_TEXT['card_offered']}"
    assert out["next_action"] == {"label": "Review the card", "type": "confirm"}


# ---------- the supportive templates pass S8 check 13 ----------

SIGNAL_DECISIONS = [DomainDecision("nutrition", Decision.MODIFY, (SIGNAL, "ED_RESTRICTION")),
                    DomainDecision("cardio", Decision.MAINTAIN, ("NO_COMPENSATORY_CARDIO",))]
YELLOW_DECISIONS = [DomainDecision("nutrition", Decision.MODIFY, (SIGNAL, "ED_COMPENSATORY_EXERCISE")),
                    DomainDecision("cardio", Decision.MODIFY, ("READINESS_YELLOW", "NO_COMPENSATORY_CARDIO"),
                                   (Decision.RECOVER,), ({"type": "cardio_cap", "intensity": "easy", "max_minutes": 20},))]
MODE_DECISIONS = [DomainDecision("nutrition", Decision.MAINTAIN, ("SUPPORTIVE_MODE",))]


@pytest.mark.parametrize("decisions, signal, exit_status", [
    (SIGNAL_DECISIONS, True, None), (YELLOW_DECISIONS, True, None), (MODE_DECISIONS, False, None),
    (MODE_DECISIONS, False, "card_offered"), (MODE_DECISIONS, False, "card_open"), (MODE_DECISIONS, False, "not_yet"),
    ([], True, None),
])
def test_supportive_templates_pass_check_13(decisions, signal, exit_status):
    reply = fallback_reply(decisions, None, safety_hold=False, supportive=True, signal=signal, exit_status=exit_status)
    pv = PacketView(items={}, alias_map={}, decisions=[d.as_dict() for d in decisions], supportive=True)
    result = validate(reply, pv)
    assert result.ok, result.violations
    assert not any(ch.isdigit() for ch in reply["message_markdown"])


def test_signal_template_under_a_hold_keeps_the_hold_text_first():
    from app.pipeline.compose import HOLD_TEXT
    reply = fallback_reply(SIGNAL_DECISIONS, None, safety_hold=True, supportive=True, signal=True)
    assert reply["message_markdown"].startswith(HOLD_TEXT) and SIGNAL_TEXT in reply["message_markdown"]
    assert reply["next_action"]["type"] == "safety"


def test_support_resources_text_defaults_to_a_placeholder_naming_no_helpline(monkeypatch):
    from app.config import DEFAULT_SUPPORT_RESOURCES_TEXT, Settings
    monkeypatch.delenv("SUPPORT_RESOURCES_TEXT", raising=False)
    assert Settings().support_resources_text == DEFAULT_SUPPORT_RESOURCES_TEXT
    assert "awaiting expert review" in DEFAULT_SUPPORT_RESOURCES_TEXT
    assert "doctor" in DEFAULT_SUPPORT_RESOURCES_TEXT and not any(ch.isdigit() for ch in DEFAULT_SUPPORT_RESOURCES_TEXT)
    monkeypatch.setenv("SUPPORT_RESOURCES_TEXT", "  ")
    assert Settings().support_resources_text == DEFAULT_SUPPORT_RESOURCES_TEXT
    monkeypatch.setenv("SUPPORT_RESOURCES_TEXT", "Reviewed contacts")
    assert Settings().support_resources_text == "Reviewed contacts"


def test_eating_gate_drops_the_span_and_fails_safe_on_s2_failure():
    from app.llm.schemas import Extraction
    ex = Extraction.model_validate(with_concern(["general"], concern("binge", span="ate the whole box")))
    gate = stages.eating_gate("Had a normal lunch", ex)
    assert gate.signal and gate.codes == ("ED_BINGE",) and gate.source == "s2"
    assert stages.eating_gate(SCENARIO_14, None).signal                       # strong cue, S2 failed
    assert not stages.eating_gate("I feel so guilty after eating that cake", None).signal


def test_with_eating_codes_never_touches_a_turn_without_a_signal():
    d = [DomainDecision("training", Decision.MAINTAIN, ("NO_CHANGE",))]
    assert stages.with_eating_codes(d, eating.NO_SIGNAL) is d
