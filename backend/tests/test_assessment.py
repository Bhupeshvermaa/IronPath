"""Onboarding stage 6, slice 1: the energy and targets preview (spec §1B, §3 Screen 1; decided 22 Dec 2026).
POST /plan/assessment saves how active the user's day is, then stores BMR and TDEE (EST) and proposed targets (REC);
GET reads them back and never shows figures that today's facts no longer support."""
from __future__ import annotations

import asyncio
import dataclasses
import itertools
from datetime import date, timedelta

import httpx
import pytest

from app.domain import energy
from app.domain.assessment import MEDICAL_NOTE, SUPPORTIVE_NOTE, Facts, assess, max_deficit, still_fits
from app.db import user_tx
from app.llm.dev_provider import dev_provider
from app.main import app
from app.pipeline.orchestrator import Deps
from app.pipeline.retrieve import build_packet
from app.status import StatusBus

from .conftest import make_user, needs_db

URL = "/api/v1/plan/assessment"
NO = {q: False for q in ("heart_condition_or_high_bp", "chest_pain", "dizziness_or_fainting",
                         "other_chronic_condition", "prescribed_medication", "bone_joint_problem",
                         "supervised_activity_only")}
BASE = Facts(goal_type="fat_loss", weight_kg=70, height_cm=165, age=35, sex_for_energy="female",
             occupation_activity="light", avg_steps=None, training_days=4)


# ---------- the rules, no database ----------
def test_no_target_is_ever_below_the_floor_or_the_deficit_limit():
    """The rounding bug found on 22 Dec: 50-kcal rounding could land up to 25 kcal under the BMR floor."""
    for sex, w, h, age, occ, goal, guarded in itertools.product(
            ("female", "male", "undisclosed"), range(40, 151, 5), range(145, 196, 10), (18, 45, 75),
            ("sedentary", "moderate"), ("fat_loss", "recomposition", "muscle_gain"), ({}, {"pregnant": True}, {"cautious": True})):
        bmr = energy.bmr_mifflin(w, h, age, sex)
        tdee = energy.tdee_formula(bmr, energy.activity_factor(occ, None, 3))
        t = energy.propose_targets(goal, tdee, bmr, w, h, sex, **guarded)
        case = (sex, w, h, age, occ, goal, guarded, t)
        assert t.kcal % 50 == 0 and t.kcal >= max(bmr.value, energy.RULES["floor_kcal"][sex]), case
        limit = 0 if "pregnant" in guarded or w / (h / 100) ** 2 < 18.5 else 0.10 if "cautious" in guarded else 0.25
        assert t.kcal >= tdee.value * (1 - limit) - 1e-6, case
        assert t.carbs_g >= 0 and abs(t.protein_g * 4 + t.fat_g * 9 + t.carbs_g * 4 - t.kcal) <= 25, case


@pytest.mark.parametrize("goal", ["general_fitness", "strength", "endurance"])
def test_maintenance_is_never_under_the_estimate_and_survives_a_pregnancy(goal):
    moved = 0
    for w, age, occ in itertools.product(range(51, 111), (22, 30, 38), ("sedentary", "light", "moderate")):
        f = dataclasses.replace(BASE, goal_type=goal, weight_kg=w, age=age, occupation_activity=occ)
        a = assess(f)
        assert a.tdee.value <= a.targets.kcal < a.tdee.value + 50 and a.targets.kcal % 50 == 0
        assert a.targets.kcal - 50 * round(a.tdee.value / 50) in (0, 50)
        moved += a.targets.kcal != 50 * round(a.tdee.value / 50)
        pregnant = dataclasses.replace(f, medical=frozenset({"pregnancy"}))
        assert still_fits(pregnant, a.targets.kcal, max_deficit(f)) == "calories_only"
    assert moved > 100                                            # the profiles that used to round down


