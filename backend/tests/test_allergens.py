"""S8 check 15: no text the user reads offers a food they are allergic to or avoid."""
from __future__ import annotations

import json
from datetime import date

import pytest

from app.db import user_tx
from app.domain import allergens, foods
from app.domain.validate import validate
from app.llm.provider import ScriptedProvider
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.pipeline.retrieve import build_packet
from app.status import StatusBus

from .conftest import make_user, needs_db
from .test_domain import _pv, _resp
from .test_foods import ROWS, add_rule
from .test_pipeline import extraction, grounded_composer


def hits(text, *allergies, avoided=()):
    return {w for w, _ in allergens.offered(text, allergies, avoided)}


@pytest.mark.parametrize("allergy,text,found", [
    ("milk", "Add paneer or a bowl of curd at lunch.", {"paneer", "curd"}),
    ("lactose", "A glass of chaas after training helps.", {"chaas"}),
    ("dairy products", "Try lassi.", {"lassi"}),
    ("doodh", "Have kheer.", {"kheer"}),
    ("peanuts", "A handful of nuts or peanut chutney works.", {"nuts", "peanut"}),
    ("moongphali", "Try chikki.", {"chikki"}),
    ("moongfali", "Try roasted peanuts as a snack.", {"peanuts"}),          # spellings a form invites (1.7.0)
    ("mungphali", "Groundnut chutney with idli.", {"groundnut"}),
    ("moongphalli", "A spoon of peanut butter.", {"peanut"}),
    ("singdana", "Add peanuts to the poha.", {"peanuts"}),
    ("badaam", "A handful of almonds.", {"almonds"}),
    ("kaaju", "Cashew curry tonight.", {"cashew"}),
    ("sea food", "Grilled prawns or rohu.", {"prawns", "rohu"}),
    ("nuts", "Add almonds and peanuts.", {"almonds", "peanuts"}),
    ("tree nuts", "Have kaju.", {"kaju"}),
    ("eggs", "Two boiled eggs or an omelette.", {"eggs", "omelette"}),
    ("wheat", "Two rotis with dal.", {"rotis"}),
    ("gluten", "Oats or a paratha.", {"oats", "paratha"}),
    ("shellfish", "Grilled prawns.", {"prawns"}),
    ("seafood", "Rohu curry or jhinga.", {"rohu", "jhinga"}),
    ("soy", "Tofu bhurji or soya chunks.", {"tofu", "soya"}),
    ("sesame", "Sprinkle til on top.", {"til"}),
    ("chana", "Besan chilla.", {"besan", "chilla"}),
    ("kiwi", "Add a kiwi.", {"kiwi"}),                                    # not in any family: its own name
    ("strawberries", "Add a strawberry.", {"strawberry"}),
    ("milk", "**Paneer** tikka", {"paneer"}),
])
def test_an_offered_allergen_is_found(allergy, text, found):
    assert hits(text, allergy) == found


@pytest.mark.parametrize("allergy,text", [
    ("milk", "Avoid paneer and have tofu."),
    ("milk", "Because you can't have milk, curd or paneer, use tofu."),
    ("milk", "Your lactose intolerance makes tofu a better pick."),
    ("milk", "Soya paneer, almond milk and peanut butter are fine."),
    ("milk", "This meal has no dairy."),
    ("milk", "You logged paneer at lunch."),
    ("peanuts", "Make the chutney without peanuts."),
    ("peanuts", "Given your peanut allergy, choose roasted chana."),
    ("peanuts", "Use a nut-free chutney."),
    ("peanuts", "Coconut chutney and doughnuts."),
    ("gluten", "Jowar roti and gluten-free bread are options."),
    ("eggs", "An eggless cake and a veggie wrap."),
    ("rice", "The price is fair."),
    ("tree nuts", "Have peanuts."),
    ("peanuts", "Check the label for peanuts."),
    ("peanuts", "Ask the mess whether the chutney contains peanuts."),
    ("gluten", "Besan chilla, not roti."),
    ("milk", "Use tofu in place of paneer."),
    ("milk", "Milk does not suit you, so use soy milk."),
])
def test_a_food_kept_away_or_absent_is_not_flagged(allergy, text):
    assert hits(text, allergy) == set()


