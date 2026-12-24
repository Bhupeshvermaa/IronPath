"""The workout logger, slice 4 (0030, decided 22 Dec 2026): cardio. One table with chat, offline-safe ids and keys, pain and
notes read for red flags, stored during a hold, never a calorie figure. No model is called."""
from __future__ import annotations

import json
from datetime import datetime
from uuid import UUID, uuid4

import asyncpg
import pytest

from app.api import cardio_routes as cr
from app.db import user_tx
from app.domain import cardio
from app.llm.provider import ScriptedProvider
from app.pipeline import compose, stages

from . import test_workout_logger as tl
from . import test_workout_pain as tp
from .conftest import needs_db
from .test_plan import _constraint, _hold
from .test_workout_logger import W, key, now, started

client = tl.client                  # the fixtures
user = tl.user
cipher = tp.cipher
C = f"{W}/cardio"


# ---------- the rules, no database ----------
def test_weekly_load_counts_minutes_by_intensity():
    assert cardio.weekly_load([("easy", 30), ("hard", 20.5), (None, 10), ("moderate", 15), ("easy", 5)]) == {
        "easy": 35, "moderate": 15, "hard": 20.5, "unspecified": 10, "total": 80.5}
    assert cardio.weekly_load([])["total"] == 0


def body(**kw):
    return {"idempotency_key": key(), "modality": "walk", "started_at": now(hours=-2), "duration_min": 30, **kw}


@pytest.mark.parametrize("field, ok, bad", [("duration_min", 600, 600.1), ("duration_min", 0.5, 0), ("distance_km", 300, 300.01),
                                            ("distance_km", 0.1, 0), ("incline_pct", 40, 40.1), ("incline_pct", 0, -0.1),
                                            ("speed_kmh", 60, 60.1), ("speed_kmh", 0.5, 0)])
def test_the_bounds(field, ok, bad):
    cr.CardioIn(**body(**{field: ok}))
    with pytest.raises(Exception):
        cr.CardioIn(**body(**{field: bad}))
    assert cr.RULES["longest_min"] == 600


@pytest.mark.parametrize("extra", [{"modality": "rowing"}, {"intensity": "brisk"}, {"kcal": 200}, {"steps": 4000},
                                   {"idempotency_key": "short"}, {"notes": ""}, {"notes": "x" * 1001}])
def test_what_an_entry_refuses(extra):
    with pytest.raises(Exception):
        cr.CardioIn(**body(**extra))


def test_cardio_pain_reasons_and_their_names():
    assert (cr.red_reason(9, "left knee"), cr.red_reason(1, "chest"), cr.red_reason(0, "head"), cr.red_reason(8, "knee")) == (
        "CARDIO_SEVERE_PAIN", "CARDIO_CHEST_PAIN", "CARDIO_HEAD_PAIN", None)
    assert stages._hold_symptoms("CARDIO_CHEST_PAIN") == "chest pain logged during cardio"
    assert stages._hold_symptoms("CARDIO_SEVERE_PAIN") == "severe pain logged during cardio"


def test_chat_stores_only_cardio_fields():
    assert set(cardio.CHAT_FIELDS) == {"modality", "started_at", "duration_min", "distance_km", "incline_pct", "speed_kmh",
                                       "intensity"}


# ---------- over the API ----------
async def put(u, cid=None, want=200, **kw):
    cid = cid or str(uuid4())
    r = await u.client.put(f"{C}/{cid}", headers=u.h, json=kw)
    assert r.status_code == want, r.text
    return (cid, r.json()) if want == 200 else r.json()["detail"]


async def rows(u, sql="SELECT * FROM cardio_sessions ORDER BY recorded_at"):
    async with user_tx(u.db.api, u.uid) as c:
        return [dict(r) for r in await c.fetch(sql)]


@needs_db
async def test_each_modality_is_stored_as_told_and_listed(user):
    u = await user()
    for m in ("walk", "incline_walk", "run", "cycle", "swim", "cross_trainer", "stair", "other"):
        cid, got = await put(u, **body(modality=m, intensity="easy", distance_km=2.25, incline_pct=3.5, speed_kmh=5.5))
        assert (got["id"], got["modality"], got["duration_min"], got["distance_km"], got["incline_pct"], got["speed_kmh"],
                got["capture_method"], got["after_hold"], got["notice"], got["pain"]) == (
            cid, m, 30, 2.25, 3.5, 5.5, "form", False, None, None)
    listed = await u.get(C)
    assert len(listed["entries"]) == 8 and listed["weekly_load"] == {"easy": 240, "moderate": 0, "hard": 0, "unspecified": 0,
                                                                     "total": 240}


