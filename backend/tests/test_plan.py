"""Onboarding stage 6, slice 3: the plan generator (decided 22 Dec 2026). Fixed rules, no model; endpoints below."""
from __future__ import annotations

import asyncio
import dataclasses
import itertools
import re
from datetime import date

import httpx
import pytest

from app.db import user_tx
from app.domain import health, plan
from app.domain.library import SELECT, allowed, available_kit, from_row
from app.domain.plan import BLOCKED_NOTES, ORDER, PER_SIDE, RULES, SPLITS, TEMPLATES, PlanFacts, build
from app.domain.training import RULES as TRAINING
from app.llm.dev_provider import dev_provider
from app.main import app
from app.pipeline.orchestrator import Deps
from app.pipeline.retrieve import build_packet
from app.status import StatusBus

from .conftest import make_user, needs_db
from .test_assessment import _clear, _onboard

URL = "/api/v1/plan/training"
KITS = {"gym": available_kit("gym", None), "dumbbells": available_kit("home", ["dumbbells", "bench"]),
        "pack": available_kit("home", ["backpack", "band"]), "bodyweight": available_kit("home", ["none"])}
GYM = PlanFacts("muscle_gain", "beginner", 3, 60, KITS["gym"])


@pytest.fixture
async def rows(owner):
    return [from_row(r) for r in await owner.fetch(SELECT)]


def names(p):
    return [[i.exercise.name for i in s.items] for s in p.sessions]


# ---------- the rules ----------
@needs_db
async def test_every_library_exercise_is_ranked_once(rows):
    assert sorted(ORDER) == sorted(r.key for r in rows) and PER_SIDE <= set(ORDER)
    assert set(plan.MOVEMENT_NAMES) == set(health.MOVEMENT_PATTERNS)


@needs_db
async def test_every_plan_keeps_every_promise(rows):
    """Each level, days, time, goal, kit and pain: only allowed exercises, on time, inside the weekly range, no weight."""
    pains = [(), ("knee",), ("shoulder",), ("low_back",), ("hinge",), ("knee", "shoulder"), ("hip", "wrist", "elbow")]
    for level, days, minutes, goal, kit, pain in itertools.product(
            ("beginner", "intermediate", "advanced"), range(1, 8), (10, 30, 45, 90), ("strength", "fat_loss", "endurance"),
            KITS, pains):
        case = (level, days, minutes, goal, kit, pain)
        p = build(PlanFacts(goal, level, days, minutes, KITS[kit], frozenset(pain)), rows)
        ok = allowed(rows, KITS[kit], level, pain)
        assert p.state == "ready" and 1 <= len(p.sessions) <= min(days, RULES["max_days"][level]), case
        assert len({s.day_of_week for s in p.sessions}) == len(p.sessions), case
        for s in p.sessions:
            assert s.items and (s.est_minutes <= minutes or len(s.items) == 1), case
            assert len({i.exercise.name for i in s.items}) == len(s.items), case
            for i in s.items:
                assert i.exercise in ok and i.sets >= 2 and set(i.substitutes) <= set(ok) and len(i.substitutes) <= 3, case
                assert i.exercise not in i.substitutes and all(x.pattern == i.exercise.pattern for x in i.substitutes), case
                assert not set(i.substitutes) & {x.exercise for x in s.items}, case
                assert i.target_rir == (3 if level == "beginner" else 2), case
                timed = i.exercise.load_type == "timed"
                assert (i.target_seconds is not None) == timed == (i.rep_low is None) == (i.rep_high is None), case
                assert timed or i.rep_low >= (8 if level == "beginner" else 5), case
        top = TRAINING["volume_bands"][level][1]
        for m, n in p.weekly_sets.items():          # above the range only when every exercise is down to 2 sets
            assert n <= top or all(i.sets == 2 for s in p.sessions for i in s.items if m in i.exercise.primary), (case, m, n)
        gone = {x["movement"] for x in p.left_out}
        assert gone.isdisjoint({e.pattern for e in ok}), case


