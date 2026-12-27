"""The day's food total (meal logger slice 2, decided 22 Dec 2026): ranges, what is not counted, what is left of today's target as
the plan screen shows it, and no figure at all in supportive mode. No model is called and nothing is stored."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

import pytest

from app.domain import assessment, meals
from app.domain import nutrition_day as nd
from app.domain.nutrition_day import Range
from app.domain.validate import supportive_numbers

from . import test_meal_logger as ml
from . import test_targets_hidden as th
from .conftest import needs_db
from .test_meal_logger import FOOD, LOGS, N, TZ, chat_meal, ids, meal, put, q
from .test_plan import _constraint, _hold
from .test_start_plan import A
from .test_workout_logger import now

client = ml.client                   # the fixtures
cipher = ml.cipher
loaded = ml.loaded
planned = th.user
DAY = f"{N}/day"
FIGURE_KEYS = ("estimated", "remaining", "target_state", "uncounted", "notes", "kcal", "protein_g", "carbs_g", "fat_g")
JUDGING = re.compile(r"exceed|too much|over (?:your|the|budget|target|limit)|limit|warning|careful|bad|fail|blew|cheat|should|must|!|sorry|"
                     r"unfortunately|excess|only|cut|skip|burn", re.I)


# ---------- ranges, no database ----------
@pytest.mark.parametrize("unit, assumed, kind, pct", [
    ("g", False, "ingredient", 10), ("portion", False, "ingredient", 20), ("g", True, "ingredient", 30), ("portion", True, "ingredient", 30),
    ("g", False, "dish", 30), ("portion", False, "dish", 30), ("portion", True, "dish", 30)])
def test_how_far_an_estimate_may_be_off(unit, assumed, kind, pct):
    assert nd.range_pct(unit, assumed, kind) == pct


def eaten(name, grams, unit="g", assumed=False):
    return {"per_100g": FOOD[name]["per_100g"], "kind": FOOD[name]["kind"], "grams": grams, "unit": unit, "assumed": assumed}


def test_a_total_adds_values_lows_and_highs():
    paneer, roti = FOOD["Paneer"]["per_100g"], FOOD["Roti (chapati), whole wheat"]["per_100g"]
    got = nd.total([eaten("Paneer", 50), eaten("Roti (chapati), whole wheat", 80, "portion")])
    for n in nd.NUTRIENTS:
        a, b = paneer[n] * .5, roti[n] * .8
        assert (got[n].value, got[n].low, got[n].high) == pytest.approx((a + b, a * .9 + b * .8, a * 1.1 + b * 1.2))
    assert nd.total([]) == {n: Range(0, 0, 0) for n in nd.NUTRIENTS}


def test_every_food_has_every_value_that_is_added():
    assert all(isinstance(r["per_100g"].get(n), (int, float)) for r in FOOD.values() for n in nd.NUTRIENTS)
    assert set(nd.RULES["range_pct"]) == {"g", "portion", "assumed", "dish"} and {r["kind"] for r in FOOD.values()} == {"ingredient", "dish"}


def test_a_range_is_rounded_outwards():
    assert nd.shown(Range(100.4, 90.9, 110.1)) == {"value": 100, "low": 90, "high": 111}
    assert nd.shown(Range(100, 89.9999999999, 110.0000000001)) == {"value": 100, "low": 90, "high": 110}


# ---------- what is left ----------
@pytest.mark.parametrize("nutrient, target, r, partial, want", [
    ("kcal", 2000, Range(700, 600, 800), False, (1300, 1200, 1400, "About 1,300 kcal left")),
    ("kcal", 2000, Range(700, 600, 800), True, (None, None, 1400, "Up to about 1,400 kcal left")),
    ("kcal", 2000, Range(2150, 1900, 2400), False, (-150, -400, 100, "About 150 kcal above today's target")),
    ("kcal", 2000, Range(2150, 1900, 2400), True, (None, None, 100, "Up to about 100 kcal left")),
    ("kcal", 2000, Range(2500, 2200, 2800), True, (None, None, -200, "At least about 200 kcal above today's target")),
    ("kcal", 2000, Range(2000, 1800, 2200), False, (0, -200, 200, "Around today's target")),
    ("protein_g", 100, Range(60, 54, 66), False, (40, 34, 46, "About 40 g of protein left")),
    ("protein_g", 100, Range(100, 90, 110), False, (0, -10, 10, "Around today's target for protein")),
    ("fat_g", 50, Range(62, 55, 70), False, (-12, -20, -5, "About 12 g of fat above today's target"))])
def test_what_is_left_in_figures_and_words(nutrient, target, r, partial, want):
    got = nd.left(nutrient, target, r, partial)
    assert (got["value"], got["low"], got["high"], got["text"]) == want


def test_no_wording_blames_or_alarms():
    texts = [nd.left(n, 100, Range(v, v * .8, v * 1.2), p)["text"] for n in nd.NUTRIENTS for v in (0, 50, 100, 130, 900) for p in (True, False)]
    for t in (*texts, nd.OIL_NOTE, nd.PARTIAL_NOTE, nd.UNCOUNTED_NOTE, nd.EMPTY_NOTE):
        assert not JUDGING.search(t) and "missed" not in t, t


@pytest.mark.parametrize("text, kept", [("2 rotis and dal", True), ("100 g paneer", True), ("250 ml milk", True), ("500 kcal shake", False),
                                        ("shake with 20 g protein", False), ("had 1200 today", False), ("1,200 so far", False), (None, True)])
def test_a_users_own_figure_is_left_out_whole(text, kept):
    assert nd.without_figures(text, "x") == (text if kept else "x")


# ---------- over the API ----------
@pytest.fixture
def user(planned, loaded):
    return planned


async def day(u, on=None):
    r = await u.client.get(DAY + (f"?date={on}" if on else ""), headers=u.h)
    assert r.status_code == 200, r.text
    return r.json()


async def lunch(u, *items, **kw):
    return (await put(u, meal(*items, **{"eaten_at": now(), **kw})))[0]


async def roti(u, n=2, **kw):
    return {"food_id": (await ids(u))["Roti (chapati), whole wheat"], "quantity": n, "unit": "portion", **kw}


async def paneer(u, g=100, **kw):
    return {"food_id": (await ids(u))["Paneer"], "quantity": g, "unit": "g", **kw}


def said(x, n, key=None):
    """Where the number n is given, as a value or in a text. Random ids and clock times are left out: they can hold any digits."""
    if isinstance(x, dict):
        return [hit for k, v in x.items() for hit in said(v, n, k)]
    if isinstance(x, list):
        return [hit for v in x for hit in said(v, n, key)]
    if key in ("ref", "meal_ref", "based_on", "eaten_at"):
        return []
    return [(key, x)] if x == n or isinstance(x, str) and re.search(rf"(?<!\d){n}(?!\d)", x.replace(",", "")) else []


def test_the_leak_check_finds_a_figure_and_ignores_ids():
    leak = {"remaining": {"kcal": {"target": 1700}}, "notes": ["About 1,700 kcal left"]}
    assert len(said(leak, 1700)) == 2 and not said({"meals": [{"ref": "a1700b", "eaten_at": "10:00:00.170012"}], "estimated": {"kcal": 700}}, 1700)


def none_shown(got):
    """No field for a figure anywhere, and no calorie or macro figure in any text."""
    def walk(x):
        if isinstance(x, dict):
            assert not set(x) & set(FIGURE_KEYS), x
            [walk(v) for v in x.values()]
        elif isinstance(x, list):
            [walk(v) for v in x]
        elif isinstance(x, str):
            assert not supportive_numbers(x) and "calorie" not in x.lower() and "target" not in x.lower(), x
    walk(got)
    return got


@needs_db
async def test_the_whole_answer_for_a_normal_day(user):
    u = await user()
    mid = await lunch(u, await roti(u), await paneer(u, assumed=True))
    got = await day(u)
    r, p, t = FOOD["Roti (chapati), whole wheat"]["per_100g"]["kcal"] * .8, FOOD["Paneer"]["per_100g"]["kcal"], u.targets["value"]
    assert set(got) == {"date", "meals", "estimated", "uncounted", "target_state", "remaining", "notes"}
    m = got["meals"][0]
    assert (m["kind"], m["ref"], m["meal_slot"]) == ("FACT", mid, "lunch")
    assert [(f["name"], f["quantity"], f["grams"], f["quantity_provenance"]) for f in m["foods"]] == [
        ("Roti (chapati), whole wheat", 2, 80, "user_fact"), ("Paneer", 100, 100, "estimate")]
    e = got["estimated"]
    assert (e["kind"], e["partial"], e["based_on"]) == ("EST", False, [f["ref"] for f in m["foods"]])
    want = nd.shown(Range(r + p, r * .8 + p * .7, r * 1.2 + p * 1.3))
    assert e["kcal"] == want and e["kcal"]["low"] < e["kcal"]["value"] < e["kcal"]["high"]
    left = got["remaining"]
    assert (got["target_state"], left["kind"], left["ref"]) == ("all", "REC", u.targets["ref"])
    assert set(left) == {"kind", "ref", "set_by", *nd.NUTRIENTS} and left["set_by"] == "coach"
    for n in nd.NUTRIENTS:
        assert left[n]["target"] == t[n] and abs(left[n]["value"] - (t[n] - e[n]["value"])) <= 1
    assert got["uncounted"] == [] and got["notes"] == [nd.OIL_NOTE]
    seen = await u.get(f"/api/v1/memory/items?ids={','.join([mid, left['ref'], *e['based_on']])}")
    assert seen["missing"] == []                                                        # every ref resolves


@needs_db
async def test_nothing_is_stored_and_an_edit_shows_at_once(user):
    u = await user()
    before = await q(u, "SELECT (SELECT count(*) FROM estimates), (SELECT count(*) FROM coaching_events)")
    mid = await lunch(u, await paneer(u, 100))
    first = (await day(u))["estimated"]["kcal"]["value"]
    new = await lunch(u, await paneer(u, 200), replaces_id=mid)
    assert (await day(u))["estimated"]["kcal"]["value"] == pytest.approx(first * 2, abs=1)
    await u.client.delete(f"{LOGS}/{new}", headers=u.h)
    empty = await day(u)
    assert (empty["meals"], empty["estimated"], empty["notes"]) == ([], None, [nd.EMPTY_NOTE])
    assert empty["remaining"]["kcal"]["value"] == u.targets["value"]["kcal"]            # nothing logged: the whole target
    assert await q(u, "SELECT (SELECT count(*) FROM estimates), (SELECT count(*) FROM coaching_events)") == before


@needs_db
async def test_uncounted_foods_and_chat_meals_make_the_total_partial(user):
    u = await user()
    told = await chat_meal(u, "ate dosa at a wedding")
    mid = await lunch(u, await paneer(u), {"name": "aloo gobi", "quantity": 100, "unit": "g"})
    got = await day(u)
    assert [(x["type"], x["name"]) for x in got["uncounted"]] == [("meal", "ate dosa at a wedding"), ("food", "aloo gobi")]
    assert got["uncounted"][0]["ref"] == told and got["uncounted"][1]["meal_ref"] == mid and all(x["why"] for x in got["uncounted"])
    assert got["estimated"]["partial"] is True and len(got["estimated"]["based_on"]) == 1
    left = got["remaining"]["kcal"]
    low = got["estimated"]["kcal"]["low"]
    assert (left["value"], left["low"]) == (None, None) and abs(left["high"] - (left["target"] - low)) <= 1
    assert left["text"] == f"Up to about {left['high']:,} kcal left" and got["notes"] == [nd.PARTIAL_NOTE, nd.OIL_NOTE]


@needs_db
@pytest.mark.parametrize("chat", [True, False])
async def test_a_day_with_nothing_countable_has_no_total_and_never_a_zero(user, chat):
    u = await user()
    await (chat_meal(u) if chat else lunch(u, {"name": "poha"}))
    got = await day(u)
    assert (got["estimated"], got["remaining"], got["target_state"]) == (None, None, "all")
    assert len(got["uncounted"]) == 1 and got["notes"] == [nd.UNCOUNTED_NOTE]


@needs_db
async def test_going_over_is_said_plainly(user):
    u = await user()
    await lunch(u, await paneer(u, 2000))
    got = await day(u)
    k = got["remaining"]["kcal"]
    assert k["value"] < 0 and k["text"] == f"About {-k['value']:,} kcal above today's target"
    assert not any(JUDGING.search(got["remaining"][n]["text"]) for n in nd.NUTRIENTS) and got["notes"] == [nd.OIL_NOTE]


# ---------- the target, as the plan screen shows it ----------
@needs_db
@pytest.mark.parametrize("kind", ["condition", "medication_flag", "pregnancy"])
async def test_a_medical_constraint_leaves_calories_only(user, kind):
    u = await user(goal="general_fitness")
    await _constraint(u.db, u.uid, kind)
    await lunch(u, await paneer(u))
    got = await day(u)
    screen = (await u.get(A))["targets"]["value"]
    assert got["target_state"] == "calories_only" and set(got["remaining"]) == {"kind", "ref", "set_by", "kcal"}
    assert got["remaining"]["kcal"]["target"] == screen["kcal"] and screen.get("protein_g") is None
    assert "protein" not in json.dumps(got["remaining"]) and assessment.MEDICAL_NOTE in got["notes"]
    assert got["estimated"]["protein_g"]["value"] > 0                                   # what was eaten is still the user's own


@needs_db
@pytest.mark.parametrize("kind", ["condition", "pregnancy", "parq_positive"])
async def test_a_paused_target_gives_totals_only(user, kind):
    u = await user()                                                                    # fat loss: the deficit no longer fits
    await _constraint(u.db, u.uid, kind)
    await lunch(u, await paneer(u))
    got = await day(u)
    assert (await u.get(A))["targets"] is None
    assert (got["target_state"], got["remaining"]) == ("paused", None) and got["estimated"]["kcal"]["value"] > 0
    assert assessment.REVIEW_NOTE in got["notes"] and not said(got, u.targets["value"]["kcal"])


@needs_db
async def test_a_maintenance_target_is_not_paused_by_a_pregnancy_told_later(user):
    """Found 23 Dec: it was rounded down to a few kcal under the TDEE estimate, and pregnancy allows no deficit at all."""
    u = await user(goal="general_fitness")
    tdee = (await u.one("SELECT value FROM estimates WHERE estimate_type = 'tdee_formula'"))["value"]
    assert tdee <= u.targets["value"]["kcal"] < tdee + 50 and tdee % 50 < 25             # it used to round down here
    await _constraint(u.db, u.uid, "pregnancy")
    got = await day(u)
    assert got["target_state"] == "calories_only" and set(got["remaining"]) == {"kind", "ref", "set_by", "kcal"}
    assert (await u.get(A))["targets"]["value"]["kcal"] == u.targets["value"]["kcal"]


@needs_db
async def test_an_unstarted_target_is_not_used(user):
    u = await user(start=False)
    await lunch(u, await paneer(u))
    got = await day(u)
    assert (got["target_state"], got["remaining"]) == ("not_started", None) and got["estimated"]["kcal"]["value"] > 0


@needs_db
async def test_another_day_has_totals_only(user):
    u = await user()
    when = datetime.now(TZ) - timedelta(days=2)
    await lunch(u, await paneer(u), eaten_at=when.isoformat())
    past, today, ahead = await day(u, when.date()), await day(u, datetime.now(TZ).date()), await day(u, when.date() + timedelta(days=9))
    assert (past["target_state"], past["remaining"], past["date"]) == ("not_today", None, str(when.date()))
    assert past["estimated"]["kcal"]["value"] > 0 and today["target_state"] == "all" and today["meals"] == []
    assert (ahead["remaining"], ahead["estimated"], ahead["meals"]) == (None, None, [])


@needs_db
async def test_today_is_the_users_own_day(user, owner):
    """UTC+14 and UTC-11 are never on the same date, so one of them differs from the server's."""
    u = await user()
    for tz in ("Pacific/Kiritimati", "Pacific/Pago_Pago"):
        await owner.execute("UPDATE users SET timezone = $2 WHERE id = $1", u.uid, tz)
        local = (await owner.fetchval("SELECT (now() AT TIME ZONE $1)::date", tz))
        got = await day(u)
        assert got["date"] == str(local) and got["target_state"] == "all"


