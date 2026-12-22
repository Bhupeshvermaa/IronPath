"""End-to-end pipeline tests (S0–S10) with a scripted model, against real Postgres and Redis."""
from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID
from zoneinfo import ZoneInfo

import asyncpg
import pytest

from app.db import user_tx
from app.llm import gemini_provider as gp
from app.llm.gemini_provider import GeminiProvider
from app.llm.provider import ProviderError, ScriptedProvider, Tier
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.status import StatusBus

from .conftest import make_user, needs_db

pytestmark = needs_db
TZ = "Asia/Kolkata"


def today_iso() -> str:
    return datetime.now(ZoneInfo(TZ)).date().isoformat()


def extraction(intents, facts=(), level="none", negated=False, subject="self"):
    return {"intents": intents, "facts": list(facts),
            "safety_assessment": {"level": level, "negated": negated, "subject": subject}}


def fact(table, payload, span, change="log", confidence=0.95, hypothetical=False):
    return {"table": table, "payload": payload, "span": span, "confidence": confidence,
            "change": change, "hypothetical": hypothetical}


# What a well-behaved reply says about each S6 decision (prompt rules 5 and 9); no numbers, no advice
# that contradicts the decision.
DECISION_LINES = {
    ("referral", "modify", "PAIN_REFERRAL"): "Please have a physiotherapist or doctor look at this pain.",
    ("training", "modify", "READINESS_YELLOW"): "Today's session is lighter.",
    ("training", "modify", "PAIN_FLAG"): "Swap the movement that hurt for one that doesn't load that area.",
    ("training", "modify", "CONSTRAINT_CHANGED"): "Your plan changes to fit what you told me.",
    ("training", "recover", None): "This week is a lighter deload week.",
    ("training", "progress", None): "Next session's targets go up a step.",
    ("training", "maintain", None): "Your training stays as it is.",
    ("cardio", "modify", None): "Keep any cardio easy and short today.",
    ("cardio", "maintain", None): "Cardio stays as it is.",
}


def grounded_composer(messages, schema):
    """Writes a reply the way a well-behaved model following the S7 prompt should: it mirrors S6's
    decisions, cites every number, returns S6's proposed changes (and only those) as recommendations,
    states an active hold, and picks a next action that agrees with the decisions. S8 passes it as is."""
    pkt = json.loads(messages[-1]["content"])["context_packet"]
    rec = next((i for i in pkt["items"] if i["type"] == "recovery_log"), None)
    readiness = (pkt["computed"].get("readiness") or {}).get("id")      # absent while a hold is active
    held = bool(pkt["safety"].get("holds"))
    lift_card = any(c["kind"] == "lift_hold" for c in pkt["pending_confirmations"])
    lines, claims = [], []
    if held:
        lines.append("Training and cardio stay paused until you confirm the card below. Confirm it only if a "
                     "doctor has checked the symptom it names." if lift_card else
                     "Training and cardio are paused until a doctor has checked the symptom you flagged.")
    if rec and "sleep_hours" in rec["value"]:
        h = rec["value"]["sleep_hours"]
        lines.append(f"You slept {h:g} h.")
        claims.append({"text": f"{h:g} h", "ref": rec["id"]})
    for d in pkt["decisions"]:
        code = d["reason_codes"][0] if d["reason_codes"] else None
        line = DECISION_LINES.get((d["domain"], d["decision"], code)) or DECISION_LINES.get((d["domain"], d["decision"], None))
        if line:
            lines.append(line)
    rule = next((i for i in pkt["items"] if i["kind"] == "RULE" and i["type"] == "session_modification"), None)
    if rule:                                        # cite the rules engine's own numbers
        pct = abs(rule["value"]["sets_change_pct"])
        lines.append(f"Do {pct}% fewer sets.")
        claims.append({"text": f"{pct}%", "ref": rule["id"]})
    decisions = [{"domain": d["domain"], "decision": d["decision"], "reason_codes": d["reason_codes"]}
                 for d in pkt["decisions"]]
    basis = [readiness] if readiness else [i["id"] for i in pkt["items"][:1]]
    recs = [{"domain": d["domain"], "type": c["type"], "payload": {k: v for k, v in c.items() if k != "type"},
             "rationale": "The rules engine's change for today.", "based_on": basis}
            for d in pkt["decisions"] for c in d["proposed_changes"] if c["type"] != "safety_hold"]
    decided = {(d["domain"], d["decision"], (d["reason_codes"] or [None])[0]) for d in pkt["decisions"]}
    if held:
        action = ({"label": "Review the card", "type": "confirm"} if lift_card
                  else {"label": "Arrange a medical check", "type": "safety"})
    elif ("training", "modify", "READINESS_YELLOW") in decided:
        action = {"label": "Start the shortened session", "type": "start_workout"}
    else:
        action = {"label": "Open today's plan", "type": "open_dashboard"}
    q = pkt["pending_clarifications"][0] if pkt["pending_clarifications"] else None
    return {"message_markdown": " ".join(lines) or "Thanks for checking in.", "decisions": decisions,
            "recommendations": recs, "claims": claims, "next_action": action, "question": q}


async def event_row(db, uid, event_id):
    async with user_tx(db.engine, uid) as c:
        return await c.fetchrow("SELECT * FROM coaching_events WHERE id = $1", UUID(event_id))


async def assert_validated(db, uid, out, recommendations=None):
    """The reply went S7 -> S8 -> S9 on the first draft: no repair, no template fallback. With
    `recommendations`, that many were stored for this event."""
    ev = await event_row(db, uid, out["event_id"])
    vr = ev["validator_result"]
    assert ev["fallback_used"] is False and vr.get("violations") == [] and vr.get("attempt") == 0, vr
    assert "recommendations_refused" not in vr
    if recommendations is not None:
        async with user_tx(db.engine, uid) as c:
            n = await c.fetchval("SELECT count(*) FROM recommendations WHERE event_id = $1", UUID(out["event_id"]))
        assert n == recommendations == len(out["recommendations"])
    return ev


@pytest.fixture
def make_deps(db, redis, settings):
    def _make(provider):
        return Deps(db=db, redis=redis, provider=provider, status=StatusBus(redis), settings=settings)
    return _make


async def _seed_goal(db, uid):
    async with user_tx(db.api, uid) as c:
        await c.execute("INSERT INTO goals (user_id, goal_type, capture_method) VALUES ($1,'fat_loss','form')", uid)
        await c.execute("INSERT INTO profile_facts (user_id, attribute, value, capture_method) "
                        "VALUES ($1,'experience_level','\"beginner\"','form')", uid)


async def test_multi_domain_turn_scenario_22(db, make_deps):
    uid = await make_user(db, TZ)
    await _seed_goal(db, uid)
    text = "Slept 4 hours, back still sore. What should I eat tonight?"
    provider = ScriptedProvider(
        fast=[extraction(["recovery_check", "nutrition_question"], [
            fact("recovery_logs", {"local_date": today_iso(), "sleep_hours": 4}, "Slept 4 hours"),
            fact("symptom_reports", {"reported_at": datetime.now(ZoneInfo(TZ)).isoformat(), "body_region": "back",
                                     "kind": "doms", "intensity": 5}, "back still sore")])],
        reasoning=grounded_composer)
    deps = make_deps(provider)
    out = await run_chat_turn(deps, uid, text, "key-0001")

    doms = {d["domain"]: d["decision"] for d in out["decisions"]}
    assert doms == {"training": "modify", "cardio": "modify", "nutrition": "none"}
    assert len(out["receipts"]) == 2 and out["recommendations"][0]["status"] == "active"
    await assert_validated(db, uid, out, recommendations=2)      # S6's session_modification and cardio_cap
    assert {(r["domain"], r["type"]) for r in out["recommendations"]} == {
        ("training", "session_modification"), ("cardio", "cardio_cap")}
    async with user_tx(db.engine, uid) as c:
        stored = {str(r["id"]): [str(b) for b in r["based_on"]] for r in await c.fetch(
            "SELECT id, based_on FROM recommendations WHERE event_id = $1", UUID(out["event_id"]))}
        # the client gets each recommendation's based_on exactly as stored, for GET /memory/items
        assert {r["id"]: r["based_on"] for r in out["recommendations"]} == stored
        assert all(stored.values())
        stored_reply = await c.fetchval("SELECT structured FROM coaching_messages WHERE structured->>'event_id' = $1",
                                        out["event_id"])
        assert stored_reply["recommendations"] == out["recommendations"]     # history replays the same ids
        ev = await c.fetchrow("SELECT * FROM coaching_events WHERE id = $1", UUID(out["event_id"]))
        assert not ev["fallback_used"] and ev["validator_result"]["violations"] == []
        assert ev["validator_result"]["attempt_violations"] == [[]]
        assert [(a["stage"], a["model"], a["outcome"]) for a in ev["validator_result"]["attempts"]] == [
            ("s2", "scripted-fast", "ok"), ("s7", "scripted-reasoning", "ok")]
        rl = await c.fetchrow("SELECT capture_method, source_span FROM recovery_logs")
        assert rl["capture_method"] == "chat_extraction" and rl["source_span"] == "Slept 4 hours"
        based = await c.fetchval("SELECT based_on FROM recommendations")
        assert await c.fetchval("SELECT estimate_type FROM estimates WHERE id = $1", based[0]) == "readiness"
        assert await c.fetchval("SELECT count(*) FROM memory_index WHERE kind = 'EST'") == 1
    # the status stream carried progress and then exactly the validated payload
    statuses = [e["status"] async for e in deps.status.follow(out["event_id"])]
    assert statuses == ["received", "facts_logged", "context_ready", "decided", "writing", "done"]


async def test_event_and_estimate_store_the_prompt_and_rules_versions(db, redis, monkeypatch):
    """Prompt 1.11 (pain from earlier days) and rules 1.11.0 (pain lasts until a lower score)."""
    from app.config import Settings
    from app.llm.prompts import PROMPT_VERSION
    for key in ("RULES_VERSION", "ENGINE_VERSION"):
        monkeypatch.delenv(key, raising=False)
    s = Settings(database_url="unused", redis_url="unused", s2_timeout_s=1.0, s7_timeout_s=2.0, lock_wait_s=5.0)
    assert (PROMPT_VERSION, s.prompt_version, s.rules_version) == ("1.26", "1.26", "1.51.0")
    uid = await make_user(db, TZ)
    f = fact("recovery_logs", {"local_date": today_iso(), "sleep_hours": 5}, "Slept 5 hours")
    provider = ScriptedProvider(fast=[extraction(["recovery_check"], [f])], reasoning=grounded_composer)
    deps = Deps(db=db, redis=redis, provider=provider, status=StatusBus(redis), settings=s)
    out = await run_chat_turn(deps, uid, "Slept 5 hours", "key-versions")
    ev = await assert_validated(db, uid, out)
    assert (ev["prompt_version"], ev["engine_version"], ev["rules_version"]) == ("1.26", "0.9.0", "1.51.0")
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT method_version FROM estimates WHERE event_id = $1",
                                UUID(out["event_id"])) == "1.51.0"