@needs_db
async def test_the_same_entry_again_writes_nothing_and_other_content_is_a_conflict(user):
    u = await user()
    b = body(intensity="moderate", distance_km=3)
    cid, first = await put(u, **b)
    assert (await put(u, cid, **b))[1] == first
    assert len(await rows(u)) == 1
    assert (await put(u, cid, 409, **{**b, "duration_min": 31}))["code"] == "id_conflict"
    assert (await put(u, None, 409, **b))["code"] == "id_conflict"                   # the same key under another id
    assert (await put(u, cid, 409, **{**b, "pain": {"score": 2, "region": "knee"}}))["code"] == "id_conflict"


@needs_db
async def test_times_follow_the_loggers_clock_rules(user):
    u = await user()
    for t, code in ((datetime.now().isoformat(), "bad_time"), (now(hours=1), "bad_time"), (now(days=-8), "bad_time")):
        assert (await put(u, None, 422, **body(started_at=t)))["code"] == code
    await put(u, **body(started_at=now(days=-6)))


@needs_db
async def test_an_edit_is_a_new_entry_and_a_delete_voids(user):
    u, other = await user(), await user()
    cid, _ = await put(u, **body(pain={"score": 5, "region": "knee", "side": "left"}))
    new, got = await put(u, **body(duration_min=45, replaces_id=cid))
    assert got["duration_min"] == 45 and got["pain"] is None
    live = await rows(u, "SELECT id, supersedes_id, voided_at IS NOT NULL AS gone FROM cardio_sessions ORDER BY recorded_at")
    assert [(str(r["id"]), r["gone"]) for r in live] == [(cid, True), (new, False)] and str(live[1]["supersedes_id"]) == cid
    assert [r["v"] for r in await rows(u, "SELECT voided_at IS NOT NULL AS v FROM symptom_reports")] == [True]
    assert (await put(u, None, 409, **body(replaces_id=cid)))["code"] == "replaces_gone"
    theirs, _ = await put(other, **body())
    assert (await put(u, None, 422, **body(replaces_id=theirs)))["code"] == "replaces_unknown"

    for _ in (1, 2):                                                                    # removing it twice answers the same
        assert (await u.client.delete(f"{C}/{new}", headers=u.h)).status_code == 204
    assert (await u.client.delete(f"{C}/{theirs}", headers=u.h)).status_code == 404
    assert (await u.get(C))["entries"] == []


@needs_db
async def test_one_table_with_chat(user, db):
    u = await user()
    async with user_tx(db.engine, u.uid) as c:                   # a walk told in chat, stored through chat's own door
        conv = await c.fetchval("INSERT INTO coaching_conversations (user_id) VALUES ($1) RETURNING id", u.uid)
        msg = await c.fetchval("INSERT INTO coaching_messages (conversation_id, user_id, role, content) "
                               "VALUES ($1, $2, 'user', 'walked 40 minutes') RETURNING id", conv, u.uid)
        await c.fetchval("SELECT record_extracted_fact($1, 'cardio_sessions', $2, $3, 'walked 40 minutes')", u.uid,
                         {"modality": "walk", "started_at": now(hours=-1), "duration_min": 40, "intensity": "easy"}, msg)
    cid, _ = await put(u, **body(modality="run", duration_min=20, intensity="hard"))
    await put(u, **body(started_at=now(days=-6, hours=-23)))
    listed = await u.get(C)
    assert sorted(e["capture_method"] for e in listed["entries"]) == ["chat_extraction", "form", "form"]
    assert listed["weekly_load"] == {"easy": 40, "moderate": 0, "hard": 20, "unspecified": 30, "total": 90}
    got = await u.client.post(f"/api/v1/facts/cardio_sessions/{cid}/correct", headers=u.h, json={"changes": {"duration_min": 25}})
    assert got.status_code == 200
    bad = await u.client.post(f"/api/v1/facts/cardio_sessions/{got.json()['id']}/correct", headers=u.h,
                              json={"changes": {"notes_enc": "\\x00"}})
    assert bad.status_code == 400


