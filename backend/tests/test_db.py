"""Database integrity: RLS, immutability, lineage, the extraction door, Confirm, memory index."""
from __future__ import annotations

from datetime import date, datetime, timezone

import asyncpg
import pytest

from app.db import user_tx
from app.pipeline.writeback import ConcurrencyConflict, supersede

from .conftest import make_user, needs_db

pytestmark = needs_db
NOW = datetime(2026, 12, 16, 7, 0, tzinfo=timezone.utc)


async def _weight(c, uid, kg=81.9, series="morning_fasted"):
    return await c.fetchval(
        "INSERT INTO measurements (user_id, metric, value, unit, measured_at, local_date, series, capture_method) "
        "VALUES ($1, 'body_weight', $2, 'kg', $3, $4, $5, 'form') RETURNING id", uid, kg, NOW, date(2026, 12, 16), series)


async def _event(c, uid):
    return await c.fetchval(
        "INSERT INTO coaching_events (user_id, trigger_type, safety_level, primary_decision, context_hash, "
        "prompt_version, engine_version, rules_version) VALUES ($1,'chat','none','none','x','1.1','t','t') RETURNING id", uid)


async def _message(c, uid, text):
    conv = await c.fetchval("INSERT INTO coaching_conversations (user_id) VALUES ($1) RETURNING id", uid)
    return await c.fetchval("INSERT INTO coaching_messages (conversation_id, user_id, role, content) "
                            "VALUES ($1, $2, 'user', $3) RETURNING id", conv, uid, text)


async def test_rls_isolates_users(db):
    a, b = await make_user(db), await make_user(db)
    async with user_tx(db.api, a) as c:
        await _weight(c, a)
    async with user_tx(db.api, b) as c:
        assert await c.fetchval("SELECT count(*) FROM measurements") == 0
        assert await c.fetchval("SELECT count(*) FROM memory_index") == 0
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with user_tx(db.api, b) as c:
            await _weight(c, a)                     # writing as someone else


async def test_facts_are_immutable_but_voidable(db):
    a = await make_user(db)
    async with user_tx(db.api, a) as c:
        mid = await _weight(c, a)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):       # column grant blocks it first
        async with user_tx(db.api, a) as c:
            await c.execute("UPDATE measurements SET value = 80 WHERE id = $1", mid)
    async with user_tx(db.api, a) as c:
        await c.execute("UPDATE measurements SET voided_at = now() WHERE id = $1", mid)
    with pytest.raises(asyncpg.CheckViolationError):              # trigger: no un-voiding
        async with user_tx(db.api, a) as c:
            await c.execute("UPDATE measurements SET voided_at = NULL WHERE id = $1", mid)
    async with user_tx(db.api, a) as c:
        assert await c.fetchval("SELECT voided_at IS NOT NULL FROM memory_index WHERE id = $1", mid)


async def test_correction_keeps_lineage_and_one_current_version(db):
    a = await make_user(db)
    async with user_tx(db.api, a) as c:
        root = await _weight(c, a, 81.9)
    with pytest.raises(asyncpg.UniqueViolationError):             # two current versions of one lineage
        async with user_tx(db.api, a) as c:
            await c.execute(
                "INSERT INTO measurements (user_id, metric, value, unit, measured_at, local_date, series, "
                "capture_method, supersedes_id) VALUES ($1,'body_weight',82,'kg',$2,$3,'morning_fasted','form',$4)",
                a, NOW, date(2026, 12, 16), root)
    async with user_tx(db.api, a) as c:
        await c.execute("UPDATE measurements SET voided_at = now() WHERE id = $1", root)
        new = await c.fetchval(
            "INSERT INTO measurements (user_id, metric, value, unit, measured_at, local_date, series, "
            "capture_method, supersedes_id) VALUES ($1,'body_weight',81.4,'kg',$2,$3,'morning_fasted','form',$4) "
            "RETURNING id", a, NOW, date(2026, 12, 16), root)
        lineages = await c.fetch("SELECT lineage_id FROM measurements WHERE id = ANY($1)", [root, new])
        assert {r["lineage_id"] for r in lineages} == {root}


async def test_engine_role_cannot_insert_facts(db):
    a = await make_user(db)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with user_tx(db.engine, a) as c:
            await _weight(c, a)