@pytest.mark.parametrize("text", [
    "Avoid sugar and have paneer.", "Swap the rice for paneer.", "Replace rice with paneer.", "No worries, paneer is fine.",
    "Instead of rice, have paneer.", "Avoid fried snacks, curd is better.", "Why not paneer?", "Don't forget the paneer.",
    "Avoid oil. Paneer is fine.", "Not only dal but paneer too.", "You had rice, so add paneer.", "Check the label for salt and have paneer.", "If it has rice, paneer is good with it.", "No need to skip dinner: paneer works.",
])
def test_a_nearby_no_does_not_excuse_an_offer(text):
    assert hits(text, "milk")


def test_a_weight_is_not_a_food():
    assert hits("About 9 grams of protein per 100 gram.", "gram") == set()
    assert hits("Try besan.", "gram") == {"besan"}


def test_an_avoided_food_is_matched_by_name_only():
    assert hits("Add paneer.", avoided=["milk"]) == set()
    assert hits("Add milk.", avoided=["milk"]) == {"milk"}


@pytest.mark.parametrize("allergy", ["milk", "eggs", "fish", "shellfish", "peanuts", "nuts", "gluten", "soy", "sesame"])
def test_the_word_lists_cover_the_food_table(allergy):
    """A food the table withholds for an allergy is also caught by name when the model writes it itself."""
    for r in ROWS:
        if r["kind"] == "ingredient" and not foods.allowed(r, [], [allergy], medical=True):
            for name in r["aliases"]:
                if allergy == "milk" and name.startswith("soy"):            # no milk in it; the table is stricter
                    continue
                assert hits(f"Have {name} today.", allergy), (allergy, r["name"], name)


def test_every_text_field_is_checked():
    pv = _pv(excluded_foods={"milk"}, allergies={"milk"})
    assert validate(_resp(), pv).ok
    base = _resp()
    rec = {**base["recommendations"][0], "rationale": "paneer helps"}
    for change in ({"message_markdown": base["message_markdown"] + " Add paneer."}, {"question": "Shall I add curd?"},
                   {"next_action": {"label": "Log your lassi", "type": "log"}}, {"recommendations": [rec]}):
        found = validate(_resp(**change), pv).violations
        assert any(v.startswith("EXCLUDED_FOOD_IN_TEXT") for v in found), change
    assert "EXCLUDED_FOOD: paneer" in validate(_resp(recommendations=[{**base["recommendations"][0], "payload": {"foods": ["paneer"]}}]), pv).violations


# ---------- pipeline ----------

def _turn(db, redis, settings, composer):
    return Deps(db=db, redis=redis, provider=ScriptedProvider(fast=[extraction(["nutrition_question"])], reasoning=composer),
                status=StatusBus(redis), settings=settings)


@needs_db
async def test_allergies_reach_the_validator(db):
    uid = await make_user(db)
    await add_rule(db, uid, "allergy", {"foods": ["milk", "sesame"]}, "medical")
    await add_rule(db, uid, "exclude_food", {"food": "brinjal"})
    async with user_tx(db.engine, uid) as c:
        view = (await build_packet(c, uid, ["general"], date(2026, 12, 19))).view()
    assert view.allergies == {"milk", "sesame"} and view.excluded_foods == {"milk", "sesame", "brinjal"}


@needs_db
async def test_an_allergen_is_repaired_before_the_user_sees_it(db, redis, settings):
    uid, sent = await make_user(db), []
    await add_rule(db, uid, "allergy", {"food": "milk"}, "medical")

    def composer(messages, schema):
        r = grounded_composer(messages, schema)
        sent.append(messages[-1]["content"])
        return {**r, "message_markdown": r["message_markdown"] + " Add paneer at lunch."} if len(sent) == 1 else r
    out = await run_chat_turn(_turn(db, redis, settings, composer), uid, "What should I eat?", "k1")
    assert len(sent) == 2 and "EXCLUDED_FOOD_IN_TEXT" in sent[1] and "cannot tolerate" in sent[1]
    assert "paneer" not in json.dumps(out).lower()


@needs_db
async def test_a_model_that_insists_gets_the_template_instead(db, redis, settings):
    uid = await make_user(db)
    await add_rule(db, uid, "allergy", {"food": "milk"}, "medical")

    def composer(messages, schema):
        r = grounded_composer(messages, schema)
        return {**r, "message_markdown": r["message_markdown"] + " Add paneer at lunch."}
    out = await run_chat_turn(_turn(db, redis, settings, composer), uid, "What should I eat?", "k1")
    assert "paneer" not in json.dumps(out).lower()
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT fallback_used FROM coaching_events WHERE user_id = $1", uid)