@needs_db
async def test_a_plain_gym_week_is_what_a_coach_would_write(rows):
    p = build(GYM, rows)
    assert (p.state, p.split_type, p.notes, p.left_out) == ("ready", "full_body", (), ())
    assert names(p) == [
        ["Goblet squat", "Dumbbell bench press", "Seated cable row", "Leg curl", "Plank"],
        ["Dumbbell Romanian deadlift", "Seated dumbbell shoulder press", "Lat pulldown", "Dumbbell lateral raise", "Dead bug"],
        ["Dumbbell reverse lunge", "Machine chest press", "Chest-supported dumbbell row", "Triceps pushdown", "Farmer's carry"]]
    assert [s.day_of_week for s in p.sessions] == [1, 3, 5]
    first = p.sessions[0].items[0]
    assert (first.sets, first.rep_low, first.rep_high, first.target_rir, first.rest_seconds) == (3, 8, 12, 3, 90)
    assert build(GYM, reversed(rows)) == p                                   # the same answers, the same plan


@needs_db
@pytest.mark.parametrize("level, asked, got, split", [
    ("beginner", 1, 1, "full_body"), ("beginner", 4, 4, "upper_lower"), ("beginner", 5, 4, "upper_lower"),
    ("beginner", 7, 4, "upper_lower"), ("intermediate", 5, 5, "upper_lower_push_pull_legs"),
    ("intermediate", 6, 6, "push_pull_legs"), ("advanced", 7, 6, "push_pull_legs")])
async def test_days_and_split(rows, level, asked, got, split):
    p = build(dataclasses.replace(GYM, level=level, days=asked), rows)
    assert (len(p.sessions), p.split_type) == (got, split)
    assert bool(p.notes) == (asked != got) and all(str(asked) in n and str(got) in n for n in p.notes)


@needs_db
async def test_goal_sets_reps_and_a_beginner_never_starts_heavy(rows):
    def main(goal, level):
        i = build(dataclasses.replace(GYM, goal_type=goal, level=level, minutes=120), rows).sessions[0].items[0]
        return i.exercise.name, i.sets, i.rep_low, i.rep_high, i.rest_seconds
    assert main("strength", "intermediate") == ("Barbell back squat", 4, 5, 8, 150)
    assert main("strength", "beginner") == ("Goblet squat", 3, 8, 12, 150)
    assert main("endurance", "beginner")[2:] == (12, 15, 60)


@needs_db
async def test_pain_leaves_movements_out_and_says_so(rows):
    p = build(dataclasses.replace(GYM, pain=frozenset({"knee"})), rows)
    assert [x["movement"] for x in p.left_out] == ["squat", "lunge", "carry"]
    assert all(x["reason"] == "pain" and "pain" in x["text"] and "instead" not in x["text"] for x in p.left_out)
    p = build(dataclasses.replace(GYM, pain=frozenset({"vertical_push"})), rows)
    [x] = p.left_out
    assert x["text"] == ("Left out: overhead presses, because of the pain or injury you told us about. "
                         "You get chest presses and push-ups instead.")
    # equipment, not pain: the reason says which
    p = build(dataclasses.replace(GYM, kit=KITS["bodyweight"], pain=frozenset({"knee"})), rows)
    assert {x["movement"]: x["reason"] for x in p.left_out} == {
        "squat": "pain", "lunge": "pain", "vertical_push": "equipment_or_level", "vertical_pull": "equipment_or_level",
        "isolation_upper": "equipment_or_level", "carry": "equipment_or_level"}


@needs_db
async def test_too_little_left_is_shared_over_full_body_days_and_never_filled(rows):
    f = dataclasses.replace(GYM, kit=KITS["bodyweight"], days=4, pain=frozenset({"shoulder"}))
    p = build(f, rows)
    assert p.split_type == "full_body" and len(p.sessions) == 3
    assert any("3 full-body days" in n for n in p.notes) and any("short" in n for n in p.notes)
    # a short session alone is about time, not about what fits: the split stays
    assert build(dataclasses.replace(GYM, days=4, minutes=15), rows).split_type == "upper_lower"


@needs_db
async def test_a_beginner_with_no_equipment_starts_with_the_easier_push_up(rows):
    f = dataclasses.replace(GYM, kit=KITS["bodyweight"])
    assert names(build(f, rows))[0][1] == "Incline push-up"
    assert names(build(dataclasses.replace(f, level="intermediate"), rows))[0][1] == "Push-up"