def test_goals_with_a_deficit_or_surplus_still_round_to_the_nearest_50():
    for goal, pct in (("fat_loss", -.175), ("recomposition", -.05), ("muscle_gain", .075)):
        down = 0
        for w in range(60, 111):
            f = dataclasses.replace(BASE, goal_type=goal, weight_kg=w)
            a = assess(f)
            want = 50 * round(a.tdee.value * (1 + pct) / 50)
            assert a.targets.kcal == want or a.targets.floor_applied
            down += want < a.tdee.value * (1 + pct)
            if pct < 0:                                           # a real deficit still pauses
                assert still_fits(dataclasses.replace(f, medical=frozenset({"pregnancy"})), a.targets.kcal, max_deficit(f)) == "no"
        assert down > 5


def test_the_case_that_was_under_the_floor():
    bmr = energy.bmr_mifflin(86, 150, 75, "female")               # 1261.5: rounded down to 1250 before
    t = energy.propose_targets("fat_loss", energy.tdee_formula(bmr, 1.225), bmr, 86, 150, "female")
    assert (t.kcal, t.floor_applied) == (1300, True)


def test_a_deficit_is_gentler_or_none_when_health_says_so():
    normal = assess(BASE)
    assert normal.state == "ready" and normal.targets.kcal < 0.85 * normal.tdee.value
    assert (normal.targets.protein_g, normal.notes) == (135, ())
    cautious = assess(dataclasses.replace(BASE, parq_yes=True))
    assert 0.90 * cautious.tdee.value <= cautious.targets.kcal < cautious.tdee.value
    assert cautious.targets.protein_g is not None                 # no medical flag: chat gives protein too
    for kind in ("condition", "medication_flag"):
        a = assess(dataclasses.replace(BASE, medical=frozenset({kind})))
        assert a.targets.kcal == cautious.targets.kcal and a.notes == (MEDICAL_NOTE,)
        assert (a.targets.protein_g, a.targets.fat_g, a.targets.carbs_g) == (None, None, None)
    pregnant = assess(dataclasses.replace(BASE, medical=frozenset({"pregnancy"}), parq_yes=True))
    assert pregnant.tdee.value <= pregnant.targets.kcal < pregnant.tdee.value + 50
    assert (pregnant.targets.protein_g, pregnant.notes) == (None, (MEDICAL_NOTE,))
    # a surplus goal is not raised or cut in pregnancy: maintenance only
    gain = assess(dataclasses.replace(BASE, goal_type="muscle_gain", medical=frozenset({"pregnancy"})))
    assert gain.targets.kcal == pregnant.targets.kcal
    thin = assess(dataclasses.replace(BASE, weight_kg=48))        # BMI 17.6
    assert thin.targets.kcal >= thin.tdee.value


def test_pending_clearance_and_supportive_mode_give_no_targets():
    p = assess(dataclasses.replace(BASE, clearance_pending=True))
    assert p.state == "clearance_pending" and p.bmr and p.tdee and p.targets is None
    s = assess(dataclasses.replace(BASE, supportive=True, clearance_pending=True))
    assert (s.state, s.bmr, s.tdee, s.targets, s.notes) == ("supportive", None, None, None, (SUPPORTIVE_NOTE,))


def test_every_note_is_plain_and_the_supportive_one_has_no_figures():
    import re
    assert not re.search(r"\d|calorie|kcal|deficit|diet|protein|weight", SUPPORTIVE_NOTE, re.I)
    assert "doctor" in MEDICAL_NOTE and not re.search(r"\d", MEDICAL_NOTE)


# ---------- the endpoints ----------
async def _onboard(client, h, goal="fat_loss", parq=None, pregnant=None, weight=70, upto=5):
    for body in ({"stage": "goal", "primary_goal": goal},
                 {"stage": "body", "sex_for_energy": "female", "height_cm": 165, "weight_kg": weight, "weighed": "other"},
                 {"stage": "training", "experience": "beginner", "training_days": 4, "session_minutes": 40,
                  "training_location": "gym"},
                 {"stage": "food", "diet_pattern": "vegetarian", "has_allergies": False},
                 {"stage": "health", "parq": {**NO, **(parq or {})}, "has_injuries": False,
                  "pregnant": pregnant})[:upto]:
        r = await client.patch("/api/v1/profile", json=body, headers=h)
        assert r.status_code == 200, r.text


