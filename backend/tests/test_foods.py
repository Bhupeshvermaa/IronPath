"""The food table (0016, db/load_foods.py), which foods reach the coach, and how S8 reads their numbers."""
from __future__ import annotations

import json
from datetime import date

import pytest

from app.db import user_tx
from app.domain import diet, foods
from app.domain.validate import validate
from app.llm.provider import ScriptedProvider
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.pipeline.retrieve import build_packet
from app.status import StatusBus

from .conftest import ROOT, make_user, needs_db
from .test_domain import _pv, _resp
from .test_pipeline import assert_validated, extraction, grounded_composer

from load_foods import load  # noqa: E402  (db/ is on sys.path, see conftest)

ROWS = json.loads((ROOT / "db" / "foods" / "indian_protein_foods.json").read_text(encoding="utf-8"))
BY_NAME = {r["name"]: r for r in ROWS}
TODAY = date(2026, 12, 19)


def names(rows):
    return [r["name"] for r in rows]


# ---------- the data ----------

def test_every_row_is_complete_and_sourced():
    assert len(ROWS) == 54 and len(BY_NAME) == 54 and len({(r["source"], r["source_ref"]) for r in ROWS}) == 54
    for r in ROWS:
        assert r["source"] in ("usda_fdc", "label") and r["source_ref"].startswith("FDC "), r["name"]
        assert {"kcal", "protein_g", "carbs_g", "fat_g"} <= set(r["per_100g"]), r["name"]
        assert r["state"] in ("cooked", "dry", "raw", "as sold") and r["aliases"] and r["contains"], r["name"]


def test_calories_agree_with_the_macros():
    """4/4/9 within 15%, or 10 kcal for very low-calorie vegetables: catches a swapped record or column."""
    for r in ROWS:
        n = r["per_100g"]
        assert abs(4 * n["protein_g"] + 4 * n["carbs_g"] + 9 * n["fat_g"] - n["kcal"]) <= max(0.15 * n["kcal"], 10), r["name"]


def test_food_groups_agree_with_the_diet_word_lists():
    """Every name and alias the word lists in diet.py would refuse is refused by the row's own groups."""
    for r in ROWS:
        for pattern, groups in diet.PATTERN_EXCLUDES.items():
            for word in [r["name"], *r["aliases"]]:
                if word in ("soya paneer", "soy paneer"):        # tofu; the word list knows "soya milk", not this
                    continue
                if diet.pattern_conflict(word, [pattern]):
                    assert set(r["food_groups"]) & groups, (r["name"], word, pattern)


# ---------- selection ----------

@pytest.mark.parametrize("pattern,out,kept", [
    ("vegetarian", ["Egg, whole, boiled", "Chicken breast, skinless, roasted", "Prawns, cooked"], ["Paneer", "Rajma, boiled"]),
    ("eggetarian", ["Chicken breast, skinless, roasted", "Tuna, canned in water"], ["Egg, whole, boiled", "Paneer"]),
    ("pescatarian", ["Chicken breast, skinless, roasted", "Goat meat (mutton), roasted"], ["Tuna, canned in water"]),
    ("vegan", ["Paneer", "Milk, whole", "Dal with ghee", "Egg white"], ["Tofu, firm", "Soya chunks, dry"]),
    ("jain", ["Egg, whole, boiled", "Chicken breast, skinless, roasted"], ["Paneer", "Moong dal, boiled"]),
])
def test_a_diet_pattern_decides_what_is_offered(pattern, out, kept):
    ok = names(r for r in ROWS if foods.allowed(r, [pattern], []))
    assert not set(out) & set(ok) and set(kept) <= set(ok)


