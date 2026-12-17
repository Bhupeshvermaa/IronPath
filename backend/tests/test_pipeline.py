"""End-to-end pipeline tests (S0–S10) with a scripted model, against real Postgres and Redis."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from types import SimpleNamespace
from uuid import UUID
from zoneinfo import ZoneInfo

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


def grounded_composer(messages, schema):
    """Writes a reply that cites real packet items, the way a well-behaved model should."""
    pkt = json.loads(messages[-1]["content"])["context_packet"]
    rec = next((i for i in pkt["items"] if i["type"] == "recovery_log"), None)
    readiness = pkt["computed"]["readiness"]["id"]
    msg, claims = "Thanks for checking in.", []
    if rec and "sleep_hours" in rec["value"]:
        h = rec["value"]["sleep_hours"]
        msg = f"You slept {h:g} h, so today is lighter. Two options for dinner below."
        claims = [{"text": f"{h:g} h", "ref": rec["id"]}]
    decisions = [{"domain": d["domain"], "decision": d["decision"], "reason_codes": d["reason_codes"]}
                 for d in pkt["decisions"]]
    rule = next((i for i in pkt["items"] if i["kind"] == "RULE" and i["type"] == "session_modification"), None)
    if rule:                                        # cite the rules engine's own numbers
        msg += f" Do {abs(rule['value']['sets_change_pct'])}% fewer sets."
        claims.append({"text": f"{abs(rule['value']['sets_change_pct'])}%", "ref": rule["id"]})
    recs = [{"domain": "training", "type": "session_modification", "payload": {"sets_change_pct": -40, "min_rir": 3},
             "rationale": "short sleep", "based_on": [readiness]}
            for d in pkt["decisions"] if d["domain"] == "training" and d["decision"] == "modify"]
    q = pkt["pending_clarifications"][0] if pkt["pending_clarifications"] else None
    return {"message_markdown": msg, "decisions": decisions, "recommendations": recs, "claims": claims,
            "next_action": {"label": "Start the shortened session", "type": "start_workout"}, "question": q}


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
    async with user_tx(db.engine, uid) as c:
        ev = await c.fetchrow("SELECT * FROM coaching_events WHERE id = $1", UUID(out["event_id"]))
        assert not ev["fallback_used"] and ev["validator_result"]["violations"] == []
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


async def test_invalid_replies_repair_then_fall_back(db, make_deps):
    uid = await make_user(db, TZ)
    bad = {"message_markdown": "You burned 900 kcal today.", "decisions": [], "claims": [],
           "next_action": {"label": "x", "type": "y"}}
    provider = ScriptedProvider(fast=[extraction(["general"])], reasoning=[bad, bad])
    out = await run_chat_turn(make_deps(provider), uid, "hello", "key-0005")
    async with user_tx(db.engine, uid) as c:
        ev = await c.fetchrow("SELECT fallback_used, validator_result FROM coaching_events")
    assert ev["fallback_used"] and ev["validator_result"]["attempt"] == 1
    assert [a["stage"] for a in ev["validator_result"]["attempts"]] == ["s2", "s7", "s7_repair"]
    assert "900" not in out["message_markdown"]


async def test_hypothetical_is_never_stored_scenario_20(db, make_deps):
    uid = await make_user(db, TZ)
    f = fact("measurements", {"metric": "body_weight", "value": 70, "unit": "kg", "series": "unspecified",
                              "measured_at": datetime.now(ZoneInfo(TZ)).isoformat(), "local_date": today_iso()},
             "got down to 70 kg", hypothetical=True)
    provider = ScriptedProvider(fast=[extraction(["progress_question"], [f])], reasoning=grounded_composer)
    out = await run_chat_turn(make_deps(provider), uid, "What if I got down to 70 kg by June?", "key-0006")
    assert out["receipts"] == []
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
    await run_chat_turn(make_deps(provider), uid, "slept 7 hours", "key-0013")
    async with user_tx(db.engine, uid) as c:
        assert (await c.fetchval("SELECT local_date FROM recovery_logs")).isoformat() == today_iso()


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
    await run_chat_turn(make_deps(provider), uid, "hello", "key-0015")
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT model_id FROM coaching_events") == "backup-model"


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