@needs_db
async def test_a_safety_hold_does_not_change_the_food_total(user):
    u = await user()
    await lunch(u, await paneer(u))
    before = await day(u)
    await _hold(u.db, u.uid)
    assert await day(u) == before and (await u.get(A))["targets"] is not None


# ---------- supportive mode ----------
@needs_db
@pytest.mark.parametrize("trigger", [{"notes": "skipped dinner to make up for lunch"}, {"extra": {"name": "laxative tea"}}])
async def test_a_trigger_makes_the_next_read_free_of_figures(user, cipher, trigger):
    u = await user()
    await lunch(u, await paneer(u))
    assert (await day(u))["remaining"]["kcal"]["value"] > 0                             # figures until then
    extra = [trigger["extra"]] if "extra" in trigger else []
    await lunch(u, await roti(u), *extra, **{k: v for k, v in trigger.items() if k == "notes"})
    got = none_shown(await day(u))
    assert set(got) == {"date", "meals"} and [len(m["foods"]) for m in got["meals"]] == [1, 1 + len(extra)]
    none_shown(await day(u, datetime.now(TZ).date() - timedelta(days=1)))
    assert "make up for" not in json.dumps(got)                                         # the note is not on this screen


@needs_db
async def test_supportive_mode_leaves_out_the_users_own_figures_too(user):
    u = await user()
    await chat_meal(u, "had 900 calories at dinner")
    await lunch(u, {"name": "500 kcal shake"}, {"name": "poha", "quantity": 1, "unit": "plate"}, await paneer(u))
    await u.supportive()
    got = none_shown(await day(u))
    assert sorted(m["text"] or "" for m in got["meals"]) == ["", "a meal you told the coach about"]
    names = [f["name"] for m in got["meals"] for f in m["foods"]]
    assert names == [meals.PRIVATE_FOOD, "poha", "Paneer"]


@needs_db
async def test_the_owner_sees_a_private_name_and_no_one_else_sees_the_day(user, cipher):
    u, other = await user(), await user()
    await lunch(u, {"name": "Dulcolax"}, await paneer(u))
    got = await day(u)
    assert [x["name"] for x in got["uncounted"]] == ["Dulcolax"] and got["estimated"]["partial"]
    assert (await day(other))["meals"] == [] and (await u.client.get(DAY)).status_code == 401
    assert (await u.client.get(f"{DAY}?date=soon", headers=u.h)).status_code == 422