@pytest.mark.parametrize("food,out", [
    ("peanuts", ["Peanuts, roasted"]), ("nuts", ["Peanuts, roasted", "Almonds"]), ("milk", ["Paneer", "Curd (dahi), whole milk"]),
    ("lactose", ["Paneer", "Milk, whole"]), ("gluten", ["Roti (chapati), whole wheat", "Oats, dry"]),
    ("soy", ["Tofu, firm", "Soya chunks, dry"]), ("shellfish", ["Prawns, cooked"]), ("eggs", ["Egg white", "Egg, whole, boiled"]),
    ("til", ["Sesame seeds (til)"]),
])
def test_an_allergy_removes_every_food_that_contains_it(food, out):
    ok = names(r for r in ROWS if foods.allowed(r, [], [food], medical=True))
    assert not set(out) & set(ok)
    assert "Dal with ghee" not in ok and "Chole cooked in oil" not in ok        # unknown full ingredients
    assert "Rajma, boiled" in ok


@pytest.mark.parametrize("text,expected", [
    ("How much protein is in rajma?", {"Rajma, boiled"}),
    ("is soya paneer good?", {"Tofu, firm"}),
    ("chana masala for lunch", {"Chole cooked in oil"}),
    ("2 eggs and 3 roti", {"Egg, whole, boiled", "Roti (chapati), whole wheat"}),
    ("Give me a price for the gym", set()),
])
def test_foods_named_in_the_message(text, expected):
    assert set(names(foods.named_in(text, ROWS))) == expected


def test_suggestions_are_high_protein_and_varied():
    got = foods.for_packet(ROWS, "what should I eat?", [], [], suggest=True)
    assert len(got) == foods.RULES["max_suggested"] and len({r["category"] for r in got}) == 7
    assert all(foods.protein_energy_pct(r) >= 20 for r in got)
    assert foods.for_packet(ROWS, "what should I eat?", [], [], suggest=False) == []
    veg = foods.for_packet(ROWS, "", ["vegetarian"], [], suggest=True)
    assert {r["category"] for r in veg} == {"pulse", "soy", "dairy"}


# ---------- S8 ----------

RAJMA = foods.packet_value(BY_NAME["Rajma, boiled"])


def food_reply(message, claims, value=RAJMA):
    pv = _pv(items={**_pv().items, "n_1": {"kind": "FOOD", "type": "food_reference", "value": value}},
             alias_map={**_pv().alias_map, "n_1": "food:x"})
    return validate(_resp(message_markdown=message, claims=[{"text": c, "ref": "n_1"} for c in claims]), pv).violations


def test_food_values_are_grounded_and_worded_as_typical():
    assert RAJMA["portion_protein_g"] == 9.7 and RAJMA["portion_g"] == 112
    assert food_reply("Rajma has about 8.7 g of protein in every 100 g, weighed after it has been boiled.", ["8.7 g", "100 g"]) == []
    assert food_reply("Rajma has 8.7 g of protein in every 100 g.", ["8.7 g", "100 g"]) == ["ESTIMATE_AS_FACT: '8.7 g'"]
    assert any(v.startswith("MISMATCH") for v in food_reply("Rajma has about 24 g of protein.", ["24 g"]))
    assert any(v.startswith("UNGROUNDED") for v in food_reply("Rajma has about 8.7 g of protein.", []))


# ---------- database and pipeline ----------

@pytest.fixture
async def loaded(migrated_dsn, owner):
    await load(migrated_dsn)
    yield owner
    await owner.execute("DELETE FROM foods")


async def packet(db, uid, intents=("nutrition_question",), text="", **kw):
    async with user_tx(db.engine, uid) as c:
        return await build_packet(c, uid, list(intents), TODAY, text=text, **kw)


def food_names(pkt):
    return {i["value"]["food"] for i in pkt.items if i["kind"] == "FOOD"}


async def add_rule(db, uid, kind, value, strictness="strict"):
    async with user_tx(db.api, uid) as c:
        await c.execute("INSERT INTO diet_rules (user_id, rule_type, value, strictness, capture_method) "
                        "VALUES ($1, $2, $3, $4, 'form')", uid, kind, value, strictness)