@needs_db
async def test_weekly_load_reads_seven_days(user, owner):
    u = await user()
    await put(u, **body(intensity="easy", duration_min=30))
    old, _ = await put(u, **body(intensity="hard", duration_min=50, started_at=now(days=-6)))
    async with owner.transaction():                                                      # an entry 10 days old
        await owner.execute("SET LOCAL session_replication_role = replica")
        await owner.execute("UPDATE cardio_sessions SET started_at = now() - interval '10 days' WHERE id = $1", UUID(old))
    assert (await u.get(C))["weekly_load"]["total"] == 30
    month = await u.get(f"{C}?days=28")
    assert len((await u.get(C))["entries"]) == 1 and len(month["entries"]) == 2
    assert month["weekly_load"]["total"] == 30                                        # the load is always the last 7 days


@needs_db
async def test_cardio_inside_a_session_follows_the_session(user, db):
    u, other = await user(), await user()
    s = await started(u)
    assert (await put(u, None, 409, **body(workout_session_id=str(uuid4()))))["code"] == "session_unknown"   # not synced yet
    s2 = await started(other)
    assert (await put(u, None, 409, **body(workout_session_id=s2.id)))["code"] == "session_unknown"         # someone else's
    inside, got = await put(u, **body(workout_session_id=s.id, modality="cycle", duration_min=10))
    assert got["workout_session_id"] == s.id
    view = await u.get(f"{W}/{s.id}")
    assert [(c["id"], c["modality"]) for c in view["cardio"]] == [(inside, "cycle")]                      # resume shows it
    alone, _ = await put(u, **body())
    assert (await put(u, None, 422, **body(replaces_id=alone, workout_session_id=s.id)))["code"] == "bad_cardio"
    gone, _ = await put(u, **body(workout_session_id=s.id, modality="stair", duration_min=5))
    assert (await u.client.delete(f"{C}/{gone}", headers=u.h)).status_code == 204       # removed while open: not resumed
    assert [c["id"] for c in (await u.get(f"{W}/{s.id}"))["cardio"]] == [inside]

    done = await u.post(f"{W}/{s.id}/finish", {})                                    # cardio only: it can finish
    r = done["review"]["value"]
    assert (r["sets"], r["volume_kg"], r["exercises"], r["cardio_minutes"], r["cardio"]) == (
        0, 0, [], 10, [{"modality": "cycle", "minutes": 10, "intensity": None}])
    based = await u.one("SELECT based_on FROM recommendations WHERE session_id = $1", UUID(s.id))
    assert based["based_on"] == [UUID(inside)]
    assert done["cardio"][0]["id"] == inside

    for call in (put(u, None, 409, **body(workout_session_id=s.id, replaces_id=inside)),
                 put(u, None, 409, **body(workout_session_id=s.id))):
        got = await call
        assert got["code"] == "session_closed" and got["use"].startswith("/api/v1/facts/cardio_sessions/")
    r = await u.client.delete(f"{C}/{inside}", headers=u.h)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "session_closed"
    fixed = await u.client.post(f"/api/v1/facts/cardio_sessions/{inside}/correct", headers=u.h,
                                json={"changes": {"duration_min": 12}})
    assert fixed.status_code == 200                                                  # after finish: corrected from the log
    assert (await put(u, **body(replaces_id=alone)))[1]["duration_min"] == 30         # standalone stays editable
    v = await user()
    s3 = await started(v)
    assert (await v.post(f"{W}/{s3.id}/finish", {}, 409))["code"] == "no_sets"        # nothing at all still refused


@needs_db
@pytest.mark.parametrize("gate", ["on_hold", "clearance_pending", "pregnancy"])
async def test_an_entry_is_stored_whatever_blocks_training(user, gate):
    u = await user()
    if gate == "on_hold":
        await _hold(u.db, u.uid)
    else:
        await _constraint(u.db, u.uid, {"clearance_pending": "parq_positive", "pregnancy": "pregnancy"}[gate])
    cid, got = await put(u, **body())
    assert got["notice"] == cr.NOTICE[gate] and got["after_hold"] is (gate == "on_hold")
    assert [str(r["id"]) for r in await rows(u)] == [cid]
    assert cr.NOTICE["clearance_pending"] == compose.LINES[("cardio", "maintain", "CLEARANCE_PENDING")]


