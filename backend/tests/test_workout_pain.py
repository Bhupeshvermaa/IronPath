"""The workout logger, slice 2 (0028, decided 22 Dec 2026): pain on a set, holds, swaps, added and removed exercises,
and session notes. No model is called."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

import asyncpg
import pytest
from cryptography.fernet import Fernet

from app.api import workout_routes as wr
from app.crypto import FieldCipher
from app.db import user_tx
from app.domain import health, library, safety
from app.pipeline import compose, stages

from . import test_workout_logger as tl
from .conftest import needs_db
from .test_workout_logger import W, key, names, started

client = tl.client                  # the fixtures
user = tl.user


# ---------- the rules, no database ----------
@pytest.mark.parametrize("score, region, quality, red, flag", [
    (0, "knee", None, None, False), (3, "knee", None, None, False), (3, "knee", "dull", None, False),
    (2, "knee", "sharp", None, True), (1, "left knee", "joint", None, True), (4, "knee", None, None, True),
    (8, "low back", None, None, True), (9, "knee", None, "SET_SEVERE_PAIN", True), (10, "right shoulder", "dull", "SET_SEVERE_PAIN", True),
    (1, "chest", None, "SET_CHEST_PAIN", False), (0, "head", None, "SET_HEAD_PAIN", False), (9, "chest", None, "SET_CHEST_PAIN", True)])
def test_what_a_pain_on_a_set_means(score, region, quality, red, flag):
    assert wr.red_reason(score, region) == red and wr.flags(score, quality) is flag


def test_the_cutoffs_are_mains_own():
    assert wr.PAIN_RULES["severe_from"] == safety.SEVERE_PAIN_FROM == 9 and wr.red_reason(8, "knee") is None
    assert wr.PAIN_RULES["flag_from"] == health.PAIN_FLAG_FROM and set(wr.PAIN_RULES["flag_qualities"]) == {"sharp", "joint"}
    assert set(wr.PAIN_REGIONS) == {*health.BODY_REGIONS, "chest", "head"} and set(wr.SIDED) < set(health.BODY_REGIONS)
    assert wr.red_reason(None, None) is None and not wr.flags(None, "sharp")


def test_the_pain_toggle_is_a_form():
    row = lambda **p: wr._pain_row(wr.PainIn(**p))                              # noqa: E731
    assert row(score=5, region="knee", side="left") == {"pain_score": 5, "pain_region": "left knee", "pain_quality": None}
    assert row(score=2, region="low_back", quality="sharp")["pain_region"] == "low back"
    assert health.canonical_region("low back") == "low_back" and health.region_side("left knee") == "left"
    for bad in ({"region": "shin"}, {"region": "neck", "side": "left"}, {"region": "chest", "side": "right"}):
        with pytest.raises(Exception) as e:
            row(score=5, **bad)
        assert e.value.status_code == 422 and e.value.detail["code"] == "bad_pain"
    for bad in ({"score": "5"}, {"score": 11}, {"score": 5.0}, {}, {"score": 5, "quality": "burning"}, {"score": 5, "side": "both"}):
        with pytest.raises(Exception):
            wr.PainIn(**{"region": "knee", **bad})


@pytest.mark.parametrize("text, hold, codes", [
    ("Felt great, legs tired by the end", None, ()),
    ("chest pain during the last set", "NOTE,S1_CHEST_PAIN", ()),
    ("no chest pain today", None, ()),
    ("my friend had chest pain", None, ()),
    ("felt dizzy and nearly fainted", "NOTE,S1_FAINTING", ()),
    ("knee pain 9 out of 10", "NOTE,S1_SEVERE_PAIN,NOTE_SEVERE_PAIN", ()),
    ("my knee was a 9 by the end", "NOTE,NOTE_SEVERE_PAIN", ()),
    ("squatted 90 kg for 10 reps, knee fine", None, ()),
    ("did 9 sets today", None, ()),
    ("session felt like a 9", None, ()),                    # a 9 with no pain or body part beside it
    ("effort was 9 out of 10", None, ()),
    ("I made myself throw up after dinner", None, ("ED_PURGING",)),
    ("I binged last night", None, ()),
])
def test_what_a_note_means(text, hold, codes):
    assert wr.note_checks(text) == (hold, codes)


def test_a_logger_hold_says_what_it_was_for():
    assert stages._hold_symptoms("SET_SEVERE_PAIN") == "severe pain logged in a workout"
    assert stages._hold_symptoms("SET_CHEST_PAIN") == "chest pain logged in a workout"
    assert stages._hold_symptoms("NOTE,S1_CHEST_PAIN") == "chest pain in a workout note"
    assert stages._hold_symptoms("NOTE,NOTE_SEVERE_PAIN") == "severe pain in a workout note"
    assert stages._hold_symptoms("S1_CHEST_PAIN") == "chest pain"


# ---------- over the API ----------
@pytest.fixture
def cipher(client):
    from app.main import app
    app.state.deps.cipher = c = FieldCipher(Fernet.generate_key().decode())
    yield c
    app.state.deps.cipher = None


async def pains(u):
    async with user_tx(u.db.api, u.uid) as c:
        return await stages.active_pain(c, u.uid)


async def holds(u):
    async with user_tx(u.db.api, u.uid) as c:
        return [r["reason_code"] for r in await c.fetch("SELECT reason_code FROM movement_restrictions WHERE status = 'active' "
                                                        "AND restriction = 'safety_hold' ORDER BY reason_code")]


async def reports(u):
    async with user_tx(u.db.api, u.uid) as c:
        return [dict(r) for r in await c.fetch("SELECT source_set_id, body_region, intensity, quality, provoking_movements, "
                                               "voided_at IS NOT NULL AS voided, capture_method FROM symptom_reports ORDER BY recorded_at")]


SQUAT = dict(load=16, load_unit="kg", reps=10)


@needs_db
async def test_a_flagging_pain_is_a_report_chat_reads_and_lists_the_swaps(user, db):
    u = await user()
    n = await names(db)
    s = await started(u)
    sid, k = str(uuid4()), key()
    got = await s.set(n["push_up"], 1, sid, idempotency_key=k, reps=10, pain={"score": 5, "region": "shoulder", "side": "left"})
    assert got["pain"] == {"score": 5, "region": "left shoulder", "quality": None} and got["after_hold"] is False
    e = got["pain_effect"]
    assert (e["level"], e["text"], e["next_action"]) == ("swap", compose.PAIN_RELIEF_TEXT, None)
    assert {x["name"] for x in e["swaps"]} == {n["push_up"], n["barbell_bench_press"]}         # both horizontal pushes
    [r] = await reports(u)
    assert (str(r["source_set_id"]), r["body_region"], r["intensity"], r["provoking_movements"], r["capture_method"]) == (
        sid, "left shoulder", 5, ["horizontal_push"], "form")
    [p] = await pains(u)
    assert (p["region"], p["side"], p["flags"]) == ("shoulder", "left", ["horizontal_push"])
    before = await tl.rows(u)
    assert await s.set(n["push_up"], 1, sid, idempotency_key=k, reps=10, pain={"score": 5, "region": "shoulder", "side": "left"}) == got
    assert await tl.rows(u) == before and len(await reports(u)) == 1
    for other in ({"score": 6, "region": "shoulder", "side": "left"}, {"score": 5, "region": "shoulder", "side": "right"},
                  {"score": 5, "region": "shoulder", "side": "left", "quality": "sharp"}, None):
        body = {"reps": 10, **({"pain": other} if other else {})}
        assert (await s.set(n["push_up"], 1, sid, idempotency_key=k, want=409, **body))["code"] == "id_conflict"
    # a lower score on the other side ends nothing; a lower one on the same side ends it
    await s.set(n["push_up"], 2, reps=10, pain={"score": 1, "region": "shoulder", "side": "right"})
    assert [(p["side"], p["flags"]) for p in await pains(u)] == [("left", ["horizontal_push"])]
    low = await s.set(n["push_up"], 3, reps=10, pain={"score": 2, "region": "shoulder", "side": "left"})
    assert low["pain_effect"] == {"level": "noted", "text": None, "next_action": None, "swaps": []}
    assert await pains(u) == [] and await holds(u) == []


@needs_db
async def test_sharp_pain_flags_at_any_score_and_takes_the_movement_out(user, db):
    u = await user()
    n = await names(db)
    s = await started(u)
    got = await s.set(n["goblet_squat"], 1, pain={"score": 2, "region": "knee", "quality": "sharp"}, **SQUAT)
    squat = next(x for x in got["pain_effect"]["swaps"] if x["name"] == n["goblet_squat"])
    assert got["pain_effect"]["level"] == "swap" and squat["options"] == []              # no squat is safe now: none is offered
    dull = await s.set(n["goblet_squat"], 2, pain={"score": 3, "region": "knee", "quality": "dull"}, **SQUAT)
    assert dull["pain_effect"]["level"] == "noted"


@needs_db
async def test_severe_pain_holds_and_later_sets_are_still_stored(user, db, cipher):
    u = await user()
    n = await names(db)
    s = await started(u)
    red = await s.set(n["goblet_squat"], 1, pain={"score": 9, "region": "knee", "side": "right"}, **SQUAT)
    assert red["pain_effect"] == {"level": "red", "text": wr.STOP_TEXT, "next_action": wr.SAFETY_ACTION, "swaps": []}
    assert red["after_hold"] is False and await holds(u) == ["SET_SEVERE_PAIN"]
    ev = await u.one("SELECT e.trigger_type, e.trigger_ref, e.safety_level, e.primary_decision::text AS d, e.domain_decisions "
                     "FROM coaching_events e JOIN movement_restrictions m ON m.event_id = e.id")
    assert (ev["trigger_type"], str(ev["trigger_ref"]), ev["safety_level"], ev["d"]) == ("log", red["id"], "red", "escalate")
    assert ev["domain_decisions"] == [{"domain": "safety", "decision": "escalate", "reason_codes": ["SET_SEVERE_PAIN"]}]
    # the queue goes on: the next set was done, so it is stored
    after = await s.set(n["goblet_squat"], 2, **SQUAT)
    assert (after["after_hold"], after["pain_effect"]) == (True, None)
    later = await s.set(n["push_up"], 1, reps=10, pain={"score": 5, "region": "wrist", "side": "left"})
    assert (later["pain_effect"]["level"], later["pain_effect"]["text"], later["pain_effect"]["swaps"]) == ("on_hold", compose.HOLD_TEXT, [])
    t = await u.get(f"{W}/today")
    assert (t["state"], t["blocked"], t["open_session"]["id"]) == ("in_progress", "on_hold", s.id)
    # new choices wait; removing and finishing do not
    plank = next(e for e in s.view["exercises"] if e["exercise"]["name"] == n["plank"])["id"]
    for got in (await u.post(f"{W}/{s.id}/exercises", {"id": str(uuid4()), "exercise_id": str(uuid4())}, 409),
                (await u.client.get(f"{W}/{s.id}/exercises/{plank}/swaps", headers=u.h)).json()["detail"]):
        assert got["code"] == "on_hold"
    assert (await u.client.delete(f"{W}/{s.id}/exercises/{plank}", headers=u.h)).status_code == 204
    assert (await u.post(f"{W}/{s.id}/finish", {}))["status"] == "completed"
    t = await u.get(f"{W}/today")
    assert (t["state"], t["blocked"], t["planned"]) == ("done", "on_hold", None)
    # removing the red set takes its report away, never its hold
    assert await holds(u) == ["SET_SEVERE_PAIN"]


@needs_db
async def test_a_hold_stays_when_its_set_is_removed_or_replaced(user, db):
    u = await user()
    n = await names(db)
    s = await started(u)
    red = await s.set(n["goblet_squat"], 1, pain={"score": 10, "region": "low_back"}, **SQUAT)
    fixed = await s.set(n["goblet_squat"], 1, replaces_set_id=red["id"], **SQUAT)
    assert fixed["pain"] is None and fixed["after_hold"] is True
    assert [r["voided"] for r in await reports(u)] == [True] and await pains(u) == []
    assert await holds(u) == ["SET_SEVERE_PAIN"]
    chest = await s.set(n["push_up"], 1, reps=5, pain={"score": 1, "region": "chest"})
    assert chest["pain_effect"]["level"] == "red" and await holds(u) == ["SET_CHEST_PAIN", "SET_SEVERE_PAIN"]
    assert [r["provoking_movements"] for r in await reports(u)][-1] == []                  # chest is never a swap
    assert (await u.client.delete(f"{W}/{s.id}/sets/{chest['id']}", headers=u.h)).status_code == 204
    assert [r["voided"] for r in await reports(u)] == [True, True] and len(await holds(u)) == 2
    head = await s.set(n["push_up"], 2, reps=5, pain={"score": 0, "region": "head"})
    assert head["pain_effect"]["level"] == "red" and "SET_HEAD_PAIN" in await holds(u)


@needs_db
async def test_an_edit_with_the_same_pain_adds_no_second_hold(user, db, owner):
    u = await user()
    n = await names(db)
    s = await started(u)
    pain = {"score": 9, "region": "knee", "side": "right", "quality": "sharp"}
    red = await s.set(n["goblet_squat"], 1, pain=pain, **SQUAT)
    fixed = await s.set(n["goblet_squat"], 1, replaces_set_id=red["id"], pain=pain, **{**SQUAT, "reps": 8})
    assert await holds(u) == ["SET_SEVERE_PAIN"] and [r["voided"] for r in await reports(u)] == [True, False]
    async with owner.transaction():                     # a doctor has checked it: the hold is lifted, and stays lifted
        await owner.execute("SET LOCAL session_replication_role = replica")
        await owner.execute("UPDATE movement_restrictions SET status = 'expired' WHERE user_id = $1", u.uid)
    again = await s.set(n["goblet_squat"], 1, replaces_set_id=fixed["id"], pain=pain, **{**SQUAT, "reps": 7})
    assert await holds(u) == []
    # another red pain is a new one, also in the same set
    worse = await s.set(n["goblet_squat"], 1, replaces_set_id=again["id"], pain={**pain, "score": 10}, **SQUAT)
    assert await holds(u) == ["SET_SEVERE_PAIN"]
    await s.set(n["goblet_squat"], 1, replaces_set_id=worse["id"], pain={**pain, "score": 10, "side": "left"}, **SQUAT)
    assert await holds(u) == ["SET_SEVERE_PAIN"] * 2


@needs_db
async def test_an_edit_that_makes_a_pain_red_holds(user, db):
    u = await user()
    n = await names(db)
    s = await started(u)
    low = await s.set(n["goblet_squat"], 1, pain={"score": 5, "region": "knee"}, **SQUAT)
    await s.set(n["goblet_squat"], 1, replaces_set_id=low["id"], pain={"score": 9, "region": "knee"}, **SQUAT)
    assert await holds(u) == ["SET_SEVERE_PAIN"]


@needs_db
async def test_today_sends_the_safety_words_for_a_phone_without_signal(user, db):
    u = await user()
    r = (await u.get(f"{W}/today"))["pain_rules"]
    assert (r["stop_text"], r["relief_text"], r["emergency_number"]) == (wr.STOP_TEXT, compose.PAIN_RELIEF_TEXT, "112")
    assert {k: r[k] for k in wr.PAIN_RULES} == wr.PAIN_RULES


@needs_db
async def test_an_exercise_with_no_plan_target_says_when_pain_rules_it_out(user, db):
    u = await user()
    n = await names(db)
    s = await started(u)
    async with user_tx(u.db.api, u.uid) as c:
        x = await c.fetchrow("SELECT id, name FROM exercises WHERE level = 'beginner' AND movement_pattern = 'squat' AND name <> $1 "
                             "AND load_type = 'external' LIMIT 1", n["goblet_squat"])
    new = str(uuid4())
    of = lambda v: next(e for e in v["exercises"] if e["id"] == new)["next"]       # noqa: E731
    assert of(await u.post(f"{W}/{s.id}/exercises", {"id": new, "exercise_id": str(x["id"])})) is None
    await s.set(n["goblet_squat"], 1, pain={"score": 5, "region": "knee"}, **SQUAT)
    got = of((await u.get(f"{W}/today"))["open_session"])
    assert (got["decision"], got["effort"]) == ("swap", None)
    await s.set(n["goblet_squat"], 2, pain={"score": 9, "region": "knee"}, **SQUAT)
    assert of((await u.get(f"{W}/today"))["open_session"]) is None              # on hold: no swap either


@needs_db
async def test_eight_is_not_red(user, db):
    u = await user()
    n = await names(db)
    s = await started(u)
    got = await s.set(n["goblet_squat"], 1, pain={"score": 8, "region": "knee"}, **SQUAT)
    assert got["pain_effect"]["level"] == "swap" and await holds(u) == []


@needs_db
async def test_a_pain_from_a_set_is_referred_when_it_lasts(user, db, owner):
    u = await user()
    n = await names(db)
    s = await started(u)
    got = await s.set(n["goblet_squat"], 1, pain={"score": 5, "region": "knee"}, **SQUAT)
    async with owner.transaction():
        await owner.execute("SET LOCAL session_replication_role = replica")
        await owner.execute("UPDATE symptom_reports SET recorded_at = recorded_at - interval '8 days', reported_at = reported_at "
                            "- interval '8 days' WHERE source_set_id = $1::uuid", got["id"])
    [p] = await pains(u)
    assert health.referral_reasons(p, datetime.now(timezone.utc)) != []


@needs_db
async def test_swap_options_and_swapping(user, db, owner):
    u = await user()
    n = await names(db)
    s = await started(u)
    squat = next(e for e in s.view["exercises"] if e["exercise"]["name"] == n["goblet_squat"])
    async with user_tx(u.db.api, u.uid) as c:
        rows = [library.from_row(r) for r in await c.fetch(library.SELECT)]
    allowed = {e.id: e for e in library.allowed(rows, library.GYM_KIT, "beginner", ())}
    pick = next(e for e in allowed.values() if e.pattern == "squat" and e.load_type == "external" and e.name != n["goblet_squat"])
    async with owner.transaction():
        await owner.execute("SET LOCAL session_replication_role = replica")
        await owner.execute("UPDATE plan_exercises SET substitute_ids = ARRAY[$2::uuid] WHERE id = $1::uuid",
                            squat["target"]["plan_exercise_id"], pick.id)
    opts = (await u.get(f"{W}/{s.id}/exercises/{squat['id']}/swaps"))["options"]
    assert opts[0]["exercise_id"] == str(pick.id) and len({o["exercise_id"] for o in opts}) == len(opts) <= 5
    assert all(allowed[UUID(o["exercise_id"])].pattern == "squat" for o in opts) and n["goblet_squat"] not in {o["name"] for o in opts}
    # with no sets: it takes the old one's place and its targets
    new, body = str(uuid4()), {"exercise_id": str(pick.id), "replaces": squat["id"], "reason": "equipment"}
    v = await u.post(f"{W}/{s.id}/exercises", {"id": new, **body})
    swapped = next(e for e in v["exercises"] if e["id"] == new)
    assert (swapped["position"], swapped["substituted_for_id"], swapped["substitution_reason"]) == (
        squat["position"], squat["exercise"]["id"], "equipment")
    assert swapped["target"]["plan_exercise_id"] == squat["target"]["plan_exercise_id"] and squat["id"] not in {e["id"] for e in v["exercises"]}
    assert str((await u.one("SELECT supersedes_id FROM session_exercises WHERE id = $1::uuid", new))["supersedes_id"]) == squat["id"]
    before = await tl.rows(u)
    assert await u.post(f"{W}/{s.id}/exercises", {"id": new, **body}) == v and await tl.rows(u) == before
    for other in ({**body, "reason": "pain"}, {**body, "exercise_id": opts[-1]["exercise_id"] if len(opts) > 1 else str(uuid4())},
                  {"exercise_id": str(pick.id)}):
        assert (await u.post(f"{W}/{s.id}/exercises", {"id": new, **other}, 409))["code"] == "id_conflict"
    assert (await u.post(f"{W}/{s.id}/exercises", {"id": str(uuid4()), **body}, 422))["code"] == "exercise_unknown"   # already replaced
    assert await u.post(W, s.body()) == await u.get(f"{W}/{s.id}")                       # the start sent again still matches
    assert (await s.set(n["goblet_squat"], 1, want=422, **SQUAT))["code"] == "exercise_unknown"


@needs_db
async def test_a_swap_after_sets_keeps_them(user, db):
    u = await user()
    n = await names(db)
    s = await started(u)
    push = next(e for e in s.view["exercises"] if e["exercise"]["name"] == n["push_up"])
    await s.set(n["push_up"], 1, reps=10)
    opt = (await u.get(f"{W}/{s.id}/exercises/{push['id']}/swaps"))["options"][0]
    new = str(uuid4())
    v = await u.post(f"{W}/{s.id}/exercises", {"id": new, "exercise_id": opt["exercise_id"], "replaces": push["id"], "reason": "preference"})
    by = {e["id"]: e for e in v["exercises"]}
    assert len(by[push["id"]]["sets"]) == 1 and by[new]["substituted_for_id"] == push["exercise"]["id"]
    assert by[new]["position"] == max(e["position"] for e in v["exercises"]) and by[new]["sets"] == []
    assert (await u.client.delete(f"{W}/{s.id}/exercises/{push['id']}", headers=u.h)).json()["detail"]["code"] == "has_sets"
    async with user_tx(u.db.api, u.uid) as c:
        hinge = await c.fetchval("SELECT id FROM exercises WHERE level = 'beginner' AND movement_pattern = 'hinge' LIMIT 1")
    await u.post(f"{W}/{s.id}/exercises", {"id": str(uuid4()), "exercise_id": str(hinge)})
    assert await u.post(W, s.body()) == await u.get(f"{W}/{s.id}")      # the start sent again still matches


@needs_db
async def test_a_swap_id_names_the_exercise_it_replaced(user, db):
    u = await user()
    n = await names(db)
    s = await started(u)
    squat = next(e for e in s.view["exercises"] if e["exercise"]["name"] == n["goblet_squat"])
    copy = str(uuid4())
    await u.post(f"{W}/{s.id}/exercises", {"id": copy, "exercise_id": squat["exercise"]["id"]})     # the same exercise again
    opt = (await u.get(f"{W}/{s.id}/exercises/{squat['id']}/swaps"))["options"][0]
    x = str(uuid4())
    await u.post(f"{W}/{s.id}/exercises", {"id": x, "exercise_id": opt["exercise_id"], "replaces": squat["id"], "reason": "pain"})
    got = await u.post(f"{W}/{s.id}/exercises", {"id": x, "exercise_id": opt["exercise_id"], "replaces": copy, "reason": "pain"}, 409)
    assert got["code"] == "id_conflict"


def test_at_most_five_options():
    class Conn:
        async def fetchval(self, *a):
            return [e.id for e in rows[1:]]
    rows = [library.Exercise(f"Squat {i}", "squat", frozenset({"none"}), "beginner", frozenset(), frozenset({"quads"}),
                             frozenset(), f"squat_{i}", "bodyweight", uuid4()) for i in range(9)]
    facts = wr.planner.PlanFacts("strength", "beginner", 3, 45, frozenset({"none"}))
    import asyncio
    got = asyncio.run(wr._options(Conn(), {"plan_exercise_id": uuid4(), "exercise_id": rows[0].id}, facts, rows))
    assert [o["name"] for o in got] == [f"Squat {i}" for i in range(1, 6)]


@needs_db
async def test_nothing_is_added_when_no_exercise_is_safe(user):
    u = await user()
    s = await started(u)
    await tl._constraint(u.db, u.uid, "pain", "shin", (), 5)
    async with user_tx(u.db.api, u.uid) as c:
        any_one = await c.fetchval("SELECT id FROM exercises WHERE level = 'beginner' LIMIT 1")
    got = await u.post(f"{W}/{s.id}/exercises", {"id": str(uuid4()), "exercise_id": str(any_one)}, 409)
    assert got["code"] == "no_safe_exercises"


@needs_db
async def test_adding_an_exercise_only_from_what_is_allowed(user, db):
    u = await user()
    n = await names(db)
    s = await started(u)
    async with user_tx(u.db.api, u.uid) as c:
        rows = {r["name"]: r for r in await c.fetch("SELECT id, name, level, movement_pattern FROM exercises")}
    hard = next(r for r in rows.values() if r["level"] == "intermediate")
    assert (await u.post(f"{W}/{s.id}/exercises", {"id": str(uuid4()), "exercise_id": str(hard["id"])}, 422))["code"] == "not_allowed"
    easy = next(r for r in rows.values() if r["level"] == "beginner" and r["movement_pattern"] == "hinge")
    new = str(uuid4())
    v = await u.post(f"{W}/{s.id}/exercises", {"id": new, "exercise_id": str(easy["id"])})
    added = next(e for e in v["exercises"] if e["id"] == new)
    assert (added["target"], added["substituted_for_id"], added["exercise"]["name"]) == (None, None, easy["name"])
    await s.set(n["goblet_squat"], 1, pain={"score": 6, "region": "knee"}, **SQUAT)       # takes the squat pattern out
    other_squat = next(r for r in rows.values() if r["level"] == "beginner" and r["movement_pattern"] == "squat"
                       and r["name"] != n["goblet_squat"])
    assert (await u.post(f"{W}/{s.id}/exercises", {"id": str(uuid4()), "exercise_id": str(other_squat["id"])}, 422))["code"] == "not_allowed"
    for bad in ({"replaces": added["id"]}, {"reason": "pain"}):
        assert (await u.post(f"{W}/{s.id}/exercises", {"id": str(uuid4()), "exercise_id": str(easy["id"]), **bad}, 422))["code"] == "bad_exercise"
    same = {"id": str(uuid4()), "exercise_id": str(easy["id"]), "replaces": added["id"], "reason": "preference"}
    assert (await u.post(f"{W}/{s.id}/exercises", same, 422))["code"] == "bad_exercise"
    # removing: one with no sets goes, twice is the same; another session's is not found
    for _ in range(2):
        assert (await u.client.delete(f"{W}/{s.id}/exercises/{new}", headers=u.h)).status_code == 204
    assert (await u.client.delete(f"{W}/{uuid4()}/exercises/{new}", headers=u.h)).status_code == 404
    await u.post(f"{W}/{s.id}/abandon", {})
    plank = next(e for e in s.view["exercises"] if e["exercise"]["name"] == n["plank"])["id"]
    assert (await u.client.delete(f"{W}/{s.id}/exercises/{plank}", headers=u.h)).json()["detail"]["code"] == "session_closed"
    assert (await u.post(f"{W}/{s.id}/exercises", {"id": str(uuid4()), "exercise_id": str(easy["id"])}, 409))["code"] == "session_closed"


@needs_db
async def test_notes_are_encrypted_and_read_for_red_flags(user, db, cipher):
    u = await user()
    n = await names(db)
    s = await started(u)
    calm = await u.client.put(f"{W}/{s.id}/notes", json={"text": "Legs tired, good session"}, headers=u.h)
    assert calm.json() == {"level": "none", "text": None, "support": None, "next_action": None, "hint": wr.CHAT_HINT}
    row = await u.one("SELECT notes, notes_enc FROM workout_sessions WHERE id = $1::uuid", s.id)
    assert row["notes"] is None and b"Legs" not in bytes(row["notes_enc"]) and cipher.decrypt(row["notes_enc"]) == "Legs tired, good session"
    assert (await u.get(f"{W}/{s.id}"))["notes"] == "Legs tired, good session"
    red = (await u.client.put(f"{W}/{s.id}/notes", json={"text": "chest pain during the last set"}, headers=u.h)).json()
    assert (red["level"], red["text"], red["next_action"]) == ("red", wr.NOTE_STOP_TEXT, wr.SAFETY_ACTION)
    assert await holds(u) == ["NOTE,S1_CHEST_PAIN"]
    await u.client.put(f"{W}/{s.id}/notes", json={"text": "chest pain during the last set"}, headers=u.h)     # the same again
    assert await holds(u) == ["NOTE,S1_CHEST_PAIN"] and await reports(u) == []            # and no fact is made of it
    await s.set(n["push_up"], 1, reps=10)
    done = await u.post(f"{W}/{s.id}/finish", {"notes": "my knee was a 9 by the end"})
    assert done["note_effect"]["level"] == "red" and done["notes"] == "my knee was a 9 by the end"
    assert sorted(await holds(u)) == ["NOTE,NOTE_SEVERE_PAIN", "NOTE,S1_CHEST_PAIN"]
    assert await u.post(f"{W}/{s.id}/finish", {"notes": "my knee was a 9 by the end"}) == done   # sent again
    assert (await u.post(f"{W}/{s.id}/finish", {"notes": "other words"}, 409))["code"] == "session_closed"
    assert (await u.client.put(f"{W}/{s.id}/notes", json={"text": "later"}, headers=u.h)).json()["detail"]["code"] == "session_closed"
    assert (await u.client.put(f"{W}/{s.id}/notes", json={"text": "my knee was a 9 by the end"}, headers=u.h)).status_code == 200
    for bad in ({"text": ""}, {"text": "x" * 1001}, {"text": "ok", "more": 1}):
        assert (await u.client.put(f"{W}/{s.id}/notes", json=bad, headers=u.h)).status_code == 422
    assert (await u.client.put(f"{W}/{uuid4()}/notes", json={"text": "hi"}, headers=u.h)).json()["detail"]["code"] == "session_unknown"


@needs_db
async def test_a_strong_eating_cue_in_a_note_enters_supportive_mode(user, db, cipher):
    from app.main import app
    u = await user()
    s = await started(u)
    got = (await u.client.put(f"{W}/{s.id}/notes", json={"text": "I made myself throw up after dinner"}, headers=u.h)).json()
    assert (got["level"], got["text"], got["support"]) == ("support", compose.SIGNAL_TEXT, app.state.deps.settings.support_resources_text)
    mode = await u.one("SELECT nutrition_mode FROM users WHERE id = $1", u.uid)
    assert mode["nutrition_mode"] == "supportive" and await holds(u) == []
    ev = await u.one("SELECT domain_decisions, safety_level FROM coaching_events WHERE trigger_type = 'log'")
    assert ev["safety_level"] == "none" and ev["domain_decisions"] == [
        {"domain": "nutrition", "decision": "modify", "reason_codes": ["DISORDERED_EATING_SIGNAL", "ED_PURGING"]}]
    weak = (await u.client.put(f"{W}/{s.id}/notes", json={"text": "I binged last night"}, headers=u.h)).json()
    assert weak["level"] == "none"


@needs_db
async def test_notes_need_the_encryption_key(user):
    u = await user()
    s = await started(u)
    got = await u.client.put(f"{W}/{s.id}/notes", json={"text": "fine"}, headers=u.h)
    assert (got.status_code, got.json()["detail"]["code"]) == (503, "notes_unavailable")
    assert (await u.one("SELECT notes_enc FROM workout_sessions WHERE id = $1::uuid", s.id))["notes_enc"] is None


@needs_db
async def test_the_hold_door_only_adds_the_loggers_own_holds(user, db, owner):
    u, other = await user(), await user()
    n = await names(db)
    s = await started(u)
    sid = (await s.set(n["push_up"], 1, reps=10))["id"]
    call = "SELECT workout_safety_event($1, $2::uuid, $3, $4, '0.9.0', 'r')"
    for args, err in (((u.uid, sid, "S2_RED", None), asyncpg.CheckViolationError),
                      ((u.uid, sid, "NOTE", None), asyncpg.CheckViolationError),
                      ((u.uid, sid, None, None), asyncpg.CheckViolationError),
                      ((u.uid, sid, None, ["PURGING"]), asyncpg.CheckViolationError),
                      ((u.uid, str(uuid4()), "SET_SEVERE_PAIN", None), asyncpg.InsufficientPrivilegeError),
                      ((other.uid, sid, "SET_SEVERE_PAIN", None), asyncpg.InsufficientPrivilegeError)):
        with pytest.raises(err):
            async with user_tx(u.db.api, u.uid) as c:
                await c.fetchval(call, *args)
    s2 = await started(other)
    theirs = (await s2.set(n["push_up"], 1, reps=10))["id"]
    with pytest.raises(asyncpg.InsufficientPrivilegeError):                    # for someone else, with their own set
        async with user_tx(u.db.api, u.uid) as c:
            await c.fetchval(call, other.uid, theirs, "SET_SEVERE_PAIN", None)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):                    # someone else's set, as them
        async with user_tx(other.db.api, other.uid) as c:
            await c.fetchval(call, other.uid, sid, "SET_SEVERE_PAIN", None)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):                    # no direct write
        async with user_tx(u.db.api, u.uid) as c:
            await c.execute("INSERT INTO movement_restrictions (user_id, restriction, reason_code, status) "
                            "VALUES ($1, 'safety_hold', 'x', 'active')", u.uid)
    assert await holds(u) == []
    with pytest.raises(asyncpg.CheckViolationError):                          # plain notes are never stored
        async with user_tx(u.db.api, u.uid) as c:
            await c.execute("UPDATE workout_sessions SET notes = 'plain' WHERE id = $1::uuid", s.id)
    with pytest.raises(asyncpg.CheckViolationError):                          # a pain needs its region
        async with user_tx(u.db.api, u.uid) as c:
            await c.execute("INSERT INTO exercise_sets (user_id, session_exercise_id, set_index, reps, pain_score, capture_method) "
                            "VALUES ($1, $2::uuid, 9, 5, 4, 'form')", u.uid, s.ex[n["push_up"]])
    with pytest.raises(asyncpg.UniqueViolationError):                         # one current report per set
        async with user_tx(u.db.api, u.uid) as c:
            for _ in range(2):
                await c.execute("INSERT INTO symptom_reports (user_id, reported_at, body_region, kind, intensity, capture_method, "
                                "source_set_id) VALUES ($1, now(), 'knee', 'pain', 3, 'form', $2::uuid)", u.uid, sid)
    await u.post(f"{W}/{s.id}/finish", {})
    with pytest.raises(asyncpg.CheckViolationError):                          # a closed session keeps its note
        async with user_tx(u.db.api, u.uid) as c:
            await c.execute("UPDATE workout_sessions SET notes_enc = '\\x00' WHERE id = $1::uuid", s.id)