@needs_db
async def test_push_and_pull_days_get_their_own_arm_exercises(rows):
    p = build(dataclasses.replace(GYM, level="intermediate", days=6, minutes=120), rows)
    for s in p.sessions:
        got = {m for i in s.items if i.exercise.pattern == "isolation_upper" for m in i.exercise.primary}
        assert got <= {"Push": {"triceps", "side_delts"}, "Pull": {"biceps", "rear_delts"}, "Legs": set()}[s.name]


@needs_db
async def test_nothing_safe_means_no_plan(rows):
    for f in (dataclasses.replace(GYM, pain=frozenset({"shin"})), dataclasses.replace(GYM, pain=frozenset({"unspecified"}))):
        p = build(f, rows)
        assert (p.state, p.sessions, p.notes) == ("no_safe_exercises", (), (BLOCKED_NOTES["no_safe_exercises"],))
    for why in BLOCKED_NOTES:
        p = build(dataclasses.replace(GYM, blocked=why), rows)
        assert (p.state, p.sessions, p.left_out) == (why, (), ())


@needs_db
async def test_a_gym_week_uses_weights_and_repeats_one_rather_than_a_band(rows):
    for level, days in (("beginner", 4), ("intermediate", 5), ("intermediate", 6)):
        p = build(dataclasses.replace(GYM, level=level, days=days, minutes=120), rows)
        for i in (i for s in p.sessions for i in s.items if i.exercise.pattern in plan.MAIN):
            assert i.exercise.load_type == "external" or i.exercise.key == "pull_up", (level, days, i.exercise.name)
    p = build(dataclasses.replace(GYM, days=4), rows)
    assert [n for s in names(p) for n in s].count("Lat pulldown") == 2
    pulls = names(build(dataclasses.replace(GYM, level="intermediate", days=6, minutes=120), rows))
    assert "Lat pulldown" in pulls[1] and "Pull-up" in pulls[4]              # a pull-up counts as loaded work


@needs_db
async def test_a_small_exercise_is_only_swapped_for_one_with_a_shared_muscle(rows):
    p = build(dataclasses.replace(GYM, days=4, minutes=120), rows)
    items = {i.exercise.key: [x.key for x in i.substitutes] for s in p.sessions for i in s.items}
    assert items["triceps_pushdown_rope"] == [] and items["seated_leg_curl"] == []
    assert items["face_pull"] == ["band_pull_apart"]


@needs_db
async def test_a_set_for_each_side_counts_twice(rows):
    items = {i.exercise.key: i for s in build(GYM, rows).sessions for i in s.items}
    lunge, press = items["reverse_lunge_db"], items["dumbbell_bench_press"]
    assert (lunge.sets, lunge.rep_high, lunge.rest_seconds) == (press.sets, press.rep_high, press.rest_seconds)
    assert plan._seconds([lunge]) - plan._seconds([press]) == lunge.sets * lunge.rep_high * RULES["rep_s"]


def test_templates_and_words():
    assert all(n in TEMPLATES for _, week in SPLITS.values() for _, n in week)
    text = " ".join([*BLOCKED_NOTES.values(), plan.OUTDATED_NOTE, *plan.MOVEMENT_NAMES.values()])
    assert not re.search(r"\bRIR\b|pattern|substitution|_|\d", text)


# ---------- the endpoints ----------
@pytest.fixture
async def client(db, redis, settings):
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True, lock_wait_s=5.0))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c


async def _new(db, client, **kw):
    uid = await make_user(db, birth=date(date.today().year - 35, 1, 1))
    h = {"X-User-Id": str(uid)}
    await _onboard(client, h, **kw)                     # beginner, 4 days, 40 minutes, gym
    return uid, h


async def _count(db, uid):
    async with user_tx(db.api, uid) as c:
        return {t: await c.fetchval(f"SELECT count(*) FROM {t} WHERE user_id = $1", uid)
                for t in ("workout_plans", "plan_sessions", "plan_exercises", "coaching_events", "recommendations")}


