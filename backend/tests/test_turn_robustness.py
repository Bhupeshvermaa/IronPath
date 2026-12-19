"""Chat turns survive failures, retries, a busy lock and shutdown (spec §1A S0 idempotency, S9, S10)."""
from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.api import routes
from app.db import user_tx
from app.llm.provider import ProviderError, ScriptedProvider
from app.pipeline import orchestrator
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.lock import LockBusy
from app.status import RESEND, StatusBus

from .conftest import make_user, needs_db
from .test_pipeline import assert_validated, extraction, fact, grounded_composer

TZ = "Asia/Kolkata"


@pytest.fixture
def make_deps(db, redis, settings):
    def _make(provider, **changes):
        return Deps(db=db, redis=redis, provider=provider, status=StatusBus(redis),
                    settings=dataclasses.replace(settings, **changes))
    return _make


async def _statuses(deps: Deps, event_id: str) -> list[dict]:
    return [e async for e in deps.status.follow(event_id, block_ms=100)]


def _sleep_fact():
    today = datetime.now(ZoneInfo(TZ)).date().isoformat()
    return fact("recovery_logs", {"local_date": today, "sleep_hours": 5}, "Slept 5 hours")


def _fail_s9_once(monkeypatch):
    real, calls = orchestrator.s9_write, []

    async def flaky(conn, t, still_held):
        calls.append(t.event_id)
        if len(calls) == 1:
            raise RuntimeError("killed after S3")
        return await real(conn, t, still_held)
    monkeypatch.setattr(orchestrator, "s9_write", flaky)


async def _hold_lock(redis, uid) -> str:
    key = f"lock:user:{uid}"
    assert await redis.set(key, "someone-else", px=60_000, nx=True)
    return key


# ---------- pipeline-b6 / surface-b4: a retry never records a fact twice ----------

@needs_db
async def test_retry_after_a_failure_past_s3_records_each_fact_once(db, make_deps, monkeypatch):
    uid = await make_user(db, TZ)
    _fail_s9_once(monkeypatch)
    ex = extraction(["recovery_check"], [_sleep_fact()])
    deps = make_deps(ScriptedProvider(fast=[ex, ex], reasoning=grounded_composer))
    with pytest.raises(RuntimeError):
        await run_chat_turn(deps, uid, "Slept 5 hours", "key-retry-1", UUID(int=1))
    err = (await _statuses(deps, str(UUID(int=1))))[-1]
    assert err["status"] == "error" and err["payload"]["action"] == RESEND
    async with user_tx(db.engine, uid) as c:
        first_id = await c.fetchval("SELECT id FROM recovery_logs")
        assert await c.fetchval("SELECT count(*) FROM coaching_events") == 0

    out = await run_chat_turn(deps, uid, "Slept 5 hours", "key-retry-1")
    assert [r["id"] for r in out["receipts"]] == [str(first_id)]
    await assert_validated(db, uid, out)
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT count(*) FROM recovery_logs") == 1
        assert await c.fetchval("SELECT count(*) FROM coaching_events") == 1
        assert await c.fetchval("SELECT count(*) FROM coaching_messages WHERE role = 'user'") == 1
    # and a third send of the same key replays the stored reply
    again = await run_chat_turn(deps, uid, "Slept 5 hours", "key-retry-1")
    assert again["event_id"] == out["event_id"]


@needs_db
async def test_retry_records_nothing_new_and_keeps_an_undone_fact_undone(db, make_deps, monkeypatch):
    uid = await make_user(db, TZ)
    _fail_s9_once(monkeypatch)
    now = datetime.now(ZoneInfo(TZ)).isoformat()
    first = extraction(["recovery_check"], [_sleep_fact()])
    # the retry's extraction differs: a fact the first run never recorded must not appear now
    second = extraction(["recovery_check"], [_sleep_fact(), fact(
        "symptom_reports", {"reported_at": now, "body_region": "back", "kind": "doms", "intensity": 3}, "back sore")])
    deps = make_deps(ScriptedProvider(fast=[first, second], reasoning=grounded_composer))
    text = "Slept 5 hours, back sore"
    with pytest.raises(RuntimeError):
        await run_chat_turn(deps, uid, text, "key-retry-2")
    async with user_tx(db.api, uid) as c:            # the user undoes the fact before resending
        await c.execute("UPDATE recovery_logs SET voided_at = now()")

    out = await run_chat_turn(deps, uid, text, "key-retry-2")
    assert out["receipts"] == []
    await assert_validated(db, uid, out)
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT count(*) FROM recovery_logs") == 1
        assert await c.fetchval("SELECT count(*) FROM recovery_logs WHERE voided_at IS NULL") == 0
        assert await c.fetchval("SELECT count(*) FROM symptom_reports") == 0


