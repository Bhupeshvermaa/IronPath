"""Where the user trains and what they have at home, told in chat: one Confirm card each (0025, decided 22 Dec)."""
from __future__ import annotations

from uuid import UUID

import asyncpg
import pytest

from app.domain.library import EQUIPMENT, GYM_KIT, available_kit, home_kit, place
from app.llm.prompts import EXTRACT_SYSTEM_PROMPT
from app.llm.provider import ScriptedProvider
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.pipeline.stages import HOME_KIT_QUESTION, WHERE_TRAIN_QUESTION
from app.status import StatusBus

from .conftest import make_user, needs_db, user_tx
from .test_pipeline import extraction, fact, grounded_composer

@pytest.fixture
def make_deps(db, redis, settings):
    return lambda provider: Deps(db=db, redis=redis, provider=provider, status=StatusBus(redis), settings=settings)


KEPT = "Your home equipment list stays saved."
BODY = "You'll get bodyweight exercises until you tell me what equipment you have."


@pytest.mark.parametrize("told, where", [
    ("gym", "gym"), ("Gym", "gym"), ("the gym", "gym"), ("full gym", "gym"), (["gym"], "gym"), ("home", "home"), ("at home", "home"),
    ("home gym", "home"), ("both", "both"), (["home", "gym"], "both"), ("other", None), ("park", None), (["gym", "park"], None),
    ("", None), (None, None), (5, None), ([], None), (["dumbbells"], None)])
def test_a_place_is_read_or_unknown(told, where):
    assert place(told) == where


def test_a_place_is_never_equipment():
    assert home_kit("gym") == [] and home_kit(["gym", "bench"]) == ["bench"]
    assert available_kit("home", "gym") == frozenset()


def test_the_prompt_names_the_two_facts_and_every_home_word():
    part = EXTRACT_SYSTEM_PROMPT.split("- profile_facts:")[1].split("3. safety_assessment")[0]
    assert "training_location" in part and "gym|home|both|other" in part
    assert all(w in part for w in set(EQUIPMENT) if not w.endswith("_machine"))


def told(attribute, value, span="I train at the gym now", change="relax_or_reset", **kw):
    return fact("profile_facts", {"attribute": attribute, "value": value}, span, change=change, **kw)


async def set_up(db, location=None, equipment=None):
    uid = await make_user(db, "Asia/Kolkata")
    async with user_tx(db.api, uid) as c:
        for a, v in (("training_location", location), ("equipment", equipment)):
            if v is not None:
                await c.execute("INSERT INTO profile_facts (user_id, attribute, value, capture_method) VALUES ($1,$2,$3,'form')", uid, a, v)
    return uid


async def now(db, uid):
    async with user_tx(db.api, uid) as c:
        rows = await c.fetch("SELECT attribute, value FROM profile_facts WHERE voided_at IS NULL")
    assert len({r["attribute"] for r in rows}) == len(rows)          # one current value each
    return {r["attribute"]: r["value"] for r in rows}


async def say(make_deps, uid, *facts, key="key-place-1"):
    provider = ScriptedProvider(fast=[extraction(["constraint_change"], list(facts))], reasoning=grounded_composer)
    return await run_chat_turn(make_deps(provider), uid, ". ".join(f["span"] for f in facts), key)


async def confirm(db, uid, card):
    async with user_tx(db.api, uid) as c:
        return await c.fetchrow("SELECT * FROM apply_confirmation($1,'t','t')", UUID(str(card["confirm_id"])))


@needs_db
@pytest.mark.parametrize("before, facts, summary, after", [
    (("home", ["bench"]), [("training_location", "gym")], f"Change where you train to the gym? {KEPT}", ("gym", ["bench"])),
    (("home", None), [("training_location", "gym")], "Change where you train to the gym?", ("gym", None)),
    ((None, None), [("equipment", "gym")], "Change where you train to the gym?", ("gym", None)),       # S2 put the place there
    (("gym", ["bench", "dumbbell", "dumbbells"]), [("training_location", "home")],
     "Change where you train to home, with your bench and dumbbells?", ("home", ["bench", "dumbbell", "dumbbells"])),
    (("gym", None), [("training_location", "home")], f"Change where you train to home? {BODY}", ("home", None)),
    (("gym", ["none"]), [("training_location", "home")], f"Change where you train to home? {BODY}", ("home", ["none"])),
    (("gym", None), [("training_location", "both")], "Change where you train to both the gym and home?", ("both", None)),
    (("home", ["box"]), [("equipment", ["resistance bands", "bench"])],
     "Set your home equipment to band and bench? This replaces your current list.", ("home", ["band", "bench"])),
    (("home", None), [("equipment", ["pull-up bar"])], "Set your home equipment to pull-up bar?", ("home", ["pull_up_bar"])),
    (("home", ["box"]), [("equipment", ["none"])],
     "Set your home equipment to none, for bodyweight exercises only? This replaces your current list.", ("home", ["none"])),
])
@pytest.mark.parametrize("change", ["log", "relax_or_reset"])
async def test_from_message_to_card_to_saved_fact(db, make_deps, before, facts, summary, after, change):
    uid = await set_up(db, *before)
    start = await now(db, uid)
    out = await say(make_deps, uid, *(told(a, v, change=change) for a, v in facts))
    [card] = out["confirmations"]
    assert (card["kind"], card["summary"]) == ("change_equipment", summary)
    assert out["receipts"] == [] and await now(db, uid) == start          # nothing changes before Confirm
    row = await confirm(db, uid, card)
    want = dict(zip(("training_location", "equipment"), after))
    assert await now(db, uid) == {k: v for k, v in want.items() if v is not None}
    async with user_tx(db.api, uid) as c:
        dd = await c.fetchval("SELECT domain_decisions FROM coaching_events WHERE id = $1", row["event_id"])
    code = "LOCATION_CHANGED_BY_USER" if summary.startswith("Change") else "EQUIPMENT_CHANGED_BY_USER"
    assert dd[0]["reason_codes"] == [code]


