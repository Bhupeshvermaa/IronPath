"""The dashboard's coach note (slice 3f, decided 24 Dec 2026): one note at most, checked against today's facts on each load, in
the server's own words. Never the model's wording, a reason code or stored advice that no longer holds. No model is called."""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from uuid import uuid4

import pytest

from app.db import user_tx
from app.domain import coach_note as cn

from . import test_workout_logger as tl
from .conftest import needs_db
from .test_plan import _constraint, _hold
from .test_workout_logger import TZ, W, key, names, now, started
from .test_workout_targets import SETS, finished

client = tl.client                  # the fixtures
user = tl.user
SAFE = "Everything is fine, training can proceed as planned."
EMPTY = {"state": "empty", "note": None}


# ---------- the words, no database ----------
@pytest.mark.parametrize("pains, lines", [
    ([{"region": "knee", "reasons": ["lasting"]}], ["Your knee pain has lasted more than a week.", "See a physiotherapist or doctor about it."]),
    ([{"region": "left knee", "reasons": ["worse"]}], ["Your left knee pain is getting worse.", "See a physiotherapist or doctor about it."]),
    ([{"region": "knee", "reasons": ["worse"], "eased": True}],
     ["Your knee pain got worse at one point and hasn't gone away.", "See a physiotherapist or doctor about it."]),
    ([{"region": "knee", "reasons": ["lasting", "worse"]}, {"region": None, "reasons": ["lasting"]}],
     ["Your knee pain has lasted more than a week and is getting worse.", "Your pain has lasted more than a week.",
      "See a physiotherapist or doctor about them."])])
def test_the_words_of_a_referral(pains, lines):
    assert cn.referral(pains) == lines


def test_the_words_of_a_swap():
    assert cn.swap(["left knee", "lower back", "left knee"]) == ["Swap any exercise that hurts your left knee.", "Swap any exercise that hurts your lower back."]
    for odd in (None, "knee [f_1]", "KNEE_PAIN", "x" * 41, "knee 9/10"):
        assert cn.swap([odd]) == ["Swap any exercise that hurts."]
        assert cn.referral([{"region": odd, "reasons": ["lasting"]}])[0] == "Your pain has lasted more than a week."


def test_easier_cardio_only_in_the_shape_the_rules_give():
    assert cn.easy_cardio({"type": "cardio_cap", "intensity": "easy", "max_minutes": 30}) == ["Keep cardio easy today, 30 minutes at most."]
    for p in (None, [], {}, {"intensity": "easy"}, {"max_minutes": 30}, {"intensity": "hard", "max_minutes": 30}, {"intensity": "easy", "max_minutes": "30"},
              {"intensity": "easy", "max_minutes": True}, {"intensity": "easy", "max_minutes": 0}):
        assert cn.easy_cardio(p) is None


def test_the_words_of_a_session():
    d = date(2026, 12, 22)
    assert cn.session(12, 0, [], d, date(2026, 12, 24)) == ["You finished 12 sets on Tuesday, 22 December."]
    assert cn.session(1, 1, [], d, d) == ["You finished 1 set and 1 minute of cardio today."]
    assert cn.session(0, 12.5, [], d, d) == ["You finished 12.5 minutes of cardio today."]
    assert cn.session(0, 0, [], d, d) == ["You finished a session today."]                        # warm-ups only
    assert cn.session(3, 0, [("knee", 2), ("knee", 5), ("knee", 3), ("left wrist", 1), ("elbow", 0)], d, d)[1:] == [
        "You logged knee pain, 5 out of 10.", "You logged left wrist pain, 1 out of 10."]


def aim(**kw):
    return {"sets": 3, "rep_low": 8, "rep_high": 12, "target_seconds": None, "target_rir": 2, "load_kg": None, "load": None,
            "load_unit": None, "stack_slab": None, "set_loads": None, **kw}


KG, LB, SLAB = {"load_unit": "kg"}, {"load_unit": "lb"}, {"load_unit": "slab"}