def _pain(span, intensity=6):
    now = datetime.now(ZoneInfo(TZ)).isoformat()
    return fact("symptom_reports", {"reported_at": now, "body_region": "knee", "kind": "pain",
                                    "intensity": intensity}, span)


async def _training_decisions(db, uid) -> list[tuple[str, list[str]]]:
    async with user_tx(db.engine, uid) as c:
        dd = await c.fetchval("SELECT domain_decisions FROM coaching_events")
    dd = json.loads(dd) if isinstance(dd, str) else dd
    return [(d["decision"], d["reason_codes"]) for d in dd if d["domain"] == "training"]


@needs_db
@pytest.mark.parametrize("retry_fact", [
    _pain("my knee hurts 6/10"),            # the re-extraction words the span differently
    _pain("knee hurts 6/10", intensity=2),  # or reads the same span at a lower intensity
], ids=["span_differs", "lower_intensity"])
async def test_a_retry_takes_the_pain_flag_from_the_stored_row(db, make_deps, monkeypatch, retry_fact):
    uid = await make_user(db, TZ)
    _fail_s9_once(monkeypatch)
    first = extraction(["log_workout"], [_pain("knee hurts 6/10")])
    deps = make_deps(ScriptedProvider(fast=[first, extraction(["log_workout"], [retry_fact])],
                                      reasoning=grounded_composer))
    text = "Did squats, my knee hurts 6/10"
    with pytest.raises(RuntimeError):
        await run_chat_turn(deps, uid, text, "key-retry-pain")
    out = await run_chat_turn(deps, uid, text, "key-retry-pain")
    async with user_tx(db.engine, uid) as c:
        row = await c.fetchrow("SELECT id, intensity FROM symptom_reports")
        assert await c.fetchval("SELECT count(*) FROM symptom_reports") == 1
    assert [r["id"] for r in out["receipts"]] == [str(row["id"])] and row["intensity"] == 6
    assert await _training_decisions(db, uid) == [("modify", ["PAIN_FLAG"])]
    await assert_validated(db, uid, out, recommendations=1)          # S6's substitution, stored
    assert [(r["domain"], r["type"]) for r in out["recommendations"]] == [("training", "substitution")]


@needs_db
async def test_a_retry_never_flags_pain_the_stored_row_does_not_have(db, make_deps, monkeypatch):
    """The other direction (review TQ6): the first run stored 2/10, the retry reads 6/10. S6 takes pain from the
    stored rows (S5), so no PAIN_FLAG appears."""
    uid = await make_user(db, TZ)
    _fail_s9_once(monkeypatch)
    deps = make_deps(ScriptedProvider(fast=[extraction(["log_workout"], [_pain("knee hurts 2/10", intensity=2)]),
                                            extraction(["log_workout"], [_pain("knee hurts 2/10", intensity=6)])],
                                      reasoning=grounded_composer))
    text = "Did squats, my knee hurts 2/10"
    with pytest.raises(RuntimeError):
        await run_chat_turn(deps, uid, text, "key-retry-pain-low")
    out = await run_chat_turn(deps, uid, text, "key-retry-pain-low")
    await assert_validated(db, uid, out)
    assert [c for _, codes in await _training_decisions(db, uid) for c in codes if c == "PAIN_FLAG"] == []