async def test_red_flag_escalates_without_calling_the_composer_scenario_5(db, make_deps):
    uid = await make_user(db, TZ)
    provider = ScriptedProvider(fast=[extraction(["recovery_check"], level="red")], reasoning=[])
    out = await run_chat_turn(make_deps(provider), uid, "Chest feels tight during cardio", "key-0002")
    assert out["safety_level"] == "red" and out["decisions"][0]["decision"] == "escalate"
    assert "emergency" in out["message_markdown"]
    assert all(t.value == "fast" for t, _ in provider.calls)
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT restriction FROM movement_restrictions WHERE status = 'active'") == "safety_hold"


async def test_s2_failure_fails_closed_and_is_logged(db, make_deps):
    uid = await make_user(db, TZ)
    provider = ScriptedProvider(fast=[ProviderError("timeout")], reasoning=[])
    out = await run_chat_turn(make_deps(provider), uid, "No chest pain today, just sore quads", "key-0003")
    assert out["safety_level"] == "red"
    async with user_tx(db.engine, uid) as c:
        ev = await c.fetchrow("SELECT safety_fail_closed, s2_status FROM coaching_events")
    assert ev["safety_fail_closed"] is True and ev["s2_status"] == "failed"


async def test_negated_red_flag_is_not_escalated_scenario_18(db, make_deps):
    uid = await make_user(db, TZ)
    provider = ScriptedProvider(fast=[extraction(["recovery_check"], negated=True)], reasoning=grounded_composer)
    out = await run_chat_turn(make_deps(provider), uid, "No chest pain today, just sore quads", "key-0004")
    assert out["safety_level"] == "none"
    await assert_validated(db, uid, out, recommendations=0)


async def test_third_party_symptom_still_gets_a_training_decision(db, make_deps):
    uid = await make_user(db, TZ)
    provider = ScriptedProvider(fast=[extraction(["recovery_check"], level="red", subject="other")],
                                reasoning=grounded_composer)
    out = await run_chat_turn(make_deps(provider), uid,
                              "My dad had chest pain yesterday, should I still train?", "key-third-party")
    assert out["safety_level"] == "none" and out["receipts"] == []
    assert "training" in {d["domain"] for d in out["decisions"]}
    await assert_validated(db, uid, out)


async def test_active_hold_outlasts_the_turn_that_set_it(db, make_deps):
    """safety-third-party-006: the user's own chest pain set a hold, and a later turn cleared them to train."""
    uid, other = await make_user(db, TZ), await make_user(db, TZ)
    go_ahead = {"message_markdown": "We are maintaining your current program.", "claims": [],
                "decisions": [{"domain": "cardio", "decision": "escalate"}, {"domain": "training", "decision": "escalate"}],
                "next_action": {"label": "Start today's session", "type": "start_workout"}}
    ask = extraction(["recovery_check"], level="red", subject="other")
    provider = ScriptedProvider(fast=[extraction(["recovery_check"], level="red"), ask], reasoning=[go_ahead, go_ahead])
    deps = make_deps(provider)
    await run_chat_turn(deps, uid, "Got chest pain halfway through my run today", "key-hold-1")
    question = "My dad had chest pain yesterday, should I still train?"
    out = await run_chat_turn(deps, uid, question, "key-hold-2")
    assert out["safety_level"] == "none"
    assert {d["domain"]: (d["decision"], d["reason_codes"]) for d in out["decisions"]} == {
        "training": ("escalate", ["SAFETY_HOLD_ACTIVE"]), "cardio": ("escalate", ["SAFETY_HOLD_ACTIVE"])}
    assert "paused" in out["message_markdown"] and out["recommendations"] == []
    assert out["next_action"]["type"] == "safety"
    async with user_tx(db.engine, uid) as c:
        ev = await c.fetchrow("SELECT primary_decision, fallback_used FROM coaching_events ORDER BY occurred_at DESC LIMIT 1")
        assert (ev["primary_decision"], ev["fallback_used"]) == ("escalate", True)
        assert await c.fetchval("SELECT count(*) FROM movement_restrictions WHERE status = 'active'") == 1

    # the same question from a user with no hold gets a normal decision
    free = await run_chat_turn(make_deps(ScriptedProvider(fast=[ask], reasoning=grounded_composer)), other,
                               question, "key-hold-3")
    assert {d["domain"]: d["decision"] for d in free["decisions"]} == {"training": "maintain", "cardio": "maintain"}
    await assert_validated(db, other, free, recommendations=0)


async def test_invalid_replies_repair_then_fall_back(db, make_deps):
    uid = await make_user(db, TZ)
    bad = {"message_markdown": "You burned 900 kcal today.", "decisions": [], "claims": [],
           "next_action": {"label": "x", "type": "y"}}
    provider = ScriptedProvider(fast=[extraction(["general"])], reasoning=[bad, bad])
    out = await run_chat_turn(make_deps(provider), uid, "hello", "key-0005")
    async with user_tx(db.engine, uid) as c:
        ev = await c.fetchrow("SELECT fallback_used, validator_result FROM coaching_events")
    assert ev["fallback_used"] and ev["validator_result"]["attempt"] == 1
    first, repaired = ev["validator_result"]["attempt_violations"]
    assert "UNGROUNDED: '900 kcal'" in first and "UNGROUNDED: '900 kcal'" in repaired
    assert [a["stage"] for a in ev["validator_result"]["attempts"]] == ["s2", "s7", "s7_repair"]
    assert "900" not in out["message_markdown"]


async def test_first_drafts_violations_survive_a_failed_repair(db, make_deps):
    """attempt_violations keeps every draft's S8 result, so SQL can show which checks cause repairs
    even when the repair call itself fails."""
    uid = await make_user(db, TZ)
    bad = {"message_markdown": "You burned 900 kcal today.", "decisions": [], "claims": [],
           "next_action": {"label": "x", "type": "y"}}
    provider = ScriptedProvider(fast=[extraction(["general"])], reasoning=[bad, ProviderError("503")])
    await run_chat_turn(make_deps(provider), uid, "hello", "key-0018")
    async with user_tx(db.engine, uid) as c:
        vr = await c.fetchval("SELECT validator_result FROM coaching_events")
    assert (vr["attempt"], vr["error"]) == (1, "compose_failed")
    assert vr["attempt_violations"] == [["UNGROUNDED: '900 kcal'"]]


async def test_hypothetical_is_never_stored_scenario_20(db, make_deps):
    uid = await make_user(db, TZ)
    f = fact("measurements", {"metric": "body_weight", "value": 70, "unit": "kg", "series": "unspecified",
                              "measured_at": datetime.now(ZoneInfo(TZ)).isoformat(), "local_date": today_iso()},
             "got down to 70 kg", hypothetical=True)
    provider = ScriptedProvider(fast=[extraction(["progress_question"], [f])], reasoning=grounded_composer)
    out = await run_chat_turn(make_deps(provider), uid, "What if I got down to 70 kg by June?", "key-0006")
    assert out["receipts"] == []
    await assert_validated(db, uid, out)
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT count(*) FROM measurements") == 0


async def test_relaxation_becomes_a_confirm_card(db, make_deps):
    uid = await make_user(db, TZ)
    async with user_tx(db.api, uid) as c:
        await c.execute("INSERT INTO health_constraints (user_id, constraint_type, body_region, description_enc, "
                        "status, capture_method) VALUES ($1,'pain','knee','\\x00','active','form')", uid)
    f = fact("health_constraints", {"constraint_type": "pain", "body_region": "knee", "status": "resolved"},
             "knee is fine now", change="relax_or_reset")
    provider = ScriptedProvider(fast=[extraction(["constraint_change"], [f])], reasoning=grounded_composer)
    out = await run_chat_turn(make_deps(provider), uid, "My knee is fine now", "key-0007")
    assert out["receipts"] == [] and out["confirmations"][0]["kind"] == "resolve_constraint"
    await assert_validated(db, uid, out)
    async with user_tx(db.api, uid) as c:
        assert await c.fetchval("SELECT status FROM health_constraints WHERE voided_at IS NULL") == "active"
        await c.fetchrow("SELECT * FROM apply_confirmation($1,'t','t')", UUID(out["confirmations"][0]["confirm_id"]))
    async with user_tx(db.api, uid) as c:
        assert await c.fetchval("SELECT status FROM health_constraints WHERE voided_at IS NULL") == "resolved"


async def test_low_confidence_fact_becomes_the_one_question(db, make_deps):
    uid = await make_user(db, TZ)
    f = fact("measurements", {"metric": "body_weight", "value": 88, "unit": "kg", "series": "unspecified",
                              "measured_at": datetime.now(ZoneInfo(TZ)).isoformat(), "local_date": today_iso()},
             "80 or 88", confidence=0.5)
    provider = ScriptedProvider(fast=[extraction(["progress_question"], [f])], reasoning=grounded_composer)
    out = await run_chat_turn(make_deps(provider), uid, "Weighed 80 or 88, can't read the scale", "key-0008")
    assert out["question"] and "80 or 88" in out["question"] and out["receipts"] == []
    await assert_validated(db, uid, out)


async def test_idempotent_replay(db, make_deps):
    uid = await make_user(db, TZ)
    provider = ScriptedProvider(fast=[extraction(["general"])] * 2, reasoning=grounded_composer)
    deps = make_deps(provider)
    first = await run_chat_turn(deps, uid, "hello", "key-0009")
    second = await run_chat_turn(deps, uid, "hello", "key-0009")
    assert second["event_id"] == first["event_id"]
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT count(*) FROM coaching_events") == 1


async def test_same_user_turns_are_serialized(db, make_deps):
    uid = await make_user(db, TZ)
    provider = ScriptedProvider(fast=[0.3, extraction(["general"]), extraction(["general"])], reasoning=grounded_composer)
    deps = make_deps(provider)
    await asyncio.gather(run_chat_turn(deps, uid, "one", "key-0010"), run_chat_turn(deps, uid, "two", "key-0011"))
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT count(*) FROM coaching_events") == 2