async def _constraint(db, uid, kind, region=None, moves=(), intensity=None):
    async with user_tx(db.api, uid) as c:
        cid = await c.fetchval("INSERT INTO health_constraints (user_id, constraint_type, body_region, provoking_movements, "
                               "description_enc, status, capture_method) VALUES ($1,$2,$3,$4,'\\x00','active','form') "
                               "RETURNING lineage_id", uid, kind, region, list(moves))
        if intensity is not None:
            await c.execute("INSERT INTO symptom_reports (user_id, reported_at, body_region, kind, intensity, constraint_id, "
                            "capture_method) VALUES ($1, now(), $2, 'pain', $3, $4, 'form')", uid, region, intensity, cid)


@needs_db
async def test_the_plan_is_saved_as_a_proposal_and_read_back(db, client, rows):
    uid, h = await _new(db, client, goal="muscle_gain")
    empty = {"state": "not_started", "plan": None, "left_out": [], "notes": [], "based_on": [], "started_on": None}
    assert (await client.get(URL, headers=h)).json() == empty
    r = await client.post(URL, headers=h)
    assert r.status_code == 200, r.text
    got = r.json()
    assert got == (await client.get(URL, headers=h)).json() and got["state"] == "ready"
    want = build(PlanFacts("muscle_gain", "beginner", 4, 40, KITS["gym"]), rows)
    v = got["plan"]["value"]
    assert (got["plan"]["kind"], v["status"], v["split_type"], v["rationale"], v["weekly_sets"]) == (
        "REC", "proposed", "upper_lower", want.rationale, want.weekly_sets)
    assert [(s["day_of_week"], s["name"], s["est_minutes"], [e["name"] for e in s["exercises"]]) for s in v["sessions"]] == [
        (s.day_of_week, s.name, s.est_minutes, [i.exercise.name for i in s.items]) for s in want.sessions]
    assert all(e["load_kg"] is None and s["est_minutes"] <= 40 for s in v["sessions"] for e in s["exercises"])
    refs = {got["plan"]["ref"]: "REC", **{b: "FACT" for b in got["based_on"]}}
    items = (await client.get("/api/v1/memory/items", params={"ids": ",".join(refs)}, headers=h)).json()
    assert items["missing"] == [] and {i["id"]: i["kind"] for i in items["items"]} == refs
    async with user_tx(db.api, uid) as c:
        row = await c.fetchrow("SELECT p.version, p.provenance::text, p.goal_id, p.valid_from, e.trigger_type, e.domain_decisions, "
                               "e.rules_version FROM workout_plans p JOIN coaching_events e ON e.id = p.event_id")
        assert row["goal_id"] == await c.fetchval("SELECT lineage_id FROM goals WHERE voided_at IS NULL")
        assert await c.fetchval("SELECT count(*) FROM plan_exercises WHERE load_kg IS NOT NULL") == 0
        pkt = await build_packet(c, uid, ["recovery_check"], date.today())
    assert (row["version"], row["provenance"], row["valid_from"], row["trigger_type"]) == (1, "recommendation", None, "plan_request")
    assert row["domain_decisions"][0]["reason_codes"] == ["PLAN_PROPOSED"]
    assert not any(i["type"] == "planned_session" for i in pkt.items)          # not the user's plan until they start it
    async with user_tx(db.api, uid) as c:                                      # its own recommendation, in the same status
        rec = await c.fetchrow("SELECT rec_type, status::text, plan_id FROM recommendations")
    assert (rec["rec_type"], rec["status"], str(rec["plan_id"])) == ("training_plan", "proposed", got["plan"]["ref"])


