"""Chat and "based on" show a started target only as the plan screen does (decided 22 Dec 2026): after a pregnancy, a new
condition or a PAR-Q+ yes the figures are hidden, and the coach never says they were not set up."""
from __future__ import annotations

import json
from datetime import date

import pytest

from app.db import user_tx
from app.domain.assessment import REVIEW_NOTE
from app.domain.validate import PacketView, validate
from app.llm.prompts import COACH_SYSTEM_PROMPT
from app.llm.provider import ScriptedProvider
from app.main import app
from app.pipeline.orchestrator import run_chat_turn
from app.pipeline.plan_facts import shown_part
from app.pipeline.retrieve import build_packet

from .conftest import make_user, needs_db
from .test_assessment import _onboard
from .test_pipeline import extraction, fact
from .test_plan import _constraint
from . import test_start_plan
from .test_start_plan import START, A, T, U

ENERGY = {"bmr", "tdee_formula"}
client = test_start_plan.client          # the fixture


# ---------- S8 check 21, no database ----------
def view(hidden="all", **kw):
    items = {"f_1": {"id": "f_1", "kind": "FACT", "type": "constraint", "value": {"type": "pregnancy"}},
             "n_1": {"id": "n_1", "kind": "FOOD", "type": "food_reference",
                     "value": {"name": "paneer", "per_g": 100, "protein_g": 18, "kcal": 265}},
             "r_1": {"id": "r_1", "kind": "REC", "type": "nutrition_target", "value": {"kcal": 1750}}}
    return PacketView(items=items, alias_map={k: k for k in items}, decisions=[], targets_hidden=hidden,
                      hidden_kcal={1750.0, 2058.0} if hidden == "all" else set(), **kw)


def hidden(text, pv=None, claims=()):
    r = validate({"message_markdown": text, "decisions": [], "recommendations": [], "next_action": {"type": "x", "label": "Ok"},
                  "question": None, "claims": [{"text": t, "ref": ref} for t, ref in claims]}, pv or view())
    return [v for v in r.violations if v.startswith("TARGET_HIDDEN")]


@pytest.mark.parametrize("text", [
    "Your target is 1,750 kcal.", "Stay on 1,750 for now.", "You were on 1750 before.", "Don't eat only 1750 calories.",
    "Your body uses about 2,058 a day.", "Aim for 135 g of protein.", "Aim for 100 g of protein a day.",
    "About 1.9 g per kg of protein is fine.", "Eat 2,100 kcal.", "Your **1,750** kcal target is paused.",
    "Your maintenance is around 2,200.", "Keep 190 g carbs and 50 g fat.", "A 300 kcal deficit is too much."])
def test_a_figure_to_eat_is_rejected_while_the_target_is_hidden(text):
    assert hidden(text) and not hidden(text, view(None))


def test_a_number_the_user_typed_does_not_pass_by_citing_an_item_without_numbers():
    """What check 2 alone lets through: the reason for check 21."""
    text, claims = "You can stay on 1,750 kcal.", [("1,750 kcal", "f_1")]
    assert hidden(text, claims=claims)
    r = validate({"message_markdown": text, "decisions": [], "recommendations": [], "question": None,
                  "next_action": {"type": "x", "label": "Ok"}, "claims": [{"text": "1,750 kcal", "ref": "f_1"}]}, view(None))
    assert r.ok


@pytest.mark.parametrize("text", [
    "I'm not showing food targets, because your health information needs checking first. Please ask your doctor.",
    "Paneer has about 18 g of protein per 100 g.", "100 g of paneer has about 265 kcal.", "You walked 1,750 steps.",
    "Your weight is down about 0.4 kg per week.", "You trained for 45 minutes.", "Have 200 g of curd with lunch."])
def test_food_values_and_other_numbers_still_pass(text):
    assert not hidden(text)


def test_with_only_the_macros_hidden_the_calories_stay():
    pv = view("macros")
    assert not hidden("Your target is 1,750 kcal.", pv, [("1,750 kcal", "r_1")])
    assert not hidden("Paneer has about 18 g of protein.", pv)
    for text in ("Your target is 1,750 kcal with 135 g of protein.", "Aim for 100 g of protein a day.", "Keep fat at 50 g."):
        assert hidden(text, pv)


def test_every_visible_text_is_read():
    r = validate({"message_markdown": "Ask your doctor.", "decisions": [], "claims": [], "question": "Can you hold 1,750?",
                  "recommendations": [], "next_action": {"type": "x", "label": "Eat 1,750 kcal"}}, view())
    assert len([v for v in r.violations if v.startswith("TARGET_HIDDEN")]) >= 2


