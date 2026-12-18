"""Supportive nutrition mode in the database (0014_supportive_mode.sql, spec §1B, scenario 14).

The engine may move a user into supportive mode and never out of it; leaving takes the user's own
Confirm, which writes its own audit row.
"""
from __future__ import annotations

import dataclasses
import shutil
from datetime import datetime, timedelta, timezone
from uuid import UUID

import asyncpg
import httpx
import pytest

import migrate as migrate_mod
from app.db import user_tx
from app.llm.dev_provider import dev_provider
from app.main import app
from app.pipeline.orchestrator import Deps
from app.status import StatusBus

from .conftest import DSN, make_user, needs_db

pytestmark = needs_db

SIGNAL = "DISORDERED_EATING_SIGNAL"
LATEST_SIGNAL = ("SELECT id, occurred_at FROM coaching_events WHERE user_id = $1 AND domain_decisions @> $2 "
                 "ORDER BY occurred_at DESC LIMIT 1")


async def _mode(owner, uid: UUID) -> str:
    return await owner.fetchval("SELECT nutrition_mode FROM users WHERE id = $1", uid)


async def _event(c, uid: UUID, reason_codes=(SIGNAL, "ED_RESTRICTION"), at: datetime | None = None) -> UUID:
    """A chat event as S9 writes it: reason codes only, never the user's words."""
    return await c.fetchval(
        "INSERT INTO coaching_events (user_id, occurred_at, trigger_type, safety_level, primary_decision, "
        "domain_decisions, context_hash, prompt_version, engine_version, rules_version) "
        "VALUES ($1, coalesce($2, now()), 'chat', 'none', 'modify', $3, 'x', 't', 't', 't') RETURNING id",
        uid, at, [{"domain": "nutrition", "decision": "modify", "reason_codes": list(reason_codes)}])


async def _end_card(c, uid: UUID, event_id: UUID) -> UUID:
    """Inserted the way writeback stores lift_hold_cards' cards (coach_engine, S9)."""
    return await c.fetchval(
        "INSERT INTO pending_confirmations (user_id, event_id, kind, payload) VALUES ($1,$2,$3,$4) RETURNING id",
        uid, event_id, "end_supportive_mode", {})


# ---------- entering ----------

async def test_engine_enters_supportive_mode_once(db, owner):
    uid = await make_user(db)
    assert await _mode(owner, uid) == "standard"
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT enter_supportive_mode($1)", uid) is True
        assert await c.fetchval("SELECT enter_supportive_mode($1)", uid) is False       # already on
    assert await _mode(owner, uid) == "supportive"


async def test_engine_cannot_leave_supportive_mode_or_touch_another_user(db, owner):
    a, b = await make_user(db), await make_user(db)
    async with user_tx(db.engine, a) as c:
        assert await c.fetchval("SELECT enter_supportive_mode($1)", a) is True
    with pytest.raises(asyncpg.InsufficientPrivilegeError):        # no UPDATE on users for the engine
        async with user_tx(db.engine, a) as c:
            await c.execute("UPDATE users SET nutrition_mode = 'standard' WHERE id = $1", a)
    with pytest.raises(asyncpg.InsufficientPrivilegeError, match="user mismatch"):
        async with user_tx(db.engine, a) as c:
            await c.fetchval("SELECT enter_supportive_mode($1)", b)
    with pytest.raises(asyncpg.InsufficientPrivilegeError, match="user mismatch"):
        async with db.engine.acquire() as c:                       # no app.user_id at all
            await c.fetchval("SELECT enter_supportive_mode($1)", b)
    assert await _mode(owner, a) == "supportive"
    assert await _mode(owner, b) == "standard"


async def test_app_api_cannot_call_enter_supportive_mode(db, owner):
    uid = await make_user(db)
    with pytest.raises(asyncpg.InsufficientPrivilegeError, match="permission denied"):
        async with user_tx(db.api, uid) as c:
            await c.fetchval("SELECT enter_supportive_mode($1)", uid)
    assert await _mode(owner, uid) == "standard"


# ---------- leaving, by Confirm ----------