@pytest.mark.parametrize("t, hands, per_side, line", [
    (aim(load=42.5, **KG), 1, False, "42.5 kg, 3 sets of 8 to 12 reps"),
    (aim(load=20.0, **KG), 2, False, "20 kg in total, 10 kg in each hand, 3 sets of 8 to 12 reps"),
    (aim(load=16.0, **KG), 1, True, "16 kg, 3 sets of 8 to 12 reps on each side"),
    (aim(load=100.0, load_kg=45.36, **LB), 1, False, "100 lb (45.4 kg), 3 sets of 8 to 12 reps"),
    (aim(load=50.0, load_kg=22.68, **LB), 2, False, "50 lb (22.7 kg) in total, 25 lb in each hand, 3 sets of 8 to 12 reps"),
    (aim(stack_slab=7, **SLAB), 1, False, "slab 7, 3 sets of 8 to 12 reps"),
    (aim(load=17.5, set_loads=[20.0, 17.5, 17.5], **KG), 1, False, "20 kg for the first set, then 17.5 kg, 3 sets of 8 to 12 reps"),
    (aim(load=32.0, set_loads=[35.0, 32.0, 32.0], **KG), 2, False,
     "35 kg in total, 17.5 kg in each hand for the first set, then 32 kg in total, 16 kg in each hand, 3 sets of 8 to 12 reps"),
    (aim(stack_slab=7, set_loads=[8, 7, 7], **SLAB), 1, False, "slab 8 for the first set, then slab 7, 3 sets of 8 to 12 reps"),
    (aim(sets=1, load=17.5, set_loads=[20.0], **KG), 1, False, "20 kg, 1 set of 8 to 12 reps"),
    (aim(), 1, False, "3 sets of 8 to 12 reps"),                                             # bodyweight, a band, or no weight known
    (aim(rep_low=10, rep_high=10), 1, False, "3 sets of 10 reps"),
    (aim(sets=2, rep_low=None, rep_high=None, target_seconds=20), 1, False, "2 sets of 20 seconds"),
    (aim(sets=2, rep_low=None, rep_high=None, target_seconds=20), 1, True, "2 sets of 20 seconds on each side"),
    (aim(load=32.0, rep_low=None, rep_high=None, target_seconds=40, **KG), 2, False, "32 kg in total, 16 kg in each hand, 3 sets of 40 seconds")])
def test_a_next_target_as_one_line(t, hands, per_side, line):
    assert cn.target(t, hands=hands, per_side=per_side) == line


def one(n=10, kg=None, **kw):
    return {"load": kg, "load_unit": "kg" if kg else None, "stack_slab": None, "reps": n, "duration_seconds": None, "completed": True, **kw}


def held(n, kg=None):
    return one(None, kg, duration_seconds=n)


@pytest.mark.parametrize("sets, hands, per_side, said", [
    ([one(15, 40.0)] * 3, 2, False, "40 kg in total, 20 kg in each hand for 15, 15 and 15 reps"),
    ([one(12, 60.0), one(10, 60.0), one(8, 62.5)], 1, False, "60 kg for 12 and 10 reps; 62.5 kg for 8 reps"),
    ([one(12, 60.0), one(8, 62.5), one(10, 60.0)], 1, False, "60 kg for 12 reps; 62.5 kg for 8 reps; 60 kg for 10 reps"),
    ([one(12, 100.0, load_unit="lb")], 1, False, "100 lb (45.4 kg) for 12 reps"),
    ([one(12, load_unit="slab", stack_slab=6), one(9, load_unit="slab", stack_slab=7)], 1, False, "slab 6 for 12 reps; slab 7 for 9 reps"),
    ([one(9), one(1)], 1, False, "9 and 1 rep"), ([one(12), one(11)], 1, True, "12 and 11 reps on each side"),
    ([held(40), held(35)], 1, False, "40 and 35 seconds"), ([held(40, 32.0)], 2, False, "32 kg in total, 16 kg in each hand for 40 seconds"),
    ([one(12, 60.0), one(0, 60.0, completed=False)], 1, False, "60 kg for 12 reps")])
def test_last_time_in_one_line(sets, hands, per_side, said):
    assert cn.last_time(date(2026, 12, 21), sets, hands=hands, per_side=per_side) == f"Last time, Monday 21 December: {said}."


def test_no_completed_set_says_nothing_about_last_time():
    assert cn.last_time(date(2026, 12, 21), [one(3, completed=False)], hands=1, per_side=False) is None