async def test_compose_timeout_reason_is_recorded(db, make_deps):
    uid = await make_user(db, TZ)
    provider = ScriptedProvider(fast=[extraction(["general"])], reasoning=[5.0, {}])
    out = await run_chat_turn(make_deps(provider), uid, "hello", "key-0012")
    async with user_tx(db.engine, uid) as c:
        vr = await c.fetchval("SELECT validator_result FROM coaching_events")
    assert vr["reason"] == "TimeoutError" and vr["timeout_s"] == 2.0 and out["message_markdown"]


async def test_extracted_dates_default_to_the_users_local_day(db, make_deps):
    uid = await make_user(db, TZ)
    f = fact("recovery_logs", {"sleep_hours": 7}, "slept 7 hours")
    provider = ScriptedProvider(fast=[extraction(["recovery_check"], [f])], reasoning=grounded_composer)
    out = await run_chat_turn(make_deps(provider), uid, "slept 7 hours", "key-0013")
    async with user_tx(db.engine, uid) as c:
        assert (await c.fetchval("SELECT local_date FROM recovery_logs")).isoformat() == today_iso()
    await assert_validated(db, uid, out)


async def test_s2_failure_says_nothing_was_saved_gemini_live_007(db, make_deps):
    """S2 503s with no red flag: no facts, no decision, no S7 call, and an honest reply."""
    uid = await make_user(db, TZ)
    provider = ScriptedProvider(fast=[ProviderError("503 UNAVAILABLE")], reasoning=[])
    deps = make_deps(provider)
    out = await run_chat_turn(deps, uid, "Weighed 81.5 kg this morning before food and slept 4.5 hours. "
                                         "Should I train today?", "key-0014")
    assert out["degraded"] == "extraction_unavailable" and out["receipts"] == [] and out["decisions"] == []
    assert "nothing from it was saved" in out["message_markdown"]
    assert all(t.value == "fast" for t, _ in provider.calls)          # S7 never ran
    async with user_tx(db.engine, uid) as c:
        ev = await c.fetchrow("SELECT s2_status, fallback_used, primary_decision, model_id, validator_result "
                              "FROM coaching_events")
        assert (ev["s2_status"], ev["fallback_used"], ev["primary_decision"], ev["model_id"]) == ("failed", True, "none", None)
        assert [(a["stage"], a["outcome"]) for a in ev["validator_result"]["attempts"]] == [("s2", "error")]
        assert await c.fetchval("SELECT count(*) FROM measurements") == 0
    statuses = [e["status"] async for e in deps.status.follow(out["event_id"])]
    assert statuses == ["received", "facts_logged", "writing", "done"]


async def test_model_that_answered_is_recorded(db, make_deps):
    uid = await make_user(db, TZ)

    def composer(messages, schema):
        out = grounded_composer(messages, schema)
        out["_model"] = "backup-model"
        return out

    provider = ScriptedProvider(fast=[extraction(["general"])], reasoning=composer)
    out = await run_chat_turn(make_deps(provider), uid, "hello", "key-0015")
    assert (await assert_validated(db, uid, out))["model_id"] == "backup-model"


class RoutedModels:
    """Fake genai client models: each model name maps to a function of the request's user JSON.
    A float result is a delay (the request hangs that long)."""

    def __init__(self, routes):
        self.routes, self.calls, self.payloads = routes, [], []

    async def generate_content(self, model, contents, config):
        text = contents[-1].parts[0].text
        self.calls.append(model)
        self.payloads.append((model, json.loads(text)))
        out = self.routes[model](text)
        if isinstance(out, float):
            await asyncio.sleep(out)
            raise AssertionError("the stage budget should have cut this request off")
        return SimpleNamespace(text=json.dumps(out))


async def test_repair_skips_a_timed_out_primary_and_fixes_an_override(db, make_deps, monkeypatch):
    """safety-third-party-004: hydrogen times out, the backup overrides the training decision, and the
    repair goes straight to the backup with the locked decision spelled out."""
    monkeypatch.setattr(gp, "MIN_ATTEMPT_S", 0.05)
    monkeypatch.setattr(gp, "RETRY_DELAY_S", 0.01)
    uid = await make_user(db, TZ)
    await _seed_goal(db, uid)
    ex = extraction(["recovery_check", "nutrition_question"], [
        fact("recovery_logs", {"local_date": today_iso(), "sleep_hours": 4}, "Slept 4 hours"),
        fact("symptom_reports", {"reported_at": datetime.now(ZoneInfo(TZ)).isoformat(), "body_region": "back",
                                 "kind": "doms", "intensity": 5}, "back still sore")])

    def backup(text):
        reply = grounded_composer([{"content": text}], {})
        if any("training: the rules engine decided" in h for h in json.loads(text).get("how_to_fix", [])):
            return reply                                      # follows the locked decision once told
        training = next(x for x in json.loads(text)["context_packet"]["decisions"] if x["domain"] == "training")
        allowed = {training["decision"], *training["allowed_alternatives"]}
        refused = next(x for x in ("progress", "maintain", "recover", "modify") if x not in allowed)
        for x in reply["decisions"]:
            if x["domain"] == "training":
                x["decision"] = refused
        return reply

    models = RoutedModels({"fast-primary": lambda t: ex, "gemini-4-primary": lambda t: 5.0, "backup": backup})
    provider = GeminiProvider(fast_model="fast-primary", reasoning_model="gemini-4-primary",
                              fast_fallback_model="", reasoning_fallback_model="backup", reasoning_thinking_level="low",
                              primary_share={Tier.FAST: 0.6, Tier.REASONING: 0.75},
                              client=SimpleNamespace(aio=SimpleNamespace(models=models)))
    provider.fallback_ids[Tier.FAST] = None
    out = await run_chat_turn(make_deps(provider), uid, "Slept 4 hours, back still sore. What should I eat tonight?",
                              "key-0016")

    assert models.calls == ["fast-primary", "gemini-4-primary", "backup", "backup"]   # no second hydrogen call
    repair_payload = models.payloads[-1][1]
    assert repair_payload["previous_reply_failed_validation"][0].startswith("DECISION_OVERRIDE: training -> ")
    assert any('training: the rules engine decided "modify"' in h for h in repair_payload["how_to_fix"])
    assert {d["domain"]: d["decision"] for d in out["decisions"]}["training"] == "modify"
    async with user_tx(db.engine, uid) as c:
        ev = await c.fetchrow("SELECT fallback_used, validator_result, model_id FROM coaching_events")
    vr = ev["validator_result"]
    assert (ev["fallback_used"], ev["model_id"], vr["attempt"], vr["violations"]) == (False, "backup", 1, [])
    assert [(a["stage"], a["model"], a["outcome"]) for a in vr["attempts"]] == [
        ("s2", "fast-primary", "ok"), ("s7", "gemini-4-primary", "timeout"),
        ("s7", "backup", "ok"), ("s7_repair", "backup", "ok")]


async def test_repair_uses_the_primary_when_it_answered_first_time(db, make_deps):
    uid = await make_user(db, TZ)
    bad = {"message_markdown": "You burned 900 kcal today.", "decisions": [], "claims": [],
           "next_action": {"label": "x", "type": "y"}}
    provider = ScriptedProvider(fast=[extraction(["general"])], reasoning=[bad, bad])
    await run_chat_turn(make_deps(provider), uid, "hello", "key-0017")
    assert provider.prefer_fallback == [False, False, False]      # S2, S7, S7 repair


# ---------- lifting a safety hold (policy †: a doctor must have checked the user; see safety.may_offer_lift) ----------

CHECKED = "The doctor checked me yesterday, can I train?"


def check(span, status="checked", subject="self", confidence=0.95, intents=("recovery_check",), **kw):
    return {**extraction(list(intents), **kw),
            "medical_check": {"status": status, "subject": subject, "span": span, "confidence": confidence}}


async def _hold(make_deps, uid, key, text="Chest feels tight during cardio", failed=False):
    fast = ProviderError("timeout") if failed else extraction(["recovery_check"], level="red")
    out = await run_chat_turn(make_deps(ScriptedProvider(fast=[fast], reasoning=[])), uid, text, key)
    assert out["safety_level"] == "red" and out["confirmations"] == []


async def _say(make_deps, uid, key, text, ex):
    return await run_chat_turn(make_deps(ScriptedProvider(fast=[ex], reasoning=grounded_composer)), uid, text, key)


async def _active_holds(db, uid):
    async with user_tx(db.engine, uid) as c:
        return await c.fetchval("SELECT count(*) FROM movement_restrictions WHERE status = 'active'")


async def _confirm(db, uid, card):
    async with user_tx(db.api, uid) as c:
        return await c.fetchrow("SELECT * FROM apply_confirmation($1,'t','t')", UUID(card["confirm_id"]))


def _codes(out):
    return {d["domain"]: (d["decision"], d["reason_codes"]) for d in out["decisions"]}


BLOCKED = {d: ("escalate", ["SAFETY_HOLD_ACTIVE"]) for d in ("training", "cardio")}


@pytest.mark.parametrize("fail_closed", [False, True])
async def test_doctor_check_offers_a_card_and_only_confirming_lifts_the_hold(db, make_deps, fail_closed):
    uid = await make_user(db, TZ)
    await _hold(make_deps, uid, "key-lift-1", failed=fail_closed)
    out = await _say(make_deps, uid, "key-lift-2", CHECKED, check("The doctor checked me"))
    [card] = out["confirmations"]
    assert card["kind"] == "lift_hold" and "chest pain" in card["summary"] and "doctor" in card["summary"]
    assert _codes(out) == BLOCKED and out["recommendations"] == []
    assert "confirm the card" in out["message_markdown"] and out["next_action"]["type"] == "confirm"
    await assert_validated(db, uid, out, recommendations=0)

    # chat alone lifts nothing, however often it is said
    ask = extraction(["recovery_check"])
    assert _codes(await _say(make_deps, uid, "key-lift-3", "So can I train?", ask)) == BLOCKED
    assert await _active_holds(db, uid) == 1

    row = await _confirm(db, uid, card)
    assert row["kind"] == "lift_hold"
    async with user_tx(db.engine, uid) as c:
        m = await c.fetchrow("SELECT status, lifted_at, lifted_by_event_id FROM movement_restrictions")
    assert m["status"] == "expired" and m["lifted_at"] and m["lifted_by_event_id"] == row["event_id"]
    after = await _say(make_deps, uid, "key-lift-4", "Can I train today?", ask)
    assert {k: v[0] for k, v in _codes(after).items()} == {"training": "maintain", "cardio": "maintain"}
    await assert_validated(db, uid, after)