@needs_db
async def test_pain_during_cardio_is_a_pain_report(user, db):
    u = await user()
    _, low = await put(u, **body(pain={"score": 3, "region": "knee", "side": "left"}))
    assert low["pain_effect"]["level"] == "noted" and low["pain"] == {"score": 3, "region": "left knee", "quality": None}
    cid, mid = await put(u, **body(modality="run", pain={"score": 5, "region": "knee", "side": "right"}))
    assert (mid["pain_effect"]["level"], mid["pain_effect"]["text"]) == ("swap", compose.PAIN_RELIEF_TEXT)
    reps = await rows(u, "SELECT source_cardio_id, body_region, intensity, provoking_movements, reported_at, capture_method "
                         "FROM symptom_reports WHERE source_cardio_id IS NOT NULL ORDER BY recorded_at")
    assert [(r["body_region"], r["intensity"], r["provoking_movements"], r["capture_method"]) for r in reps] == [
        ("left knee", 3, [], "form"), ("right knee", 5, [], "form")]
    told = (await rows(u, f"SELECT started_at FROM cardio_sessions WHERE id = '{cid}'"))[0]["started_at"]
    assert reps[1]["reported_at"] == told                                            # when it happened, not the sync
    active = [a for a in await tp.pains(u) if a["flags"]]
    assert [(a["region_said"], a["flags"]) for a in active] == [("right knee", ["knee"])]   # no movement: the region swaps
    assert await tp.holds(u) == []

    for region, score, reason in (("knee", 9, "CARDIO_SEVERE_PAIN"), ("chest", 1, "CARDIO_CHEST_PAIN"),
                                  ("head", 0, "CARDIO_HEAD_PAIN")):
        rid, red = await put(u, **body(pain={"score": score, "region": region}))
        assert red["pain_effect"]["level"] == "red" and red["pain_effect"]["text"].startswith("Stop this workout now")
        assert reason in await tp.holds(u) and red["after_hold"] is False
    after = (await put(u, **body()))[1]
    assert after["after_hold"] is True and after["notice"] == compose.HOLD_TEXT
    assert (await u.client.delete(f"{C}/{rid}", headers=u.h)).status_code == 204
    assert len(await tp.holds(u)) == 3                                                # removing it never lifts a hold
    assert (await rows(u, f"SELECT voided_at IS NOT NULL AS v FROM symptom_reports WHERE source_cardio_id = '{rid}'"))[0]["v"]
    assert (await u.get(C))["entries"][0]["id"] != rid


@needs_db
async def test_the_same_pain_with_an_edit_adds_no_second_hold(user, db):
    u = await user()
    pain = {"score": 9, "region": "knee", "side": "left"}
    first, _ = await put(u, **body(pain=pain))
    second, got = await put(u, **body(duration_min=25, pain=pain, replaces_id=first))
    assert got["pain_effect"]["level"] == "red" and await tp.holds(u) == ["CARDIO_SEVERE_PAIN"]
    live = await rows(u, "SELECT source_cardio_id FROM symptom_reports WHERE voided_at IS NULL")
    assert [str(r["source_cardio_id"]) for r in live] == [second]                     # the report itself stays, once
    third, _ = await put(u, **body(pain={**pain, "score": 10}, replaces_id=second))
    assert len(await tp.holds(u)) == 2                                                # a worse pain is a new one
    calm, _ = await put(u, **body(replaces_id=third))
    await put(u, **body(pain=pain, replaces_id=calm))
    assert len(await tp.holds(u)) == 3                                                # told again after it was taken out


@needs_db
async def test_notes_are_encrypted_and_read_for_red_flags(user, cipher):
    u = await user()
    cid, got = await put(u, **body(notes="Chest feels tight during cardio"))       # spec scenario 5
    assert got["notes"] == "Chest feels tight during cardio" and got["note_effect"]["level"] == "red"
    raw = (await rows(u))[0]
    assert b"Chest" not in bytes(raw["notes_enc"]) and cipher.decrypt(raw["notes_enc"]) == got["notes"]
    assert await tp.holds(u) == ["NOTE,S1_CHEST_PAIN"]
    assert (await put(u, cid, **body(notes="Chest feels tight during cardio") | {"idempotency_key": raw["idempotency_key"],
                                                                                 "started_at": raw["started_at"].isoformat()}))
    assert len(await tp.holds(u)) == 1                                                # sent again: no second hold
    _, calm = await put(u, **body(notes="no chest pain today, easy pace"))
    assert calm["note_effect"]["level"] == "none" and len(await tp.holds(u)) == 1

    v = await user()
    _, ed = await put(v, **body(notes="I made myself throw up so I ran for an hour"))
    assert ed["note_effect"]["level"] == "support" and ed["note_effect"]["support"]
    assert (await v.one("SELECT nutrition_mode FROM users WHERE id = $1", v.uid))["nutrition_mode"] == "supportive"


