"""Weights a user can pick, what load_kg means, diet patterns and diet rule shapes, English replies."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import asyncpg
import pytest
from fastapi import HTTPException

from app.api.routes import CorrectIn, correct
from app.db import user_tx
from app.domain import diet, training
from app.domain.types import Decision, Readiness
from app.domain.validate import validate
from app.llm.provider import ScriptedProvider
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.pipeline.retrieve import build_packet
from app.pipeline.stages import _session_progressions
from app.status import StatusBus

from .conftest import make_user, needs_db
from .test_domain import _pv, _resp
from .test_pipeline import assert_validated, extraction, fact, grounded_composer

NOW = datetime(2026, 12, 19, 7, 0, tzinfo=timezone.utc)


@pytest.fixture
def make_deps(db, redis, settings):
    return lambda p: Deps(db=db, redis=redis, provider=p, status=StatusBus(redis), settings=settings)


# ---------- loads ----------

@pytest.mark.parametrize("mode,implements,unit,inc,base,expected", [
    ("dumbbell", 2, "kg", 2.5, 15, 20),          # 2 x 7.5 -> 2 x 10, never 2 x 8.5
    ("dumbbell", 1, "kg", 2.5, 12.5, 15),
    ("stack", 1, "kg", 5, 25, 30),
    ("stack", 1, "kg", 2.5, 25, 30),             # an increment smaller than a slab still moves one slab
    ("stack", 1, "lb", 5, 22.68, 27.22),         # 50 lb -> 60 lb
    ("barbell", 1, "kg", 2.5, 45, 47.5),
    ("barbell", 1, "kg", 5, 45, 50),
    ("pack", 1, "kg", 1, 6, 7),
    ("dumbbell", 2, "kg", 2.5, 16, 20),          # 2 x 8 from another gym: back onto this rack
])
def test_next_load_is_one_the_equipment_has(mode, implements, unit, inc, base, expected):
    t = training.Target("external", 3, 8, 10, load_kg=base, increment_kg=inc, load_mode=mode,
                        implements=implements, load_unit=unit)
    assert training.next_load(t, base) == pytest.approx(expected, abs=0.01)


def test_next_load_always_goes_up_and_stays_on_the_steps():
    for (mode, unit), step in training.LOAD_STEPS.items():
        for n in (1, 2) if mode == "dumbbell" else (1,):
            k = training.KG_PER_LB if unit == "lb" else 1
            for i in range(1, 40):
                base = round(i * step * k * n, 2)
                t = training.Target("external", 3, 8, 10, increment_kg=step * k, load_mode=mode, implements=n, load_unit=unit)
                got = training.next_load(t, base)
                assert got == pytest.approx((i + 1) * step * k * n, abs=0.02), (mode, unit, n, base)


def test_partial_progression_uses_a_real_weight_on_the_first_set():
    t = training.Target("external", 2, 8, 10, load_kg=15, increment_kg=2.5, load_mode="dumbbell", implements=2)
    s = training.SessionLog(date(2026, 12, 12), (training.SetLog(10, 15, rir=3), training.SetLog(8, 15, rir=2)))
    p = training.next_targets(t, [s], "beginner", Readiness.GREEN, False)
    assert p.decision is Decision.PROGRESS and p.next_target.set_loads == (20, 15)


async def _exercise(c, name):
    return await c.fetchval("SELECT id FROM exercises WHERE name = $1", name)


async def _session(c, uid, name, sets, day=0, plan=None, unit="kg", close=True):
    """sets: (load_kg, or the slab number when unit is slab; reps; rir). Returns the session id. Sets go in while it is
    open (0027), then it is finished unless close is False."""
    sid = await c.fetchval("INSERT INTO workout_sessions (user_id, plan_session_id, started_at, status, capture_method) "
                           "VALUES ($1, $2, $3, 'in_progress', 'form') RETURNING id",
                           uid, plan and plan[0], NOW - timedelta(days=day))
    se = await c.fetchval("INSERT INTO session_exercises (user_id, session_id, exercise_id, plan_exercise_id, position, "
                          "capture_method) VALUES ($1, $2, $3, $4, 1, 'form') RETURNING id",
                          uid, sid, await _exercise(c, name), plan and plan[1])
    for i, (load, reps, rir) in enumerate(sets, 1):
        await c.execute("INSERT INTO exercise_sets (user_id, session_exercise_id, set_index, load_kg, stack_slab, "
                        "reps, rir, load_unit, capture_method) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,'form')",
                        uid, se, i, None if unit == "slab" else load, load if unit == "slab" else None, reps, rir, unit)
    if close:
        await c.execute("UPDATE workout_sessions SET status = 'completed', ended_at = started_at + interval '1 hour' "
                        "WHERE id = $1", sid)
    return sid


async def _plan(c, uid, name, kg, slab=None):
    pid = await c.fetchval("INSERT INTO workout_plans (user_id, version, split_type, status, rationale, provenance) "
                           "VALUES ($1, 1, 'x', 'active', 'x', 'user_fact') RETURNING id", uid)
    ps = await c.fetchval("INSERT INTO plan_sessions (user_id, plan_id, name, position) VALUES ($1,$2,'Lower B',1) "
                          "RETURNING id", uid, pid)
    pe = await c.fetchval("INSERT INTO plan_exercises (user_id, plan_session_id, exercise_id, position, sets, rep_low, "
                          "rep_high, target_rir, rest_seconds, load_kg, stack_slab) "
                          "VALUES ($1,$2,$3,1,2,8,10,2,90,$4,$5) RETURNING id", uid, ps, await _exercise(c, name), kg, slab)
    return ps, pe


@needs_db
@pytest.mark.parametrize("name,kg,unit,expected", [
    ("Dumbbell step-up to low box", 15, "kg", 20),      # two dumbbells: 2 x 7.5 -> 2 x 10
    ("Goblet squat", 15, "kg", 17.5),
    ("Leg curl", 25, "kg", 30),
    ("Leg curl", 22.68, "lb", 27.22),
    ("Barbell back squat", 45, "kg", 50),
])
async def test_logged_sessions_progress_to_a_pickable_weight(db, name, kg, unit, expected):
    uid = await make_user(db)
    async with user_tx(db.api, uid) as c:
        plan = await _plan(c, uid, name, kg)
        sid = await _session(c, uid, name, [(kg, 10, 3)] * 2, plan=plan, unit=unit)
    async with user_tx(db.engine, uid) as c:
        progs, _ = await _session_progressions(c, uid, sid, "beginner", False)
    assert [p.decision for p in progs] == [Decision.PROGRESS]
    assert progs[0].next_target.load_kg == pytest.approx(expected, abs=0.01)


@needs_db
@pytest.mark.parametrize("plan_kg,plan_slab", [(None, 5), (None, None), (25, None)])     # a kg plan names no slab
async def test_a_numbers_only_stack_moves_up_one_slab_and_claims_no_weight(db, plan_kg, plan_slab):
    uid = await make_user(db)
    async with user_tx(db.api, uid) as c:
        plan = await _plan(c, uid, "Leg curl", plan_kg, plan_slab)
        sid = await _session(c, uid, "Leg curl", [(5, 10, 3)] * 2, plan=plan, unit="slab")
        part = await _session(c, uid, "Leg curl", [(5, 10, 3), (5, 8, 2)], plan=plan, unit="slab", day=-1)
    async with user_tx(db.engine, uid) as c:
        (p,), _ = await _session_progressions(c, uid, sid, "beginner", False)
        (q,), _ = await _session_progressions(c, uid, part, "beginner", False)
    assert p.decision is Decision.PROGRESS and (p.next_target.slab, p.next_target.load_kg) == (6, None)
    assert q.reason_codes == ("FIRST_SET_AT_TOP",) and q.next_target.set_loads == (6, 5)


@needs_db
async def test_progress_reads_finished_sessions_and_the_one_judged(db):
    """Decided 22 Dec 2026: an open or abandoned session never counts towards progress; the session being judged does,
    open or not. An intermediate needs two sessions at the top."""
    uid = await make_user(db)
    async with user_tx(db.api, uid) as c:
        plan = await _plan(c, uid, "Leg curl", 25)
        sid = await _session(c, uid, "Leg curl", [(25, 10, 3)] * 2, plan=plan)
        older = await _session(c, uid, "Leg curl", [(25, 10, 3)] * 2, day=3, plan=plan, close=False)
    async with user_tx(db.engine, uid) as c:
        (p,), _ = await _session_progressions(c, uid, sid, "intermediate", False)
    assert p.decision is Decision.MAINTAIN                                    # the open one is not the second session
    async with user_tx(db.api, uid) as c:
        await c.execute("UPDATE workout_sessions SET status = 'abandoned', ended_at = started_at + interval '1 hour' "
                        "WHERE id = $1", older)
    async with user_tx(db.engine, uid) as c:
        (p,), _ = await _session_progressions(c, uid, sid, "intermediate", False)
    assert p.decision is Decision.MAINTAIN
    uid = await make_user(db)
    async with user_tx(db.api, uid) as c:
        plan = await _plan(c, uid, "Leg curl", 25)
        open_ = await _session(c, uid, "Leg curl", [(25, 10, 3)] * 2, plan=plan, close=False)
    async with user_tx(db.engine, uid) as c:
        (p,), _ = await _session_progressions(c, uid, open_, "beginner", False)
    assert p.decision is Decision.PROGRESS                                    # the one judged counts while open


@needs_db
@pytest.mark.parametrize("before,after", [(("kg", 25), ("slab", 5)), (("slab", 5), ("kg", 25))])
async def test_slab_numbers_are_never_compared_with_weights(db, before, after):
    """25 kg then slab 5 is another machine, not an 80% drop; the old sets do not count towards progress."""
    uid = await make_user(db)
    async with user_tx(db.api, uid) as c:
        plan = await _plan(c, uid, "Leg curl", None)
        for day in (14, 7, 3):
            await _session(c, uid, "Leg curl", [(before[1], 10, 3)] * 2, day=day, plan=plan, unit=before[0])
        sid = await _session(c, uid, "Leg curl", [(after[1], 10, 3)] * 2, plan=plan, unit=after[0])
    async with user_tx(db.engine, uid) as c:
        (p,), streak = await _session_progressions(c, uid, sid, "intermediate", False)
    assert streak == 0 and p.decision is Decision.MAINTAIN      # an intermediate needs two sessions on this machine


@needs_db
@pytest.mark.parametrize("name,kg,slab,unit", [
    ("Leg curl", 25, 5, "slab"), ("Leg curl", None, 5, "kg"), ("Leg curl", None, None, "slab"), ("Leg curl", None, 0, "slab"),
    ("Barbell back squat", None, 5, "slab"),
])
async def test_impossible_slab_sets_are_refused(db, name, kg, slab, unit):
    uid = await make_user(db)
    async with user_tx(db.api, uid) as c:
        sid = await _session(c, uid, name, [], close=False)     # else 0027 refuses any set
        se = await c.fetchval("SELECT id FROM session_exercises WHERE session_id = $1", sid)
    with pytest.raises(asyncpg.CheckViolationError):
        async with user_tx(db.api, uid) as c:
            await c.execute("INSERT INTO exercise_sets (user_id, session_exercise_id, set_index, load_kg, stack_slab, load_unit, "
                            "reps, capture_method) VALUES ($1,$2,1,$3,$4,$5,8,'form')", uid, se, kg, slab, unit)


def test_a_plan_without_a_load_progresses_from_the_weight_lifted():
    t = training.Target("external", 2, 8, 10, increment_kg=5, load_mode="stack")
    s = training.SessionLog(date(2026, 12, 12), (training.SetLog(10, 25, rir=3), training.SetLog(10, 25, rir=3)))
    assert training.next_targets(t, [s], "beginner", Readiness.GREEN, False).next_target.load_kg == 30


def _squat(*loads, reps=8, target=45.0, sets=2):
    t = training.Target("external", sets, 6, 8, load_kg=target, increment_kg=5, load_mode="barbell")
    s = training.SessionLog(date(2026, 12, 12), tuple(training.SetLog(reps, kg, rir=3) for kg in loads))
    return training.next_targets(t, [s], "beginner", Readiness.GREEN, False)


def test_full_reps_under_the_coachs_weight_do_not_raise_it():
    """40 kg lifted against a 45 kg target used to move the target to 50 kg, a weight 10 kg above the lift."""
    for loads in ((40, 40), (45, 40)):
        p = _squat(*loads)
        assert (p.decision, p.reason_codes, p.next_target.load_kg) == (Decision.MAINTAIN, ("BELOW_TARGET_LOAD",), 45)


def test_same_as_or_over_the_coach_moves_up_from_what_was_lifted():
    assert _squat(45, 45).next_target.load_kg == 50
    assert _squat(50, 50).next_target.load_kg == 55
    assert _squat(50, 47.5).next_target.load_kg == 52.5        # from the lightest set, not the best one


def test_a_light_first_set_does_not_raise_the_first_set():
    t = training.Target("external", 2, 6, 8, load_kg=45, increment_kg=5, load_mode="barbell")
    s = lambda kg: training.SessionLog(date(2026, 12, 12), (training.SetLog(8, kg, rir=3), training.SetLog(6, kg, rir=2)))
    under, same = (training.next_targets(t, [s(kg)], "beginner", Readiness.GREEN, False) for kg in (40, 45))
    assert under.decision is Decision.MAINTAIN and same.next_target.set_loads == (50, 45)


@needs_db
async def test_the_exercise_says_how_many_dumbbells(owner):
    rows = await owner.fetch("SELECT name, implement_count n FROM exercises WHERE implement_count IS NOT NULL")
    assert {r["name"] for r in rows if r["n"] == 1} == {"Goblet squat", "One-arm dumbbell row", "Dumbbell hip thrust"}
    assert {r["name"] for r in rows if r["n"] == 2} == {
        "Dumbbell bench press", "Dumbbell step-up to low box", "Seated dumbbell shoulder press", "Dumbbell floor press",
        "Chest-supported dumbbell row", "Dumbbell bent-over row", "Dumbbell Romanian deadlift", "Dumbbell reverse lunge",
        "Farmer's carry", "Dumbbell lateral raise", "Dumbbell curl"}
    for bad in ("UPDATE exercises SET implement_count = NULL WHERE name = 'Goblet squat'",
                "UPDATE exercises SET implement_count = 2 WHERE name = 'Leg curl'"):
        with pytest.raises(asyncpg.CheckViolationError):
            await owner.execute(bad)


@needs_db
async def test_a_zero_load_is_refused_and_a_refused_correction_changes_nothing(db, make_deps):
    uid, deps = await make_user(db), make_deps(ScriptedProvider())
    with pytest.raises(asyncpg.CheckViolationError):
        async with user_tx(db.api, uid) as c:
            await _session(c, uid, "Leg curl", [(0, 8, 2)])
    async with user_tx(db.api, uid) as c:
        await _session(c, uid, "Dumbbell bench press", [(15, 10, 2)])
        old = await c.fetchval("SELECT id FROM exercise_sets WHERE user_id = $1", uid)
    with pytest.raises(HTTPException) as e:
        await correct("exercise_sets", old, CorrectIn(changes={"load_kg": 0}), uid, deps)
    assert e.value.status_code == 400
    await correct("exercise_sets", old, CorrectIn(changes={"load_kg": 20}), uid, deps)
    async with user_tx(db.api, uid) as c:
        assert await c.fetchval("SELECT load_kg FROM exercise_sets WHERE user_id = $1 AND voided_at IS NULL", uid) == 20


@needs_db
async def test_every_loaded_exercise_has_a_mode_and_an_increment_it_can_make(owner):
    rows = await owner.fetch("SELECT name, load_mode, load_increment_kg FROM exercises WHERE load_type = 'external'")
    assert {"Leg curl", "Machine calf raise", "Dumbbell step-up to low box"} <= {r["name"] for r in rows}
    for r in rows:
        assert float(r["load_increment_kg"]) % training.LOAD_STEPS[(r["load_mode"], "kg")] == 0, r["name"]


# ---------- diet ----------

@pytest.mark.parametrize("food,patterns,broken", [
    ("3 eggs with a glass of milk", {"eggetarian"}, None),
    ("3 eggs with a glass of milk", {"vegetarian"}, "vegetarian"),
    ("3 eggs with a glass of milk", {"eggetarian", "vegetarian"}, "vegetarian"),     # a vegetarian weekday
    ("Chicken, rice", {"eggetarian"}, "eggetarian"),
    ("Grilled fish", {"pescatarian"}, None),
    ("Besan chilla with paneer", {"vegetarian"}, None),
    ("Besan chilla with paneer", {"vegan"}, "vegan"),
    ("Aloo paratha", {"jain"}, "jain"),
    ("Moong dal and roti", {"jain"}, None),
    ("Eggless cake", {"vegetarian"}, None),
    ("egg-free pancakes", {"vegetarian"}, None),
    ("Soya keema", {"vegetarian"}, None),
    ("Almond milk", {"vegan"}, None),
    ("Eggplant curry", {"vegetarian"}, None),
    ("Chicken biryani", {"non_vegetarian"}, None),
])
def test_diet_patterns(food, patterns, broken):
    assert diet.pattern_conflict(food, patterns) == broken


@pytest.mark.parametrize("said,pattern", [
    ("vegetarian", "vegetarian"), ("pure veg", "vegetarian"), ("Eggetarian", "eggetarian"), ("ovo-vegetarian", "eggetarian"),
    ("vegetarian with eggs", "eggetarian"), ("vegetarian, no eggs", "vegetarian"), ("eggless vegetarian", "vegetarian"),
    ("non-veg", "non_vegetarian"), ("nonveg", "non_vegetarian"), ("non vegetarian", "non_vegetarian"), ("Jain", "jain"),
    ("vegan", "vegan"), ("vegetables", None), ("keto", None), ("", None), (None, None),
])
def test_parse_pattern(said, pattern):
    assert diet.parse_pattern(said) == pattern


@pytest.mark.parametrize("payload,kind,value", [
    ({"rule_type": "pattern", "value": "vegetarian"}, "pattern", {"pattern": "vegetarian"}),
    ({"rule_type": "pattern", "value": {"pattern": "veg", "weekdays": ["Tuesday", 6]}}, "weekday_pattern",
     {"pattern": "vegetarian", "weekdays": [2, 6]}),
    ({"rule_type": "allergy", "value": "peanuts"}, "allergy", {"food": "peanuts"}),
    ({"rule_type": "allergy", "value": ["peanuts", "milk"]}, "allergy", {"foods": ["peanuts", "milk"]}),
])
def test_rules_are_stored_in_one_shape(payload, kind, value):
    r = diet.normalise_rule(payload)
    assert (r["rule_type"], r["value"]) == (kind, value) and r["strictness"] in diet.STRICTNESS


@pytest.mark.parametrize("payload", [
    {"rule_type": "pattern", "value": "keto"}, {"rule_type": "weekday_pattern", "value": {"pattern": "veg"}},
    {"rule_type": "weekday_pattern", "value": {"pattern": "veg", "weekdays": ["Tuesday", "someday"]}},
    {"rule_type": "allergy", "value": {}}, {"rule_type": "vegetarian", "value": True}, {},
])
def test_unreadable_rules_are_refused(payload):
    assert diet.normalise_rule(payload) is None


def test_exclusions_match_singular_and_plural():
    assert diet.is_excluded("Peanut chutney", {"peanuts"}) and diet.is_excluded("Boiled eggs", {"egg"})
    assert not diet.is_excluded("Veggie wrap", {"egg"}) and not diet.is_excluded("Dal", {"peanuts"})


def test_eggs_pass_s8_for_an_eggetarian_only():
    r = _resp(decisions=[{"domain": "nutrition", "decision": "modify"}], recommendations=[
        {"domain": "nutrition", "type": "meal_guidance_update", "payload": {"foods": ["eggs"]}, "rationale": "x", "based_on": ["f_3"]}])
    dec = [{"domain": "nutrition", "decision": "modify", "allowed_alternatives": [], "proposed_changes": [{"type": "meal_guidance_update"}]}]
    codes = lambda p: [v for v in validate(r, _pv(decisions=dec, diet_patterns={p})).violations if v.startswith("DIET")]
    assert codes("eggetarian") == [] and codes("vegetarian") == ["DIET_PATTERN: eggs (vegetarian)"]


@needs_db
async def test_a_bare_string_diet_rule_is_stored_well_and_the_next_turn_works(db, make_deps):
    """Stored as it came, "vegetarian" used to break S4 on every later turn."""
    uid = await make_user(db)
    f = fact("diet_rules", {"rule_type": "pattern", "value": "eggetarian"}, "I am eggetarian", "new_restriction")
    deps = make_deps(ScriptedProvider(fast=[extraction(["constraint_change"], [f]), extraction(["general"])],
                                      reasoning=grounded_composer))
    a = await run_chat_turn(deps, uid, "I am eggetarian", "k1")
    b = await run_chat_turn(deps, uid, "hello", "k2")
    await assert_validated(db, uid, a)
    await assert_validated(db, uid, b)
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT value FROM diet_rules WHERE user_id = $1", uid) == {"pattern": "eggetarian"}
        assert (await build_packet(c, uid, ["general"], date(2026, 12, 19))).guards["diet_patterns"] == {"eggetarian"}


@needs_db
async def test_an_unreadable_diet_rule_asks_again(db, make_deps):
    uid = await make_user(db)
    f = fact("diet_rules", {"rule_type": "pattern", "value": "keto"}, "I do keto", "new_restriction")
    out = await run_chat_turn(make_deps(ScriptedProvider(fast=[extraction(["general"], [f])], reasoning=grounded_composer)),
                              uid, "I do keto", "k1")
    assert "I do keto" in out["question"]
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT count(*) FROM diet_rules WHERE user_id = $1", uid) == 0


@needs_db
@pytest.mark.parametrize("kind,value", [
    ("pattern", "vegetarian"), ("pattern", {}), ("pattern", {"pattern": "veg"}), ("weekday_pattern", {"pattern": "vegetarian"}),
    ("weekday_pattern", {"pattern": "vegetarian", "weekdays": []}), ("weekday_pattern", {"pattern": "vegetarian", "weekdays": [8]}),
    ("allergy", {"name": "peanuts"}),
])
async def test_the_database_refuses_other_diet_rule_shapes(db, kind, value):
    uid = await make_user(db)
    with pytest.raises(asyncpg.CheckViolationError):
        async with user_tx(db.api, uid) as c:
            await c.execute("INSERT INTO diet_rules (user_id, rule_type, value, strictness, capture_method) "
                            "VALUES ($1, $2, $3, 'strict', 'form')", uid, kind, value)


@needs_db
async def test_the_coach_sees_who_cooks(db):
    uid = await make_user(db)
    async with user_tx(db.api, uid) as c:
        await c.execute("INSERT INTO profile_facts (user_id, attribute, value, capture_method) "
                        "VALUES ($1, 'who_cooks', $2, 'form')", uid, "mess_or_tiffin")
    async with user_tx(db.engine, uid) as c:
        pkt = await build_packet(c, uid, ["nutrition_question"], date(2026, 12, 19))
    assert [i["value"] for i in pkt.items if i["type"] == "who_cooks"] == ["mess_or_tiffin"]


# ---------- English replies ----------

@pytest.mark.parametrize("text,english", [
    ("Aaj legs kar sakti ho, bas thoda halka.", False),
    ("Sirf ek raat kam neend hui hai, isliye exercises wahi rakhe hain.", False),
    ("आज आराम करें।", False),
    ("Dal, roti and aloo gobi are a good dinner.", True),
    ("By \"dard\" do you mean a dull ache?", True),
    ("Chow mein is fine once in a while.", True),
])
def test_replies_must_be_english(text, english):
    v = validate(_resp(message_markdown=text), _pv()).violations
    assert ("REPLY_NOT_ENGLISH" not in v) is english


@needs_db
async def test_a_hinglish_message_gets_an_english_reply_after_one_repair(db, make_deps):
    uid, drafts = await make_user(db), []

    def composer(messages, schema):
        r = grounded_composer(messages, schema)
        drafts.append(messages[-1]["content"])
        return {**r, "message_markdown": "Aaj thoda halka karo."} if len(drafts) == 1 else r
    out = await run_chat_turn(make_deps(ScriptedProvider(fast=[extraction(["general"])], reasoning=composer)),
                              uid, "Aaj gym band hai, ghar pe kya karun?", "k1")
    assert len(drafts) == 2 and "plain English" in drafts[1] and "Aaj" not in out["message_markdown"]


@needs_db
async def test_a_chat_removal_of_one_weekday_names_every_day_it_removes(db):
    """Onboarding stores "vegetarian on Tue and Thu" as one rule. "Not vegetarian on Tuesdays any more" can only
    remove the whole rule, so the card says so; a whole-pattern removal never picks a weekday rule."""
    from app.llm.schemas import ExtractedFact
    from app.pipeline.stages import _confirmation_for
    uid = await make_user(db)
    async with user_tx(db.api, uid) as c:
        for kind, value in (("pattern", {"pattern": "non_vegetarian"}),
                            ("weekday_pattern", {"pattern": "vegetarian", "weekdays": [2, 4]}),
                            ("weekday_pattern", {"pattern": "jain", "weekdays": [1]})):
            await c.execute("INSERT INTO diet_rules (user_id, rule_type, value, strictness, capture_method) "
                            "VALUES ($1,$2,$3,'strict','form')", uid, kind, value)
        lineage = {r["value"]["pattern"]: str(r["lineage_id"]) for r in await c.fetch(
            "SELECT lineage_id, value FROM diet_rules")}

    def relax(rule_type, value):
        return ExtractedFact(table="diet_rules", payload={"rule_type": rule_type, "value": value}, span="x",
                             confidence=0.9, change="relax_or_reset")

    async with user_tx(db.engine, uid) as c:
        card = await _confirmation_for(c, uid, relax("weekday_pattern", {"pattern": "vegetarian", "weekdays": ["tue"]}))
        assert card == {"kind": "remove_diet_rule", "payload": {"rule_lineage_id": lineage["vegetarian"]},
                        "summary": "Remove vegetarian on Tue and Thu?"}
        assert await _confirmation_for(c, uid, relax("weekday_pattern", {"pattern": "vegetarian", "weekdays": [5]})) \
            is None                                                     # no vegetarian Friday: asked again
        assert await _confirmation_for(c, uid, relax("pattern", {"pattern": "vegetarian"})) is None
        card = await _confirmation_for(c, uid, relax("pattern", {"pattern": "non_vegetarian"}))
        assert card["payload"] == {"rule_lineage_id": lineage["non_vegetarian"]}

    async with user_tx(db.engine, uid) as c:   # a chat rule for Tuesday alone is the exact match, so it goes first
        conv = await c.fetchval("INSERT INTO coaching_conversations (user_id) VALUES ($1) RETURNING id", uid)
        msg = await c.fetchval("INSERT INTO coaching_messages (conversation_id, user_id, role, content) "
                               "VALUES ($1,$2,'user','veg on tuesdays') RETURNING id", conv, uid)
        await c.fetchval("SELECT record_extracted_fact($1,'diet_rules',$2,$3,'veg on tuesdays')", uid,
                         {"rule_type": "weekday_pattern", "value": {"pattern": "vegetarian", "weekdays": [2]},
                          "strictness": "strict"}, msg)
        card = await _confirmation_for(c, uid, relax("weekday_pattern", {"pattern": "vegetarian", "weekdays": [2]}))
        assert card["summary"] == "Remove vegetarian on Tue?" and card["payload"]["rule_lineage_id"] != lineage["vegetarian"]
