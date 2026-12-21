"""The exercise library (stage 6, slice 2; migration 0024; decided 22 Dec 2026): 48 exercises, one fixed list of equipment
words, † a pain tag for every body region on the form, and the filters that read them."""
from __future__ import annotations

import collections
import dataclasses

import asyncpg
import httpx
import pytest

from app.db import user_tx
from app.domain import health, library, training
from app.domain.library import EQUIPMENT, GYM_KIT, PAIN_TAGS, Exercise, allowed, available_kit, home_kit
from app.llm.dev_provider import dev_provider
from app.main import app
from app.pipeline.orchestrator import Deps
from app.status import StatusBus

from .conftest import make_user, needs_db

MACHINES = {"cable_machine", "leg_curl_machine", "calf_raise_machine", "leg_press_machine", "chest_press_machine",
            "shoulder_press_machine", "row_machine"}


def ex(name, pattern="squat", equipment=("none",), level="beginner", tags=(), primary=("quads",), secondary=()):
    return Exercise(name, pattern, frozenset(equipment), level, frozenset(tags), frozenset(primary), frozenset(secondary))


# ---------- equipment ----------
def test_a_gym_has_every_machine_and_a_pull_up_bar_without_any_equipment_fact():
    kit = available_kit("gym", None)
    assert MACHINES | {"pull_up_bar", "barbell", "rack", "bench", "dumbbell", "dumbbells"} <= kit and kit == GYM_KIT
    assert "backpack" not in kit
    assert available_kit("gym", ["dumbbells"]) == kit                     # a leftover home answer adds nothing
    assert available_kit("both", ["backpack"]) == kit | {"backpack"}


@pytest.mark.parametrize("location, stored, want", [
    ("home", ["none"], set()), ("home", [], set()), ("home", None, set()),
    ("home", ["dumbbells"], {"dumbbell", "dumbbells"}), ("home", ["dumbbell"], {"dumbbell"}),
    ("home", ["band", "pull_up_bar"], {"band", "pull_up_bar"}),
    ("home", ["kettlebell", "band"], {"band"}),                           # an unknown word unlocks nothing
    ("home", "gym", set()), ("home", 7, set()), ("home", [None, {"a": 1}], set()),
    (None, None, set()), ("office", ["band"], {"band"}),                  # an unknown place is not a gym
])
def test_an_unreadable_answer_never_unlocks_equipment(location, stored, want):
    assert available_kit(location, stored) == want


@pytest.mark.parametrize("told, want", [
    (["dumbbells"], ["dumbbell", "dumbbells"]), ("dumbbells", ["dumbbell", "dumbbells"]),
    (["resistance bands", "Pull-up bar"], ["band", "pull_up_bar"]), (["Bench", "bench"], ["bench"]),
    (["none"], ["none"]), (["kettlebell"], ["kettlebell"]), (["none", "bench"], ["bench"]),
    (["dumbbells", "Kettlebell"], ["dumbbell", "dumbbells", "kettlebell"]), ([], []), (None, []), (5, []), ([None], [])])
def test_words_told_in_chat_become_library_words(told, want):
    assert home_kit(told) == want


# ---------- the filter and the swap ----------
def test_allowed_reads_equipment_level_and_pain():
    rows = [ex("A"), ex("B", equipment=("dumbbell",)), ex("C", level="intermediate"), ex("D", tags=("knee_pain",)),
            ex("E", pattern="hinge")]
    names = lambda *a: [r.name for r in allowed(rows, *a)]
    assert names(set(), "beginner", []) == ["A", "D", "E"]
    assert names({"dumbbell"}, "intermediate", []) == ["A", "B", "C", "D", "E"]
    assert names(set(), "beginner", ["knee"]) == names(set(), "beginner", ["left knee"]) == ["A", "E"]
    assert names(set(), "beginner", ["squat"]) == ["E"]                   # a movement told: that pattern, not the region
    assert names(set(), "beginner", ["shin"]) == []                       # no tag covers it: nothing is known to be safe
    assert names(set(), None, []) == names(set(), "expert", []) == ["A", "D", "E"]     # unknown level: beginner


def test_substitute_keeps_the_pattern_and_ranks_by_shared_muscles():
    a = ex("A", primary=("quads", "glutes"), secondary=("core",))
    rows = [a, ex("A bit shared", primary=("quads",)), ex("Best", primary=("quads", "glutes")),
            ex("Hurts", primary=("quads", "glutes"), secondary=("core",), tags=("knee_pain",)),
            ex("No kit", primary=("quads", "glutes"), equipment=("rack",)), ex("Other pattern", pattern="lunge")]
    assert [r.name for r in training.substitute(a, rows, set(), "beginner", ["knee"])] == ["Best", "A bit shared"]
    assert [r.name for r in training.substitute(a, rows, set(), "beginner", ["knee"], limit=1)] == ["Best"]
    assert training.substitute(a, rows, set(), "beginner", ["squat"]) == []