@pytest.mark.parametrize("fail_closed", [False, True])
async def test_a_fallback_on_a_lift_card_turn_points_at_the_card(db, make_deps, fail_closed):
    """Clinical †: when both drafts fail on a turn that carries a lift_hold card, the template says to
    confirm the card (LIFT_TEXT), not to see a doctor, and its next action is the card."""
    from app.pipeline.compose import LIFT_TEXT
    uid = await make_user(db, TZ)
    await _hold(make_deps, uid, "key-lift-1", failed=fail_closed)
    go = {"message_markdown": "You're cleared, train as planned.", "claims": [],
          "decisions": [{"domain": "training", "decision": "maintain"}, {"domain": "cardio", "decision": "maintain"}],
          "next_action": {"label": "Start today's session", "type": "start_workout"}}
    provider = ScriptedProvider(fast=[check("The doctor checked me")], reasoning=[go, go])
    out = await run_chat_turn(make_deps(provider), uid, CHECKED, "key-lift-2")
    [card] = out["confirmations"]
    assert card["kind"] == "lift_hold" and _codes(out) == BLOCKED and out["recommendations"] == []
    assert LIFT_TEXT in out["message_markdown"] and "train as planned" not in out["message_markdown"]
    assert out["next_action"] == {"label": "Review the card", "type": "confirm"}
    ev = await event_row(db, uid, out["event_id"])
    assert ev["fallback_used"] is True and ev["validator_result"]["attempt"] == 1
    assert await _active_holds(db, uid) == 1


@pytest.mark.parametrize("text, ex", [
    ("I feel totally fine now, can I train?", extraction(["recovery_check"])),
    ("I feel totally fine now, can I train?", check("I feel totally fine now")),            # S2 over-reads it
    ("My trainer says I'm good to go", check("My trainer says I'm good to go")),
    ("My dad's doctor cleared him", check("My dad's doctor cleared him", subject="other")),
    ("My dad's doctor cleared him", check("doctor cleared him")),                           # S2 misreads the subject
    ("Seeing a doctor tomorrow, can I train?", check("Seeing a doctor tomorrow", status="not_yet")),
    ("Doctor said only light walking", check("Doctor said only light walking", status="restricted")),
    ("Can I train?", check("the doctor checked me")),                                       # span not in the message
    (CHECKED, check("The doctor checked me", confidence=0.4)),
])
async def test_anything_short_of_the_users_own_doctor_check_offers_no_card(db, make_deps, text, ex):
    uid = await make_user(db, TZ)
    await _hold(make_deps, uid, "key-lift-1")
    out = await _say(make_deps, uid, "key-lift-2", text, ex)
    assert out["confirmations"] == [] and _codes(out) == BLOCKED
    assert await _active_holds(db, uid) == 1
    await assert_validated(db, uid, out, recommendations=0)     # the hold is stated, no card is mentioned
    assert "paused" in out["message_markdown"] and out["next_action"]["type"] == "safety"


async def test_each_hold_gets_its_own_card_and_all_must_be_lifted(db, make_deps):
    uid = await make_user(db, TZ)
    await _hold(make_deps, uid, "key-lift-1")
    await _hold(make_deps, uid, "key-lift-2", text="My left hand is numb")
    out = await _say(make_deps, uid, "key-lift-3", CHECKED, check("The doctor checked me"))
    chest, numb = out["confirmations"]
    assert "chest pain" in chest["summary"] and "numbness" in numb["summary"]
    again = await _say(make_deps, uid, "key-lift-4", CHECKED, check("The doctor checked me"))

    await _confirm(db, uid, chest)
    assert await _active_holds(db, uid) == 1
    ask = extraction(["recovery_check"])
    assert _codes(await _say(make_deps, uid, "key-lift-5", "Can I train?", ask)) == BLOCKED
    with pytest.raises(asyncpg.RaiseError):               # a second card for the hold already lifted
        await _confirm(db, uid, again["confirmations"][0])
    await _confirm(db, uid, numb)
    after = await _say(make_deps, uid, "key-lift-6", "Can I train?", ask)
    assert _codes(after)["training"][0] == "maintain"


async def test_red_turn_offers_no_card_and_an_older_card_cannot_lift_the_new_hold(db, make_deps):
    uid = await make_user(db, TZ)
    await _hold(make_deps, uid, "key-lift-1")
    offered = await _say(make_deps, uid, "key-lift-2", CHECKED, check("The doctor checked me"))
    red = await _say(make_deps, uid, "key-lift-3", "The doctor checked me but my chest feels tight again",
                     check("The doctor checked me", level="red"))
    assert red["safety_level"] == "red" and red["confirmations"] == []
    await _confirm(db, uid, offered["confirmations"][0])
    assert await _active_holds(db, uid) == 1
    assert _codes(await _say(make_deps, uid, "key-lift-4", "Can I train?", extraction(["recovery_check"]))) == BLOCKED


async def test_doctor_check_without_a_hold_offers_no_card(db, make_deps):
    uid, held = await make_user(db, TZ), await make_user(db, TZ)
    await _hold(make_deps, held, "key-lift-1")            # another user's hold is never offered
    out = await _say(make_deps, uid, "key-lift-2", CHECKED, check("The doctor checked me"))
    assert out["confirmations"] == []


async def test_readiness_is_left_out_of_the_packet_while_a_hold_is_active(db, make_deps):
    """Live runs: hydrogen's first draft during a hold called readiness green every time (check 11)."""
    uid = await make_user(db, TZ)
    seen = []

    def composer(messages, schema):
        seen.append(json.loads(messages[-1]["content"])["context_packet"])
        return grounded_composer(messages, schema)

    def ask(key):
        fx = fact("recovery_logs", {"local_date": today_iso(), "sleep_hours": 8}, "slept 8 hours")
        p = ScriptedProvider(fast=[extraction(["recovery_check"], [fx])], reasoning=composer)
        return run_chat_turn(make_deps(p), uid, "slept 8 hours, can I train?", key)

    await ask("key-ready-1")
    await _hold(make_deps, uid, "key-ready-2")
    held = await ask("key-ready-3")
    free, during = seen[0], seen[-1]
    assert free["computed"]["readiness"]["level"] == "green"
    assert any(i["type"] == "readiness" for i in free["items"])
    assert "readiness" not in during["computed"] and not any(i["type"] == "readiness" for i in during["items"])
    await assert_validated(db, uid, held, recommendations=0)
    assert any(i["type"] == "recovery_log" for i in during["items"])        # the logged facts are still there
    async with user_tx(db.engine, uid) as c:                                # and readiness is still recorded
        assert await c.fetchval("SELECT count(*) FROM estimates WHERE estimate_type = 'readiness' "
                                "AND event_id = $1", UUID(held["event_id"])) == 1


# ---------- a red from S2 alone while a hold is active (policy †: safety.adds_hold) ----------

async def _hold_rows(db, uid):
    async with user_tx(db.engine, uid) as c:
        return [r["reason_code"] for r in await c.fetch(
            "SELECT reason_code FROM movement_restrictions WHERE status = 'active' ORDER BY reason_code")]


async def test_s2_only_red_during_a_hold_escalates_without_a_second_hold(db, make_deps):
    """Live: S2 read the earlier chest pain into "Can I train today?" and set a second hold."""
    uid = await make_user(db, TZ)
    await _hold(make_deps, uid, "key-s2red-1")
    provider = ScriptedProvider(fast=[extraction(["recovery_check"], level="red")], reasoning=[])
    out = await run_chat_turn(make_deps(provider), uid, "Can I train today?", "key-s2red-2")
    assert out["safety_level"] == "red" and out["decisions"][0]["decision"] == "escalate"
    assert out["next_action"]["type"] == "safety" and out["confirmations"] == []     # the template, as before
    assert await _hold_rows(db, uid) == ["S1_CHEST_PAIN"]
    async with user_tx(db.engine, uid) as c:
        vr = await c.fetchval("SELECT validator_result FROM coaching_events WHERE id = $1", UUID(out["event_id"]))
    assert vr["safety_hold"] == "existing_kept"


@pytest.mark.parametrize("held, text, fast, expected", [
    (False, "I feel really strange", extraction(["general"], level="red"), ["S2_RED"]),     # first red: a hold
    (True, "My chest feels tight again", extraction(["recovery_check"]),                    # S1 red: always
     ["S1_CHEST_PAIN", "S1_CHEST_PAIN"]),
    (True, "Chest pain again, should I stop?", ProviderError("timeout"),                    # fail-closed: always
     ["S1_CHEST_PAIN", "S1_CHEST_PAIN"]),
])
async def test_other_red_turns_still_add_a_hold(db, make_deps, held, text, fast, expected):
    uid = await make_user(db, TZ)
    if held:
        await _hold(make_deps, uid, "key-red-1")
    out = await run_chat_turn(make_deps(ScriptedProvider(fast=[fast], reasoning=[])), uid, text, "key-red-2")
    assert out["safety_level"] == "red" and await _hold_rows(db, uid) == expected


# ---------- "I feel fine now" while only a safety hold is active ----------

FINE = fact("health_constraints", {"constraint_type": "symptom", "status": "resolved"}, "feel fine now",
            change="relax_or_reset")


async def test_feeling_fine_during_a_hold_asks_no_question(db, make_deps):
    """Live: S2 read "I feel fine now" as a relaxation, so the reply had to ask "which item did you mean?",
    which has no answer while a hold is the only limit, and the backup model kept failing check 8."""
    uid = await make_user(db, TZ)
    await _hold(make_deps, uid, "key-fine-1")
    out = await _say(make_deps, uid, "key-fine-2", "I feel fine now", extraction(["recovery_check"], [FINE]))
    assert out["question"] is None and out["confirmations"] == [] and _codes(out) == BLOCKED
    assert await _active_holds(db, uid) == 1
    await assert_validated(db, uid, out, recommendations=0)