@needs_db
async def test_the_same_facts_write_nothing_and_a_change_replaces_the_proposal(db, client):
    uid, h = await _new(db, client)
    first = (await client.post(URL, headers=h)).json()
    before = await _count(db, uid)
    again = await asyncio.gather(*[client.post(URL, headers=h) for _ in range(3)])
    assert [r.json() for r in again] == [first] * 3 and await _count(db, uid) == before
    async with user_tx(db.api, uid) as c:                                      # "I train at home now", confirmed
        old = await c.fetchval("SELECT id FROM profile_current WHERE attribute = 'training_location'")
        await c.execute("UPDATE profile_facts SET voided_at = now() WHERE id = $1", old)
        await c.execute("INSERT INTO profile_facts (user_id, attribute, value, capture_method, supersedes_id) "
                        "VALUES ($1,'training_location',$3,'form',$2)", uid, old, "home")
    got = (await client.get(URL, headers=h)).json()
    assert (got["state"], got["plan"], got["notes"]) == ("outdated", None, [plan.OUTDATED_NOTE])
    new = (await client.post(URL, headers=h)).json()
    assert new["state"] == "ready" and {e["name"] for s in new["plan"]["value"]["sessions"] for e in s["exercises"]} <= {
        "Bodyweight squat", "Sit-to-stand from a chair", "Glute bridge", "Reverse lunge", "Push-up", "Incline push-up",
        "Lying W raise", "Plank", "Dead bug", "Side plank", "Standing calf raise", "Side-lying leg raise"}
    async with user_tx(db.api, uid) as c:
        plans = await c.fetch("SELECT id, version, status::text, supersedes_id FROM workout_plans ORDER BY version")
    assert [(str(p["id"]), p["version"], p["status"]) for p in plans] == [
        (first["plan"]["ref"], 1, "superseded"), (new["plan"]["ref"], 2, "proposed")]
    assert plans[1]["supersedes_id"] == plans[0]["id"]


@needs_db
async def test_a_new_goal_makes_the_plan_outdated_even_when_the_week_is_the_same(db, client):
    uid, h = await _new(db, client, goal="fat_loss")
    await client.post(URL, headers=h)
    async with user_tx(db.api, uid) as c:
        await c.execute("UPDATE goals SET voided_at = now()")
        await c.execute("INSERT INTO goals (user_id, goal_type, capture_method) VALUES ($1,'muscle_gain','form')", uid)
    assert (await client.get(URL, headers=h)).json()["state"] == "outdated"


@needs_db
async def test_a_changed_exercise_alone_makes_it_outdated(db, client):
    uid, h = await _new(db, client)
    first = (await client.post(URL, headers=h)).json()["plan"]["value"]
    await _constraint(db, uid, "pain", "elbow", ("isolation_lower",), 2)
    assert (await client.get(URL, headers=h)).json()["state"] == "outdated"
    new = (await client.post(URL, headers=h)).json()["plan"]["value"]
    assert (new["rationale"], new["split_type"]) == (first["rationale"], first["split_type"])     # only the exercises differ
    assert new["sessions"] != first["sessions"]


@needs_db
async def test_a_gym_plan_does_not_rest_on_the_saved_home_list(db, client):
    uid, h = await _new(db, client)
    async with user_tx(db.api, uid) as c:
        kit = await c.fetchval("INSERT INTO profile_facts (user_id, attribute, value, capture_method) "
                               "VALUES ($1,'equipment',$2,'form') RETURNING id", uid, ["band"])
    assert str(kit) not in (await client.post(URL, headers=h)).json()["based_on"]


@needs_db
@pytest.mark.parametrize("told, gone", [
    (("pain", "left knee", (), 6), {"squat", "lunge", "carry"}),               # an active pain: its region
    (("pain", "knee", (), 2), set()),                                          # a low score alone stops nothing
    (("pain", "knee", ("lunge",), 2), {"lunge"}),                              # a movement they named stays out
    (("injury", "knee", (), 2), {"squat", "lunge", "carry"}),                  # an open injury: its region
    (("injury", "knee", ("squat",), None), {"squat"})])
async def test_pain_and_injuries_shape_the_plan(db, client, told, gone):
    uid, h = await _new(db, client)
    await _constraint(db, uid, *told)
    got = (await client.post(URL, headers=h)).json()
    assert got["state"] == "ready" and {x["movement"] for x in got["left_out"]} == gone
    assert all(x["reason"] == "pain" for x in got["left_out"])
    kinds = {i["src_table"] for i in (await client.get(
        "/api/v1/memory/items", params={"ids": ",".join(got["based_on"])}, headers=h)).json()["items"]}
    assert ("health_constraints" in kinds or "symptom_reports" in kinds) == bool(gone)


async def _hold(db, uid, restriction="safety_hold", pattern=None):
    async with user_tx(db.engine, uid) as c:
        ev = await c.fetchval("INSERT INTO coaching_events (user_id, trigger_type, safety_level, primary_decision, domain_decisions, "
                              "context_hash, prompt_version, engine_version, rules_version) "
                              "VALUES ($1,'chat','red','escalate','[]','x','t','t','t') RETURNING id", uid)
        await c.execute("INSERT INTO movement_restrictions (user_id, restriction, pattern, reason_code, event_id, status) "
                        "VALUES ($1,$2,$3,'S1_CHEST_PAIN',$4,'active')", uid, restriction, pattern, ev)