async def test_extraction_door(db):
    a = await make_user(db)
    async with user_tx(db.engine, a) as c:
        mid = await _message(c, a, "Weighed 81.9 this morning before breakfast")
        payload = {"metric": "body_weight", "value": 81.9, "unit": "kg", "series": "morning_fasted",
                   "measured_at": NOW.isoformat(), "local_date": "2026-12-16"}
        fid = await c.fetchval("SELECT record_extracted_fact($1,'measurements',$2,$3,$4)",
                               a, payload, mid, "Weighed 81.9 this morning")
        row = await c.fetchrow("SELECT capture_method, source_span, lineage_id FROM measurements WHERE id = $1", fid)
        assert row["capture_method"] == "chat_extraction" and row["lineage_id"] == fid
        assert await c.fetchval("SELECT kind FROM memory_index WHERE id = $1", fid) == "FACT"
    for table, payload, span, err in [
        ("measurements", payload, "weighed 70", asyncpg.CheckViolationError),                 # span not in message
        ("measurements", {**payload, "value": 900}, "Weighed 81.9", asyncpg.CheckViolationError),  # implausible
        ("goals", {"goal_type": "strength"}, "Weighed", asyncpg.InsufficientPrivilegeError),  # needs Confirm
        ("profile_facts", {"attribute": "equipment", "value": ["bands"]}, "Weighed", asyncpg.InsufficientPrivilegeError),
        ("health_constraints", {"constraint_type": "pain", "description_enc": "\\x", "status": "resolved"},
         "Weighed", asyncpg.InsufficientPrivilegeError),                                     # relaxing needs Confirm
    ]:
        with pytest.raises(err):
            async with user_tx(db.engine, a) as c:
                await c.fetchval("SELECT record_extracted_fact($1,$2,$3,$4,$5)", a, table, payload, mid, span)


async def test_profile_fact_supersedes_previous_value(db):
    a = await make_user(db)
    async with user_tx(db.engine, a) as c:
        mid = await _message(c, a, "I sleep about 6 hours, actually more like 7 hours")
        first = await c.fetchval("SELECT record_extracted_fact($1,'profile_facts',$2,$3,$4)", a,
                                 {"attribute": "sleep_typical_hours", "value": 6}, mid, "about 6 hours")
        second = await c.fetchval("SELECT record_extracted_fact($1,'profile_facts',$2,$3,$4)", a,
                                  {"attribute": "sleep_typical_hours", "value": 7}, mid, "more like 7 hours")
        assert await c.fetchval("SELECT value FROM profile_current WHERE attribute = 'sleep_typical_hours'") == 7
        assert await c.fetchval("SELECT lineage_id FROM profile_facts WHERE id = $1", second) == first


async def test_confirm_resolves_constraint_and_lifts_restriction(db):
    a = await make_user(db)
    async with user_tx(db.api, a) as c:
        root = await c.fetchval(
            "INSERT INTO health_constraints (user_id, constraint_type, body_region, description_enc, status, "
            "capture_method) VALUES ($1,'pain','knee','\\x00','active','form') RETURNING id", a)
    async with user_tx(db.engine, a) as c:
        ev = await _event(c, a)
        rid = await c.fetchval(
            "INSERT INTO movement_restrictions (user_id, constraint_id, pattern, restriction, reason_code, event_id, "
            "status) VALUES ($1,$2,'lunge','avoid','PAIN_FLAG',$3,'active') RETURNING id", a, root, ev)
        cid = await c.fetchval("INSERT INTO pending_confirmations (user_id, event_id, kind, payload) "
                               "VALUES ($1,$2,'resolve_constraint',$3) RETURNING id", a, ev,
                               {"constraint_lineage_id": str(root)})
        expired = await c.fetchval("INSERT INTO pending_confirmations (user_id, event_id, kind, payload, expires_at) "
                                   "VALUES ($1,$2,'lift_hold',$3, now() - interval '1 minute') RETURNING id", a, ev,
                                   {"restriction_id": str(rid)})
    async with user_tx(db.api, a) as c:
        row = await c.fetchrow("SELECT * FROM apply_confirmation($1,'t','t')", cid)
        assert row["kind"] == "resolve_constraint"
        cur = await c.fetchrow("SELECT status, lineage_id FROM health_constraints WHERE lineage_id = $1 "
                               "AND voided_at IS NULL", root)
        assert cur["status"] == "resolved"
        r = await c.fetchrow("SELECT status, lifted_by_event_id FROM movement_restrictions WHERE id = $1", rid)
        assert r["status"] == "expired" and r["lifted_by_event_id"] == row["event_id"]
        assert await c.fetchval("SELECT trigger_type FROM coaching_events WHERE id = $1", row["event_id"]) == "confirm"
    for used in (cid, expired):
        with pytest.raises(asyncpg.NoDataFoundError):
            async with user_tx(db.api, a) as c:
                await c.fetchrow("SELECT * FROM apply_confirmation($1,'t','t')", used)