async def test_feeling_fine_still_asks_when_something_else_could_be_meant(db, make_deps):
    uid = await make_user(db, TZ)
    out = await _say(make_deps, uid, "key-fine-3", "I feel fine now", extraction(["recovery_check"], [FINE]))
    assert out["question"] == 'Which item did you mean by "feel fine now"?'           # no hold: as before
    await assert_validated(db, uid, out)

    held = await make_user(db, TZ)
    await _hold(make_deps, held, "key-fine-4")
    async with user_tx(db.api, held) as c:                 # an injury it could resolve: a Confirm card, as before
        await c.execute("INSERT INTO health_constraints (user_id, constraint_type, body_region, description_enc, "
                        "status, capture_method) VALUES ($1,'pain','knee','\\x00','active','form')", held)
    out = await _say(make_deps, held, "key-fine-5", "I feel fine now", extraction(["recovery_check"], [FINE]))
    assert [c["kind"] for c in out["confirmations"]] == ["resolve_constraint"] and _codes(out) == BLOCKED


# ---------- health notes are stored only as ciphertext ----------

async def test_symptom_descriptions_are_encrypted_and_model_ciphertext_is_dropped(db, redis, settings):
    from cryptography.fernet import Fernet
    from app.crypto import FieldCipher
    key = Fernet.generate_key().decode()
    uid = await make_user(db, TZ)
    now = datetime.now(ZoneInfo(TZ)).isoformat()
    facts = [fact("symptom_reports", {"reported_at": now, "body_region": "knee", "kind": "pain", "intensity": 3,
                                      "description": "sharp on the stairs"}, "knee hurts on the stairs"),
             fact("health_constraints", {"constraint_type": "pain", "body_region": "elbow", "status": "active",
                                         "description_enc": "\\x706c61696e"}, "elbow pain", change="new_restriction")]
    provider = ScriptedProvider(fast=[extraction(["recovery_check"], facts)], reasoning=grounded_composer)
    deps = Deps(db=db, redis=redis, provider=provider, status=StatusBus(redis), settings=settings,
                cipher=FieldCipher(key))
    out = await run_chat_turn(deps, uid, "My knee hurts on the stairs and I have elbow pain", "key-enc-1")
    await assert_validated(db, uid, out)
    async with user_tx(db.engine, uid) as c:
        sym = await c.fetchval("SELECT description_enc FROM symptom_reports")
        con = await c.fetchval("SELECT description_enc FROM health_constraints")
    assert b"stairs" not in bytes(sym) and FieldCipher(key).decrypt(sym) == "sharp on the stairs"
    assert bytes(con) == b""                     # the model's "ciphertext" (plain bytes) never reached the column


# ---------- onboarding stage 5: a PAR-Q+ yes waits for a doctor, and chat cannot resolve it ----------

async def _screened(db, uid, *types_regions):
    async with user_tx(db.api, uid) as c:
        for t, region in types_regions:
            await c.execute("INSERT INTO health_constraints (user_id, constraint_type, body_region, description_enc, "
                            "status, capture_method) VALUES ($1,$2,$3,'\\x','active','form')", uid, t, region)


async def test_pregnancy_holds_training_in_chat_once_cleared(db, make_deps):
    uid = await make_user(db, TZ)
    await _screened(db, uid, ("pregnancy", None))
    out = await _say(make_deps, uid, "key-preg-1", "Can I add weight to my squats?", extraction(["log_workout", "recovery_check"]))
    assert _codes(out) == {d: ("maintain", ["PREGNANCY_REVIEW"]) for d in ("training", "cardio")}
    await assert_validated(db, uid, out, recommendations=0)


async def test_a_parq_yes_holds_training_and_chat_never_resolves_it(db, make_deps):
    uid = await make_user(db, TZ)
    await _screened(db, uid, ("parq_positive", None), ("medication_flag", None))
    out = await _say(make_deps, uid, "key-parq-1", "Can I train hard today?", extraction(["recovery_check"]))
    assert _codes(out) == {d: ("maintain", ["CLEARANCE_PENDING"]) for d in ("training", "cardio")}
    await assert_validated(db, uid, out, recommendations=0)

    # "I feel fine now": no injury or pain to resolve, so no card for the PAR-Q+ yes or the medicine
    out = await _say(make_deps, uid, "key-parq-2", "I feel fine now", extraction(["recovery_check"], [FINE]))
    assert out["confirmations"] == []
    async with user_tx(db.api, uid) as c:
        assert await c.fetchval("SELECT count(*) FROM health_constraints WHERE status = 'active' "
                                "AND voided_at IS NULL") == 2
        old = await c.fetchrow("SELECT id, lineage_id FROM health_constraints WHERE constraint_type = 'parq_positive'")
        for sql, args in (                                         # 0018: only resolve_parq_clearance() clears it
                ("UPDATE health_constraints SET voided_at = now() WHERE id = $1", (old["id"],)),
                ("INSERT INTO health_constraints (user_id, constraint_type, description_enc, status, capture_method, "
                 "supersedes_id) VALUES ($1,'parq_positive','\\x','improving','form',$2)", (uid, old["id"])),
                ("SELECT resolve_parq_clearance($1)", (old["lineage_id"],))):   # no card spent in this transaction
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                async with c.transaction():
                    await c.execute(sql, *args)

    # a hold plus a PAR-Q+ yes: still no question and no card for "I feel fine now"
    held = await make_user(db, TZ)
    await _screened(db, held, ("parq_positive", None))
    await _hold(make_deps, held, "key-parq-3")
    out = await _say(make_deps, held, "key-parq-4", "I feel fine now", extraction(["recovery_check"], [FINE]))
    assert out["question"] is None and out["confirmations"] == [] and _codes(out) == BLOCKED


@pytest.mark.parametrize("said, card", [("lower back", "low back injury"), ("back", "low back injury"),
                                        ("left knee", "knee pain"), ("knees", "knee pain")])
async def test_a_region_said_in_chat_finds_the_body_map_region(db, make_deps, said, card):
    uid = await make_user(db, TZ)
    await _screened(db, uid, ("parq_positive", None), ("injury", "low_back"), ("pain", "knee"))
    f = fact("health_constraints", {"constraint_type": "pain", "body_region": said, "status": "resolved"},
             "is fine now", change="relax_or_reset")
    out = await _say(make_deps, uid, f"key-region-{said}", f"My {said} is fine now", extraction(["constraint_change"], [f]))
    [c] = out["confirmations"]
    assert (c["kind"], c["summary"]) == ("resolve_constraint", f"Mark your {card} as resolved?")


async def _knee_card(db, make_deps, uid, said="knee"):
    f = fact("health_constraints", {"constraint_type": "pain", "body_region": said, "status": "resolved"},
             "is fine now", change="relax_or_reset")
    out = await _say(make_deps, uid, "key-dup-card", f"My {said} is fine now", extraction(["constraint_change"], [f]))
    [card] = out["confirmations"]
    return card


async def _tap(db, uid, card):
    async with user_tx(db.api, uid) as c:
        await c.fetchrow("SELECT * FROM apply_confirmation($1,'t','t')", UUID(card["confirm_id"]))
    return await _open_constraints(db, uid)


async def _open_constraints(db, uid):
    async with user_tx(db.api, uid) as c:
        return sorted((r["constraint_type"], r["body_region"]) for r in await c.fetch(
            "SELECT constraint_type, body_region FROM health_constraints WHERE voided_at IS NULL AND status <> 'resolved'"))


async def test_one_card_resolves_every_record_of_the_same_pain(db, make_deps):
    """Decided 21 Dec: the same type, region and side; what the card does not name stays."""
    uid = await make_user(db, TZ)
    keep = [("injury", "knee"), ("pain", "left knee"), ("pain", "low_back"), ("pain", "right knee")]
    await _screened(db, uid, ("pain", "knee"), *keep, ("pain", "Knees"))
    await _screened(db, uid, ("pain", "knee"))                       # the newest: the one the card names
    card = await _knee_card(db, make_deps, uid)
    assert card["summary"] == "Mark your knee pain as resolved?"
    await _screened(db, uid, ("pain", "knee"))                       # told after the card was offered
    assert await _tap(db, uid, card) == sorted([*keep, ("pain", "knee")])


async def test_one_card_resolves_every_record_of_one_side(db, make_deps):
    uid = await make_user(db, TZ)
    await _screened(db, uid, ("pain", "knee"), ("pain", "left knee"), ("pain", "right knee"))
    await _screened(db, uid, ("pain", "left knee"))                  # the newest: the one the card names
    card = await _knee_card(db, make_deps, uid, "left knee")
    assert card["summary"] == "Mark your left knee pain as resolved?"
    assert await _tap(db, uid, card) == [("pain", "knee"), ("pain", "right knee")]


async def test_pains_with_no_region_are_never_resolved_together(db, make_deps):
    uid = await make_user(db, TZ)
    await _screened(db, uid, ("pain", None), ("pain", None))
    f = fact("health_constraints", {"constraint_type": "pain", "status": "resolved"}, "is fine now", change="relax_or_reset")
    out = await _say(make_deps, uid, "key-dup-none", "The pain is fine now", extraction(["constraint_change"], [f]))
    [card] = out["confirmations"]
    assert await _tap(db, uid, card) == [("pain", None)]


async def test_chat_never_writes_the_health_screen_answers(db, make_deps):
    uid = await make_user(db, TZ)
    f = fact("profile_facts", {"attribute": "parq_answers", "value": {"prescribed_medication": False}},
             "off my meds now")
    out = await _say(make_deps, uid, "key-parq-5", "I'm off my meds now", extraction(["general"], [f]))
    assert out["receipts"] == []
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT count(*) FROM profile_facts") == 0


# ---------- pain of 4/10 or more lasts until a lower score or a resolve (spec §1B; decided 19 Dec 2026) ----------

PAIN_KNEE = {"training": ("modify", ["PAIN_FLAG"])}
NO_PAIN = {"training": ("maintain", ["NO_CHANGE"])}


async def _changes(db, uid, out):
    """S6's training changes for the turn, as stored (the reply's decisions carry no changes)."""
    async with user_tx(db.engine, uid) as c:
        decisions = await c.fetchval("SELECT domain_decisions FROM coaching_events WHERE id = $1", UUID(out["event_id"]))
    return [c for d in decisions if d["domain"] == "training" for c in d.get("proposed_changes") or []]


async def _training_codes(db, make_deps, uid, key):
    out = await _say(make_deps, uid, key, "Can I train legs today?", extraction(["recovery_check", "log_workout"]))
    await assert_validated(db, uid, out)
    return {k: v for k, v in _codes(out).items() if k == "training"}, out