@needs_db
async def test_notes_need_the_key(user):
    u = await user()
    assert (await put(u, None, 503, **body(notes="felt good")))["code"] == "notes_unavailable"
    assert await rows(u) == []


@needs_db
async def test_the_database_doors(user, db, owner):
    u, other = await user(), await user()
    mine, _ = await put(u, **body())
    theirs, _ = await put(other, **body())
    call = "SELECT workout_safety_event($1, $2, $3, NULL, 'e', 'r')"
    for args, err in (((u.uid, UUID(theirs), "CARDIO_SEVERE_PAIN"), asyncpg.InsufficientPrivilegeError),
                      ((u.uid, UUID(mine), "CARDIO_KNEE_PAIN"), asyncpg.CheckViolationError),
                      ((u.uid, UUID(mine), "CARDIO_SEVERE_PAIN,X"), asyncpg.CheckViolationError)):
        with pytest.raises(err):
            async with user_tx(u.db.api, u.uid) as c:
                await c.fetchval(call, *args)
    s = await started(other)
    for sid, err in ((UUID(s.id), asyncpg.InsufficientPrivilegeError), (None, None)):
        async with user_tx(u.db.api, u.uid) as c:
            ins = c.execute("INSERT INTO cardio_sessions (user_id, modality, started_at, duration_min, workout_session_id, "
                            "capture_method) VALUES ($1, 'walk', now(), 10, $2, 'form')", u.uid, sid)
            if err:
                with pytest.raises(err):
                    await ins
            else:
                await ins
    await other.post(f"{W}/{s.id}/abandon", {})
    with pytest.raises(asyncpg.CheckViolationError):                                  # a closed session takes none
        async with user_tx(other.db.api, other.uid) as c:
            await c.execute("INSERT INTO cardio_sessions (user_id, modality, started_at, duration_min, workout_session_id, "
                            "capture_method) VALUES ($1, 'walk', now(), 10, $2, 'form')", other.uid, UUID(s.id))
    for minutes, col, val in ((0, "incline_pct", 1), (1441, "incline_pct", 1), (10, "distance_km", 301), (10, "incline_pct", 41),
                              (10, "speed_kmh", 61), (10, "speed_kmh", 0)):
        with pytest.raises(asyncpg.CheckViolationError):
            async with user_tx(u.db.api, u.uid) as c:
                await c.execute(f"INSERT INTO cardio_sessions (user_id, modality, started_at, duration_min, {col}, capture_method) "
                                f"VALUES ($1, 'walk', now(), $2, $3, 'form')", u.uid, minutes, val)
    with pytest.raises(asyncpg.UniqueViolationError):
        async with user_tx(u.db.api, u.uid) as c:
            for _ in (1, 2):
                await c.execute("INSERT INTO symptom_reports (user_id, reported_at, body_region, kind, intensity, capture_method, "
                                "source_cardio_id) VALUES ($1, now(), 'knee', 'pain', 2, 'form', $2)", u.uid, UUID(mine))


@needs_db
async def test_no_calorie_figure_and_no_model(user, cipher):
    from app.main import app
    app.state.deps.provider = spy = ScriptedProvider(fast=[], reasoning=[])
    for supportive in (False, True):
        u = await user()
        if supportive:
            await put(u, **body(notes="I made myself throw up so I ran for an hour"))
        s = await started(u)
        cid, got = await put(u, **body(workout_session_id=s.id, modality="run", distance_km=5, speed_kmh=10, intensity="hard",
                                       pain={"score": 4, "region": "hip", "side": "left"}, notes="steady"))
        texts = [got, await u.get(C), await u.post(f"{W}/{s.id}/finish", {}), await u.get(f"{W}/{s.id}"),
                 dash := await u.get("/api/v1/dashboard")]
        if not supportive:
            del dash["cards"]["food"]               # what is left to eat is its own; nothing burned may be anywhere
        blob = json.dumps(texts).lower()
        assert not any(w in blob for w in ("kcal", "calorie", "burn")), (supportive, blob[:300])
    assert spy.calls == []