@pytest.fixture
async def client(db, redis, settings):
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True, lock_wait_s=5.0))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c


async def _new(db, client, **kw):
    uid = await make_user(db, birth=date(date.today().year - 35, 1, 1))
    h = {"X-User-Id": str(uid)}
    await _onboard(client, h, **kw)
    return uid, h


async def _count(db, uid):
    async with user_tx(db.api, uid) as c:
        return {t: await c.fetchval(f"SELECT count(*) FROM {t} WHERE user_id = $1", uid)
                for t in ("estimates", "nutrition_targets", "coaching_events", "profile_facts", "recommendations")}


@needs_db
async def test_preview_stores_facts_estimates_and_a_proposed_target(db, client):
    uid, h = await _new(db, client)
    r = await client.get(URL, headers=h)
    assert r.json() == {"state": "not_started", "inputs": {"occupation_activity": None, "avg_steps": None},
                        "estimates": {"bmr": None, "tdee": None}, "targets": None, "notes": [], "based_on": [],
                        "started_on": None}
    r = await client.post(URL, json={"occupation_activity": "light", "avg_steps": 8200}, headers=h)
    assert r.status_code == 200, r.text
    got = r.json()
    assert got == (await client.get(URL, headers=h)).json()
    assert got["state"] == "ready"
    assert [(k, v["kind"], v["value"]) for k, v in got["inputs"].items()] == [
        ("occupation_activity", "FACT", "light"), ("avg_steps", "FACT", 8200)]
    want = assess(dataclasses.replace(BASE, avg_steps=8200))
    for name, est in (("bmr", want.bmr), ("tdee", want.tdee)):
        e = got["estimates"][name]
        assert e["kind"] == "EST" and e["value"] == {
            "value": est.value, "low": est.low, "high": est.high, "unit": "kcal/day", "method": est.method}
        assert e["value"]["low"] < e["value"]["value"] < e["value"]["high"]
    t = got["targets"]
    assert t["kind"] == "REC" and t["value"] == {
        "kcal": want.targets.kcal, "protein_g": want.targets.protein_g, "fat_g": want.targets.fat_g,
        "carbs_g": want.targets.carbs_g, "floor_applied": False, "status": "proposed", "rationale": want.targets.rationale,
        "suggested": None}
    # every id resolves, with the kind it was given
    refs = {got["inputs"]["avg_steps"]["ref"]: "FACT", got["estimates"]["bmr"]["ref"]: "EST",
            got["estimates"]["tdee"]["ref"]: "EST", t["ref"]: "REC", **{b: "FACT" for b in got["based_on"]}}
    items = (await client.get("/api/v1/memory/items", params={"ids": ",".join(refs)}, headers=h)).json()
    assert items["missing"] == [] and {i["id"]: i["kind"] for i in items["items"]} == refs
    assert {i["src_table"] for i in items["items"] if i["kind"] == "FACT"} == {"profile_facts", "measurements", "goals"}
    async with user_tx(db.api, uid) as c:
        row = await c.fetchrow("SELECT basis_estimate_ids, event_id, provenance::text FROM nutrition_targets")
        ev = await c.fetchrow("SELECT * FROM coaching_events WHERE id = $1", row["event_id"])
    assert {str(i) for i in row["basis_estimate_ids"]} == {got["estimates"][k]["ref"] for k in ("bmr", "tdee")}
    assert (ev["trigger_type"], ev["domain_decisions"][0]["reason_codes"]) == ("plan_request", ["TARGETS_PROPOSED"])
    async with user_tx(db.api, uid) as c:                         # its own recommendation, in the same status (0026)
        rec = await c.fetchrow("SELECT * FROM recommendations")
    assert (rec["rec_type"], rec["status"], str(rec["nutrition_target_id"]), rec["payload"]["kcal"], rec["payload"]["chosen"]) == (
        "nutrition_target", "proposed", t["ref"], t["value"]["kcal"], None)
    assert {str(b) for b in rec["based_on"]} == set(got["based_on"])