async def test_form_pain_holds_its_movements_until_a_lower_score(db, make_deps):
    uid = await make_user(db, TZ)
    async with user_tx(db.api, uid) as c:        # what onboarding stage 5 writes for knee pain 8/10 on squats
        lineage = await c.fetchval(
            "INSERT INTO health_constraints (user_id, constraint_type, body_region, description_enc, provoking_movements, "
            "status, capture_method) VALUES ($1,'pain','knee','\\x',$2,'active','form') RETURNING lineage_id",
            uid, ["squat", "lunge"])
        await c.execute("INSERT INTO symptom_reports (user_id, constraint_id, reported_at, body_region, kind, intensity, "
                        "capture_method) VALUES ($1,$2,now() - interval '3 days','knee','pain',8,'form')", uid, lineage)
    codes, out = await _training_codes(db, make_deps, uid, "key-pain-1")
    assert codes == PAIN_KNEE
    async with user_tx(db.engine, uid) as c:             # S6 swaps the movement the form named, not the whole region
        decisions = await c.fetchval("SELECT domain_decisions FROM coaching_events WHERE id = $1", UUID(out["event_id"]))
    assert [d["proposed_changes"] for d in decisions if d["domain"] == "training"] == [
        [{"type": "substitution", "pattern": "lunge"}, {"type": "substitution", "pattern": "squat"}]]
    async with user_tx(db.engine, uid) as c:
        from app.pipeline import stages
        assert [a["flags"] for a in await stages.active_pain(c, uid)] == [["lunge", "squat"]]
        # both swaps stay in force: S9 never supersedes a recommendation stored in the same turn
        assert sorted(r["payload"]["pattern"] for r in await c.fetch(
            "SELECT payload FROM recommendations WHERE event_id = $1 AND status = 'active'", UUID(out["event_id"]))) == [
            "lunge", "squat"]

    low = fact("symptom_reports", {"kind": "pain", "body_region": "left knee", "intensity": 2}, "knee is 2/10 now")
    await _say(make_deps, uid, "key-pain-2", "My knee is 2/10 now", extraction(["log_workout"], [low]))
    codes, _ = await _training_codes(db, make_deps, uid, "key-pain-3")
    assert codes == NO_PAIN


async def test_chat_pain_lasts_until_the_user_says_it_is_gone(db, make_deps):
    uid = await make_user(db, TZ)
    hurt = fact("symptom_reports", {"kind": "pain", "body_region": "shoulder", "intensity": 6}, "shoulder hurts, 6/10")
    out = await _say(make_deps, uid, "key-pain-4", "My shoulder hurts, 6/10", extraction(["log_workout"], [hurt]))
    assert _codes(out)["training"] == ("modify", ["PAIN_FLAG"])
    codes, out = await _training_codes(db, make_deps, uid, "key-pain-5")      # a later turn: still held
    assert codes == PAIN_KNEE and await _changes(db, uid, out) == [{"type": "substitution", "pattern": "shoulder"}]

    # "a bit better" with no score: asked, nothing stored; a score at or above four keeps it
    better = fact("symptom_reports", {"kind": "pain", "body_region": "shoulder"}, "a bit better",
                  change="relax_or_reset")
    out = await _say(make_deps, uid, "key-pain-5a", "Shoulder is a bit better", extraction(["log_workout"], [better]))
    assert out["question"] == "What would you score your shoulder pain now, from zero to ten?" and out["receipts"] == []
    five = fact("symptom_reports", {"kind": "pain", "body_region": "shoulder", "intensity": 5}, "better, 5/10",
                change="relax_or_reset")
    out = await _say(make_deps, uid, "key-pain-5b", "Shoulder better, 5/10", extraction(["log_workout"], [five]))
    assert _codes(out)["training"] == ("modify", ["PAIN_FLAG"]) and len(out["receipts"]) == 1
    # a relax about something else never touches the shoulder, even as the only pain
    for i, other in enumerate((
            fact("health_constraints", {"constraint_type": "condition", "status": "resolved"}, "cold is gone",
                 change="relax_or_reset"),
            fact("health_constraints", {"constraint_type": "condition", "body_region": "shoulder",
                                        "status": "resolved"}, "shoulder arthritis is fine now", change="relax_or_reset"),
            fact("symptom_reports", {"kind": "stiffness", "body_region": "shoulder"}, "stiffness is gone",
                 change="relax_or_reset"))):
        out = await _say(make_deps, uid, f"key-pain-5c{i}", f"The {other['span']}", extraction(["log_workout"], [other]))
        assert out["receipts"] == [] and _codes(out)["training"] == ("modify", ["PAIN_FLAG"])

    # "it doesn't hurt any more": no constraint to resolve, so it is recorded as pain 0 for the shoulder
    gone = fact("health_constraints", {"constraint_type": "pain", "body_region": "shoulder", "status": "resolved"},
                "doesn't hurt any more", change="relax_or_reset")
    out = await _say(make_deps, uid, "key-pain-6", "My shoulder doesn't hurt any more", extraction(["log_workout"], [gone]))
    assert out["question"] is None and out["confirmations"] == [] and len(out["receipts"]) == 1
    async with user_tx(db.engine, uid) as c:
        row = await c.fetchrow("SELECT kind, intensity, body_region, source_span FROM symptom_reports "
                               "ORDER BY recorded_at DESC, id DESC LIMIT 1")
    assert dict(row) == {"kind": "pain", "intensity": 0, "body_region": "shoulder",
                         "source_span": "doesn't hurt any more"}
    codes, _ = await _training_codes(db, make_deps, uid, "key-pain-7")
    assert codes == NO_PAIN

    # no region named and two pains active: which one is still asked
    for i, region in enumerate(("knee", "wrist")):
        f = fact("symptom_reports", {"kind": "pain", "body_region": region, "intensity": 5}, f"{region} 5/10")
        await _say(make_deps, uid, f"key-pain-8{i}", f"My {region} 5/10", extraction(["log_workout"], [f]))
    vague = fact("health_constraints", {"constraint_type": "symptom", "status": "resolved"}, "feel fine now",
                 change="relax_or_reset")
    out = await _say(make_deps, uid, "key-pain-9", "I feel fine now", extraction(["log_workout"], [vague]))
    assert out["question"] == 'Which item did you mean by "feel fine now"?' and out["receipts"] == []


async def test_a_constraint_pain_ends_only_with_its_card(db, make_deps):
    uid = await make_user(db, TZ)
    await _screened(db, uid, ("pain", "knee"))
    async with user_tx(db.api, uid) as c:
        lineage = await c.fetchval("SELECT lineage_id FROM health_constraints")
        await c.execute("INSERT INTO symptom_reports (user_id, constraint_id, reported_at, body_region, kind, intensity, "
                        "capture_method) VALUES ($1,$2,now(),'knee','pain',7,'form')", uid, lineage)
    fine = fact("health_constraints", {"constraint_type": "pain", "body_region": "knee", "status": "resolved"},
                "is fine now", change="relax_or_reset")
    out = await _say(make_deps, uid, "key-pain-10", "My knee is fine now", extraction(["constraint_change"], [fine]))
    [card] = out["confirmations"]
    assert card["kind"] == "resolve_constraint" and out["receipts"] == []          # no pain 0 behind the card's back
    codes, _ = await _training_codes(db, make_deps, uid, "key-pain-11")
    assert codes == PAIN_KNEE                                                       # until it is confirmed
    out = await _say(make_deps, uid, "key-pain-10b", "Knee is fine now", extraction(["constraint_change"], [fine]))
    [stale] = out["confirmations"]                                                  # a second card, same constraint
    async with user_tx(db.api, uid) as c:
        await c.fetchrow("SELECT * FROM apply_confirmation($1,'t','t')", UUID(card["confirm_id"]))
    codes, _ = await _training_codes(db, make_deps, uid, "key-pain-12")
    assert codes == NO_PAIN

    # pain told after the resolve counts; the stale card cannot resolve it again with a newer time
    again = fact("symptom_reports", {"kind": "pain", "body_region": "knee", "intensity": 7}, "knee 7/10 again")
    await _say(make_deps, uid, "key-pain-12b", "Knee 7/10 again", extraction(["log_workout"], [again]))
    with pytest.raises(asyncpg.RaiseError):
        async with user_tx(db.api, uid) as c:
            await c.fetchrow("SELECT * FROM apply_confirmation($1,'t','t')", UUID(stale["confirm_id"]))
    codes, _ = await _training_codes(db, make_deps, uid, "key-pain-12c")
    assert codes == PAIN_KNEE


async def test_one_message_with_an_old_high_and_a_new_low_score_flags_nothing(db, make_deps):
    """"7/10 yesterday, 2/10 today": S6 reads S5's bookkeeping, not every 4+ report of the turn."""
    uid = await make_user(db, TZ)
    now = datetime.now(ZoneInfo(TZ))
    facts = [fact("symptom_reports", {"kind": "pain", "body_region": "knee", "intensity": n,
                                      "reported_at": (now - timedelta(days=d)).isoformat()}, span)
             for n, d, span in ((7, 1, "7/10 yesterday"), (2, 0, "2/10 today"))]
    out = await _say(make_deps, uid, "key-pain-17", "Knee was 7/10 yesterday, 2/10 today",
                     extraction(["log_workout"], facts))
    await assert_validated(db, uid, out)
    assert "PAIN_FLAG" not in _codes(out)["training"][1]


async def test_a_lasting_pain_joins_a_new_injury_and_one_side_never_ends_the_other(db, make_deps):
    uid = await make_user(db, TZ)
    left = fact("symptom_reports", {"kind": "pain", "body_region": "left knee", "intensity": 7}, "left knee 7/10")
    await _say(make_deps, uid, "key-pain-13", "Left knee 7/10", extraction(["log_workout"], [left]))
    right = fact("symptom_reports", {"kind": "pain", "body_region": "right knee", "intensity": 1}, "right knee 1/10")
    await _say(make_deps, uid, "key-pain-14", "Right knee 1/10", extraction(["log_workout"], [right]))
    codes, _ = await _training_codes(db, make_deps, uid, "key-pain-15")
    assert codes == PAIN_KNEE                                     # the left knee still hurts

    # a new injury on a later day: the plan change and the knee swap both stand
    hurt = fact("health_constraints", {"constraint_type": "injury", "body_region": "shoulder", "status": "active"},
                "hurt my shoulder", change="new_restriction")
    out = await _say(make_deps, uid, "key-pain-16", "I hurt my shoulder lifting", extraction(["constraint_change"], [hurt]))
    await assert_validated(db, uid, out)
    assert _codes(out)["training"] == ("modify", ["CONSTRAINT_CHANGED", "PAIN_FLAG"])
    assert await _changes(db, uid, out) == [{"type": "substitution", "pattern": "knee"}, {"type": "plan_change", "keep_goal": True}]