def test_how_hard_a_set_may_be():
    assert cn.effort(aim()) == "Stop each set with about 2 reps left in you."
    assert cn.effort(aim(target_rir=1)) == "Stop each set with about 1 rep left in you."
    assert cn.effort(aim(target_seconds=20)) is None and cn.effort(aim(target_rir=None)) is None


# ---------- which note is sent ----------
async def note(u):
    return (await u.get("/api/v1/dashboard"))["cards"]["coach_note"]


async def rec(u, kind="cardio_cap", payload=None, domain="cardio", status="active", at=None, until=None):
    async with user_tx(u.db.engine, u.uid) as c:
        ev = await c.fetchval("INSERT INTO coaching_events (user_id, trigger_type, safety_level, primary_decision, domain_decisions, "
                              "context_hash, prompt_version, engine_version, rules_version) "
                              "VALUES ($1,'chat','none','modify','[]','x','t','t','t') RETURNING id", u.uid)
        return str(await c.fetchval(
            "INSERT INTO recommendations (user_id, event_id, domain, rec_type, payload, rationale, based_on, status, valid_from, valid_until) "
            "VALUES ($1,$2,$3,$4,$5,$6,ARRAY[$2::uuid],$7,COALESCE($8, now()),$9) RETURNING id", u.uid, ev, domain, kind,
            {"intensity": "easy", "max_minutes": 30} if payload is None else payload, SAFE, status, at, until))


async def pain(u, score, region="knee", days=0, **kw):
    at = datetime.now(TZ) - timedelta(days=days)
    async with user_tx(u.db.api, u.uid) as c:
        cols = {"user_id": u.uid, "reported_at": at, "recorded_at": at, "body_region": region, "kind": "pain", "intensity": score, "capture_method": "form", **kw}
        return str(await c.fetchval(f"INSERT INTO symptom_reports ({', '.join(cols)}) VALUES ({', '.join(f'${i + 1}' for i in range(len(cols)))}) "
                                    "RETURNING id", *cols.values()))


async def slept(u, hours):
    async with user_tx(u.db.api, u.uid) as c:
        await c.execute("INSERT INTO recovery_logs (user_id, local_date, sleep_hours, capture_method, recorded_at) "
                        "VALUES ($1,$2,$3,'form',clock_timestamp())", u.uid, datetime.now(TZ).date(), hours)


async def block(u, why):
    if why == "safety_hold":
        await _hold(u.db, u.uid)
    elif why == "no_safe_exercises":
        await _constraint(u.db, u.uid, "injury", "shin")                    # no tag covers it, and it is no active pain
    elif why == "no_profile":
        async with user_tx(u.db.api, u.uid) as c:
            await c.execute("UPDATE profile_facts SET voided_at = now() WHERE attribute = 'parq_answers'")
    else:
        await _constraint(u.db, u.uid, why)


@needs_db
async def test_nothing_to_say(user):
    u = await user()
    assert await note(u) == EMPTY                                          # its started plan and target have their own screen
    await started(u)
    assert await note(u) == EMPTY                                          # not finished


@needs_db
@pytest.mark.parametrize("kind, domain", [
    ("maintain_plan", "training"), ("safety_assessment", "recovery"), ("monitoring", "recovery"), ("medical_clearance", "referral"),
    ("referral", "referral"), ("substitution", "training"), ("plan_change", "training"), ("target_change", "nutrition"),
    ("session_modification", "training"), ("deload_week", "training"), ("next_targets", "training"), ("meal_guidance_update", "nutrition")])
async def test_stored_advice_is_never_shown_as_it_is(user, kind, domain):
    """A stored referral or swap whose pain is gone included: those two notes come from today's pain alone."""
    u = await user()
    await slept(u, 5)
    for status in ("proposed", "active"):
        await rec(u, kind, {"region": "knee", "pattern": "knee", "reasons": ["worse"], "kcal": 1750, "intensity": "easy", "max_minutes": 30}, domain, status)
        assert await note(u) == EMPTY


