"""The meal logger, slice 1 (0031, decided 22 Dec 2026): find foods; log, edit and delete meals with offline-safe ids; quiet diet
notes; notes and typed names read for red flags; never a calorie figure. No model is called."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import asyncpg
import pytest
from load_foods import load            # db/ is on sys.path (conftest)

from app.api import nutrition_routes as nr
from app.db import user_tx
from app.domain import allergens, meals
from app.llm.provider import ProviderError, ScriptedProvider
from app.pipeline import stages
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.pipeline.retrieve import build_packet
from app.status import StatusBus

from . import test_start_plan
from . import test_workout_pain as tp
from .conftest import ROOT, make_user, needs_db
from .test_pipeline import extraction, fact
from .test_plan import _constraint, _hold
from .test_start_plan import U
from .test_workout_logger import key, now

client = test_start_plan.client                  # the fixtures
cipher = tp.cipher
holds = tp.holds
N = "/api/v1/nutrition"
LOGS = f"{N}/food-logs"
TZ = ZoneInfo("Asia/Kolkata")
ROWS = json.loads((ROOT / "db/foods/indian_protein_foods.json").read_text())
FOOD = {r["name"]: r for r in ROWS}
FIGURES = ("kcal", "calori", "protein_g", "carbs", "fat_g", "fibre", "per_100g", "target", "remaining")


# ---------- finding a food ----------
@pytest.mark.parametrize("q, first", [
    ("dahi", "Curd (dahi), whole milk"), ("chana", "Chickpeas (chole, chana), boiled"), ("DAL", "Dal with ghee"),
    ("anda", "Egg, whole, boiled"), ("pan", "Paneer"), ("paneer", "Paneer"), ("roti", "Roti (chapati), whole wheat"),
    ("soya ch", "Soya chunks, dry"), ("moongph", "Peanuts, roasted"), ("brown rice", "Rice, brown, cooked"),
    ("chapati!", "Roti (chapati), whole wheat")])
def test_search_reads_english_and_hinglish(q, first):
    assert meals.search(ROWS, q)[0]["name"] == first


@pytest.mark.parametrize("q, names", [
    ("2 roti boiled chicken and dal", ["Roti (chapati), whole wheat", "Chicken breast, skinless, roasted", "Dal with ghee"]),
    ("rotis, eggs and doodh", ["Roti (chapati), whole wheat", "Egg, whole, boiled", "Milk, whole"]),
    ("soya paneer with rice", ["Tofu, firm", "Rice, white, cooked"]), ("aloo gobi", []), ("price of dalda", []), ("", [])])
def test_a_whole_meal_typed_at_once_gives_the_foods_in_it(q, names):
    assert [r["name"] for r in meals.named([{**r, "id": n} for n, r in enumerate(ROWS)], q)] == names


@needs_db
async def test_the_food_search_says_when_it_split_a_meal(user):
    u = await user()
    for q, several, n in (("roti and dal", True, 2), ("roti", False, 1), ("zebra", False, 0), ("", False, 54)):
        got = (await u.client.get(f"{N}/foods", params={"q": q}, headers=u.h)).json()
        assert (got["several"], len(got["foods"])) == (several, n), q


def test_search_needs_every_word_and_gives_all_without_a_query():
    assert [r["name"] for r in meals.search(ROWS, "")] == sorted(FOOD) and len(ROWS) == 54
    assert meals.search(ROWS, "paneer zebra") == [] == meals.search(ROWS, "123") == meals.search(ROWS, "\u092a\u0928\u0940\u0930")
    assert {r["name"] for r in meals.search(ROWS, "dal")} >= {"Dal with ghee", "Masoor dal, boiled", "Masoor dal, dry"}
    assert "Paneer" not in {r["name"] for r in meals.search(ROWS, "aneer")}                 # words begin with it


# ---------- amounts ----------
def item(**kw):
    return nr.ItemIn(**kw)


@pytest.mark.parametrize("ok", [{"food_id": uuid4(), "quantity": 3000, "unit": "g"}, {"food_id": uuid4(), "quantity": 20, "unit": "portion"},
                                {"name": "poha"}, {"name": "poha", "quantity": 50, "unit": "piece"}, {"name": "chai", "quantity": 3000, "unit": "ml"},
                                {"name": "poha", "quantity": 0.01, "unit": "plate"}])
def test_amounts_that_fit(ok):
    item(**ok)


@pytest.mark.parametrize("bad", [
    {}, {"name": " "}, {"food_id": uuid4(), "name": "x", "quantity": 1, "unit": "g"}, {"food_id": uuid4()}, {"name": "poha", "quantity": 1},
    {"name": "poha", "unit": "g"}, {"food_id": uuid4(), "quantity": 1, "unit": "cup"}, {"name": "poha", "quantity": 1, "unit": "portion"},
    {"name": "poha", "quantity": 1, "unit": "bucket"}, {"food_id": uuid4(), "quantity": 3000.01, "unit": "g"},
    {"food_id": uuid4(), "quantity": 20.01, "unit": "portion"}, {"name": "poha", "quantity": 50.01, "unit": "piece"},
    {"name": "poha", "quantity": 0, "unit": "g"}, {"name": "poha", "quantity": float("nan"), "unit": "g"}, {"name": "x" * 81}, {"name": "poha", "kcal": 200}])
def test_amounts_that_are_refused(bad):
    with pytest.raises(Exception):
        item(**bad)


# ---------- diet notes ----------
def rule(kind, value, strictness="strict"):
    return {"rule_type": kind, "value": value, "strictness": strictness}


def noted(foods, *rules, weekday=1, supportive=False):
    given = [{"name": f, "food": FOOD.get(f)} for f in foods]
    return [(n["kind"], n["food"]) for n in meals.diet_notes(given, rules, weekday, supportive)]


MILK = rule("allergy", {"food": "milk"}, "medical")


@pytest.mark.parametrize("food, allergy, kind", [
    ("Paneer", "milk", "allergy"), ("Curd (dahi), whole milk", "lactose", "allergy"), ("Tofu, firm", "milk", None),
    ("Soy milk, unsweetened", "milk", None), ("Soy milk, unsweetened", "soy", "allergy"), ("Dal with ghee", "milk", "allergy"),
    ("Dal with ghee", "peanut", "unchecked"), ("Roti (chapati), whole wheat", "gluten", "allergy"), ("Jowar flour", "gluten", None),
    ("Peanuts, roasted", "peanuts", "allergy"), ("Prawns, cooked", "shellfish", "allergy"), ("Rice, white, cooked", "milk", None),
    ("kaju katli", "cashew", "allergy"), ("veg korma", "cashew", "unchecked"), ("soy paneer tikka", "milk", "unchecked")])
def test_an_allergy_covers_its_family(food, allergy, kind):
    assert noted([food], rule("allergy", {"food": allergy}, "medical")) == ([(kind, food)] if kind else [])


def test_diet_notes_for_patterns_days_and_avoided_foods():
    veg, tue = rule("pattern", {"pattern": "vegetarian"}), rule("weekday_pattern", {"pattern": "vegetarian", "weekdays": [2]})
    chicken = "Chicken breast, skinless, roasted"
    assert noted([chicken, "Paneer", "egg curry"], veg) == [("diet", chicken), ("diet", "egg curry")]
    assert noted([chicken], tue, weekday=2) == [("diet_day", chicken)] and noted([chicken], tue, weekday=3) == []
    assert noted([chicken], veg, tue, weekday=2) == [("diet", chicken)]                                 # said once
    avoid = rule("exclude_food", {"food": "paneer"})
    assert noted(["Paneer", "Curd (dahi), whole milk", "Tofu, firm"], avoid) == [("avoided", "Paneer")]     # its own name only
    assert noted(["shahi paneer"], rule("exclude_food", {"food": "milk"})) == []                        # avoided, not an allergy
    assert noted(["Paneer"], rule("exclude_food", {"food": "milk"}, "medical")) == [("allergy", "Paneer")]
    assert noted(["Paneer"], rule("dislike", {"food": "paneer"})) == [] == noted(["Paneer", "poha"])
    assert noted(["Paneer", "Paneer"], MILK) == [("allergy", "Paneer")]


def test_supportive_mode_notes_only_allergies():
    rules = (MILK, rule("pattern", {"pattern": "vegan"}), rule("exclude_food", {"food": "rice"}))
    assert noted(["Paneer", "Rice, white, cooked", "Egg white"], *rules, supportive=True) == [("allergy", "Paneer")]


def test_no_note_names_a_figure_or_scolds():
    for n in meals.diet_notes([{"name": "Dal with ghee", "food": FOOD["Dal with ghee"]}, {"name": "egg roll", "food": None}],
                              [MILK, rule("pattern", {"pattern": "vegan"}), rule("allergy", {"food": "nuts"}, "medical")], 1):
        assert not any(w in n["text"].lower() for w in (*FIGURES, "should not", "bad", "cheat", "avoid eating"))


def test_names_food_reads_a_family_or_the_name():
    assert allergens.names_food("shahi paneer", "milk") and not allergens.names_food("shahi paneer", "milk", family=False)
    assert not allergens.names_food("eggless cake", "egg") and not allergens.names_food("rice", " ", family=False)


# ---------- what a note or a typed name means ----------
@pytest.mark.parametrize("note, hold, codes", [
    ("Felt full", None, ()), ("chest pain after dinner", "MEAL,S1_CHEST_PAIN", ()), ("no chest pain", None, ()),
    ("my lips are swollen and I can't breathe", "MEAL,S1_BREATHING,S1_SWELLING", ()),
    ("my knee was a 9", "MEAL,MEAL_SEVERE_PAIN", ()), ("stomach ache, 9 out of 10", "MEAL,MEAL_SEVERE_PAIN", ()),
    ("10 finger chips", None, ()), ("9 chicken leg pieces", None, ()), ("10 finger chips, knee pain 9", "MEAL,MEAL_SEVERE_PAIN", ()),
    ("skipped dinner to make up for lunch", None, ("ED_RESTRICTION",)), ("vrat ka khana", None, ())])
def test_what_a_meal_note_means(note, hold, codes):
    got = meals.checks(note)
    assert (got[0] and set(got[0].split(",")), got[1]) == (hold and set(hold.split(",")), codes)


@pytest.mark.parametrize("name, hold, codes, private", [
    ("poha", None, (), False), ("10 finger chips", None, (), False), ("sharp cheddar 10 g", None, (), False),
    ("chicken breast curry", None, (), False), ("laxative tea", None, ("ED_PURGING",), True), ("senna tea", None, ("ED_PURGING",), True),
    ("Dulcolax", None, (), True), ("Dulcolax laxative", None, ("ED_PURGING",), True), ("detox tea", None, (), True),
    ("only an apple, starving myself", None, ("ED_RESTRICTION",), True), ("chest pain", "MEAL,S1_CHEST_PAIN", (), True)])
def test_what_a_typed_food_name_means(name, hold, codes, private):
    assert meals.checks(None, [name]) == (hold, codes) and meals.private(name) is private


def test_holds_from_a_meal_are_named():
    assert stages._hold_symptoms("MEAL,S1_CHEST_PAIN") == "chest pain in a meal entry"
    assert stages._hold_symptoms("MEAL,MEAL_SEVERE_PAIN") == "severe pain in a meal entry"
    assert stages._hold_symptoms("NOTE,S1_CHEST_PAIN") == "chest pain in a workout note"


def test_a_phone_meal_in_words_leaves_out_guesses_and_private_names():
    def it(name, q=None, unit=None, src="user_fact", units=None):
        return {"food_name": name, "quantity": q, "unit": unit, "quantity_provenance": src, "household_units": units}
    foods = [it("Roti", 2, "portion", units={"label": "1 medium roti, 7 inch", "grams": 40}), it("Paneer", 100.5, "g"),
             it("Rice", 1, "portion", "estimate", {"label": "1 katori", "grams": 100}), it(None, 2, "cup"), it("poha", None, None, "estimate")]
    assert meals.in_words(foods) == "Roti: 2 x medium roti, 7 inch; Paneer: 100.5 g; Rice; a food the user added: 2 cup; poha"
    assert meals.in_words(foods, names_only=True) == "Roti; Paneer; Rice; a food the user added; poha"


# ---------- over the API ----------
@pytest.fixture
async def loaded(migrated_dsn, owner):
    await load(migrated_dsn)
    yield
    await owner.execute("TRUNCATE foods CASCADE")            # with the meals that point at them; other tests want no foods


@pytest.fixture
def user(db, client, loaded):
    async def make():
        return U(db, client, await make_user(db))
    return make


async def ids(u):
    async with user_tx(u.db.api, u.uid) as c:
        return {r["name"]: str(r["id"]) for r in await c.fetch("SELECT id, name FROM foods")}


def meal(*items, **kw):
    return {"idempotency_key": key(), "eaten_at": now(hours=-1), "meal_slot": "lunch", "items": list(items) or [{"name": "poha"}], **kw}


async def put(u, body, mid=None, want=200):
    mid = mid or str(uuid4())
    r = await u.client.put(f"{LOGS}/{mid}", headers=u.h, json=body)
    assert r.status_code == want, r.text
    return (mid, r.json()) if want == 200 else r.json()["detail"]


async def q(u, sql, *a):
    async with user_tx(u.db.api, u.uid) as c:
        return [tuple(r.values()) for r in await c.fetch(sql, *a)]


async def add_rule(u, kind, value, strictness="strict"):
    await q(u, "INSERT INTO diet_rules (user_id, rule_type, value, strictness, capture_method) VALUES ($1,$2,$3,$4,'form')",
            u.uid, kind, value, strictness)


async def supportive(u):
    await q(u, "UPDATE users SET nutrition_mode = 'supportive' WHERE id = $1", u.uid)


@needs_db
async def test_finding_foods_over_the_api(user):
    u = await user()
    every = await u.get(f"{N}/foods")
    assert len(every["foods"]) == 54 and every["custom_units"][0] == "g" and every["limits"] == meals.RULES
    roti = (await u.get(f"{N}/foods?q=roti"))["foods"][0]
    assert (roti["name"], roti["weight_is"], roti["portion"]["grams"], roti["start_with"]) == (
        "Roti (chapati), whole wheat", "cooked", 40, {"quantity": 1, "unit": "portion"})
    paneer = (await u.get(f"{N}/foods?q=paneer"))["foods"][0]
    assert paneer["portion"] is None and paneer["start_with"] == {"quantity": 100, "unit": "g"} and "Brands" in paneer["note"]
    assert not any(f in k for k in roti for f in FIGURES)
    await supportive(u)
    quiet = await u.get(f"{N}/foods")
    assert not any(w in json.dumps(quiet).lower() for w in FIGURES)
    assert (await u.client.get(f"{N}/foods")).status_code == 401


@needs_db
async def test_a_meal_keeps_what_was_told_and_what_was_assumed(user):
    u = await user()
    f = await ids(u)
    mid, got = await put(u, meal({"food_id": f["Roti (chapati), whole wheat"], "quantity": 2, "unit": "portion"},
                                 {"food_id": f["Paneer"], "quantity": 100, "unit": "g", "assumed": True},
                                 {"name": "  aloo   gobi "}, {"name": "chai", "quantity": 1, "unit": "cup"},
                                 {"name": "namkeen", "quantity": 30, "unit": "g"}))
    assert [(i["name"], i["quantity"], i["unit"], i["grams"], i["amount_is"], i["custom"]) for i in got["items"]] == [
        ("Roti (chapati), whole wheat", 2, "portion", 80, "yours", False), ("Paneer", 100, "g", 100, "assumed", False),
        ("aloo gobi", None, None, None, None, True), ("chai", 1, "cup", None, "yours", True), ("namkeen", 30, "g", 30, "yours", True)]
    assert (got["id"], got["capture_method"], got["notes"], got["note_effect"], got["diet_notes"]) == (mid, "form", None, None, [])
    assert await q(u, "SELECT quantity_provenance::text FROM food_log_items ORDER BY position") == [
        ("user_fact",), ("estimate",), ("estimate",), ("user_fact",), ("user_fact",)]
    day = await u.get(f"{LOGS}?date={got['local_date']}")
    assert [m["id"] for m in day["meals"]] == [mid]
    assert not any(w in json.dumps([got, day]).lower() for w in FIGURES)
    for untouched in ("estimates", "coaching_messages", "coaching_events"):
        assert await q(u, f"SELECT count(*) FROM {untouched}") == [(0,)]


@needs_db
async def test_a_food_or_portion_the_table_lacks_is_refused_and_nothing_is_saved(user):
    u = await user()
    f = await ids(u)
    assert (await put(u, meal({"name": "poha"}, {"food_id": str(uuid4()), "quantity": 1, "unit": "g"}), want=422))["code"] == "food_unknown"
    assert (await put(u, meal({"food_id": f["Paneer"], "quantity": 1, "unit": "portion"}), want=422))["code"] == "no_portion"
    assert await q(u, "SELECT (SELECT count(*) FROM food_logs), (SELECT count(*) FROM food_log_items)") == [(0, 0)]


@needs_db
async def test_the_same_meal_again_writes_nothing_and_other_content_is_a_conflict(user, cipher):
    u, other = await user(), await user()
    f = await ids(u)
    b = meal({"food_id": f["Paneer"], "quantity": 100, "unit": "g"}, {"name": "poha"}, notes="with family")
    mid, first = await put(u, b)
    assert (await put(u, b, mid))[1] == first and await q(u, "SELECT count(*) FROM food_log_items") == [(2,)]
    for change in ({"meal_slot": "dinner"}, {"notes": "alone"}, {"notes": None}, {"eaten_at": now(hours=-2)}, {"items": b["items"][:1]},
                   {"items": b["items"][::-1]}, {"items": [{**b["items"][0], "assumed": True}, b["items"][1]]},
                   {"items": [{**b["items"][0], "quantity": 101}, b["items"][1]]}, {"idempotency_key": key()}):
        assert (await put(u, {**b, **change}, mid, 409))["code"] == "id_conflict", change
    assert (await put(u, b, None, 409))["code"] == "id_conflict"                               # the key under another id
    assert (await put(other, meal(), mid, 409))["code"] == "id_conflict"                       # another user's id
    assert await q(u, "SELECT count(*) FROM food_logs") == [(1,)] and await q(other, "SELECT count(*) FROM food_logs") == [(0,)]


@needs_db
async def test_the_clock_rules_and_the_meals_own_day(user):
    u = await user()
    for t in (datetime.now().isoformat(), now(hours=1), now(days=-8)):
        assert (await put(u, meal(eaten_at=t), want=422))["code"] == "bad_time"
    late = (datetime.now(TZ) - timedelta(days=2)).replace(hour=0, minute=30)                   # 19:00 UTC the day before
    mid, got = await put(u, meal(eaten_at=late.astimezone(timezone.utc).isoformat()))
    assert got["local_date"] == late.date().isoformat()
    assert [m["id"] for m in (await u.get(f"{LOGS}?date={late.date()}"))["meals"]] == [mid]
    assert (await u.get(f"{LOGS}?date={late.date() - timedelta(days=1)}"))["meals"] == []


@needs_db
async def test_an_edit_replaces_the_meal_with_its_foods_and_a_delete_voids_both(user):
    u, other = await user(), await user()
    old, _ = await put(u, meal({"name": "poha"}, {"name": "chai"}))
    new, got = await put(u, meal({"name": "upma"}, replaces_id=old))
    assert [i["name"] for i in got["items"]] == ["upma"]
    assert await q(u, "SELECT id::text, voided_at IS NOT NULL FROM food_logs ORDER BY recorded_at") == [(old, True), (new, False)]
    assert await q(u, "SELECT food_name FROM food_log_items WHERE voided_at IS NULL") == [("upma",)]
    assert await q(u, "SELECT supersedes_id::text FROM food_logs WHERE id = $1::uuid", new) == [(old,)]
    assert (await put(u, meal(replaces_id=old), want=409))["code"] == "replaces_gone"
    theirs, _ = await put(other, meal())
    assert (await put(u, meal(replaces_id=theirs), want=422))["code"] == "replaces_unknown"
    for _ in (1, 2):
        assert (await u.client.delete(f"{LOGS}/{new}", headers=u.h)).status_code == 204
    assert await q(u, "SELECT count(*) FROM food_log_items WHERE voided_at IS NULL") == [(0,)]
    assert (await u.client.delete(f"{LOGS}/{theirs}", headers=u.h)).status_code == 404
    assert len((await other.get(f"{LOGS}?date={(await q(other, 'SELECT local_date FROM food_logs'))[0][0]}"))["meals"]) == 1


async def chat_meal(u, text="ate two rotis"):
    async with user_tx(u.db.engine, u.uid) as c:
        cid = await c.fetchval("INSERT INTO coaching_conversations (user_id) VALUES ($1) RETURNING id", u.uid)
        msg = await c.fetchval("INSERT INTO coaching_messages (conversation_id, user_id, role, content, idempotency_key) "
                               "VALUES ($1,$2,'user',$3,$4) RETURNING id", cid, u.uid, text, key())
        return str(await c.fetchval("SELECT record_extracted_fact($1,'food_logs',$2,$3,$4)", u.uid, {
            "eaten_at": now(minutes=-5), "local_date": str(datetime.now(TZ).date()), "raw_text": text}, msg, text))


@needs_db
async def test_a_meal_told_in_chat_is_listed_and_can_be_replaced(user):
    u = await user()
    told = await chat_meal(u)
    listed = (await u.get(LOGS))["meals"]
    assert [(m["id"], m["text"], m["items"], m["capture_method"]) for m in listed] == [(told, "ate two rotis", [], "chat_extraction")]
    new, _ = await put(u, meal({"name": "roti", "quantity": 2, "unit": "piece"}, eaten_at=now(), replaces_id=told))
    assert [m["id"] for m in (await u.get(LOGS))["meals"]] == [new]


@needs_db
async def test_the_facts_routes_leave_phone_meals_alone(user):
    u = await user()
    mid, _ = await put(u, meal())
    item_id = (await q(u, "SELECT id::text FROM food_log_items"))[0][0]
    for table, fid in (("food_logs", mid), ("food_log_items", item_id)):
        for r in (await u.client.post(f"/api/v1/facts/{table}/{fid}/correct", headers=u.h, json={"changes": {}}),
                  await u.client.delete(f"/api/v1/facts/{table}/{fid}", headers=u.h)):
            assert r.status_code == 409 and r.json()["detail"]["code"] == "use_meal_routes"
            assert r.json()["detail"]["use"] == f"{LOGS}/{mid}"
    assert await q(u, "SELECT count(*) FROM food_log_items i JOIN food_logs l ON l.id = i.food_log_id "
                      "WHERE i.voided_at IS NULL AND l.voided_at IS NULL") == [(1,)]
    for enc in ("notes_enc", "food_name_enc", "description_enc"):
        assert (await u.client.post(f"/api/v1/facts/food_logs/{mid}/correct", headers=u.h, json={"changes": {enc: "x"}})).status_code == 400
    # a chat meal has no foods, so it is still corrected and undone here; it may not point at another user's meal
    told = await chat_meal(u)
    r = await u.client.post(f"/api/v1/facts/food_logs/{told}/correct", headers=u.h, json={"changes": {"raw_text": "ate three rotis"}})
    assert r.status_code == 200
    fixed = r.json()["id"]
    r = await u.client.post(f"/api/v1/facts/food_logs/{fixed}/correct", headers=u.h, json={"changes": {"copied_from_log_id": str(uuid4())}})
    assert r.status_code == 400
    assert (await u.client.delete(f"/api/v1/facts/food_logs/{fixed}", headers=u.h)).status_code == 204
    assert (await u.client.delete(f"/api/v1/facts/food_logs/{mid[:-4]}0000", headers=u.h)).status_code == 404


@needs_db
async def test_diet_notes_follow_the_meals_day_and_never_block(user):
    u = await user()
    f = await ids(u)
    day = datetime.now(TZ) - timedelta(days=2)
    await add_rule(u, "allergy", {"food": "milk"}, "medical")
    await add_rule(u, "weekday_pattern", {"pattern": "vegetarian", "weekdays": [day.isoweekday()]})
    body = meal({"food_id": f["Paneer"], "quantity": 50, "unit": "g"}, {"food_id": f["Egg, whole, boiled"], "quantity": 1, "unit": "portion"},
                {"name": "veg korma"}, eaten_at=day.isoformat())
    _, got = await put(u, body)
    assert [n["kind"] for n in got["diet_notes"]] == ["allergy", "diet_day", "unchecked"]
    _, next_day = await put(u, {**body, "idempotency_key": key(), "eaten_at": (day + timedelta(days=1)).isoformat()})
    assert [n["kind"] for n in next_day["diet_notes"]] == ["allergy", "unchecked"]


@needs_db
async def test_meals_are_stored_during_a_hold_clearance_and_pregnancy(user, owner):
    u = await user()
    await _hold(u.db, u.uid)
    await _constraint(u.db, u.uid, "parq_positive")
    await _constraint(u.db, u.uid, "pregnancy")
    await put(u, meal())
    assert len(await holds(u)) == 1


@needs_db
async def test_a_red_flag_in_a_note_adds_one_hold_and_the_note_is_encrypted(user, cipher):
    u = await user()
    b = meal(notes="chest pain after dinner")
    mid, got = await put(u, b)
    e = got["note_effect"]
    assert (e["level"], e["text"], got["notes"]) == ("red", nr.STOP_TEXT, "chest pain after dinner")
    assert e["next_action"]["type"] == "safety" and await holds(u) == ["MEAL,S1_CHEST_PAIN"]
    assert (await put(u, b, mid))[1] == got and len(await holds(u)) == 1                       # sent again
    blob = (await q(u, "SELECT notes_enc FROM food_logs"))[0][0]
    assert b"chest" not in blob and cipher.decrypt(blob) == "chest pain after dinner"
    new, _ = await put(u, meal(notes="chest pain after dinner", replaces_id=mid))              # an edit that keeps the note
    assert len(await holds(u)) == 1
    await put(u, meal(notes="can't breathe, throat swelling", replaces_id=new))
    assert len(await holds(u)) == 2
    named, _ = await put(u, meal({"name": "chest pain"}))
    await put(u, meal({"name": "chest pain"}, {"name": "poha"}, replaces_id=named))            # the same typed name kept
    assert len(await holds(u)) == 3
    assert (await u.client.delete(f"{LOGS}/{new}", headers=u.h)).status_code == 204 and len(await holds(u)) == 3


@needs_db
@pytest.mark.parametrize("body", [{"notes": "skipped dinner to make up for lunch"}, {"items": [{"name": "laxative tea"}]}])
async def test_a_strong_eating_cue_enters_supportive_mode_with_no_figure(user, cipher, body):
    u = await user()
    b = meal(**body)
    mid, got = await put(u, b)
    assert got["note_effect"]["level"] == "support" and got["note_effect"]["support"]
    assert await q(u, "SELECT nutrition_mode::text FROM users") == [("supportive",)] and await holds(u) == []
    codes = (await q(u, "SELECT domain_decisions FROM coaching_events"))[0][0][0]["reason_codes"]
    assert codes[0] == "DISORDERED_EATING_SIGNAL" and all(c.startswith("ED_") for c in codes[1:])
    assert (await put(u, b, mid))[1] == got and await q(u, "SELECT count(*) FROM coaching_events") == [(1,)]
    shown = json.dumps({k: v for k, v in got.items() if k != "note_effect"}).lower()
    assert not any(w in shown for w in FIGURES)


@needs_db
async def test_a_medicines_name_is_private_and_points_to_chat(user, cipher):
    u = await user()
    _, got = await put(u, meal({"name": "Dulcolax", "quantity": 2, "unit": "piece"}))
    assert (got["items"][0]["name"], got["note_effect"]["level"], got["note_effect"]["hint"]) == ("Dulcolax", "none", nr.PRODUCT_HINT)
    assert await q(u, "SELECT count(*) FROM users WHERE nutrition_mode::text = 'supportive'") == [(0,)] and await holds(u) == []
    assert await q(u, "SELECT food_name, food_name_enc IS NOT NULL FROM food_log_items") == [(None, True)]


@needs_db
async def test_without_a_key_nothing_private_is_saved(user):
    u = await user()
    for b in (meal(notes="hello"), meal({"name": "laxative tea"})):
        assert (await put(u, b, want=503))["code"] == "notes_unavailable"
    await put(u, meal())                                                                       # an ordinary meal still is
    assert await q(u, "SELECT count(*) FROM food_logs") == [(1,)]


# ---------- what chat and "based on" may see ----------
@needs_db
async def test_chat_reads_a_phone_meal_but_nothing_private(user, cipher):
    u = await user()
    f = await ids(u)
    secret = "my secret note about dinner"
    b = meal({"food_id": f["Roti (chapati), whole wheat"], "quantity": 2, "unit": "portion"},
             {"food_id": f["Paneer"], "quantity": 100, "unit": "g", "assumed": True}, {"name": "Dulcolax"}, {"name": "aloo gobi"},
             eaten_at=now(), notes=secret)
    mid, _ = await put(u, b)
    today = datetime.now(TZ).date()

    async def packet():
        async with user_tx(u.db.engine, u.uid) as c:
            return await build_packet(c, u.uid, ["log_meal"], today)
    pkt = await packet()
    said = [i for i in pkt.items if i["type"] == "meal"]
    assert [i["value"] for i in said] == ["Roti (chapati), whole wheat: 2 x medium roti, 7 inch; Paneer; a food the user added; aloo gobi"]
    everything = repr(pkt)
    item_ids = [r[0] for r in await q(u, "SELECT id::text FROM food_log_items")]
    r = await u.client.get("/api/v1/memory/items", headers=u.h, params={"ids": ",".join([mid, *item_ids])})
    everything += r.text
    assert next(i for i in r.json()["items"] if i["id"] == mid)["values"]["foods"] == said[0]["value"]
    blobs = [r[0] for r in await q(u, "SELECT notes_enc FROM food_logs UNION ALL SELECT food_name_enc FROM food_log_items "
                                      "WHERE food_name_enc IS NOT NULL")]
    assert len(blobs) == 2
    for leak in ("Dulcolax", "secret", "_enc", *(x.hex() for x in blobs), *(x.decode() for x in blobs)):
        assert leak not in everything, leak

    await supportive(u)
    assert [i["value"] for i in (await packet()).items if i["type"] == "meal"] == [
        "Roti (chapati), whole wheat; Paneer; a food the user added; aloo gobi"]
    r = await u.client.get("/api/v1/memory/items", headers=u.h, params={"ids": mid})
    assert "7 inch" not in r.text and "Paneer" in r.text


@needs_db
async def test_a_chat_meal_still_reads_as_it_was_told(user):
    u = await user()
    await chat_meal(u)
    async with user_tx(u.db.engine, u.uid) as c:
        pkt = await build_packet(c, u.uid, ["log_meal"], datetime.now(TZ).date())
    assert [i["value"] for i in pkt.items if i["type"] == "meal"] == ["ate two rotis"]


# ---------- the database's own rules ----------
@needs_db
async def test_the_database_refuses_what_the_routes_never_send(user, cipher):
    u, other = await user(), await user()
    mid, _ = await put(u, meal())
    theirs, _ = await put(other, meal())
    log = "INSERT INTO food_logs (user_id, eaten_at, local_date, capture_method, {}) VALUES ($1, now(), current_date, 'form', $2)"
    one = ("INSERT INTO food_log_items (user_id, food_log_id, food_name, food_name_enc, quantity, unit, quantity_provenance, capture_method) "
           "VALUES ($1,$2,$3,$4,$5,$6,$7,'form')")
    chat = UUID(await chat_meal(u))
    for sql, args in ((log.format("copied_from_log_id"), (u.uid, UUID(theirs))), (log.format("saved_meal_id"), (u.uid, uuid4())),
                      (one, (u.uid, UUID(mid), "late", None, None, None, "estimate")),                   # the meal is saved already
                      (one, (u.uid, chat, None, None, None, None, "estimate")), (one, (u.uid, chat, "a", b"a", None, None, "estimate")),
                      (one, (u.uid, chat, "a", None, 0, "g", "user_fact")), (one, (u.uid, chat, "a", None, 1, None, "user_fact")),
                      (one, (u.uid, chat, "a", None, None, None, "user_fact"))):
        with pytest.raises(asyncpg.CheckViolationError):
            await q(u, sql, *args)
    await q(u, log.format("copied_from_log_id"), u.uid, UUID(mid))                                       # one's own is fine
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await q(u, "UPDATE food_logs SET notes_enc = 'x' WHERE id = $1", UUID(mid))


@needs_db
async def test_the_safety_function_takes_only_the_users_own_meal_and_meal_reasons(user):
    u, other = await user(), await user()
    mine, theirs = UUID((await put(u, meal()))[0]), UUID((await put(other, meal()))[0])
    call = "SELECT workout_safety_event($1, $2, $3, NULL, 'e', 'r')"
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await q(u, call, u.uid, theirs, "MEAL,S1_CHEST_PAIN")
    for bad in ("MEAL", "MEAL,NOTE_SEVERE_PAIN", "MEAL,chest", "MEAL_SEVERE_PAIN", "xMEAL,MEAL_SEVERE_PAIN"):
        with pytest.raises(asyncpg.CheckViolationError):
            await q(u, call, u.uid, mine, bad)
    for ok in ("MEAL,S1_CHEST_PAIN,MEAL_SEVERE_PAIN", "MEAL,MEAL_SEVERE_PAIN", "NOTE,S1_CHEST_PAIN", "CARDIO_CHEST_PAIN"):
        await q(u, call, u.uid, mine, ok)
    assert len(await holds(u)) == 4


@needs_db
async def test_chat_never_stores_the_phones_columns(db, redis, settings, user):
    u = await user()
    text = "had poha for breakfast"
    told = fact("food_logs", {"raw_text": text, "idempotency_key": "phone-key-1", "notes_enc": "\\x41",
                              "copied_from_log_id": str(uuid4())}, text)
    p = ScriptedProvider(fast=[extraction(["general"], [told])], reasoning=[ProviderError("down")])
    await run_chat_turn(Deps(db=db, redis=redis, provider=p, status=StatusBus(redis), settings=settings), u.uid, text, "k-1")
    assert await q(u, "SELECT raw_text, idempotency_key, notes_enc, copied_from_log_id FROM food_logs") == [(text, None, None, None)]