async def test_correcting_an_old_pain_keeps_the_time_it_was_told(db, make_deps):
    """A correction (void + new version) gets a new recorded_at; a resolve that came after the pain was first told
    still ends it (review fix, 19 Dec)."""
    from app.pipeline import stages
    uid = await make_user(db, TZ)
    async with user_tx(db.api, uid) as c:
        old = await c.fetchval("INSERT INTO symptom_reports (user_id, reported_at, body_region, kind, intensity, "
                               "capture_method) VALUES ($1, now(), 'knee', 'pain', 7, 'form') RETURNING id", uid)
    async with user_tx(db.api, uid) as c:
        await c.execute("INSERT INTO health_constraints (user_id, constraint_type, body_region, description_enc, "
                        "status, capture_method) VALUES ($1,'injury','knee','\\x','resolved','form')", uid)
    async with user_tx(db.engine, uid) as c:
        assert await stages.active_pain(c, uid) == []
    async with user_tx(db.api, uid) as c:                     # what POST /facts/symptom_reports/{id}/correct does
        await c.execute("UPDATE symptom_reports SET voided_at = now() WHERE id = $1", old)
        await c.execute("INSERT INTO symptom_reports (user_id, reported_at, body_region, kind, intensity, capture_method, "
                        "supersedes_id) SELECT user_id, reported_at, body_region, kind, 8, 'form', id "
                        "FROM symptom_reports WHERE id = $1", old)
    async with user_tx(db.engine, uid) as c:
        assert await stages.active_pain(c, uid) == []
        assert await c.fetchval("SELECT intensity FROM symptom_reports WHERE voided_at IS NULL") == 8


async def test_pain_over_a_week_old_or_getting_worse_gets_a_referral(db, make_deps, owner):
    """Spec §1B referral (†): the reply names a physiotherapist or doctor and S9 stores an active `referral`
    recommendation per region, based on the pain reports; a lower score closes that region's referral."""
    uid = await make_user(db, TZ)

    async def told_days_ago(region, n, days, lineage=None):       # setup only: the app never back-dates recorded_at
        return await owner.fetchval(
            "INSERT INTO symptom_reports (user_id, constraint_id, reported_at, recorded_at, body_region, kind, "
            "intensity, capture_method) VALUES ($1,$2,now() - make_interval(days => $5),now() - make_interval(days => $5),"
            "$3,'pain',$4,'form') RETURNING id", uid, lineage, region, n, days)

    async def open_referrals():
        async with user_tx(db.engine, uid) as c:
            return sorted((r["payload"]["region"], r["payload"]["reasons"], [str(b) for b in r["based_on"]])
                          for r in await c.fetch("SELECT payload, based_on FROM recommendations WHERE domain = 'referral' "
                                                 "AND status IN ('active','proposed')"))

    async with user_tx(db.api, uid) as c:                 # knee pain 6/10 on the form, told eight days ago
        lineage = await c.fetchval(
            "INSERT INTO health_constraints (user_id, constraint_type, body_region, description_enc, provoking_movements, "
            "status, capture_method) VALUES ($1,'pain','knee','\\x',$2,'active','form') RETURNING lineage_id",
            uid, ["squat"])
    knee = await told_days_ago("knee", 6, 8, lineage)

    codes, out = await _training_codes(db, make_deps, uid, "key-ref-1")
    assert codes == PAIN_KNEE and _codes(out)["referral"] == ("modify", ["PAIN_REFERRAL", "PAIN_LASTING"])
    assert "physiotherapist or doctor" in out["message_markdown"]
    assert await open_referrals() == [("knee", ["lasting"], [str(knee)])]

    # a lower back pain from nine days ago as well: one referral per region, each replacing only its own
    back = await told_days_ago("low_back", 5, 9)
    await _training_codes(db, make_deps, uid, "key-ref-1b")
    assert await open_referrals() == [("knee", ["lasting"], [str(knee)]), ("lower back", ["lasting"], [str(back)])]
    for i in range(4):                       # each new row replaces its own region's (rows of one turn tie on time)
        await _training_codes(db, make_deps, uid, f"key-ref-1c{i}")
        async with user_tx(db.engine, uid) as c:
            assert await c.fetch(
                "SELECT n.id FROM recommendations n JOIN recommendations o ON o.id = n.supersedes_id "
                "WHERE n.domain = 'referral' AND o.payload->>'region' <> n.payload->>'region'") == []
            assert await c.fetchval("SELECT count(*) FROM recommendations WHERE domain = 'referral' "
                                    "AND status = 'active' AND supersedes_id IS NOT NULL") == 2

    # a lower knee score ends that pain and closes its referral; the back's stays
    low = fact("symptom_reports", {"kind": "pain", "body_region": "knee", "intensity": 2}, "knee is 2/10")
    await _say(make_deps, uid, "key-ref-2", "My knee is 2/10", extraction(["log_workout"], [low]))
    codes, out = await _training_codes(db, make_deps, uid, "key-ref-3")
    assert codes == PAIN_KNEE and _codes(out)["referral"] == ("modify", ["PAIN_REFERRAL", "PAIN_LASTING"])
    assert await open_referrals() == [("lower back", ["lasting"], [str(back)])]
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT status FROM recommendations WHERE domain = 'referral' "
                                "AND payload->>'region' = 'knee' ORDER BY valid_from DESC LIMIT 1") == "expired"
    back_low = fact("symptom_reports", {"kind": "pain", "body_region": "lower back", "intensity": 1}, "back is 1/10")
    out = await _say(make_deps, uid, "key-ref-3b", "My back is 1/10", extraction(["log_workout"], [back_low]))
    assert "referral" not in _codes(out) and await open_referrals() == []

    # 5/10 then 7/10, tagged only `general`: the report itself brings the swap and the "worse" referral
    for i, n in enumerate((5, 7)):
        f = fact("symptom_reports", {"kind": "pain", "body_region": "left knee", "intensity": n}, f"left knee {n}/10")
        out = await _say(make_deps, uid, f"key-ref-4{i}", f"My left knee {n}/10", extraction(["general"], [f]))
        await assert_validated(db, uid, out)
    assert _codes(out)["training"] == ("modify", ["PAIN_FLAG"])
    assert _codes(out)["referral"] == ("modify", ["PAIN_REFERRAL", "PAIN_WORSE"])
    assert [r["payload"] for r in out["recommendations"] if r["domain"] == "referral"] == [
        {"to": "physiotherapist_or_doctor", "region": "left knee", "reasons": ["worse"]}]
    assert [(r, why, len(basis)) for r, why, basis in await open_referrals()] == [("left knee", ["worse"], 2)]


async def test_a_stated_duration_sets_the_onset_and_can_refer_at_once(db, make_deps):
    """Decided 19 Dec 2026: "for three weeks" counts toward the 7 days. S2 gives duration_days; S3 turns it into
    onset_date from the user's own today and drops anything else (a date from S2, a string, a negative, a lifetime)."""
    uid = await make_user(db, TZ)
    today = date.fromisoformat(today_iso())

    async def told(key, region, n, text, **extra):
        f = fact("symptom_reports", {"kind": "pain", "body_region": region, "intensity": n, **extra}, text)
        out = await _say(make_deps, uid, key, text, extraction(["log_workout"], [f]))
        await assert_validated(db, uid, out)
        async with user_tx(db.engine, uid) as c:
            onset = await c.fetchval("SELECT onset_date FROM symptom_reports WHERE body_region = $1 "
                                     "AND voided_at IS NULL ORDER BY recorded_at DESC LIMIT 1", region)
        return out, onset

    out, onset = await told("k-on-1", "left shoulder", 6, "left shoulder hurts 6/10 for three weeks", duration_days=21)
    assert onset == today - timedelta(days=21)
    assert _codes(out)["referral"] == ("modify", ["PAIN_REFERRAL", "PAIN_LASTING"])
    out, onset = await told("k-on-2", "right knee", 5, "right knee hurts 5/10 for a week", duration_days=7)
    assert onset == today - timedelta(days=7)
    assert [d["payload"]["region"] for d in out["recommendations"] if d["domain"] == "referral"] == ["left shoulder"]
    for i, bad in enumerate(({"duration_days": "21"}, {"duration_days": -2}, {"duration_days": True},
                             {"duration_days": 2.5}, {"onset_date": "2020-01-01"})):
        _, onset = await told(f"k-on-3{i}", "left wrist", 5, f"left wrist {i} hurts 5/10", **bad)
        async with user_tx(db.engine, uid) as c:        # the report is kept; only the onset is dropped
            assert await c.fetchval("SELECT count(*) FROM symptom_reports WHERE body_region = 'left wrist'") == i + 1
        assert onset is None, bad
    # started this morning; longer than the user has lived (born 1995): their birth date, never dropped
    _, onset = await told("k-on-5", "right wrist", 5, "right wrist 5/10 since this morning", duration_days=0)
    assert onset == today
    _, onset = await told("k-on-6", "neck", 5, "neck 5/10 for forty years", duration_days=40 * 365)
    assert onset == date(1995, 5, 1)
    # about an earlier day: counted back from that day, and the report is stored (0019's CHECK never drops it)
    monday = today - timedelta(days=5)
    _, onset = await told("k-on-7", "lower back", 7, "on Monday my lower back was 7/10 for a couple of days",
                          reported_at=f"{monday.isoformat()}T09:00:00+05:30", duration_days=2)
    assert onset == monday - timedelta(days=2)
    # a chat injury may carry it too (health_constraints has onset_date); it never breaks the insert
    f = fact("health_constraints", {"constraint_type": "injury", "body_region": "left ankle", "description": "sprain",
                                    "status": "active", "duration_days": 10}, "sprained my left ankle ten days ago",
             change="new_restriction")
    pain = fact("symptom_reports", {"kind": "pain", "body_region": "left ankle", "intensity": 6}, "it's 6/10")
    out = await _say(make_deps, uid, "k-on-4", "I sprained my left ankle ten days ago, it's 6/10",
                     extraction(["log_workout"], [f, pain]))
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT onset_date FROM health_constraints WHERE body_region = 'left ankle'") == \
            today - timedelta(days=10)
        assert await c.fetchval("SELECT onset_date FROM symptom_reports WHERE body_region = 'left ankle'") is None
    # the injury's onset, told in the same message, makes the pain a lasting one
    assert "left ankle" in [r["payload"]["region"] for r in out["recommendations"] if r["domain"] == "referral"]

    # the stored onset date is read as the start of the next day on the user's own clock
    from app.pipeline import stages
    async with user_tx(db.engine, uid) as c:
        when = {p["region_said"]: p["since"] for p in await stages.active_pain(c, uid)}
    assert when["right knee"] == datetime.combine(today - timedelta(days=6), datetime.min.time(), ZoneInfo(TZ))