@needs_db
async def test_a_swap_lasts_as_long_as_its_pain(user):
    u = await user()
    await slept(u, 5)
    await rec(u)
    first = await pain(u, 5, "left knee", 2)
    assert (await note(u))["note"] == {
        "type": "swap", "lines": ["Swap any exercise that hurts your left knee."], "kind": "REC", "ref": None,
        "as_of": datetime.now(TZ).date().isoformat(), "based_on": [first]}
    back = await pain(u, None, "low_back", 1, quality="sharp", provoking_movements=["hinge"])
    got = (await note(u))["note"]
    assert (set(got["lines"]), set(got["based_on"])) == (
        {"Swap any exercise that hurts your left knee.", "Swap any exercise that hurts your lower back."}, {first, back})
    await pain(u, 1, "left knee")
    await pain(u, 0, "low_back")
    assert (await note(u))["note"]["type"] == "easy_cardio"


@needs_db
async def test_a_referral_comes_first_and_goes_when_the_pain_does(user, db):
    u = await user()
    await finished(u, await names(db), {"goblet_squat": SETS["goblet_squat"]}, 1)
    await slept(u, 5)
    await rec(u)
    a = await pain(u, 5, "knee", 6)
    assert (await note(u))["note"]["type"] == "swap"
    b = await pain(u, 7, "knee", 5)
    got = (await note(u))["note"]
    assert (got["type"], got["lines"][0], set(got["based_on"]), got["ref"]) == ("referral", "Your knee pain is getting worse.", {a, b}, None)
    await pain(u, 6, "knee", 4)
    assert (await note(u))["note"]["lines"][0] == "Your knee pain got worse at one point and hasn't gone away."
    await pain(u, 5, "wrist", 9)
    assert (await note(u))["note"]["lines"][1:] == ["Your wrist pain has lasted more than a week.", "See a physiotherapist or doctor about them."]
    await pain(u, 1, "wrist", 0)
    await pain(u, 1, "knee", 0)
    assert (await note(u))["note"]["type"] == "easy_cardio"


@needs_db
@pytest.mark.parametrize("why", ["safety_hold", "parq_positive", "pregnancy", "no_profile", "no_safe_exercises"])
async def test_while_training_is_blocked_only_a_referral_or_the_facts(user, db, why):
    u = await user()
    await finished(u, await names(db), {"goblet_squat": SETS["goblet_squat"]}, 1)
    await rec(u)
    await rec(u, "maintain_plan", {}, "training", "proposed")
    assert (await note(u))["note"]["next"]
    await block(u, why)
    got = (await note(u))["note"]
    assert (got["type"], got["next"], got["lines"][1:]) == ("session", [], [cn.NO_NEXT])
    await slept(u, 5)
    assert (await note(u))["note"]["type"] == "session"                   # no word about cardio
    await pain(u, 5, "knee", 2)
    assert (await note(u))["note"]["type"] == "session"                   # nor a swap
    await pain(u, 6, "knee", 1)
    got = await note(u)
    assert got["note"]["type"] == "referral" and "doctor" in got["note"]["lines"][-1]
    assert not re.search(r"proceed|minutes at most|Swap", json.dumps(got))


@needs_db
async def test_easier_cardio_is_for_today_and_only_while_not_recovered(user):
    u = await user()
    await slept(u, 5)
    today = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    await rec(u, at=today - timedelta(seconds=1))                            # yesterday's
    assert await note(u) == EMPTY
    for kw in ({"status": "proposed"}, {"status": "rejected"}, {"until": today}, {"payload": {"intensity": "easy"}}):
        await rec(u, **kw, at=today)
        assert await note(u) == EMPTY, kw
    r = await rec(u)
    got = (await note(u))["note"]
    assert (got["lines"], got["ref"], got["type"], len(got["based_on"])) == (["Keep cardio easy today, 30 minutes at most."], r, "easy_cardio", 1)
    await slept(u, 8)                                                        # corrected since
    assert await note(u) == EMPTY