async def test_end_card_confirmed_through_the_api_sets_standard_with_an_audit_row(db, redis, settings, owner):
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True))
    uid = await make_user(db)
    async with user_tx(db.engine, uid) as c:
        ev = await _event(c, uid)
        assert await c.fetchval("SELECT enter_supportive_mode($1)", uid) is True
    async with user_tx(db.engine, uid) as c:
        later = await _event(c, uid, reason_codes=("SUPPORTIVE_MODE",))
        cards = [await _end_card(c, uid, later) for _ in range(2)]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        h = {"X-User-Id": str(uid)}
        r = await client.post(f"/api/v1/confirmations/{cards[0]}", headers=h)
        assert r.status_code == 200 and r.json()["kind"] == "end_supportive_mode"
        audit = UUID(r.json()["event_id"])
        assert (await client.post(f"/api/v1/confirmations/{cards[1]}", headers=h)).status_code == 409   # already ended
        assert (await client.post(f"/api/v1/confirmations/{cards[0]}", headers=h)).status_code == 410   # used
    assert await _mode(owner, uid) == "standard"
    row = await owner.fetchrow("SELECT user_id, trigger_type, trigger_ref, domain_decisions FROM coaching_events "
                               "WHERE id = $1", audit)
    assert row["user_id"] == uid and row["trigger_type"] == "confirm" and row["trigger_ref"] == cards[0]
    assert '"SUPPORTIVE_MODE_ENDED_BY_USER"' in row["domain_decisions"] and '"nutrition"' in row["domain_decisions"]
    # The 409 rolled back: the second card is still unused and wrote no audit row.
    assert await owner.fetchval("SELECT used_at FROM pending_confirmations WHERE id = $1", cards[1]) is None
    assert await owner.fetchval("SELECT count(*) FROM coaching_events WHERE trigger_type = 'confirm' "
                                "AND user_id = $1", uid) == 1
    assert ev != audit


async def test_end_card_cannot_be_used_by_another_user(db, owner):
    a, b = await make_user(db), await make_user(db)
    async with user_tx(db.engine, a) as c:
        await c.fetchval("SELECT enter_supportive_mode($1)", a)
        card = await _end_card(c, a, await _event(c, a))
    with pytest.raises(asyncpg.NoDataFoundError):
        async with user_tx(db.api, b) as c:
            await c.fetchrow("SELECT * FROM apply_confirmation($1,'t','t')", card)
    assert await _mode(owner, a) == "supportive"


async def test_end_card_offered_before_a_new_signal_no_longer_applies(db, owner):
    """A card offered after quiet days is void once a fresh signal arrives: confirming it raises
    (the route answers 409), rolls back used_at and the audit row, and the mode stays supportive."""
    uid = await make_user(db)
    old = datetime.now(timezone.utc) - timedelta(days=20)
    async with user_tx(db.engine, uid) as c:
        await _event(c, uid, at=old)
        assert await c.fetchval("SELECT enter_supportive_mode($1)", uid) is True
        card = await _end_card(c, uid, await _event(c, uid, reason_codes=("SUPPORTIVE_MODE",)))
    async with user_tx(db.engine, uid) as c:                      # scenario 14 again, after the card
        await _event(c, uid, reason_codes=(SIGNAL, "ED_RESTRICTION", "ED_COMPENSATORY_EXERCISE"))
    with pytest.raises(asyncpg.RaiseError, match="after this card was offered"):
        async with user_tx(db.api, uid) as c:
            await c.fetchrow("SELECT * FROM apply_confirmation($1,'t','t')", card)
    assert await _mode(owner, uid) == "supportive"
    assert await owner.fetchval("SELECT used_at FROM pending_confirmations WHERE id = $1", card) is None
    assert await owner.fetchval("SELECT count(*) FROM coaching_events WHERE trigger_type = 'confirm' "
                                "AND user_id = $1", uid) == 0


async def test_older_confirmation_kinds_still_apply(db, owner):
    """The redefined apply_confirmation keeps the 0007 branches (lift_hold here) and their domain."""
    uid = await make_user(db)
    async with user_tx(db.engine, uid) as c:
        ev = await _event(c, uid, reason_codes=("S1_CHEST_PAIN",))
        hold = await c.fetchval(
            "INSERT INTO movement_restrictions (user_id, restriction, reason_code, event_id, status) "
            "VALUES ($1,'safety_hold','S1_CHEST_PAIN',$2,'active') RETURNING id", uid, ev)
        card = await c.fetchval(
            "INSERT INTO pending_confirmations (user_id, event_id, kind, payload) VALUES ($1,$2,'lift_hold',$3) "
            "RETURNING id", uid, ev, {"restriction_id": str(hold)})
    async with user_tx(db.api, uid) as c:
        row = await c.fetchrow("SELECT * FROM apply_confirmation($1,'t','t')", card)
        dd = await c.fetchval("SELECT domain_decisions FROM coaching_events WHERE id = $1", row["event_id"])
    assert dd == [{"domain": "training", "decision": "modify", "reason_codes": ["HOLD_LIFTED_BY_USER"]}]
    assert await owner.fetchval("SELECT status FROM movement_restrictions WHERE id = $1", hold) == "expired"
    with pytest.raises(asyncpg.CheckViolationError):
        async with user_tx(db.engine, uid) as c:
            await c.execute("INSERT INTO pending_confirmations (user_id, event_id, kind, payload) "
                            "VALUES ($1,$2,'end_everything','{}')", uid, ev)


# ---------- the quiet-days lookup ----------