@needs_db
async def test_loading_twice_updates_in_place(loaded, migrated_dsn):
    before = {r["source_ref"]: r["id"] for r in await loaded.fetch("SELECT id, source_ref FROM foods")}
    await loaded.execute("UPDATE foods SET name = 'wrong'")
    assert await load(migrated_dsn) == 54
    after = {r["source_ref"]: r["id"] for r in await loaded.fetch("SELECT id, source_ref FROM foods WHERE name <> 'wrong'")}
    assert before == after and len(after) == 54


@needs_db
async def test_ifct_rows_are_refused(migrated_dsn, tmp_path):
    f = tmp_path / "f.json"
    f.write_text(json.dumps([{**ROWS[0], "source": "ifct_2017"}]))
    with pytest.raises(ValueError, match="ICMR-NIN"):
        await load(migrated_dsn, f)


@needs_db
async def test_the_packet_offers_only_foods_that_fit(db, loaded):
    uid = await make_user(db)
    await add_rule(db, uid, "pattern", {"pattern": "vegetarian"})
    await add_rule(db, uid, "allergy", {"food": "peanuts"}, "medical")
    await add_rule(db, uid, "dislike", {"food": "tofu"}, "preference")
    pkt = await packet(db, uid, text="Can I have chicken, peanuts, tofu or rajma?")
    got = food_names(pkt)
    assert "Rajma, boiled" in got and not {"Tofu, firm", "Peanuts, roasted"} & got
    assert not any(set(BY_NAME[n]["food_groups"]) & {"meat", "fish", "egg"} for n in got)
    assert not [u for u in pkt.stored_ids() if u.startswith("food:")]


@needs_db
async def test_no_food_figures_in_supportive_mode(db, loaded):
    uid = await make_user(db)
    assert food_names(await packet(db, uid, text="rajma"))
    assert not food_names(await packet(db, uid, text="rajma", entering_supportive=True))
    async with user_tx(db.api, uid) as c:
        await c.execute("UPDATE users SET nutrition_mode = 'supportive' WHERE id = $1", uid)
    assert not food_names(await packet(db, uid, text="rajma"))


@needs_db
@pytest.mark.parametrize("kind,suggested", [("condition", False), ("pregnancy", False), ("medication_flag", False), ("injury", True)])
async def test_no_suggestions_while_a_medical_constraint_is_active(db, loaded, kind, suggested):
    uid = await make_user(db)
    async with user_tx(db.api, uid) as c:
        await c.execute("INSERT INTO health_constraints (user_id, constraint_type, description_enc, status, capture_method) "
                        "VALUES ($1, $2, 'x', 'active', 'form')", uid, kind)
    assert bool(food_names(await packet(db, uid, text="what should I eat?"))) is suggested


@needs_db
async def test_logging_a_meal_brings_only_the_foods_named(db, loaded):
    uid = await make_user(db)
    assert food_names(await packet(db, uid, ["log_meal"], "had 2 eggs")) == {"Egg, whole, boiled"}
    assert not food_names(await packet(db, uid, ["general"], "had 2 eggs"))


@needs_db
async def test_a_chat_turn_can_state_a_food_value(db, redis, settings, loaded):
    uid = await make_user(db)

    def composer(messages, schema):
        r = grounded_composer(messages, schema)
        items = json.loads(messages[-1]["content"])["context_packet"]["items"]
        rajma = next(i for i in items if i["kind"] == "FOOD" and i["value"]["food"] == "Rajma, boiled")
        return {**r, "message_markdown": r["message_markdown"] + " Boiled rajma has about 8.7 g of protein per 100 g.",
                "claims": r["claims"] + [{"text": "8.7 g", "ref": rajma["id"]}, {"text": "100 g", "ref": rajma["id"]}]}
    deps = Deps(db=db, redis=redis, provider=ScriptedProvider(fast=[extraction(["nutrition_question"])], reasoning=composer),
                status=StatusBus(redis), settings=settings)
    out = await run_chat_turn(deps, uid, "How much protein is in rajma?", "k1")
    await assert_validated(db, uid, out)
    assert "8.7 g" in out["message_markdown"]