@needs_db
async def test_the_same_answers_write_nothing_and_new_ones_are_corrections(db, client):
    uid, h = await _new(db, client)
    first = (await client.post(URL, json={"occupation_activity": "light", "avg_steps": 8200}, headers=h)).json()
    before = await _count(db, uid)
    both = await asyncio.gather(*[client.post(URL, json={"occupation_activity": "light", "avg_steps": 8200}, headers=h)
                                  for _ in range(3)])
    assert [r.json() for r in both] == [first] * 3 and await _count(db, uid) == before
    new = (await client.post(URL, json={"occupation_activity": "heavy"}, headers=h)).json()
    assert new["inputs"]["avg_steps"] is None and new["targets"]["value"]["kcal"] > first["targets"]["value"]["kcal"]
    async with user_tx(db.api, uid) as c:
        facts = await c.fetch("SELECT value, voided_at IS NULL AS live, supersedes_id, capture_method::text AS how, lineage_id "
                              "FROM profile_facts WHERE attribute = 'occupation_activity' ORDER BY recorded_at")
        assert [(f["value"], f["live"], f["how"]) for f in facts] == [("light", False, "form"), ("heavy", True, "form")]
        assert facts[0]["lineage_id"] == facts[1]["lineage_id"] and facts[1]["supersedes_id"] is not None
        targets = await c.fetch("SELECT id, status::text, supersedes_id FROM nutrition_targets")
        assert {(str(t["id"]) == new["targets"]["ref"], t["status"], str(t["supersedes_id"])) for t in targets} == {
            (False, "superseded", "None"), (True, "proposed", first["targets"]["ref"])}
        live = await c.fetch("SELECT estimate_type FROM estimates WHERE superseded_by IS NULL ORDER BY 1")
        assert [r["estimate_type"] for r in live] == ["bmr", "tdee_formula"]


@needs_db
async def test_clearance_pending_shows_estimates_then_gentler_targets(db, client, owner):
    uid, h = await _new(db, client, parq={"bone_joint_problem": True})
    got = (await client.post(URL, json={"occupation_activity": "light"}, headers=h)).json()
    assert got["state"] == "clearance_pending" and got["estimates"]["tdee"] and got["targets"] is None
    assert "doctor" in got["notes"][0] and (await _count(db, uid))["nutrition_targets"] == 0
    await _clear(owner, uid)
    assert (await client.get(URL, headers=h)).json()["state"] == "outdated"
    got = (await client.post(URL, json={"occupation_activity": "light"}, headers=h)).json()
    tdee = got["estimates"]["tdee"]["value"]["value"]
    assert got["state"] == "ready" and tdee > got["targets"]["value"]["kcal"] >= 0.9 * tdee


async def _clear(owner, uid):
    """What resolve_parq_clearance() leaves behind (0018, covered in test_api): the yes is no longer current."""
    async with owner.transaction():
        await owner.execute("SET LOCAL session_replication_role = replica")
        await owner.execute("UPDATE health_constraints SET voided_at = now() WHERE user_id = $1 "
                            "AND constraint_type = 'parq_positive'", uid)