def test_a_carry_keeps_its_weight_and_grows_by_time():
    t = training.Target("timed", 2, target_seconds=30, load_kg=20, load_mode="dumbbell", implements=2)
    done = training.SetLog(reps=None, load_kg=20, rir=3, duration_s=30)
    p = training.next_targets(t, [training.SessionLog(__import__("datetime").date(2026, 12, 20), (done, done))],
                              "beginner", training.Readiness.GREEN, False)
    assert (p.next_target.target_seconds, p.next_target.load_kg) == (40, 20)


# ---------- the rows ----------
async def _rows(c) -> list[Exercise]:
    return [library.from_row(r) for r in await c.fetch(library.SELECT)]


@needs_db
async def test_48_exercises_with_unique_keys_and_known_words(owner):
    rows = await owner.fetch("SELECT * FROM exercises")
    assert len(rows) == 48 and len({r["library_key"] for r in rows}) == 48
    assert {e for r in rows for e in r["equipment"]} == set(EQUIPMENT)
    assert {t for r in rows for t in r["contraindication_tags"]} == PAIN_TAGS == {f"{b}_pain" for b in health.BODY_REGIONS}
    assert collections.Counter(r["movement_pattern"] for r in rows) == {
        "horizontal_push": 6, "vertical_push": 4, "horizontal_pull": 8, "vertical_pull": 3, "squat": 5, "hinge": 4,
        "lunge": 4, "carry": 2, "core": 3, "isolation_upper": 5, "isolation_lower": 4}
    for r in rows:
        assert len(r["instructions"]) > 20 and r["primary_muscles"], r["name"]
        assert (r["load_mode"] is None) == (r["load_type"] in ("bodyweight", "band")
                                            or r["load_type"] == "timed" and r["movement_pattern"] == "core"), r["name"]
    by_id = {r["id"]: r for r in rows}
    for r in rows:                                              # a next step is another exercise for the same pattern
        if r["progression_next_id"]:
            n = by_id[r["progression_next_id"]]
            assert n["id"] != r["id"] and n["movement_pattern"] == r["movement_pattern"]


@needs_db
@pytest.mark.parametrize("column, value", [
    ("equipment", ["dumbells"]), ("equipment", []), ("equipment", ["none", "bench"]),
    ("contraindication_tags", ["knee"]), ("library_key", "Bad Key"), ("load_mode", None)])
async def test_the_database_refuses_a_word_outside_the_lists(owner, column, value):
    with pytest.raises(asyncpg.IntegrityConstraintViolationError):
        await owner.execute(f"UPDATE exercises SET {column} = $1 WHERE name = 'Goblet squat'", value)


KITS = {"bodyweight": available_kit("home", ["none"]), "backpack and band": available_kit("home", ["backpack", "band"]),
        "dumbbells": available_kit("home", ["dumbbells"]), "dumbbells and bench": available_kit("home", ["dumbbells", "bench"]),
        "gym": available_kit("gym", None)}
PATTERNS = set(health.MOVEMENT_PATTERNS) - {"conditioning"}
FAMILIES = {"push": {"horizontal_push", "vertical_push"}, "pull": {"horizontal_pull", "vertical_pull"},
            "lower": {"squat", "hinge", "lunge", "isolation_lower"}, "core": {"core"}}


@needs_db
async def test_coverage_for_beginners_with_no_pain(owner):
    rows = await _rows(owner)
    missing = {k: PATTERNS - {r.pattern for r in allowed(rows, kit, "beginner", [])} for k, kit in KITS.items()}
    assert missing == {"gym": set(), "backpack and band": set(), "dumbbells and bench": {"vertical_pull"},
                       "dumbbells": {"vertical_push", "vertical_pull"},
                       # decided 22 Dec: the pike push-up is intermediate, so a beginner with no kit has no overhead press
                       "bodyweight": {"vertical_push", "vertical_pull", "carry", "isolation_upper"}}
    pike = [r for r in rows if r.name == "Pike push-up"]
    assert pike[0].level == "intermediate" and pike[0] in allowed(rows, set(), "intermediate", [])


# † Pain in these regions leaves a beginner with no exercise of a whole family. Every other pair keeps push, pull, lower and core.
GAPS = {("push", r, k) for r in ("shoulder", "elbow", "wrist", "hand") for k in KITS}      # every press loads these
GAPS |= {("pull", "upper_back", k) for k in KITS}               # every row and pulldown works the upper back
GAPS |= {("pull", r, "bodyweight") for r in ("neck", "shoulder", "low_back")} | {("pull", "low_back", "dumbbells")}


@needs_db
async def test_coverage_with_pain_in_any_region(owner):
    rows = await _rows(owner)
    gaps = {(f, region, k) for k, kit in KITS.items() for region in health.BODY_REGIONS for f, patterns in FAMILIES.items()
            if not patterns & {r.pattern for r in allowed(rows, kit, "beginner", [region])}}
    assert gaps == GAPS
    for kit in KITS.values():                                   # and nobody is left with nothing
        for region in health.BODY_REGIONS:
            assert len(allowed(rows, kit, "beginner", [region])) >= 5, (kit, region)