@needs_db
@pytest.mark.parametrize("why", ["on_hold", "clearance_pending", "pregnancy", "no_safe_exercises"])
async def test_no_plan_when_health_says_wait(db, client, why):
    uid, h = await _new(db, client)
    old = (await client.post(URL, headers=h)).json()["plan"]["ref"]
    if why == "on_hold":
        await _constraint(db, uid, "pregnancy")                                # the hold is said first
        await _hold(db, uid)
    else:
        await _constraint(db, uid, *{"clearance_pending": ("parq_positive",), "pregnancy": ("pregnancy",),
                                     "no_safe_exercises": ("pain", "shin", (), 5)}[why])
    before = await _count(db, uid)
    for r in (await client.get(URL, headers=h), await client.post(URL, headers=h), await client.get(URL, headers=h)):
        assert r.status_code == 200 and r.json() == {
            "state": why, "plan": None, "left_out": [], "notes": [BLOCKED_NOTES[why]], "based_on": [],
            "started_on": None}
    assert await _count(db, uid) == before
    async with user_tx(db.api, uid) as c:                                      # the old proposal can no longer be started
        assert await c.fetchval("SELECT status::text FROM workout_plans WHERE id = $1::uuid", old) == "expired"


@needs_db
async def test_a_restricted_movement_is_left_out(db, client):
    uid, h = await _new(db, client)
    await _hold(db, uid, "avoid", "hinge")
    got = (await client.post(URL, headers=h)).json()
    assert got["state"] == "ready" and [x["movement"] for x in got["left_out"]] == ["hinge"]


@needs_db
async def test_after_a_doctor_clears_them_the_plan_can_be_made(db, client, owner):
    uid, h = await _new(db, client, parq={"bone_joint_problem": True})
    assert (await client.post(URL, headers=h)).json()["state"] == "clearance_pending"
    await _clear(owner, uid)
    assert (await client.get(URL, headers=h)).json()["state"] == "not_started"
    assert (await client.post(URL, headers=h)).json()["state"] == "ready"


@needs_db
async def test_refusals_write_nothing(db, client, redis, owner):
    uid, h = await _new(db, client, upto=4)
    r = await client.post(URL, headers=h)
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "onboarding_unfinished")
    assert (await client.get(URL, headers=h)).json()["state"] == "not_started"
    uid2, h2 = await _new(db, client)
    before = await _count(db, uid2)
    async with user_tx(db.api, uid2) as c:
        await c.execute("UPDATE goals SET voided_at = now()")
        await c.execute("UPDATE profile_facts SET voided_at = now() WHERE attribute = 'session_minutes'")
    r = await client.post(URL, headers=h2)
    assert (r.status_code, r.json()["detail"]["code"], r.json()["detail"]["missing"]) == (
        409, "missing_facts", ["goal", "session_minutes"])
    uid3, h3 = await _new(db, client)
    app.state.deps = dataclasses.replace(app.state.deps, settings=dataclasses.replace(app.state.deps.settings, lock_wait_s=0.2))
    await redis.set(f"lock:user:{uid3}", "a chat turn", px=2000)
    r = await client.post(URL, headers=h3)
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "busy")
    await redis.delete(f"lock:user:{uid3}")
    assert (await _count(db, uid2), await _count(db, uid3)) == (before, before)
    await client.post(URL, headers=h3)
    async with owner.transaction():
        for table in ("workout_plans", "recommendations"):
            await owner.execute(f"UPDATE {table} SET status = 'active' WHERE user_id = $1", uid3)
    before = await _count(db, uid3)
    r = await client.post(URL, headers=h3)
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "plan_started") and await _count(db, uid3) == before
    assert (await client.get(URL)).status_code == 401 and (await client.post(URL)).status_code == 401


@needs_db
async def test_another_user_sees_none_of_it(db, client):
    _, h = await _new(db, client)
    await client.post(URL, headers=h)
    _, other = await _new(db, client)
    assert (await client.get(URL, headers=other)).json()["state"] == "not_started"