@needs_db
async def test_pregnancy_after_clearance_matches_what_chat_says(db, client, owner):
    """Prompt rule 17: chat gives no protein amount in pregnancy, so the preview gives none either."""
    uid, h = await _new(db, client, pregnant=True)
    assert (await client.post(URL, json={"occupation_activity": "light"}, headers=h)).json()["targets"] is None
    await _clear(owner, uid)
    got = (await client.post(URL, json={"occupation_activity": "light"}, headers=h)).json()
    v = got["targets"]["value"]
    assert v["kcal"] >= got["estimates"]["tdee"]["value"]["value"] and got["notes"] == [MEDICAL_NOTE]
    assert (v["protein_g"], v["fat_g"], v["carbs_g"]) == (None, None, None) and "protein" not in v["rationale"].lower()
    async with user_tx(db.engine, uid) as c:
        async def target_item():
            pkt = await build_packet(c, uid, ["nutrition_question"], date.today())
            return next((i["value"] for i in pkt.items if i["type"] == "nutrition_target"), None)
        assert await target_item() is None                        # a proposed target is not the user's target yet
        for table in ("nutrition_targets", "recommendations"):
            await c.execute(f"UPDATE {table} SET status = 'active' WHERE user_id = $1 AND status = 'proposed'", uid)
        assert await target_item() == {"kcal": v["kcal"]}         # and once started, no protein reaches the coach
    r = await client.post(URL, json={"occupation_activity": "heavy"}, headers=h)
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "plan_started")


@needs_db
async def test_a_changed_fact_hides_the_old_targets(db, client):
    uid, h = await _new(db, client)
    await client.post(URL, json={"occupation_activity": "light"}, headers=h)
    async with user_tx(db.api, uid) as c:                         # a pregnancy told in chat after the preview
        await c.execute("INSERT INTO health_constraints (user_id, constraint_type, description_enc, status, "
                        "capture_method) VALUES ($1, 'pregnancy', '\\x00', 'active', 'form')", uid)
    got = (await client.get(URL, headers=h)).json()
    assert (got["state"], got["targets"], got["estimates"]) == ("outdated", None, {"bmr": None, "tdee": None})
    got = (await client.post(URL, json={"occupation_activity": "light"}, headers=h)).json()
    assert got["state"] == "ready" and got["targets"]["value"]["kcal"] >= got["estimates"]["tdee"]["value"]["value"]


@needs_db
async def test_the_latest_weight_is_used(db, client):
    uid, h = await _new(db, client)
    await client.post(URL, json={"occupation_activity": "light"}, headers=h)
    for kg, ago in ((66, 0), (90, 3)):                            # told in this order; the older day is not the latest
        async with user_tx(db.api, uid) as c:
            await c.execute("INSERT INTO measurements (user_id, metric, value, unit, measured_at, local_date, series, "
                            "capture_method) VALUES ($1,'body_weight',$2,'kg', now() + interval '1 minute' - $3 * interval '1 day', "
                            "$4, 'unspecified', 'form')", uid, kg, ago, date.today() - timedelta(days=ago))
    assert (await client.get(URL, headers=h)).json()["state"] == "outdated"
    got = (await client.post(URL, json={"occupation_activity": "light"}, headers=h)).json()
    assert got["estimates"]["bmr"]["value"]["value"] == assess(dataclasses.replace(BASE, weight_kg=66)).bmr.value


@needs_db
async def test_supportive_mode_shows_and_stores_no_figures(db, client):
    uid, h = await _new(db, client)
    before = (await client.post(URL, json={"occupation_activity": "light"}, headers=h)).json()
    async with user_tx(db.engine, uid) as c:
        assert await c.fetchval("SELECT enter_supportive_mode($1)", uid)
    counts = await _count(db, uid)
    for r in (await client.get(URL, headers=h),
              await client.post(URL, json={"occupation_activity": "moderate"}, headers=h)):
        got = r.json()
        assert (got["state"], got["estimates"], got["targets"], got["notes"], got["based_on"]) == (
            "supportive", {"bmr": None, "tdee": None}, None, [SUPPORTIVE_NOTE], [])
    assert got["inputs"]["occupation_activity"]["value"] == "moderate"           # the answer itself is kept
    after = await _count(db, uid)
    assert (after["estimates"], after["nutrition_targets"]) == (counts["estimates"], counts["nutrition_targets"])
    async with user_tx(db.api, uid) as c:                          # the old proposal can no longer be started
        assert await c.fetchval("SELECT status::text FROM nutrition_targets WHERE id = $1::uuid",
                                before["targets"]["ref"]) == "expired"