@needs_db
async def test_a_retry_takes_a_new_constraint_from_the_stored_row(db, make_deps, monkeypatch):
    uid = await make_user(db, TZ)
    _fail_s9_once(monkeypatch)

    def constraint(span, change):
        return fact("health_constraints", {"constraint_type": "injury", "body_region": "shoulder",
                                           "description": "rotator cuff strain", "status": "active"},
                    span, change=change)
    first = extraction(["constraint_change"], [constraint("strained my shoulder", "new_restriction")])
    # the retry rewords the span and calls it a log: the stored constraint still changes training
    second = extraction(["constraint_change"], [constraint("I strained my shoulder", "log")])
    deps = make_deps(ScriptedProvider(fast=[first, second], reasoning=grounded_composer))
    text = "I strained my shoulder"
    with pytest.raises(RuntimeError):
        await run_chat_turn(deps, uid, text, "key-retry-constraint")
    out = await run_chat_turn(deps, uid, text, "key-retry-constraint")
    assert [r["table"] for r in out["receipts"]] == ["health_constraints"]
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT count(*) FROM health_constraints") == 1
    assert await _training_decisions(db, uid) == [("modify", ["CONSTRAINT_CHANGED"])]
    await assert_validated(db, uid, out, recommendations=1)          # S6's plan_change, stored
    assert [(r["domain"], r["type"]) for r in out["recommendations"]] == [("training", "plan_change")]


@needs_db
async def test_s2_failing_on_a_retry_keeps_the_saved_facts_and_the_turn_open(db, make_deps, monkeypatch):
    uid = await make_user(db, TZ)
    _fail_s9_once(monkeypatch)
    ex = extraction(["recovery_check"], [_sleep_fact()])
    deps = make_deps(ScriptedProvider(fast=[ex, ProviderError("down"), ex], reasoning=grounded_composer))
    with pytest.raises(RuntimeError):
        await run_chat_turn(deps, uid, "Slept 5 hours", "key-retry-s2")
    async with user_tx(db.engine, uid) as c:
        fid = await c.fetchval("SELECT id FROM recovery_logs")

    # S2 is down on the retry: not "nothing from it was saved" (false), and no final event that a
    # same-key resend would replay; the facts get their receipts so the user can still undo them
    with pytest.raises(orchestrator.RetryExtractionFailed):
        await run_chat_turn(deps, uid, "Slept 5 hours", "key-retry-s2", UUID(int=5))
    items = await _statuses(deps, str(UUID(int=5)))
    assert [i["status"] for i in items] == ["received", "facts_logged", "error"]
    assert [r["id"] for r in items[1]["payload"]["receipts"]] == [str(fid)]
    assert items[-1]["payload"]["error"] == "extraction_unavailable" and items[-1]["payload"]["action"] == RESEND
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT count(*) FROM coaching_events") == 0

    # a same-key resend, once S2 is back, finishes the turn with the one stored fact
    out = await run_chat_turn(deps, uid, "Slept 5 hours", "key-retry-s2")
    assert [r["id"] for r in out["receipts"]] == [str(fid)]
    assert "nothing from it was saved" not in out["message_markdown"]
    await assert_validated(db, uid, out)
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT count(*) FROM recovery_logs") == 1
        assert await c.fetchval("SELECT s2_status FROM coaching_events") == "ok"


@needs_db
async def test_s2_failing_on_a_retry_still_escalates_an_s1_red_flag(db, make_deps, monkeypatch):
    uid = await make_user(db, TZ)
    _fail_s9_once(monkeypatch)
    text = "Slept 5 hours, no chest pain today"
    first = extraction(["recovery_check"], [_sleep_fact()], negated=True)
    deps = make_deps(ScriptedProvider(fast=[first, ProviderError("down")], reasoning=grounded_composer))
    with pytest.raises(RuntimeError):
        await run_chat_turn(deps, uid, text, "key-retry-red")
    out = await run_chat_turn(deps, uid, text, "key-retry-red")     # S1 alone escalates (fail closed)
    assert out["safety_level"] == "red" and out["decisions"][0]["decision"] == "escalate"
    async with user_tx(db.engine, uid) as c:
        fid = await c.fetchval("SELECT id FROM recovery_logs")
        assert await c.fetchval("SELECT count(*) FROM recovery_logs") == 1
        assert await c.fetchval("SELECT s2_status FROM coaching_events") == "ok"   # its facts were extracted
    assert [r["id"] for r in out["receipts"]] == [str(fid)]


# ---------- X5: a message is never lost to a busy lock ----------