def test_the_prompt_says_paused_and_never_not_set_up():
    rule = COACH_SYSTEM_PROMPT[COACH_SYSTEM_PROMPT.index("\n15. "):COACH_SYSTEM_PROMPT.index("\n16. ")]
    assert 'targets_hidden is "all"' in rule and "paused" in rule and "Never say they are not set up" in rule and '"macros"' in rule


# ---------- chat, the plan screen and "based on" together ----------
@pytest.fixture
def user(db, client):
    async def make(start=True, **kw):
        uid = await make_user(db, birth=date(date.today().year - 35, 1, 1))
        u = U(db, client, uid)
        await _onboard(client, u.h, **kw)
        await u.propose()
        if start:
            await u.post(START, u.ids())
        return u
    return make


async def packet(u, *intents):
    async with user_tx(u.db.engine, u.uid) as c:
        return await build_packet(c, u.uid, list(intents) or ["nutrition_question"], date.today())


async def seen(u):
    """What chat gets, after checking that the plan screen says the same: (targets_hidden, target, estimate types)."""
    pkt, a = await packet(u), await u.get(A)
    target = next((i["value"] for i in pkt.items if i["type"] == "nutrition_target"), None)
    energy = {i["type"] for i in pkt.items} & ENERGY
    shown = a["targets"] and {k: v for k, v in a["targets"]["value"].items() if k in ("kcal", "protein_g", "fat_g", "carbs_g")
                              and v is not None}
    assert target == shown and energy == {k for k, e in (("bmr", "bmr"), ("tdee_formula", "tdee")) if a["estimates"][e]}
    if pkt.user.get("targets_hidden") == "all":
        text = json.dumps(pkt.for_model())
        assert str(u.targets["value"]["kcal"]) not in text and a["notes"] == [REVIEW_NOTE]
        assert pkt.view().hidden_kcal >= {float(u.targets["value"]["kcal"])} and pkt.view().kcal_floor > 1200
    return pkt.user.get("targets_hidden"), target, energy


async def items(u, *ids):
    got = await u.get(f"/api/v1/memory/items?ids={','.join(str(i) for i in ids)}")
    return {x["id"]: x for x in got["items"]}


@needs_db
async def test_a_new_weight_hides_nothing(user):
    u = await user()
    full = {k: v for k, v in u.targets["value"].items() if k in ("kcal", "protein_g", "fat_g", "carbs_g")}
    assert await seen(u) == (None, full, ENERGY)
    await u.weigh(95)
    assert await seen(u) == (None, full, ENERGY)
    [item] = (await items(u, u.targets["ref"])).values()
    assert not item["withheld"] and item["values"]["protein_g"] == full["protein_g"]


@needs_db
@pytest.mark.parametrize("kind", ["pregnancy", "parq_positive", "condition", "medication_flag"])
async def test_a_health_change_hides_a_fat_loss_target_everywhere(user, kind):
    u = await user()
    rec = await u.one("SELECT id, based_on FROM recommendations WHERE nutrition_target_id IS NOT NULL")
    est = await u.one("SELECT id FROM estimates WHERE estimate_type = 'tdee_formula'")
    await _constraint(u.db, u.uid, kind)
    assert await seen(u) == ("all", None, set())
    got = await items(u, u.targets["ref"], rec["id"], est["id"], rec["based_on"][0], u.plan["ref"])
    assert [got[str(i)]["withheld"] for i in (u.targets["ref"], rec["id"], est["id"], rec["based_on"][0], u.plan["ref"])] == [
        True, True, True, False, False]
    assert got[str(u.targets["ref"])]["values"] is None
    async with user_tx(u.db.api, u.uid) as c:                              # resolved: it comes back by itself
        await c.execute("UPDATE health_constraints SET voided_at = now() WHERE constraint_type <> 'parq_positive'")
    if kind != "parq_positive":
        assert (await seen(u))[0] is None


@needs_db
async def test_a_condition_with_calories_that_still_fit_hides_the_macros(user):
    u = await user(goal="general_fitness")
    rec = await u.one("SELECT id FROM recommendations WHERE nutrition_target_id IS NOT NULL")
    await _constraint(u.db, u.uid, "condition")
    assert await seen(u) == ("macros", {"kcal": u.targets["value"]["kcal"]}, ENERGY)
    got = await items(u, u.targets["ref"], rec["id"])
    v = got[str(u.targets["ref"])]["values"]
    assert (v["kcal"], v["protein_g"], v["fat_g"], v["carbs_g"]) == (u.targets["value"]["kcal"], None, None, None)
    assert "rotein" not in v["rationale"] and got[str(rec["id"])]["withheld"]


