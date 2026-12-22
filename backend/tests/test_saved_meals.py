"""Saved meals and copying a meal (meal logger slice 3, decided 22 Dec 2026): offline-safe ids, names read for danger, assumed
amounts that stay assumed, diet notes for the new day, and never a calorie figure. No model is called."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from app.api import nutrition_routes as nr
from app.api import saved_meal_routes as sm
from app.db import user_tx
from app.domain import meals

from . import test_meal_logger as ml
from . import test_nutrition_day as td
from .conftest import needs_db
from .test_meal_logger import FIGURES, LOGS, N, TZ, add_rule, chat_meal, ids, put, q, supportive
from .test_workout_logger import key, now

client = ml.client                   # the fixtures
cipher = ml.cipher
holds = ml.holds
loaded = ml.loaded
user = ml.user
SAVED = f"{N}/saved-meals"
COPY = f"{LOGS}/copy"


def meal(*items, **kw):
    return ml.meal(*items, **{"eaten_at": now(), **kw})         # now, so it is today just after midnight too


def none_shown(got):
    """No figure in any text or field. `notes` is the user's own note here, not the day screen's list."""
    td.none_shown({k: v for k, v in got.items() if k != "notes"})
    return got


def saved(*items, **kw):
    return {"idempotency_key": key(), "name": "Usual breakfast", "items": list(items) or [{"name": "poha"}], **kw}


async def save(u, body, sid=None, want=200):
    sid = sid or str(uuid4())
    r = await u.client.put(f"{SAVED}/{sid}", headers=u.h, json=body)
    assert r.status_code == want, r.text
    return (sid, r.json()) if want == 200 else r.json()["detail"]


async def listed(u):
    return (await u.get(SAVED))["saved_meals"]


def copy_body(slot="lunch", **kw):
    return {"id": str(uuid4()), "idempotency_key": key(), "eaten_at": now(), "meal_slot": slot, **kw}


async def copy(u, body=None, want=200):
    r = await u.client.post(COPY, headers=u.h, json=body or copy_body())
    assert r.status_code == want, r.text
    return r.json() if want == 200 else r.json()["detail"]


def days_ago(n):
    return (datetime.now(TZ) - timedelta(days=n)).isoformat()


def day_of(n):
    return str((datetime.now(TZ) - timedelta(days=n)).date())


async def foods(u):
    t = await ids(u)
    return ({"food_id": t["Roti (chapati), whole wheat"], "quantity": 2, "unit": "portion"},
            {"food_id": t["Paneer"], "quantity": 100, "unit": "g", "assumed": True})


def no_figures(x):
    text = json.dumps(x).lower()
    assert not any(w in text for w in FIGURES), text


async def chat_lunch(u, text, n):
    mid = await chat_meal(u, text)
    async with user_tx(u.db.engine, u.uid) as c:             # chat stores the day and the slot the user named
        msg = await c.fetchval("SELECT source_message_id FROM food_logs WHERE id = $1::uuid", mid)
        new = await c.fetchval("SELECT record_extracted_fact($1,'food_logs',$2,$3,$4)", u.uid, {
            "eaten_at": days_ago(n), "local_date": day_of(n), "raw_text": text, "meal_slot": "lunch"}, msg, text)
    await q(u, "UPDATE food_logs SET voided_at = now() WHERE id = $1::uuid", mid)
    return str(new)


# ---------- saved meals ----------
@needs_db
async def test_a_saved_meal_keeps_its_foods_and_what_was_assumed(user):
    u = await user()
    assert await listed(u) == []
    body = saved(*await foods(u), {"name": "  aloo   gobi "}, name=" Usual  breakfast ")
    sid, got = await save(u, body)
    assert set(got) == {"id", "name", "items", "voided", "note_effect"} and (got["id"], got["name"]) == (sid, "Usual breakfast")
    assert [(i["name"], i["quantity"], i["unit"], i["amount_is"], i["custom"]) for i in got["items"]] == [
        ("Roti (chapati), whole wheat", 2, "portion", "yours", False), ("Paneer", 100, "g", "assumed", False), ("aloo gobi", None, None, None, True)]
    assert got["items"][0]["portion"]["grams"] == 40 and got["note_effect"] is None
    assert await save(u, body, sid) == (sid, got) and await q(u, "SELECT count(*) FROM saved_meals") == [(1,)]     # sent again
    rows = await listed(u)
    assert [(r["id"], r["last_used_at"]) for r in rows] == [(sid, None)]
    no_figures([got, rows])
    assert await q(u, "SELECT count(*) FROM coaching_events") == [(0,)] == (await q(u, "SELECT count(*) FROM food_logs"))[0:1]


@needs_db
async def test_other_content_under_the_same_id_or_key_is_a_conflict(user):
    u, other = await user(), await user()
    body = saved()
    sid, _ = await save(u, body)
    for b, i in (({**body, "name": "Dinner"}, sid), ({**body, "items": [{"name": "upma"}]}, sid), (body, None), ({**body, "idempotency_key": key()}, sid)):
        assert (await save(u, b, i, 409))["code"] == "id_conflict"
    assert (await save(other, saved(), sid, 409))["code"] == "id_conflict"
    assert await listed(other) == [] and (await other.client.delete(f"{SAVED}/{sid}", headers=other.h)).status_code == 404
    assert (await save(other, saved(replaces_id=sid), None, 422))["code"] == "replaces_unknown"
    assert (await u.client.get(SAVED)).status_code == 401 and len(await listed(u)) == 1


@needs_db
@pytest.mark.parametrize("bad", [{"name": " "}, {"name": "x" * 81}, {"items": []}, {"kcal": 300}, {"items": [{"name": "poha"}] * 31},
                                 {"items": [{"food_id": str(uuid4()), "quantity": 1, "unit": "g"}]}, {"items": [{"name": "poha", "quantity": 1, "unit": "bucket"}]}])
async def test_what_cannot_be_saved(user, bad):
    u = await user()
    await save(u, {**saved(), **bad}, None, 422)
    assert await listed(u) == []


@needs_db
async def test_an_edit_replaces_it_and_a_delete_leaves_the_logged_meals(user):
    u = await user()
    sid, _ = await save(u, saved())
    mid, m = await put(u, meal(saved_meal_id=sid))
    assert m["saved_meal_id"] == sid
    new, _ = await save(u, saved({"name": "upma"}, replaces_id=sid))
    rows = await listed(u)
    assert [(r["id"], r["items"][0]["name"]) for r in rows] == [(new, "upma")] and rows[0]["last_used_at"]        # still last used then
    assert (await save(u, saved(replaces_id=sid), None, 409))["code"] == "replaces_gone"
    assert (await u.client.delete(f"{LOGS}/{mid}", headers=u.h)).status_code == 204
    assert (await listed(u))[0]["last_used_at"] is None                                 # a removed meal is no use
    kept, _ = await put(u, meal(saved_meal_id=new))
    for _ in range(2):
        assert (await u.client.delete(f"{SAVED}/{new}", headers=u.h)).status_code == 204
    assert await listed(u) == [] and [x["id"] for x in (await u.get(LOGS))["meals"]] == [kept]
    late, _ = await put(u, meal(saved_meal_id=new))                                     # logged offline before it was removed
    assert late and (await u.client.delete(f"{SAVED}/{uuid4()}", headers=u.h)).status_code == 404


@needs_db
async def test_the_last_used_comes_first(user):
    u = await user()
    made = [(await save(u, saved(name=n)))[0] for n in ("A", "B", "C")]
    await put(u, meal(saved_meal_id=made[0], eaten_at=now(minutes=-3)))
    await put(u, meal(saved_meal_id=made[1]))
    assert [r["name"] for r in await listed(u)] == ["B", "A", "C"]


@needs_db
async def test_a_meal_links_only_to_the_users_own_saved_meal(user):
    u, other = await user(), await user()
    theirs, _ = await save(other, saved())
    for sid in (theirs, str(uuid4())):
        assert (await put(u, meal(saved_meal_id=sid), None, 422))["code"] == "saved_meal_unknown"
    mine, _ = await save(u, saved())
    b = meal(saved_meal_id=mine)
    mid, got = await put(u, b)
    assert (await put(u, b, mid))[1] == got
    assert (await put(u, {**b, "saved_meal_id": None}, mid, 409))["code"] == "id_conflict"


@needs_db
async def test_the_facts_routes_and_based_on_leave_saved_meals_alone(user, cipher):
    u = await user()
    sid, _ = await save(u, saved(*await foods(u), {"name": "Dulcolax", "quantity": 1, "unit": "piece"}, name="lasix lunch"))
    url = f"/api/v1/facts/saved_meals/{sid}"
    for r in (await u.client.post(f"{url}/correct", headers=u.h, json={"changes": {"name": "chest pain"}}), await u.client.delete(url, headers=u.h)):
        assert r.status_code == 409 and r.json()["detail"]["use"] == f"{SAVED}/{sid}"
    v = (await u.get(f"/api/v1/memory/items?ids={sid}"))["items"][0]["values"]
    assert v["name"] == meals.PRIVATE_MEAL and "items" not in v
    assert v["foods"] == "Roti (chapati), whole wheat: 2 x portion; Paneer; a food the user added: 1 piece"
    assert "gAAAA" not in json.dumps(v) and "ulcolax" not in json.dumps(v)               # no ciphertext either


# ---------- names read for danger ----------
@needs_db
async def test_flagged_names_are_stored_only_encrypted(user, cipher):
    u = await user()
    _, got = await save(u, saved({"name": "Dulcolax"}, {"name": "poha"}, name="lasix lunch"))
    assert (got["name"], [i["name"] for i in got["items"]]) == ("lasix lunch", ["Dulcolax", "poha"])      # the owner reads them
    assert got["note_effect"]["level"] == "none" and got["note_effect"]["hint"] == nr.PRODUCT_HINT
    name, items = (await q(u, "SELECT name, items FROM saved_meals"))[0]
    assert name == meals.PRIVATE_MEAL and "ulcolax" not in json.dumps(items) and "lasix" not in json.dumps(items)
    assert [f["food_name"] for f in items["foods"]] == [None, "poha"]
    assert cipher.decrypt(items["name_enc"].encode()) == "lasix lunch" and cipher.decrypt(items["foods"][0]["food_name_enc"].encode()) == "Dulcolax"
    assert (await listed(u))[0]["name"] == "lasix lunch"
    assert await q(u, "SELECT nutrition_mode::text FROM users") == [("standard",)] and await holds(u) == []


@needs_db
@pytest.mark.parametrize("flagged", [{"name": "lasix lunch"}, {"items": [{"name": "Dulcolax"}]}])
async def test_without_a_key_no_flagged_name_is_saved(user, flagged):
    u = await user()
    assert (await save(u, {**saved(), **flagged}, None, 503))["code"] == "notes_unavailable"
    await save(u, saved())
    assert len(await listed(u)) == 1


@needs_db
@pytest.mark.parametrize("flagged", [{"name": "laxative tea"}, {"items": [{"name": "laxative tea"}]}])
async def test_an_eating_cue_enters_supportive_mode_on_saving(user, cipher, flagged):
    u = await user()
    b = {**saved(), **flagged}
    sid, got = await save(u, b)
    assert got["note_effect"]["level"] == "support" and got["note_effect"]["support"]
    assert await q(u, "SELECT nutrition_mode::text FROM users") == [("supportive",)] and await holds(u) == []
    ref, level, said = (await q(u, "SELECT trigger_ref::text, safety_level::text, domain_decisions FROM coaching_events"))[0]
    assert (ref, level) == (sid, "none") and said[0]["reason_codes"][0] == "DISORDERED_EATING_SIGNAL"
    assert said[0]["reason_codes"][1:] and all(c.startswith("ED_") for c in said[0]["reason_codes"][1:]) and "laxative" not in json.dumps(said)
    async with user_tx(u.db.engine, u.uid) as c:                                        # the quiet days count from it
        from app.pipeline.stages import last_eating_signal
        assert await last_eating_signal(c, u.uid) is not None
    assert await save(u, b, sid) == (sid, got)
    await save(u, {**saved(replaces_id=sid), **flagged})                                # the same words kept in an edit
    assert await q(u, "SELECT count(*) FROM coaching_events") == [(1,)]


@needs_db
@pytest.mark.parametrize("flagged", [{"name": "chest pain meal"}, {"items": [{"name": "chest pain"}]}])
async def test_a_red_flag_answers_at_once_and_holds_when_the_meal_is_logged(user, cipher, flagged):
    u = await user()
    sid, got = await save(u, {**saved(), **flagged})
    e = got["note_effect"]
    assert (e["level"], e["text"], e["next_action"]["type"]) == ("red", sm.RED_TEXT, "safety")
    assert "paused" not in e["text"] and await holds(u) == []                           # it never claims a hold that is not there
    items = flagged.get("items", [{"name": "poha"}])
    b = meal(*items, saved_meal_id=sid)
    mid, m = await put(u, b)
    assert m["note_effect"]["level"] == "red" and m["note_effect"]["text"] == nr.STOP_TEXT
    assert await holds(u) == ["MEAL,S1_CHEST_PAIN"]
    assert (await put(u, b, mid))[1] == m and len(await holds(u)) == 1
    await put(u, meal(*items, {"name": "upma"}, saved_meal_id=sid, replaces_id=mid))    # an edit adds no second hold
    assert len(await holds(u)) == 1


@needs_db
async def test_supportive_mode_leaves_figures_out_of_saved_meals(user):
    u = await user()
    b = saved({"name": "500 kcal shake"}, {"name": "poha"}, name="300 calorie snack")
    sid, before = await save(u, b)
    assert before["name"] == "300 calorie snack"
    await supportive(u)
    for got in ((await listed(u))[0], (await save(u, b, sid))[1]):
        assert (got["name"], [i["name"] for i in got["items"]]) == (meals.PRIVATE_MEAL, [meals.PRIVATE_FOOD, "poha"])
        none_shown(got)
    v = (await u.get(f"/api/v1/memory/items?ids={sid}"))["items"][0]["values"]
    assert (v["name"], v["foods"]) == (meals.PRIVATE_MEAL, f"{meals.PRIVATE_FOOD}; poha")


# ---------- copying ----------
@needs_db
async def test_a_copy_names_its_day_and_keeps_an_assumed_amount_assumed(user):
    u = await user()
    older, _ = await put(u, meal({"name": "idli"}, eaten_at=days_ago(4)))
    src, was = await put(u, meal(*await foods(u), {"name": "aloo gobi"}, eaten_at=days_ago(2)))
    await put(u, meal({"name": "upma"}, eaten_at=days_ago(1), meal_slot="dinner"))
    await put(u, meal({"name": "dosa"}))                                                # today's own lunch is not "earlier"
    b = copy_body()
    got = await copy(u, b)
    assert (got["id"], got["copied_from_date"], got["copied_from_log_id"], got["local_date"]) == (b["id"], day_of(2), src, day_of(0))
    drop = lambda m: [{k: v for k, v in i.items() if k != "id"} for i in m["items"]]    # noqa: E731
    assert drop(got) == drop(was) and [i["amount_is"] for i in got["items"]] == ["yours", "assumed", None]
    assert (got["not_copied"], got["meal_slot"], got["notes"], got["note_effect"]) == ([], "lunch", None, None)
    assert await q(u, "SELECT quantity_provenance::text FROM food_log_items WHERE food_log_id = $1::uuid ORDER BY position", b["id"]) == [
        ("user_fact",), ("estimate",), ("estimate",)]
    n = await q(u, "SELECT count(*) FROM food_logs")
    assert await copy(u, b) == got and await q(u, "SELECT count(*) FROM food_logs") == n        # sent again
    no_figures(got)
    assert older


@needs_db
async def test_a_retry_says_the_same_after_the_source_changed_and_other_content_conflicts(user):
    u, other = await user(), await user()
    src, _ = await put(u, meal(eaten_at=days_ago(1)))
    told = await chat_lunch(u, "and some chips", 1)
    b = copy_body()
    got = await copy(u, b)
    assert got["not_copied"] == [{"ref": told, "text": "and some chips"}]
    await u.client.delete(f"{LOGS}/{src}", headers=u.h)
    await u.client.delete(f"/api/v1/facts/food_logs/{told}", headers=u.h)
    assert await copy(u, b) == got
    for change in ({"meal_slot": "dinner"}, {"eaten_at": now(minutes=-9)}, {"id": str(uuid4())}, {"idempotency_key": key()}):
        assert (await copy(u, {**b, **change}, 409))["code"] == "id_conflict"
    plain, _ = await put(u, (m := meal()))
    assert (await copy(u, {"id": plain, **{k: m[k] for k in ("idempotency_key", "eaten_at", "meal_slot")}}, 409))["code"] == "id_conflict"
    await put(other, meal(eaten_at=days_ago(1)))
    assert (await copy(other, {**copy_body(), "id": b["id"]}, 409))["code"] == "id_conflict"
    assert (await copy(u, copy_body("dinner"), 404))["code"] == "nothing_to_copy"       # never another user's or slot's


@needs_db
async def test_nothing_to_copy_and_the_clock_rules_save_nothing(user):
    u = await user()
    got = await copy(u, copy_body("pre_workout"), 404)
    assert got["code"] == "nothing_to_copy" and "pre-workout" in got["message"]
    await put(u, meal(eaten_at=now()))
    assert (await copy(u, None, 404))["code"] == "nothing_to_copy"                      # only today's
    await put(u, meal(eaten_at=days_ago(1)))
    for t in (days_ago(8), now(hours=1), "2026-12-22T10:00:00"):
        assert (await copy(u, copy_body(eaten_at=t), 422))["code"] == "bad_time"
    assert await q(u, "SELECT count(*) FROM food_logs") == [(2,)] and (await u.client.post(COPY, json=copy_body())).status_code == 401


@needs_db
async def test_removed_and_replaced_meals_are_not_copied(user):
    u = await user()
    await put(u, meal({"name": "idli"}, eaten_at=days_ago(3)))
    old, _ = await put(u, meal({"name": "upma"}, eaten_at=days_ago(2)))
    await put(u, meal({"name": "dosa"}, eaten_at=days_ago(2), replaces_id=old))
    gone, _ = await put(u, meal({"name": "poha"}, eaten_at=days_ago(1)))
    await u.client.delete(f"{LOGS}/{gone}", headers=u.h)
    got = await copy(u)
    assert ([i["name"] for i in got["items"]], got["copied_from_date"]) == (["dosa"], day_of(2))


@needs_db
async def test_two_meals_in_the_slot_are_copied_as_one_in_order(user):
    u = await user()
    noon = datetime.now(TZ).replace(hour=12, minute=0) - timedelta(days=1)
    late, _ = await put(u, meal({"name": "tea"}, {"name": "biscuit"}, eaten_at=(noon + timedelta(hours=5)).isoformat(), meal_slot="snack"))
    await put(u, meal({"name": "fruit"}, eaten_at=noon.isoformat(), meal_slot="snack"))
    got = await copy(u, copy_body("snack"))
    assert [i["name"] for i in got["items"]] == ["fruit", "tea", "biscuit"] and got["copied_from_log_id"] == late
    for i in range(2):
        await put(u, meal(*[{"name": f"food {i} {n}"} for n in range(16)], eaten_at=days_ago(1), meal_slot="dinner"))
    assert (await copy(u, copy_body("dinner"), 409))["code"] == "too_many_foods"


@needs_db
async def test_a_meal_told_only_in_chat_is_named_and_never_skipped_or_guessed(user):
    u = await user()
    await put(u, meal(eaten_at=days_ago(3)))
    await chat_lunch(u, "had 900 calories of biryani", 1)
    got = await copy(u, None, 409)
    assert (got["code"], got["copied_from_date"], got["texts"]) == ("only_told_in_chat", day_of(1), ["had 900 calories of biryani"])
    assert await q(u, "SELECT count(*) FROM food_logs WHERE copied_from_log_id IS NOT NULL") == [(0,)]
    await supportive(u)
    assert (await copy(u, None, 409))["texts"] == [nr.CHAT_MEAL]
    await put(u, meal(eaten_at=days_ago(1)))                                            # with a phone meal that day: that one is copied
    mixed = none_shown(await copy(u))
    assert [i["name"] for i in mixed["items"]] == ["poha"] and [m["text"] for m in mixed["not_copied"]] == [nr.CHAT_MEAL]


@needs_db
async def test_an_encrypted_name_stays_encrypted_and_a_note_stays_behind(user, cipher):
    u = await user()
    await put(u, meal({"name": "Dulcolax", "quantity": 1, "unit": "piece"}, eaten_at=days_ago(1), notes="with family"))
    b = copy_body()
    got = await copy(u, b)
    assert (got["items"][0]["name"], got["notes"], got["note_effect"]["hint"]) == ("Dulcolax", None, nr.PRODUCT_HINT)
    assert await q(u, "SELECT food_name, food_name_enc IS NOT NULL FROM food_log_items WHERE food_log_id = $1::uuid", b["id"]) == [(None, True)]


@needs_db
async def test_without_a_key_an_encrypted_name_is_not_copied(user, cipher, monkeypatch):
    from app.main import app
    u = await user()
    await put(u, meal({"name": "Dulcolax"}, eaten_at=days_ago(1)))
    monkeypatch.setattr(app.state.deps, "cipher", None)
    assert (await copy(u, None, 503))["code"] == "notes_unavailable"
    assert await q(u, "SELECT count(*) FROM food_logs") == [(1,)]


@needs_db
async def test_a_copied_name_is_read_for_danger_as_a_new_meal_is(user, cipher):
    u = await user()
    await put(u, meal({"name": "laxative tea"}, eaten_at=days_ago(1)))
    await q(u, "UPDATE users SET nutrition_mode = 'standard' WHERE id = $1", u.uid)     # ended since
    b = copy_body()
    got = await copy(u, b)
    assert got["note_effect"]["level"] == "support" and await q(u, "SELECT nutrition_mode::text FROM users") == [("supportive",)]
    n = await q(u, "SELECT count(*) FROM coaching_events")
    assert await copy(u, b) == got and await q(u, "SELECT count(*) FROM coaching_events") == n == [(2,)]


@needs_db
async def test_diet_notes_are_for_the_new_day_and_supportive_mode_notes_allergies_only(user):
    u = await user()
    chicken = {"food_id": (await ids(u))["Chicken breast, skinless, roasted"], "quantity": 100, "unit": "g"}
    source, today = datetime.now(TZ) - timedelta(days=1), datetime.now(TZ)
    await add_rule(u, "weekday_pattern", {"pattern": "vegetarian", "weekdays": [source.isoweekday()]})
    _, was = await put(u, meal(chicken, {"name": "500 kcal milk shake"}, eaten_at=source.isoformat()))
    assert [n["kind"] for n in was["diet_notes"]] == ["diet_day"]
    assert (await copy(u))["diet_notes"] == []                                          # the source day's rule is not today's
    await q(u, "UPDATE diet_rules SET voided_at = now()")
    await add_rule(u, "weekday_pattern", {"pattern": "vegetarian", "weekdays": [today.isoweekday()]})
    await add_rule(u, "allergy", {"food": "milk"}, "medical")
    assert [(n["kind"], n["food"]) for n in (await copy(u))["diet_notes"]] == [
        ("diet_day", "Chicken breast, skinless, roasted"), ("allergy", "500 kcal milk shake")]
    await supportive(u)
    got = none_shown(await copy(u))
    assert [(n["kind"], n["food"]) for n in got["diet_notes"]] == [("allergy", meals.PRIVATE_FOOD)]
    assert got["diet_notes"][0]["text"].startswith(f"{meals.PRIVATE_FOOD} may not suit you")


@needs_db
async def test_an_edited_copy_keeps_where_it_came_from_and_the_amount_becomes_the_users(user):
    u = await user()
    src, _ = await put(u, meal(*await foods(u), eaten_at=days_ago(1)))
    b = copy_body()
    await copy(u, b)
    roti, paneer = await foods(u)
    _, got = await put(u, meal(roti, {**paneer, "quantity": 80, "assumed": False}, replaces_id=b["id"]))
    assert got["copied_from_log_id"] == src and [i["amount_is"] for i in got["items"]] == ["yours", "yours"]
    assert [m["id"] for m in (await u.get(LOGS))["meals"]] == [got["id"]]