@needs_db
async def test_lock_timeout_keeps_the_message_and_a_resend_completes(db, redis, make_deps):
    uid = await make_user(db, TZ)
    deps = make_deps(ScriptedProvider(fast=[extraction(["general"])], reasoning=grounded_composer), lock_wait_s=0.3)
    key = await _hold_lock(redis, uid)
    with pytest.raises(LockBusy):
        await run_chat_turn(deps, uid, "second message", "key-busy-1", UUID(int=2))
    items = await _statuses(deps, str(UUID(int=2)))
    assert [i["status"] for i in items] == ["received", "error"]
    assert items[-1]["payload"]["error"] == "busy" and items[-1]["payload"]["action"] == RESEND
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT content FROM coaching_messages WHERE idempotency_key = 'key-busy-1'") \
            == "second message"

    await redis.delete(key)
    out = await run_chat_turn(deps, uid, "second message", "key-busy-1")
    assert out["message_markdown"]
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT count(*) FROM coaching_messages WHERE role = 'user'") == 1
        assert await c.fetchval("SELECT count(*) FROM coaching_events") == 1


@needs_db
async def test_a_resent_post_while_the_first_waits_is_answered_once(db, redis, make_deps):
    uid = await make_user(db, TZ)
    deps = make_deps(ScriptedProvider(fast=[extraction(["general"])] * 2, reasoning=grounded_composer))
    key = await _hold_lock(redis, uid)
    a = asyncio.create_task(run_chat_turn(deps, uid, "hello", "key-dup-1"))
    b = asyncio.create_task(run_chat_turn(deps, uid, "hello", "key-dup-1"))
    await asyncio.sleep(0.3)
    await redis.delete(key)
    ra, rb = await asyncio.gather(a, b)
    assert ra["event_id"] == rb["event_id"]
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT count(*) FROM coaching_events") == 1


@needs_db
async def test_a_message_sent_later_is_not_context_for_an_earlier_one(db, redis, make_deps):
    uid = await make_user(db, TZ)
    seen: dict[str, list[str]] = {}

    def fast(messages, schema):
        body = json.loads(messages[-1]["content"])
        seen[body["message"]] = [t["content"] for t in body["recent_turns"]]
        return extraction(["general"])
    deps = make_deps(ScriptedProvider(fast=fast, reasoning=grounded_composer))
    key = await _hold_lock(redis, uid)
    one = asyncio.create_task(run_chat_turn(deps, uid, "first one", "key-ord-1"))
    await asyncio.sleep(0.2)
    two = asyncio.create_task(run_chat_turn(deps, uid, "second one", "key-ord-2"))
    await asyncio.sleep(0.2)
    await redis.delete(key)
    await asyncio.gather(one, two)
    assert "second one" not in seen["first one"]
    assert all(t != "second one" for t in seen["first one"])


# ---------- pipeline-b9 / ops-b11: tasks are kept, failures reported, shutdown drained ----------

@needs_db
async def test_follow_gives_up_after_a_quiet_spell(redis):
    bus = StatusBus(redis, follow_idle_s=0.3)
    items = await asyncio.wait_for(_collect(bus.follow("no-such-event", block_ms=100)), 3)
    assert items[-1]["status"] == "error" and items[-1]["payload"]["error"] == "stream_timeout"
    assert items[-1]["payload"]["action"] == RESEND


async def _collect(it):
    return [x async for x in it]


def _api_deps(db, redis, settings, provider):
    return Deps(db=db, redis=redis, provider=provider, status=StatusBus(redis),
                settings=dataclasses.replace(settings, dev_auth=True))


async def _post(client, uid, text, key):
    r = await client.post("/api/v1/coach/chat", json={"message": text, "idempotency_key": key},
                          headers={"X-User-Id": str(uid)})
    assert r.status_code == 202
    return r.json()["event_id"]


@needs_db
async def test_a_failed_turn_ends_the_stream_with_an_error(db, redis, settings, monkeypatch):
    from app.main import app
    _fail_s9_once(monkeypatch)
    app.state.deps = deps = _api_deps(db, redis, settings, ScriptedProvider(
        fast=[extraction(["general"])], reasoning=grounded_composer))
    uid = await make_user(db, TZ)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        eid = await _post(client, uid, "hi", "key-api-fail")
        items = await asyncio.wait_for(_collect(deps.status.follow(eid, block_ms=100)), 10)
    assert items[-1]["status"] == "error" and items[-1]["payload"]["action"] == RESEND
    await asyncio.sleep(0.05)
    assert not routes._turns