@needs_db
async def test_the_last_finished_session_as_facts(user, db):
    u = await user()
    n = await names(db)
    await finished(u, n, {"push_up": SETS["push_up"]}, 3)
    s = await finished(u, n, {"goblet_squat": SETS["goblet_squat"], "push_up": SETS["push_up"]}, 1)
    left = await finished(u, n, {"push_up": SETS["push_up"]}, 0, finish=False)
    await u.post(f"{W}/{left.id}/abandon", {})
    day = datetime.now(TZ).date() - timedelta(days=1)
    got = (await note(u))["note"]
    assert (got["type"], got["ref"], got["as_of"]) == ("session", s.done["review"]["id"], day.isoformat())
    assert got["lines"] == [f"You finished 6 sets on {day:%A}, {day.day} {day:%B}."]
    assert {x["name"]: x["target"]["load_kg"] for x in got["next"]} == {n["goblet_squat"]: 17.5, n["push_up"]: None}
    assert [x["line"] for x in got["next"]] == [f"{n['goblet_squat']}: 17.5 kg, 3 sets of 8 to 12 reps", f"{n['push_up']}: 3 sets of 8 to 14 reps"]
    assert sorted(got["based_on"]) == sorted(i for ids in s.set_ids.values() for i in ids)
    first = s.set_ids["goblet_squat"][0]
    assert (await u.client.delete(f"/api/v1/facts/exercise_sets/{first}", headers=u.h)).status_code == 204
    got = (await note(u))["note"]
    assert got["lines"][0].startswith("You finished 5 sets") and first not in got["based_on"]        # counted again, not the stored review
    assert not re.search(r"[A-Z]+_[A-Z]+|missed|planned|great|well done", json.dumps(got["lines"]))
    await slept(u, 5)
    got = (await note(u))["note"]
    assert got["next"] == [] and cn.NO_NEXT not in got["lines"]             # today's lighter targets are not next time's


@needs_db
async def test_the_line_of_two_dumbbells_a_side_and_an_exercise_pain_rules_out(user, db, owner):
    u = await user()
    n = await names(db)
    async with owner.transaction():                                          # an exercise done on each side, in the plank's place
        await owner.execute("SET LOCAL session_replication_role = replica")
        await owner.execute("UPDATE plan_exercises SET exercise_id = (SELECT id FROM exercises WHERE library_key = 'side_plank') "
                            "WHERE user_id = $1 AND exercise_id = (SELECT id FROM exercises WHERE library_key = 'plank')", u.uid)
    side = await owner.fetchval("SELECT name FROM exercises WHERE library_key = 'side_plank'")
    await finished(u, {**n, "side_plank": side}, {k: SETS[k] for k in ("farmers_carry", "goblet_squat")} | {"side_plank": SETS["plank"]}, 1)
    lines = [x["line"] for x in (await note(u))["note"]["next"]]
    assert f"{n['farmers_carry']}: 32 kg in total, 16 kg in each hand, 3 sets of 40 seconds" in lines
    assert f"{side}: 3 sets of 40 seconds on each side" in lines
    await _constraint(u.db, u.uid, "injury", "knee")                         # an injury is no active pain: no swap note
    got = (await note(u))["note"]
    assert got["type"] == "session"
    assert {x["name"]: x["line"] for x in got["next"]}[n["goblet_squat"]] == f"{n['goblet_squat']}: doesn't suit your pain right now, so swap it"


@needs_db
async def test_pain_and_cardio_in_the_session(user, db):
    u = await user()
    n = await names(db)
    s = await started(u, started_at=now(days=-1))
    await s.set(n["push_up"], 1, reps=10, rir=2, pain={"score": 2, "region": "wrist", "side": "right"})
    r = await u.client.put(f"{W}/cardio/{uuid4()}", headers=u.h, json={"idempotency_key": key(), "modality": "walk", "started_at": now(days=-1, minutes=10), "duration_min": 20,
                                         "workout_session_id": s.id, "pain": {"score": 3, "region": "knee", "side": "left"}})
    assert r.status_code == 200, r.text
    await u.post(f"{W}/{s.id}/finish", {"finished_at": now(days=-1, minutes=40)})
    lines = (await note(u))["note"]["lines"]
    assert lines[0].startswith("You finished 1 set and 20 minutes of cardio on ")
    assert lines[1:] == ["You logged right wrist pain, 2 out of 10.", "You logged left knee pain, 3 out of 10."]


@needs_db
async def test_another_users_facts_never_count(user, db):
    u, v = await user(), await user()
    await finished(u, await names(db), {"goblet_squat": SETS["goblet_squat"]}, 1)
    await pain(u, 5)
    assert await note(v) == EMPTY