@needs_db
async def test_gym_and_back_keeps_the_home_list_and_the_history(db, make_deps):
    uid = await set_up(db, "home", ["band"])
    for i, (where, kit) in enumerate((("gym", GYM_KIT), ("home", {"band"}))):
        out = await say(make_deps, uid, told("training_location", where), key=f"key-place-{i}")
        await confirm(db, uid, out["confirmations"][0])
        facts = await now(db, uid)
        assert available_kit(facts["training_location"], facts["equipment"]) == kit
    async with user_tx(db.api, uid) as c:
        rows = await c.fetch("SELECT id, supersedes_id, capture_method FROM profile_facts "
                             "WHERE attribute = 'training_location' ORDER BY recorded_at")
    assert [r["supersedes_id"] for r in rows] == [None, rows[0]["id"], rows[1]["id"]]


@needs_db
async def test_home_and_its_equipment_in_one_message(db, make_deps):
    uid = await set_up(db, "gym")
    out = await say(make_deps, uid, told("training_location", "home", "I train at home now"),
                    told("equipment", ["band"], "I have a band"), told("equipment", "home", "I train at home now"))
    assert [c["summary"] for c in out["confirmations"]] == [
        "Change where you train to home?", "Set your home equipment to band?"]
    for card in out["confirmations"]:
        await confirm(db, uid, card)
    assert await now(db, uid) == {"training_location": "home", "equipment": ["band"]}


@needs_db
@pytest.mark.parametrize("attribute, value, question", [
    ("training_location", "other", WHERE_TRAIN_QUESTION), ("training_location", None, WHERE_TRAIN_QUESTION),
    ("equipment", [], HOME_KIT_QUESTION), ("equipment", {"x": 1}, HOME_KIT_QUESTION),
    ("training_location", "gym", None), ("equipment", ["dumbbells"], None)])       # None: that is what is stored
@pytest.mark.parametrize("change", ["log", "relax_or_reset"])
async def test_unclear_is_asked_and_no_change_needs_no_card(db, make_deps, attribute, value, question, change):
    uid = await set_up(db, "gym", ["dumbbell", "dumbbells"])
    start = await now(db, uid)
    out = await say(make_deps, uid, told(attribute, value, "I train in the park", change=change))
    assert out["confirmations"] == [] and out["question"] == question and await now(db, uid) == start


@needs_db
@pytest.mark.parametrize("payload", [
    {"equipment": "gym"}, {"equipment": ["gym"]}, {"equipment": []}, {"equipment": [5]}, {"equipment": [" "]}, {"equipment": None}, {},
    {"training_location": "park"}, {"training_location": None}, {"training_location": ["gym"]},
    {"training_location": "gym", "equipment": ["band"]}, {"equipment": ["band"], "other": 1}])
async def test_a_damaged_or_old_card_is_refused_and_changes_nothing(db, payload):
    uid = await set_up(db, "home", ["bench"])
    async with user_tx(db.engine, uid) as c:
        ev = await c.fetchval(
            "INSERT INTO coaching_events (user_id, trigger_type, safety_level, primary_decision, domain_decisions, context_hash, "
            "prompt_version, engine_version, rules_version) VALUES ($1,'chat','none','modify','[]','x','t','t','t') RETURNING id", uid)
        card = await c.fetchval("INSERT INTO pending_confirmations (user_id, event_id, kind, payload) "
                                "VALUES ($1,$2,'change_equipment',$3) RETURNING id", uid, ev, payload)
    with pytest.raises(asyncpg.RaiseError):                                 # the route answers 409
        await confirm(db, uid, {"confirm_id": card})
    assert await now(db, uid) == {"training_location": "home", "equipment": ["bench"]}
    async with user_tx(db.api, uid) as c:
        assert await c.fetchval("SELECT used_at FROM pending_confirmations WHERE id = $1", card) is None
        assert await c.fetchval("SELECT count(*) FROM coaching_events") == 1