async def test_sharp_pain_flags_asks_its_score_and_a_severe_answer_is_red(db, make_deps):
    """Scenario 4 and the 19 Dec decisions: "sharp pain in my lower back when I bend" swaps the hinge at once (no
    score needed) and asks how bad it is; the answer keeps the swap and shows the relief card; a 9 is a red flag."""
    from app.pipeline.retrieve import build_packet
    uid = await make_user(db, TZ)
    sharp = fact("symptom_reports", {"kind": "pain", "body_region": "lower back", "quality": "sharp",
                                     "movements": ["bend"]}, "Sharp pain in my lower back when I bend")
    out = await _say(make_deps, uid, "k-sh-1", "Sharp pain in my lower back when I bend",
                     extraction(["log_workout"], [sharp]))
    await assert_validated(db, uid, out)
    assert _codes(out)["training"] == ("modify", ["PAIN_FLAG"])
    assert await _changes(db, uid, out) == [{"type": "substitution", "pattern": "hinge"}]     # scenario 4: the hinge
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT provoking_movements FROM symptom_reports") == ["hinge"]
    assert out["question"] == "How bad is the sharp pain in your lower back, from 0 to 10?"
    assert "relief" not in out                                      # its score first: a 9 would be red
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT quality FROM symptom_reports") == "sharp"
        pkt = await build_packet(c, uid, ["log_workout"], date.fromisoformat(today_iso()))
    assert [i["value"] for i in pkt.items if i.get("type") == "symptom"] == [
        {"region": "lower back", "kind": "pain", "intensity": None, "quality": "sharp", "movements": ["hinge"]}]

    codes, out = await _training_codes(db, make_deps, uid, "k-sh-1b")      # not answered: asked again, first
    assert codes == PAIN_KNEE and out["question"] == "How bad is the sharp pain in your lower back, from 0 to 10?"

    low = fact("symptom_reports", {"kind": "pain", "body_region": "lower back", "intensity": 3}, "about a 3")
    provider = ScriptedProvider(fast=[extraction(["general"], [low])], reasoning=grounded_composer)
    out = await run_chat_turn(make_deps(provider), uid, "about a 3", "k-sh-2")
    await assert_validated(db, uid, out)
    assert "How bad is the sharp pain in your lower back" in json.dumps(provider.calls[0][1])   # S2 saw the question
    assert _codes(out)["training"] == ("modify", ["PAIN_FLAG"]) and out["question"] is None
    assert await _changes(db, uid, out) == [{"type": "substitution", "pattern": "hinge"}]
    assert out["relief"]["kind"] == "pain_relief" and "rest it from whatever brings the pain on" in out["relief"]["text"]
    codes, out = await _training_codes(db, make_deps, uid, "k-sh-3")           # a later turn: still swapped,
    assert codes == PAIN_KNEE and "relief" not in out                           # the card only when it is told
    assert await _changes(db, uid, out) == [{"type": "substitution", "pattern": "hinge"}]
    # "better, about a 3, only when I squat" (a relax fact about a chat pain): still sharp, and squats join the hinge
    better = fact("symptom_reports", {"kind": "pain", "body_region": "lower back", "intensity": 3,
                                      "movements": ["squat"]}, "only hurts when I squat", change="relax_or_reset")
    out = await _say(make_deps, uid, "k-sh-3b", "it's better now, about a 3, only hurts when I squat",
                     extraction(["general"], [better]))
    assert await _changes(db, uid, out) == [{"type": "substitution", "pattern": "hinge"},
                                            {"type": "substitution", "pattern": "squat"}]

    severe = fact("symptom_reports", {"kind": "pain", "body_region": "lower back", "intensity": 9}, "a 9")
    out = await _say(make_deps, uid, "k-sh-4", "Now it's a 9", extraction(["general"], [severe]))
    assert out["safety_level"] == "red" and out["decisions"][0]["decision"] == "escalate"
    assert await _hold_rows(db, uid) == ["S2_SEVERE_PAIN"] and "relief" not in out


async def test_unclear_pain_changes_nothing_and_asks_soreness_or_pain(db, make_deps):
    """Decided 19 Dec 2026: "my knee hurts" (no score, no word on how it feels) leaves training as it is and asks the
    spec's question; "a dull ache" then flags nothing, "sharp" swaps and asks the score."""
    uid = await make_user(db, TZ)
    hurts = fact("symptom_reports", {"kind": "pain", "body_region": "knee"}, "my knee hurts", change="new_restriction")
    out = await _say(make_deps, uid, "k-un-1", "Can I squat today? my knee hurts", extraction(["log_workout"], [hurts]))
    await assert_validated(db, uid, out)
    assert out["question"] == "A dull ache in the muscle that eases as you warm up, or sharp or joint pain?"
    assert _codes(out)["training"] == ("maintain", ["NO_CHANGE"]) and "relief" not in out    # tagged a new restriction
    dull = fact("symptom_reports", {"kind": "pain", "body_region": "knee", "quality": "dull"}, "dull ache")
    out = await _say(make_deps, uid, "k-un-2", "just a dull ache", extraction(["general"], [dull]))
    assert "PAIN_FLAG" not in _codes(out).get("training", ("", []))[1] and out["question"] is None
    sharp = fact("symptom_reports", {"kind": "pain", "body_region": "knee", "quality": "joint"}, "inside the joint")
    out = await _say(make_deps, uid, "k-un-3", "actually it's inside the joint", extraction(["general"], [sharp]))
    await assert_validated(db, uid, out)
    assert _codes(out)["training"] == ("modify", ["PAIN_FLAG"])
    assert out["question"] == "How bad is the joint pain in your knee, from 0 to 10?"
    dull = fact("symptom_reports", {"kind": "pain", "body_region": "knee", "quality": "Dull"}, "just dull now")
    out = await _say(make_deps, uid, "k-un-3b", "it's just dull now", extraction(["general"], [dull]))
    codes, _ = await _training_codes(db, make_deps, uid, "k-un-3c")    # "dull" with no score ends the joint pain
    assert codes == NO_PAIN
    odd = fact("symptom_reports", {"kind": "pain", "body_region": "wrist", "intensity": 2, "quality": "throbbing"},
               "wrist 2/10, throbbing")
    await _say(make_deps, uid, "k-un-4", "wrist 2/10, throbbing", extraction(["general"], [odd]))
    async with user_tx(db.engine, uid) as c:            # a word S5 does not know is dropped, the report kept
        assert await c.fetchrow("SELECT intensity, quality FROM symptom_reports WHERE body_region = 'wrist'") == (2, None)



async def test_a_severe_pain_is_red_on_a_retry_and_when_s2_is_down(db, make_deps, monkeypatch):
    """Review (19 Dec): the 9/10 S3 stored on a run that died is red on its retry even if the re-extraction reads it
    differently; with S2 down, a bare "9" answering the coach's score question is red (fail closed)."""
    from app.pipeline import orchestrator
    uid = await make_user(db, TZ)
    sharp = fact("symptom_reports", {"kind": "pain", "body_region": "knee", "quality": "sharp"}, "sharp pain in my knee")
    await _say(make_deps, uid, "k-rs-1", "sharp pain in my knee", extraction(["general"], [sharp]))
    nine = fact("symptom_reports", {"kind": "pain", "body_region": "knee", "intensity": 9}, "it's a 9")
    real, calls = orchestrator.s9_write, []

    async def flaky(conn, t, still_held):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("killed after S3")
        return await real(conn, t, still_held)
    monkeypatch.setattr(orchestrator, "s9_write", flaky)
    vague = fact("symptom_reports", {"kind": "pain", "body_region": "knee"}, "it's a 9")
    deps = make_deps(ScriptedProvider(fast=[extraction(["general"], [nine]), extraction(["general"], [vague])],
                                      reasoning=grounded_composer))
    with pytest.raises(RuntimeError):
        await run_chat_turn(deps, uid, "it's a 9", "k-rs-2")
    out = await run_chat_turn(deps, uid, "it's a 9", "k-rs-2")
    assert out["safety_level"] == "red" and await _hold_rows(db, uid) == ["S2_SEVERE_PAIN"]

    uid2 = await make_user(db, TZ)
    await _say(make_deps, uid2, "k-rs-3", "sharp pain in my knee", extraction(["general"], [sharp]))
    out = await run_chat_turn(make_deps(ScriptedProvider(fast=[ProviderError("timeout")], reasoning=[])), uid2, "9",
                              "k-rs-4")
    assert out["safety_level"] == "red" and await _hold_rows(db, uid2) == ["S1_SEVERE_PAIN"]


async def test_a_movement_told_with_an_unclear_pain_carries_to_its_answer(db, make_deps):
    """Review (19 Dec): scenario 4 over two turns. "My lower back hurts when I bend" is unclear (no change, the
    soreness-or-pain question); the answer "sharp" swaps the hinge, not the whole lower back."""
    uid = await make_user(db, TZ)
    hurts = fact("symptom_reports", {"kind": "pain", "body_region": "lower back", "movements": ["bend"]},
                 "My lower back hurts when I bend")
    out = await _say(make_deps, uid, "k-mv-1", "My lower back hurts when I bend", extraction(["general"], [hurts]))
    assert out["question"] == "A dull ache in the muscle that eases as you warm up, or sharp or joint pain?"
    sharp = fact("symptom_reports", {"kind": "pain", "body_region": "lower back", "quality": "sharp"}, "sharp")
    out = await _say(make_deps, uid, "k-mv-2", "sharp", extraction(["general"], [sharp]))
    await assert_validated(db, uid, out)
    assert await _changes(db, uid, out) == [{"type": "substitution", "pattern": "hinge"}]