async def test_engine_reads_the_latest_disordered_eating_event(db):
    a, b = await make_user(db), await make_user(db)
    now = datetime.now(timezone.utc)
    async with user_tx(db.engine, a) as c:
        await _event(c, a, at=now - timedelta(days=20))
        latest = await _event(c, a, reason_codes=(SIGNAL, "ED_PURGING"), at=now - timedelta(days=5))
        await _event(c, a, reason_codes=("SUPPORTIVE_MODE",), at=now - timedelta(days=1))     # not a signal
    async with user_tx(db.engine, b) as c:
        await _event(c, b, at=now)                                                         # someone else's
    pattern = [{"reason_codes": [SIGNAL]}]
    async with user_tx(db.engine, a) as c:
        row = await c.fetchrow(LATEST_SIGNAL, a, pattern)
        assert row["id"] == latest
        assert await c.fetchval("SELECT count(*) FROM coaching_events WHERE domain_decisions @> $1", pattern) == 2
    async with user_tx(db.engine, b) as c:
        assert await c.fetchrow(LATEST_SIGNAL, a, pattern) is None                         # RLS


# ---------- the migration ----------

async def test_new_and_redefined_functions_search_pg_temp_last(owner):
    rows = await owner.fetch(
        "SELECT p.proname, p.prosecdef, p.proconfig FROM pg_proc p "
        "WHERE p.pronamespace = 'public'::regnamespace AND p.proname IN ('enter_supportive_mode','apply_confirmation')")
    assert {r["proname"]: r["prosecdef"] for r in rows} == {"enter_supportive_mode": True, "apply_confirmation": False}
    for r in rows:
        assert any(c.startswith("search_path=") and c.replace(" ", "").endswith(",pg_temp") for c in r["proconfig"])
    grants = await owner.fetch(
        "SELECT r.rolname, has_function_privilege(r.rolname, 'enter_supportive_mode(uuid)', 'EXECUTE') AS ok "
        "FROM pg_roles r WHERE r.rolname IN ('app_api','coach_engine','account_deletion')")
    assert {g["rolname"]: g["ok"] for g in grants} == {"app_api": False, "coach_engine": True,
                                                        "account_deletion": False}


async def test_upgrade_from_0013_applies_cleanly(migrated_dsn, tmp_path, monkeypatch):
    """A database at 0013 with a user and an open card takes 0014 without losing either."""
    base, name = DSN.rsplit("/", 1)
    upg = f"{name}_upg"
    admin = await asyncpg.connect(base + "/postgres")
    await admin.execute(f'DROP DATABASE IF EXISTS "{upg}" WITH (FORCE)')
    await admin.execute(f'CREATE DATABASE "{upg}"')
    real = migrate_mod.MIGRATIONS
    try:
        for f in sorted(real.glob("*.sql")):
            if f.name < "0014":
                shutil.copy(f, tmp_path / f.name)
        monkeypatch.setattr(migrate_mod, "MIGRATIONS", tmp_path)
        applied = await migrate_mod.migrate(f"{base}/{upg}")
        assert applied[-1] == "0013_fact_source_message_idx.sql"

        c = await asyncpg.connect(f"{base}/{upg}")
        try:
            uid = await c.fetchval("INSERT INTO users (email, birth_date, timezone) "
                                   "VALUES ('u@test.local', '1995-05-01', 'Asia/Kolkata') RETURNING id")
            ev = await c.fetchval(
                "INSERT INTO coaching_events (user_id, trigger_type, safety_level, primary_decision, context_hash, "
                "prompt_version, engine_version, rules_version) "
                "VALUES ($1,'chat','none','maintain','x','t','t','t') RETURNING id", uid)
            card = await c.fetchval("INSERT INTO pending_confirmations (user_id, event_id, kind, payload) "
                                    "VALUES ($1,$2,'change_goal','{}') RETURNING id", uid, ev)

            monkeypatch.setattr(migrate_mod, "MIGRATIONS", real)
            assert (await migrate_mod.migrate(f"{base}/{upg}"))[0] == "0014_supportive_mode.sql"   # later ones follow
            assert await migrate_mod.migrate(f"{base}/{upg}") == []                       # once only

            assert await c.fetchval("SELECT kind FROM pending_confirmations WHERE id = $1", card) == "change_goal"
            assert await c.fetchval("SELECT nutrition_mode FROM users WHERE id = $1", uid) == "standard"
            await c.execute("INSERT INTO pending_confirmations (user_id, event_id, kind, payload) "
                            "VALUES ($1,$2,'end_supportive_mode','{}')", uid, ev)
            assert await c.fetchval(
                "SELECT has_function_privilege('coach_engine', 'enter_supportive_mode(uuid)', 'EXECUTE')")
        finally:
            await c.close()
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{upg}" WITH (FORCE)')
        await admin.close()