@needs_db
async def test_refusals_write_nothing(db, client):
    uid, h = await _new(db, client, upto=4)
    before = await _count(db, uid)
    r = await client.post(URL, json={"occupation_activity": "light"}, headers=h)
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "onboarding_unfinished")
    assert (await client.get(URL, headers=h)).json()["state"] == "not_started"
    uid2, h2 = await _new(db, client)
    before2 = await _count(db, uid2)
    for body in ({}, {"occupation_activity": "lazy"}, {"occupation_activity": "light", "avg_steps": -1},
                 {"occupation_activity": "light", "avg_steps": 60001}, {"occupation_activity": "light", "avg_steps": 7500.5},
                 {"occupation_activity": "light", "avg_steps": True}, {"occupation_activity": "light", "kcal": 900}):
        assert (await client.post(URL, json=body, headers=h2)).status_code == 422, body
    assert (await _count(db, uid), await _count(db, uid2)) == (before, before2)
    assert (await client.get(URL)).status_code == 401 and (await client.post(URL, json={})).status_code == 401


@needs_db
async def test_a_missing_or_unusable_fact_is_named_not_guessed(db, client):
    uid, h = await _new(db, client)
    async with user_tx(db.api, uid) as c:
        await c.execute("UPDATE measurements SET voided_at = now() WHERE metric = 'body_weight'")
        await c.execute("UPDATE goals SET voided_at = now()")
        old = await c.fetchval("SELECT id FROM profile_current WHERE attribute = 'height_cm'")
        await c.execute("UPDATE profile_facts SET voided_at = now() WHERE id = $1", old)
        await c.execute("INSERT INTO profile_facts (user_id, attribute, value, effective_from, capture_method, supersedes_id) "
                        "VALUES ($1,'height_cm',$2,$3,'form',$4)", uid, 5.5, date.today(), old)   # feet, not cm
    r = await client.post(URL, json={"occupation_activity": "light"}, headers=h)
    assert (r.status_code, r.json()["detail"]["code"], r.json()["detail"]["missing"]) == (
        409, "missing_facts", ["goal", "height_cm", "weight_kg"])
    assert (await _count(db, uid))["estimates"] == 0


@needs_db
async def test_it_waits_for_a_chat_turn_and_writes_nothing_meanwhile(db, client, redis):
    uid, h = await _new(db, client)
    app.state.deps = dataclasses.replace(app.state.deps, settings=dataclasses.replace(
        app.state.deps.settings, lock_wait_s=0.2))
    before = await _count(db, uid)
    await redis.set(f"lock:user:{uid}", "a chat turn", px=5000)
    r = await client.post(URL, json={"occupation_activity": "light"}, headers=h)
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "busy") and await _count(db, uid) == before


@needs_db
async def test_another_user_sees_none_of_it(db, client):
    _, h = await _new(db, client)
    await client.post(URL, json={"occupation_activity": "light"}, headers=h)
    _, other = await _new(db, client)
    assert (await client.get(URL, headers=other)).json()["state"] == "not_started"


@needs_db
async def test_a_target_has_all_its_macros_or_none(db, client):
    import asyncpg
    uid, _ = await _new(db, client)
    for protein, fat, carbs, ok in ((None, None, None, True), (100, 60, 200, True), (100, None, 200, False)):
        async def insert():
            async with user_tx(db.engine, uid) as c:
                await c.execute("INSERT INTO nutrition_targets (user_id, kcal, protein_g, fat_g, carbs_g, floor_applied, "
                                "basis_estimate_ids, rationale, status) VALUES ($1,1800,$2,$3,$4,false,'{}','x','expired')",
                                uid, protein, fat, carbs)
        if ok:
            await insert()
        else:
            with pytest.raises(asyncpg.CheckViolationError):
                await insert()