async def test_a_resolve_card_may_name_several_constraints(db):
    """0022: all of them or none; one already resolved is skipped; with none left the card is refused."""
    a, b = await make_user(db), await make_user(db)

    async def constraint(user, kind="pain"):
        async with user_tx(db.api, user) as c:
            return str(await c.fetchval(
                "INSERT INTO health_constraints (user_id, constraint_type, body_region, description_enc, status, "
                "capture_method) VALUES ($1,$2,'knee','\\x00','active','form') RETURNING id", user, kind))

    async def tap(*lineages):
        async with user_tx(db.engine, a) as c:
            cid = await c.fetchval("INSERT INTO pending_confirmations (user_id, event_id, kind, payload) "
                                   "VALUES ($1,$2,'resolve_constraint',$3) RETURNING id", a, await _event(c, a),
                                   {"constraint_lineage_id": lineages[0], "constraint_lineage_ids": list(lineages)})
        async with user_tx(db.api, a) as c:
            await c.fetchrow("SELECT * FROM apply_confirmation($1,'t','t')", cid)

    async def versions(user, lineage):
        async with user_tx(db.api, user) as c:
            return [r["status"] for r in await c.fetch(
                "SELECT status FROM health_constraints WHERE lineage_id = $1::uuid ORDER BY recorded_at, voided_at NULLS LAST",
                lineage)]

    one, two, three, parq, theirs = [await constraint(a) for _ in range(3)] + [
        await constraint(a, "parq_positive"), await constraint(b)]
    await tap(one, theirs)                                            # another user's is never touched
    assert await versions(a, one) == ["active", "resolved"] and await versions(b, theirs) == ["active"]
    await tap(one, two, two)
    assert len(await versions(a, one)) == 2 and await versions(a, two) == ["active", "resolved"]
    with pytest.raises(asyncpg.RaiseError):
        await tap(one, two)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):           # 0018's guard holds, and nothing is half done
        await tap(three, parq)
    assert await versions(a, three) == ["active"] and await versions(a, parq) == ["active"]


async def test_open_session_can_finish_then_freezes(db):
    a = await make_user(db)
    async with user_tx(db.api, a) as c:
        sid = await c.fetchval("INSERT INTO workout_sessions (user_id, started_at, status, capture_method) "
                               "VALUES ($1, $2, 'in_progress', 'form') RETURNING id", a, NOW)
        await c.execute("UPDATE workout_sessions SET status = 'completed', ended_at = now(), session_rpe = 7 "
                        "WHERE id = $1", sid)
    with pytest.raises(asyncpg.CheckViolationError):
        async with user_tx(db.api, a) as c:
            await c.execute("UPDATE workout_sessions SET notes = 'late edit' WHERE id = $1", sid)


async def test_child_rows_must_share_the_parent_user(db, owner):
    a, b = await make_user(db), await make_user(db)
    async with user_tx(db.api, a) as c:
        sid = await c.fetchval("INSERT INTO workout_sessions (user_id, started_at, status, capture_method) "
                               "VALUES ($1, $2, 'in_progress', 'form') RETURNING id", a, NOW)
    ex = await owner.fetchval("SELECT id FROM exercises WHERE name = 'Push-up'")
    with pytest.raises(asyncpg.RaiseError):
        async with user_tx(db.api, b) as c:
            await c.execute("INSERT INTO session_exercises (user_id, session_id, exercise_id, position, capture_method) "
                            "VALUES ($1, $2, $3, 1, 'form')", b, sid, ex)


async def test_conditional_supersede_aborts_on_stale_row(db):
    a = await make_user(db)
    async with user_tx(db.engine, a) as c:
        ev = await _event(c, a)
        rec = await c.fetchval(
            "INSERT INTO recommendations (user_id, event_id, domain, rec_type, payload, rationale, based_on, status) "
            "VALUES ($1,$2,'training','session_modification','{}','x',$3,'active') RETURNING id", a, ev, [ev])
        await supersede(c, "recommendations", rec)
        with pytest.raises(ConcurrencyConflict):
            await supersede(c, "recommendations", rec)