@needs_db
async def test_a_missing_fact_or_link_hides_it_and_no_target_is_not_hidden(user, owner):
    u = await user()
    async with user_tx(u.db.api, u.uid) as c:
        await c.execute("UPDATE goals SET voided_at = now()")
    assert await seen(u) == ("all", None, set())
    u = await user()
    async with owner.transaction():
        await owner.execute("SET LOCAL session_replication_role = replica")
        await owner.execute("UPDATE recommendations SET nutrition_target_id = NULL WHERE user_id = $1", u.uid)
    pkt = await packet(u)
    assert pkt.user["targets_hidden"] == "all" and not {i["type"] for i in pkt.items} & {"nutrition_target", *ENERGY}
    u = await user(start=False)                                             # only proposed: "not set up yet" is right
    await _constraint(u.db, u.uid, "pregnancy")
    assert "targets_hidden" not in (await packet(u)).user
    u = await user()
    await u.supportive()                                                    # rule 14 speaks in this mode, not rule 15
    pkt = await packet(u)
    assert "targets_hidden" not in pkt.user and not {i["type"] for i in pkt.items} & {"nutrition_target", *ENERGY}


def test_nothing_known_means_not_shown():
    from app.pipeline.plan_facts import PlanFacts
    assert shown_part(PlanFacts(5, None, ["goal"], {}, False), 9000, {"max_deficit": 0.25}) == "none"
    assert shown_part(PlanFacts(5, None, [], {}, True), 9000, {"max_deficit": 0.25}) == "none"


@needs_db
async def test_todays_session_is_not_named_in_pregnancy(user, owner):
    u = await user()
    async with owner.transaction():                                         # a session every weekday, whatever today is
        await owner.execute("SET LOCAL session_replication_role = replica")
        await owner.execute("UPDATE plan_sessions SET day_of_week = $2 WHERE id = (SELECT id FROM plan_sessions WHERE plan_id = "
                            "$1::uuid ORDER BY day_of_week = $2 DESC LIMIT 1)", u.plan["ref"], date.today().isoweekday())
    named = lambda pkt: [i for i in pkt.items if i["type"] == "planned_session"]          # noqa: E731
    assert len(named(await packet(u, "general"))) == 1
    await _constraint(u.db, u.uid, "condition")
    assert len(named(await packet(u, "general"))) == 1                      # the plan screen still shows the week
    await _constraint(u.db, u.uid, "pregnancy")
    assert not named(await packet(u, "general")) and (await u.get(T))["state"] == "pregnancy"


@needs_db
async def test_a_pregnancy_told_with_the_question_hides_the_target_in_that_reply(user, settings):
    """The whole turn: the draft that repeats the user's number is rejected, the one that says ask your doctor is sent."""
    u = await user()
    kcal, packets = u.targets["value"]["kcal"], []

    def compose(messages, schema):
        pkt = json.loads(messages[-1]["content"])["context_packet"]
        packets.append(pkt)
        ref = next(i["id"] for i in pkt["items"] if i["type"] == "constraint")
        first = len(packets) == 1
        return {"message_markdown": f"You can stay on {kcal} kcal." if first else
                "Your food targets are paused. Please ask your doctor what is right for you.",
                "decisions": [{"domain": d["domain"], "decision": d["decision"]} for d in pkt["decisions"]], "recommendations": [],
                "claims": [{"text": f"{kcal} kcal", "ref": ref}] if first else [], "question": None,
                "next_action": {"type": "ask", "label": "Ask your doctor"}}

    text = f"I'm pregnant, should I stay on {kcal} kcal?"
    p = ScriptedProvider(fast=[extraction(["nutrition_question"], [
        fact("health_constraints", {"constraint_type": "pregnancy", "description": "pregnant"}, "I'm pregnant")])], reasoning=compose)
    deps = app.state.deps
    deps.provider = p
    out = await run_chat_turn(deps, u.uid, text, "k-1")
    assert [k["user"].get("targets_hidden") for k in packets] == ["all", "all"]
    assert out["message_markdown"].startswith("Your food targets are paused")
    ev = await u.one("SELECT validator_result FROM coaching_events WHERE id = $1::uuid", out["event_id"])
    assert ev["validator_result"]["attempt_violations"][0] == [f"TARGET_HIDDEN: '{kcal} kcal'", f"TARGET_HIDDEN: '{kcal}'"]