@needs_db
async def test_the_most_loading_exercises_are_never_offered_for_that_pain(owner):
    rows = await _rows(owner)
    for region, patterns in {"knee": {"squat", "lunge"}, "shoulder": {"horizontal_push", "vertical_push", "vertical_pull"},
                             "low_back": {"carry"}, "neck": {"vertical_push"}, "hip": {"squat", "lunge", "hinge"}}.items():
        left = {r.pattern for r in allowed(rows, set(EQUIPMENT), "advanced", [region])}
        assert not left & patterns, (region, left & patterns)
    names = {r.name for r in allowed(rows, set(EQUIPMENT), "advanced", ["low_back"])}
    assert not names & {"Romanian deadlift", "Dumbbell Romanian deadlift", "Barbell back squat", "Backpack row", "Leg press",
                        "Seated cable row", "Dumbbell bent-over row"}


@needs_db
async def test_swaps_from_the_real_library(owner):
    rows = await _rows(owner)
    by = {r.name: r for r in rows}
    gym = available_kit("gym", None)
    swap = lambda n, kit, pain: [r.name for r in training.substitute(by[n], rows, kit, "beginner", pain, limit=20)]
    assert {"Machine chest press", "Dumbbell bench press"} <= set(swap("Push-up", gym, []))
    assert "Chest-supported machine row" in swap("Seated cable row", gym, ["low_back"])
    assert "Seated cable row" not in swap("Backpack row", gym, ["low_back"])
    assert swap("Goblet squat", gym, ["left knee"]) == []
    assert "Pull-up" not in swap("Lat pulldown", gym, [])       # intermediate


@needs_db
async def test_a_carry_and_only_a_timed_or_loaded_exercise_may_have_a_load_mode(owner):
    rows = await owner.fetch("SELECT name, load_type, load_mode, implement_count FROM exercises WHERE movement_pattern = 'carry' "
                             "ORDER BY name")
    assert [tuple(r) for r in rows] == [("Backpack carry", "timed", "pack", None), ("Farmer's carry", "timed", "dumbbell", 2)]
    with pytest.raises(asyncpg.CheckViolationError):
        await owner.execute("UPDATE exercises SET load_mode = 'pack' WHERE name = 'Push-up'")


# ---------- onboarding ----------
@needs_db
async def test_onboarding_takes_the_new_words(db, redis, settings):
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True))
    uid = await make_user(db)
    h = {"X-User-Id": str(uid)}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        async def patch(body):
            return await client.patch("/api/v1/profile", json=body, headers=h)
        await patch({"stage": "goal", "primary_goal": "strength"})
        await patch({"stage": "body", "sex_for_energy": "male", "height_cm": 175, "weight_kg": 80, "weighed": "other"})
        home = {"stage": "training", "experience": "beginner", "training_days": 3, "session_minutes": 45,
                "training_location": "home", "equipment": ["pull_up_bar", "band"]}
        r = await patch(home)
        assert r.status_code == 200 and r.json()["training"]["equipment"] == ["band", "pull_up_bar"]
        assert (await patch({**home, "equipment": ["bands"]})).status_code == 422
        await patch({"stage": "food", "diet_pattern": "vegetarian", "has_allergies": False})
        no = {q: False for q in ("heart_condition_or_high_bp", "chest_pain", "dizziness_or_fainting",
                                 "other_chronic_condition", "prescribed_medication", "bone_joint_problem",
                                 "supervised_activity_only")}
        body = {"stage": "health", "parq": no, "has_injuries": True, "injuries": [
            {"region": "shoulder", "kind": "pain", "intensity": 5,
             "provoking_movements": ["vertical_push", "carry", "conditioning"]}]}
        bad = {**body, "injuries": [{**body["injuries"][0], "provoking_movements": ["dancing"]}]}
        assert (await patch(bad)).status_code == 422
        r = await patch(body)                                   # an overhead press was refused before 0024
        assert r.status_code == 200, r.text
        assert r.json()["health"]["injuries"][0]["provoking_movements"] == ["carry", "conditioning", "vertical_push"]


@needs_db
@pytest.mark.parametrize("told, stored", [(["dumbbells"], ["dumbbell", "dumbbells"]), ("resistance bands", ["band"])])
async def test_the_chat_equipment_card_counts_a_pair_as_one_too(db, told, stored):
    from app.llm.schemas import ExtractedFact
    from app.pipeline.stages import _confirmation_for
    uid = await make_user(db)
    fact = ExtractedFact(table="profile_facts", span="I have dumbbells", confidence=0.95, change="log",
                         payload={"attribute": "equipment", "value": told})
    async with user_tx(db.engine, uid) as c:
        card = await _confirmation_for(c, uid, fact)
    assert (card["kind"], card["payload"]) == ("change_equipment", {"equipment": stored})