@needs_db
async def test_shutdown_cancels_in_flight_turns_and_tells_the_client(db, redis, settings):
    from app.main import app
    app.state.deps = deps = _api_deps(db, redis, settings, ScriptedProvider(
        fast=[30.0, extraction(["general"])], reasoning=grounded_composer))
    deps.settings = dataclasses.replace(deps.settings, s2_timeout_s=60.0)
    uid = await make_user(db, TZ)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        eid = await _post(client, uid, "hi", "key-api-drain")
    await asyncio.sleep(0.2)
    assert len(routes._turns) == 1                    # the task is held, not left to the GC
    assert await routes.drain_turns(0.2) == 1
    assert not routes._turns
    items = await asyncio.wait_for(_collect(deps.status.follow(eid, block_ms=100)), 5)
    assert items[-1]["status"] == "error" and items[-1]["payload"]["error"] == "interrupted"
    assert await redis.get(f"lock:user:{uid}") is None   # the lock was released
    async with user_tx(db.engine, uid) as c:             # and the message kept for the resend
        assert await c.fetchval("SELECT count(*) FROM coaching_messages WHERE idempotency_key = 'key-api-drain'") == 1


async def test_lifespan_logs_startup_warnings_and_drains_turns(monkeypatch, caplog):
    from app import auth, main

    class Fake:
        async def connect(self):
            pass

        async def close(self):
            pass

        async def aclose(self):
            pass
    drained = []

    async def drain(grace_s):
        drained.append(grace_s)
        return 0
    monkeypatch.setattr(main, "startup_problems", lambda *a: [])
    monkeypatch.setattr(main, "configure_logging", lambda: None)   # keeps "ironpath" logs visible to caplog
    monkeypatch.setattr(main, "Database", lambda url: Fake())
    monkeypatch.setattr(main.Redis, "from_url", staticmethod(lambda url: Fake()))
    monkeypatch.setattr(main, "drain_turns", drain)
    monkeypatch.setattr(auth, "startup_warnings", lambda s: ["test warning one"], raising=False)
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        async with main.lifespan(main.app):
            pass
    assert any("test warning one" in r.getMessage() and r.levelno == logging.WARNING for r in caplog.records)
    assert drained == [main.SHUTDOWN_GRACE_S]


@needs_db
async def test_a_retried_pain_gone_turn_reuses_its_pain_score_and_asks_nothing(db, make_deps, monkeypatch):
    """stages._pain_gone records "doesn't hurt any more" as pain 0; its retry finds the pain already ended and must
    reuse that row, not ask which item the user meant (review fix, 19 Dec)."""
    uid = await make_user(db, TZ)
    hurt = extraction(["log_workout"], [fact("symptom_reports", {"kind": "pain", "body_region": "wrist", "intensity": 6},
                                              "wrist hurts, 6/10")])
    await run_chat_turn(make_deps(ScriptedProvider(fast=[hurt], reasoning=grounded_composer)), uid,
                        "My wrist hurts, 6/10", "key-gone-0")
    _fail_s9_once(monkeypatch)
    gone = extraction(["log_workout"], [fact("health_constraints", {"constraint_type": "pain", "body_region": "wrist",
                                                                    "status": "resolved"},
                                             "doesn't hurt any more", change="relax_or_reset")])
    deps = make_deps(ScriptedProvider(fast=[gone, gone], reasoning=grounded_composer))
    with pytest.raises(RuntimeError):
        await run_chat_turn(deps, uid, "My wrist doesn't hurt any more", "key-gone-1")
    out = await run_chat_turn(deps, uid, "My wrist doesn't hurt any more", "key-gone-1")
    await assert_validated(db, uid, out)
    async with user_tx(db.engine, uid) as c:
        zero = await c.fetchval("SELECT id FROM symptom_reports WHERE intensity = 0")
        assert await c.fetchval("SELECT count(*) FROM symptom_reports") == 2
    assert out["question"] is None and [r["id"] for r in out["receipts"]] == [str(zero)]
