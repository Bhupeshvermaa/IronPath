"""Onboarding stage 6, slice 4: adjusting the targets, starting the plan and the accept gap (0026, decided 22 Dec 2026)."""
from __future__ import annotations

import asyncio
import dataclasses
import itertools
from datetime import date, datetime
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import asyncpg
import httpx
import pytest

from app.db import user_tx
from app.domain import energy
from app.domain.assessment import (MEDICAL_NOTE, OUTDATED_NOTE, REVIEW_NOTE, SUPPORTIVE_NOTE, adjust, assess, max_deficit, still_fits)
from app.domain.plan import BLOCKED_NOTES
from app.llm.dev_provider import dev_provider
from app.main import app
from app.llm.provider import ScriptedProvider
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.pipeline.retrieve import build_packet
from app.status import StatusBus

from .conftest import make_user, needs_db
from .test_assessment import BASE, _onboard
from .test_plan import _constraint, _hold
from .test_pipeline import extraction
from .test_turn_robustness import _pain, grounded_composer

A, T, ADJUST, START = (f"/api/v1/plan/{x}" for x in ("assessment", "training", "targets/adjust", "start"))
TABLES = ("workout_plans", "nutrition_targets", "recommendations", "coaching_events")


# ---------- the limits, no database ----------
def refused(f, a, **chosen):
    with pytest.raises(energy.OutOfRange) as e:
        adjust(f, a, **chosen)
    return e.value.field, e.value.low, e.value.high


HEALTH = ({}, {"parq_yes": True}, {"medical": frozenset({"condition"})}, {"medical": frozenset({"medication_flag"})},
          {"medical": frozenset({"pregnancy"})})


def test_calories_stop_exactly_at_the_limits():
    """Every goal, sex, size and health flag: the first number outside is refused, the last one inside is kept as given."""
    for goal, sex, (w, h), health in itertools.product(energy.RULES["protein_range_g_per_kg"], ("female", "male", "undisclosed"),
                                                       ((45, 175), (57, 165), (80, 170), (140, 165)), HEALTH):
        f = dataclasses.replace(BASE, goal_type=goal, sex_for_energy=sex, weight_kg=w, height_cm=h, **health)
        a, case = assess(f), (goal, sex, w, h, health)
        limit = 0 if "pregnancy" in f.medical or w / (h / 100) ** 2 < 18.5 else 0.10 if health else 0.25
        _, low, high = refused(f, a, kcal=1)
        assert low >= max(a.bmr.value, energy.RULES["floor_kcal"][sex], a.tdee.value * (1 - limit)) > low - 1, case
        assert high <= max(a.tdee.value * 1.10, a.targets.kcal) and low <= a.targets.kcal <= high, case
        assert adjust(f, a, low).kcal == low and adjust(f, a, high).kcal == high, case
        assert refused(f, a, kcal=low - 1) == refused(f, a, kcal=high + 1) == ("kcal", low, high), case


def test_protein_and_fat_stop_at_the_spec_ranges_and_the_coachs_own_always_pass():
    for goal, w in itertools.product(energy.RULES["protein_range_g_per_kg"], range(45, 160)):
        f = dataclasses.replace(BASE, goal_type=goal, weight_kg=w)
        a = assess(f)
        t, ref = a.targets, energy.reference_weight(w, f.height_cm)
        same = adjust(f, a, t.kcal, t.protein_g, t.fat_g)
        assert (same.kcal, same.protein_g, same.fat_g, same.carbs_g) == (t.kcal, t.protein_g, t.fat_g, t.carbs_g)
        lo, hi = energy.RULES["protein_range_g_per_kg"][goal]
        _, low, high = refused(f, a, kcal=t.kcal, protein_g=0)
        assert lo * ref <= low + 1e-9 < lo * ref + 1 and hi * ref - 1 < high <= hi * ref + 1e-9, (goal, w)
        assert refused(f, a, kcal=t.kcal, protein_g=high + 1) == ("protein_g", low, high)
        field, low, high = refused(f, a, kcal=t.kcal, fat_g=0)
        least = max(0.6 * w, 0.2 * t.kcal / 9)
        assert field == "fat_g" and min(least, t.fat_g) <= low < least + 1 and high <= max(0.4 * t.kcal / 9, t.fat_g)
        assert refused(f, a, kcal=t.kcal, fat_g=high + 1) == ("fat_g", low, high)


def test_what_is_left_out_is_worked_out_and_carbs_are_never_below_zero():
    a = assess(BASE)
    got = adjust(BASE, a, a.targets.kcal + 200)
    assert got.protein_g == a.targets.protein_g and got.carbs_g > a.targets.carbs_g and "chose" in got.rationale
    got = adjust(BASE, a, a.targets.kcal, fat_g=50)
    assert got.fat_g == 50 and abs(got.protein_g * 4 + 450 + got.carbs_g * 4 - got.kcal) <= 10
    # protein and fat can each be allowed and still be more than the calories together
    est = lambda v: energy.Estimate(v, v - 100, v + 100, "kcal/day", "x", "1", {})
    limits = dict(goal_type="fat_loss", tdee=est(1700), bmr=est(900), weight_kg=130, height_cm=220, sex_for_energy="female",
                  suggested=energy.propose_targets("fat_loss", est(1700), est(900), 130, 220, "female"), kcal=1564)
    assert energy.adjust_targets(protein_g=208, fat_g=78, **limits).carbs_g >= 0
    with pytest.raises(energy.OutOfRange) as e:
        energy.adjust_targets(protein_g=286, fat_g=78, **limits)
    assert (e.value.field, e.value.low) == ("carbs_g", 0)


def test_a_medical_user_sets_calories_only():
    for kind in ("condition", "medication_flag", "pregnancy"):
        f = dataclasses.replace(BASE, medical=frozenset({kind}))
        a = assess(f)
        got = adjust(f, a, a.targets.kcal + 20)
        assert (got.protein_g, got.fat_g, got.carbs_g) == (None, None, None) and "rotein" not in got.rationale
        for more in ({"protein_g": 100}, {"fat_g": 50}):
            with pytest.raises(ValueError):
                adjust(f, a, a.targets.kcal, **more)


def test_a_started_target_is_hidden_only_for_a_health_reason():
    low = 1600                                                     # under a 10% deficit, inside a 25% one
    assert max_deficit(BASE) == 0.25 and assess(BASE).tdee.value * 0.9 > low > assess(BASE).tdee.value * 0.75
    yes = lambda kcal=low, then=0.25, **kw: still_fits(dataclasses.replace(BASE, **kw), kcal, then)
    assert yes() == yes(weight_kg=120) == yes(then=0.1, parq_yes=True) == "yes"          # a new weight changes nothing
    assert yes(parq_yes=True) == yes(weight_kg=48) == yes(medical=frozenset({"pregnancy"})) == "no"
    assert yes(medical=frozenset({"condition"})) == "no" and yes(9000, medical=frozenset({"condition"})) == "calories_only"
    assert yes(9000, clearance_pending=True) == yes(9000, supportive=True) == still_fits(None, 9000, 0.25) == "no"


# ---------- the endpoints ----------
@pytest.fixture
async def client(db, redis, settings):
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True, lock_wait_s=5.0))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c


class U:
    """A made-up user who finished onboarding and has a proposed plan and targets."""
    def __init__(self, db, client, uid):
        self.db, self.client, self.uid, self.h = db, client, uid, {"X-User-Id": str(uid)}

    async def post(self, url, body=None, want=200):
        r = await self.client.post(url, json=body, headers=self.h)
        assert r.status_code == want, r.text
        return r.json() if want == 200 else r.json()["detail"]

    async def get(self, url):
        return (await self.client.get(url, headers=self.h)).json()

    async def rows(self):
        async with user_tx(self.db.api, self.uid) as c:
            return {t: [tuple(r.values()) for r in await c.fetch(f"SELECT * FROM {t} ORDER BY id")] for t in TABLES}

    async def status(self):
        async with user_tx(self.db.api, self.uid) as c:
            return {t: sorted(r[0] for r in await c.fetch(f"SELECT status::text FROM {t}")) for t in TABLES[:3]}

    async def one(self, sql, *a):
        async with user_tx(self.db.api, self.uid) as c:
            return await c.fetchrow(sql, *a)

    async def set_fact(self, attribute, value):
        async with user_tx(self.db.api, self.uid) as c:
            old = await c.fetchval("SELECT id FROM profile_current WHERE attribute = $1", attribute)
            await c.execute("UPDATE profile_facts SET voided_at = now() WHERE id = $1", old)
            await c.execute("INSERT INTO profile_facts (user_id, attribute, value, capture_method, supersedes_id) "
                            "VALUES ($1,$2,$3,'form',$4)", self.uid, attribute, value, old)

    async def weigh(self, kg):
        async with user_tx(self.db.api, self.uid) as c:
            await c.execute("INSERT INTO measurements (user_id, metric, value, unit, measured_at, local_date, series, capture_method) "
                            "VALUES ($1,'body_weight',$2,'kg', now() + interval '1 minute', $3, 'unspecified', 'form')",
                            self.uid, kg, date.today())

    async def supportive(self):
        async with user_tx(self.db.engine, self.uid) as c:
            await c.execute("SELECT enter_supportive_mode($1)", self.uid)

    async def propose(self):
        self.targets = (await self.post(A, {"occupation_activity": "light"}))["targets"]
        self.plan = (await self.post(T))["plan"]
        return self

    def ids(self, **kw):
        return {"plan_id": self.plan and self.plan["ref"], "targets_id": self.targets and self.targets["ref"], **kw}

    def adjust_body(self, **kw):
        return {"targets_id": self.targets["ref"], "kcal": self.targets["value"]["kcal"], **kw}

    async def refuses(self, url, body, code, **more):
        """A 409 with that code, and not one row different."""
        before = await self.rows()
        got = await self.post(url, body, 409)
        assert (got["code"], {k: got[k] for k in more}) == (code, more) and await self.rows() == before
        return got


@pytest.fixture
def user(db, client):
    async def make(propose=True, **kw):
        uid = await make_user(db, birth=date(date.today().year - 35, 1, 1))
        u = U(db, client, uid)
        await _onboard(client, u.h, **kw)
        return await u.propose() if propose else u
    return make


@needs_db
async def test_adjusting_keeps_the_coachs_figures_and_the_diff(user):
    u = await user()
    was = u.targets["value"]
    got = await u.post(ADJUST, u.adjust_body(kcal=was["kcal"] + 130, protein_g=was["protein_g"] - 6))
    v = got["targets"]["value"]
    assert got == await u.get(A) and got["state"] == "ready" and got["targets"]["ref"] != u.targets["ref"]
    assert (v["kcal"], v["protein_g"], v["status"]) == (was["kcal"] + 130, was["protein_g"] - 6, "proposed")
    assert v["suggested"] == {k: was[k] for k in ("kcal", "protein_g", "fat_g", "carbs_g", "floor_applied")}
    assert str(was["kcal"]) in v["rationale"] and "chose" in v["rationale"]
    first = await u.one("SELECT status::text, user_edit, responded_at FROM recommendations WHERE nutrition_target_id = $1::uuid",
                        u.targets["ref"])
    want = {k: {"from": was[k], "to": v[k]} for k in ("kcal", "protein_g", "fat_g", "carbs_g") if was[k] != v[k]}
    assert (first["status"], first["user_edit"]) == ("modified", want) and first["responded_at"] and {"kcal", "protein_g"} <= set(want)
    new = await u.one("SELECT r.status::text, r.supersedes_id, r.user_edit, t.supersedes_id AS old, t.basis_estimate_ids, "
                      "e.domain_decisions FROM recommendations r JOIN nutrition_targets t ON t.id = r.nutrition_target_id "
                      "JOIN coaching_events e ON e.id = t.event_id WHERE t.id = $1::uuid", got["targets"]["ref"])
    assert new["status"] == "proposed" and str(new["old"]) == u.targets["ref"] and new["supersedes_id"] and new["user_edit"] is None
    assert len(new["basis_estimate_ids"]) == 2 and new["domain_decisions"][0]["reason_codes"] == ["TARGETS_ADJUSTED"]
    assert (await u.status())["nutrition_targets"] == ["proposed", "superseded"]
    # the same again, and the same stage 6 answers again: nothing is written and the user's figures stay
    before = await u.rows()
    u.targets = got["targets"]
    assert await u.post(ADJUST, u.adjust_body(protein_g=v["protein_g"])) == got
    assert await u.post(A, {"occupation_activity": "light"}) == got and await u.rows() == before
    # twice: the coach's own figures are still the ones shown beside it
    again = await u.post(ADJUST, u.adjust_body(kcal=v["kcal"] + 10))
    assert again["targets"]["value"]["suggested"] == v["suggested"]
    await u.refuses(ADJUST, u.adjust_body(kcal=v["kcal"] + 20), "changed")                    # an old tab's target
    # back to the coach's own: no longer the user's edit
    u.targets = again["targets"]
    back = await u.post(ADJUST, u.adjust_body(kcal=was["kcal"]))
    assert back["targets"]["value"] == was
    assert (await u.status())["recommendations"] == ["modified"] * 3 + ["proposed"] * 2          # targets and plan


@needs_db
async def test_figures_outside_the_limits_are_refused_with_the_range(user):
    u = await user()
    before, a = await u.rows(), assess(dataclasses.replace(BASE, training_days=4))
    low, high = energy.lowest_kcal(a.tdee, a.bmr, "female", 0.25), a.tdee.value * 1.1
    for body, field in (({"kcal": int(low) - 1}, "kcal"), ({"kcal": int(high) + 1}, "kcal"), ({"protein_g": 400}, "protein_g"),
                        ({"protein_g": 10}, "protein_g"), ({"fat_g": 5}, "fat_g"), ({"fat_g": 200}, "fat_g")):
        d = await u.post(ADJUST, u.adjust_body(**body), 422)
        assert (d["code"], d["field"]) == ("out_of_range", field) and str(d["low"]) in d["message"] and str(d["high"]) in d["message"]
    for body in ({"kcal": 1800.5}, {"kcal": "1800"}, {"kcal": True}, {"carbs_g": 100}, {"kcal": None}, {"targets_id": "x"}):
        await u.post(ADJUST, u.adjust_body(**body), 422)
    assert await u.rows() == before


@needs_db
async def test_protein_and_fat_above_the_calories_are_refused(user, monkeypatch):
    u = await user()
    monkeypatch.setitem(energy.RULES, "fat_max_pct_kcal", 1.0)           # only so the carbs rule is the one that speaks
    v, before = u.targets["value"], await u.rows()
    exact = (v["kcal"] - v["protein_g"] * 4) // 9
    d = await u.post(ADJUST, u.adjust_body(protein_g=v["protein_g"], fat_g=exact + 1), 422)
    assert (d["code"], d["field"], d["low"]) == ("out_of_range", "carbs_g", 0) and await u.rows() == before
    got = await u.post(ADJUST, u.adjust_body(protein_g=v["protein_g"], fat_g=exact))
    assert got["targets"]["value"]["carbs_g"] == 0


@needs_db
async def test_medical_users_adjust_calories_only(user):
    u = await user()
    await _constraint(u.db, u.uid, "condition")
    await u.propose()
    for more in ({"protein_g": 100}, {"fat_g": 50}):
        d = await u.post(ADJUST, u.adjust_body(**more), 422)
        assert (d["code"], d["message"]) == ("calories_only", MEDICAL_NOTE)
    got = await u.post(ADJUST, u.adjust_body(kcal=u.targets["value"]["kcal"] + 30))
    v = got["targets"]["value"]
    assert (v["protein_g"], v["fat_g"], v["carbs_g"], v["suggested"]["protein_g"]) == (None,) * 4 and got["notes"] == [MEDICAL_NOTE]


@needs_db
async def test_adjust_is_refused_when_it_should_be(user, redis):
    u = await user()
    await _hold(u.db, u.uid)
    await u.refuses(ADJUST, u.adjust_body(), "on_hold", message=BLOCKED_NOTES["on_hold"])
    u = await user()
    await _constraint(u.db, u.uid, "parq_positive")
    await u.refuses(ADJUST, u.adjust_body(), "clearance_pending")
    u = await user()
    await u.weigh(90)
    await u.refuses(ADJUST, u.adjust_body(), "outdated")
    u = await user()
    await u.supportive()
    got = await u.refuses(ADJUST, u.adjust_body(kcal=1), "supportive", message=SUPPORTIVE_NOTE)
    assert set(got) == {"code", "message"}
    async with user_tx(u.db.api, u.uid) as c:                               # said also when a fact is missing
        await c.execute("UPDATE goals SET voided_at = now()")
    await u.refuses(ADJUST, u.adjust_body(), "supportive")
    u = await user(propose=False)
    await u.refuses(ADJUST, {"targets_id": str(uuid4()), "kcal": 1800}, "not_started")
    u2 = await user()
    await u2.refuses(ADJUST, u2.adjust_body(targets_id=str(uuid4())), "changed")
    await u2.post(START, u2.ids())
    await u2.refuses(ADJUST, u2.adjust_body(), "plan_started")
    u = await user(propose=False, upto=4)
    await u.refuses(ADJUST, {"targets_id": str(uuid4()), "kcal": 1800}, "onboarding_unfinished")
    await u.refuses(START, {"plan_id": str(uuid4())}, "onboarding_unfinished")


@needs_db
async def test_start_makes_everything_active_together(user):
    u = await user()
    adjusted = await u.post(ADJUST, u.adjust_body(kcal=u.targets["value"]["kcal"] + 100))
    u.targets = adjusted["targets"]
    week = (await u.get(T))["plan"]["value"]["sessions"]
    got = await u.post(START, u.ids())
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    assert got == {"state": "started", "started_on": today, **u.ids()}
    assert await u.status() == {"workout_plans": ["active"], "nutrition_targets": ["active", "superseded"],
                                "recommendations": ["active", "active", "modified"]}
    row = await u.one("SELECT p.valid_from AS p, t.valid_from AS t FROM workout_plans p, nutrition_targets t WHERE t.status = 'active'")
    assert row["p"].isoformat() == row["t"].isoformat() == today
    ev = await u.one("SELECT * FROM coaching_events WHERE trigger_ref = $1::uuid", u.plan["ref"])
    assert (ev["trigger_type"], ev["domain_decisions"][0]["reason_codes"]) == ("plan_request", ["PLAN_STARTED", "TARGETS_STARTED"])
    a, t = await u.get(A), await u.get(T)
    assert (a["state"], a["started_on"], a["targets"]["value"]) == ("started", today, {**u.targets["value"], "status": "active"})
    assert a["estimates"]["tdee"] and (t["state"], t["started_on"], t["plan"]["value"]["sessions"]) == ("started", today, week)
    # again: the same answer and nothing written; other ids are refused
    before = await u.rows()
    assert await u.post(START, u.ids()) == got and await u.rows() == before
    await u.refuses(START, u.ids(plan_id=str(uuid4())), "plan_started")
    await u.refuses(START, u.ids(targets_id=None), "plan_started")
    await u.refuses(A, {"occupation_activity": "heavy"}, "plan_started")
    await u.refuses(T, None, "plan_started")
    # chat sees the week and the target, with the day it began
    async with user_tx(u.db.engine, u.uid) as c:
        pkt = await build_packet(c, u.uid, ["nutrition_question"], date.today())
    [item] = [i for i in pkt.items if i["type"] == "nutrition_target"]
    assert item["value"]["kcal"] == u.targets["value"]["kcal"] and item["since"] == today


@needs_db
async def test_three_starts_at_once_start_once(user, client):
    u = await user()
    got = await asyncio.gather(*[client.post(START, json=u.ids(), headers=u.h) for _ in range(3)])
    assert [r.status_code for r in got] == [200] * 3 and len({r.text for r in got}) == 1
    async with user_tx(u.db.api, u.uid) as c:
        assert await c.fetchval("SELECT count(*) FROM coaching_events WHERE trigger_ref = $1::uuid", u.plan["ref"]) == 1


@needs_db
async def test_a_failure_halfway_changes_nothing(user, owner):
    u = await user()
    before = await u.rows()
    await owner.execute("CREATE FUNCTION boom() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'boom'; END $$")
    await owner.execute("CREATE TRIGGER boom BEFORE UPDATE ON nutrition_targets FOR EACH ROW EXECUTE FUNCTION boom()")
    try:
        with pytest.raises(asyncpg.RaiseError):                 # the plan was already set active in this transaction
            await u.client.post(START, json=u.ids(), headers=u.h)
    finally:
        await owner.execute("DROP TRIGGER boom ON nutrition_targets")
        await owner.execute("DROP FUNCTION boom()")
    assert await u.rows() == before
    assert (await u.post(START, u.ids()))["state"] == "started"


@needs_db
@pytest.mark.parametrize("why", ["on_hold", "clearance_pending", "pregnancy", "no_safe_exercises"])
async def test_start_checks_health_again(user, why):
    u = await user()
    if why == "on_hold":
        await _hold(u.db, u.uid)
    else:
        await _constraint(u.db, u.uid, *{"clearance_pending": ("parq_positive",), "pregnancy": ("pregnancy",),
                                         "no_safe_exercises": ("pain", "shin", (), 5)}[why])
    await u.refuses(START, u.ids(), why, message=BLOCKED_NOTES[why])


@needs_db
async def test_start_refuses_what_todays_facts_no_longer_give(user):
    u = await user()
    await u.weigh(90)
    await u.refuses(START, u.ids(), "outdated", outdated=["targets"], message=OUTDATED_NOTE)
    await _constraint(u.db, u.uid, "pain", "knee", (), 6)
    await u.refuses(START, u.ids(), "outdated", outdated=["plan", "targets"])
    assert (await u.get(A))["state"] == (await u.get(T))["state"] == "outdated"
    await u.propose()
    old = u.ids()
    await u.weigh(91)
    await u.propose()
    await u.refuses(START, old, "changed")                                 # the screen still shows the last ones
    await u.refuses(START, u.ids(plan_id=str(uuid4())), "changed")
    assert (await u.post(START, u.ids()))["state"] == "started"


@needs_db
async def test_an_edit_is_not_outdated_but_must_fit_todays_limits(user):
    """A stricter limit with the same suggestion: maintenance is suggested before and after, the user's cut is not allowed."""
    u = await user(goal="general_fitness")
    tdee = (await u.get(A))["estimates"]["tdee"]["value"]["value"]
    u.targets = (await u.post(ADJUST, u.adjust_body(kcal=round(tdee * 0.8))))["targets"]
    assert (await u.get(A))["state"] == "ready"
    parq = (await u.one("SELECT value FROM profile_current WHERE attribute = 'parq_answers'"))["value"]
    await u.set_fact("parq_answers", {**parq, "bone_joint_problem": True})            # a yes a doctor has cleared: 10%
    assert (await u.get(A))["state"] == "outdated"
    await u.refuses(ADJUST, u.adjust_body(), "outdated")
    await u.refuses(START, u.ids(), "outdated", outdated=["plan", "targets"] if (await u.get(T))["state"] == "outdated" else ["targets"])
    await u.propose()
    assert u.targets["value"]["suggested"] is None                                     # worked out again, the edit is gone
    u.targets = (await u.post(ADJUST, u.adjust_body(kcal=round(tdee * 0.95))))["targets"]
    assert (await u.post(START, u.ids()))["state"] == "started"


@needs_db
async def test_an_edit_is_outdated_when_the_coach_would_suggest_something_else(user):
    """Every figure is the user's own and still allowed, but it was chosen beside a suggestion that is no longer made."""
    u = await user()
    v = u.targets["value"]
    u.targets = (await u.post(ADJUST, u.adjust_body(kcal=v["kcal"] + 60, protein_g=v["protein_g"], fat_g=v["fat_g"])))["targets"]
    assert (await u.get(A))["state"] == "ready"
    async with user_tx(u.db.api, u.uid) as c:                               # a new goal: the energy estimates stay the same
        await c.execute("UPDATE goals SET voided_at = now()")
        await c.execute("INSERT INTO goals (user_id, goal_type, capture_method) VALUES ($1,'muscle_gain','form')", u.uid)
    assert (await u.get(A))["state"] == "outdated"
    await u.refuses(ADJUST, u.adjust_body(kcal=v["kcal"] + 70), "outdated")
    await u.refuses(START, u.ids(), "outdated", outdated=["plan", "targets"])


@needs_db
async def test_missing_pieces_are_named(user):
    u = await user(propose=False)
    await u.refuses(START, {"plan_id": str(uuid4())}, "plan_missing")
    plan = (await u.post(T))["plan"]["ref"]
    await u.refuses(START, {"plan_id": plan}, "targets_missing")
    async with user_tx(u.db.api, u.uid) as c:
        await c.execute("UPDATE goals SET voided_at = now()")
    await u.refuses(START, {"plan_id": plan}, "missing_facts", missing=["goal"])


@needs_db
async def test_supportive_mode_starts_the_plan_alone(user):
    u = await user()
    await u.supportive()
    got = await u.post(START, u.ids())
    assert (got["state"], got["targets_id"]) == ("started", None)
    assert await u.status() == {"workout_plans": ["active"], "nutrition_targets": ["expired"], "recommendations": ["active", "expired"]}
    before = await u.rows()
    assert await u.post(START, u.ids(targets_id=None)) == await u.post(START, u.ids()) == got and await u.rows() == before
    a = await u.get(A)
    assert (a["state"], a["targets"], a["estimates"], a["started_on"]) == (
        "supportive", None, {"bmr": None, "tdee": None}, got["started_on"])
    assert (await u.get(T))["state"] == "started"
    async with user_tx(u.db.api, u.uid) as c:                               # the mode ends later: no targets were started
        await c.execute("UPDATE users SET nutrition_mode = 'standard' WHERE id = $1", u.uid)
    a = await u.get(A)
    assert (a["state"], a["targets"], a["estimates"]) == ("started", None, {"bmr": None, "tdee": None})
    # no targets were ever worked out
    u = await user(propose=False)
    await u.supportive()
    plan = (await u.post(T))["plan"]["ref"]
    assert (await u.post(START, {"plan_id": plan}))["state"] == "started"


@needs_db
async def test_what_was_started_stays_until_health_says_otherwise(user, owner):
    u = await user()
    await u.post(START, u.ids())
    started = await u.get(A), await u.get(T)
    await u.weigh(90)
    await u.set_fact("training_location", "home")
    assert (await u.get(A), await u.get(T)) == started
    await _constraint(u.db, u.uid, "pregnancy")
    a, t = await u.get(A), await u.get(T)
    assert (a["state"], a["targets"], a["estimates"], a["notes"]) == ("started", None, {"bmr": None, "tdee": None}, [REVIEW_NOTE])
    assert (t["state"], t["plan"], t["started_on"]) == ("pregnancy", None, a["started_on"])
    assert await u.status() == {"workout_plans": ["active"], "nutrition_targets": ["active"], "recommendations": ["active"] * 2}
    u = await user(goal="general_fitness")                                  # maintenance still fits: calories only
    await u.post(START, u.ids())
    await _constraint(u.db, u.uid, "condition")
    a = await u.get(A)
    v = a["targets"]["value"]
    assert (v["kcal"], v["protein_g"], v["carbs_g"], a["notes"]) == (u.targets["value"]["kcal"], None, None, [MEDICAL_NOTE])
    assert "rotein" not in v["rationale"]
    u = await user()
    await u.post(START, u.ids())
    await u.supportive()
    a = await u.get(A)
    assert (a["state"], a["targets"], a["based_on"]) == ("supportive", None, [])
    again = await u.post(START, u.ids())
    assert again["state"] == "started" and again["targets_id"] is None


@needs_db
async def test_both_wait_for_a_chat_turn_and_stay_with_their_owner(user, redis, client):
    u, other = await user(), await user()
    await other.refuses(START, u.ids(), "changed")
    await other.refuses(ADJUST, u.adjust_body(), "changed")
    app.state.deps = dataclasses.replace(app.state.deps, settings=dataclasses.replace(app.state.deps.settings, lock_wait_s=0.2))
    await redis.set(f"lock:user:{u.uid}", "a chat turn", px=5000)
    await u.refuses(START, u.ids(), "busy")
    await u.refuses(ADJUST, u.adjust_body(), "busy")
    await redis.delete(f"lock:user:{u.uid}")
    for url in (START, ADJUST):
        assert (await client.post(url, json={})).status_code == 401


# ---------- the accept gap ----------
async def _respond(u, rec, action):
    return await u.client.post(f"/api/v1/recommendations/{rec}/respond", json={"action": action}, headers=u.h)


@needs_db
async def test_a_plan_or_target_is_never_answered_on_the_accept_route(user):
    u = await user()
    recs = {k: (await u.one(f"SELECT id FROM recommendations WHERE {k} IS NOT NULL"))["id"] for k in ("plan_id", "nutrition_target_id")}
    use = {"plan_id": {"accept": "start", "modify": "training", "reject": "training"},
           "nutrition_target_id": {"accept": "start", "modify": "targets/adjust", "reject": "targets/adjust"}}
    for start in (False, True):
        if start:
            await u.post(START, u.ids())
        before = await u.rows()
        for (link, rec), action in itertools.product(recs.items(), ("accept", "modify", "reject")):
            r = await _respond(u, rec, action)
            d = r.json()["detail"]
            assert (r.status_code, d["code"], d["use"][0]) == (409, "use_plan_routes", f"/api/v1/plan/{use[link][action]}")
        assert "/api/v1/plan/assessment" in (await _respond(u, recs["nutrition_target_id"], "reject")).json()["detail"]["use"]
        assert await u.rows() == before
    assert (await _respond(await user(), recs["plan_id"], "accept")).status_code == 409


async def _chat_rec(u, domain, rec_type, status="proposed"):
    async with user_tx(u.db.engine, u.uid) as c:
        ev = await c.fetchval("SELECT id FROM coaching_events LIMIT 1")
        return await c.fetchval("INSERT INTO recommendations (user_id, event_id, domain, rec_type, payload, rationale, based_on, status) "
                                "VALUES ($1,$2,$3,$4,'{}','x',$5,$6::rec_status) RETURNING id", u.uid, ev, domain, rec_type, [ev], status)


@needs_db
async def test_chats_own_recommendations(user):
    u = await user()
    for domain, kind in (("training", "plan_change"), ("nutrition", "target_change")):
        rec = await _chat_rec(u, domain, kind)
        for action in ("accept", "modify"):
            r = await _respond(u, rec, action)
            assert (r.status_code, r.json()["detail"]["code"]) == (409, "not_available_yet")
        r = await _respond(u, rec, "reject")
        assert (r.status_code, r.json()) == (200, {"id": str(rec), "status": "rejected"})
        assert (await _respond(u, rec, "reject")).status_code == 409                  # answered once
    for action, status in (("accept", "active"), ("modify", "modified"), ("reject", "rejected")):
        rec = await _chat_rec(u, "cardio", "cardio_cap")
        assert (await _respond(u, rec, action)).json()["status"] == status
    assert (await _respond(u, uuid4(), "accept")).status_code == 409


@needs_db
async def test_the_dashboard_note_is_never_the_plan_or_the_targets(user):
    u = await user()
    assert (await u.get("/api/v1/dashboard"))["cards"]["coach_note"]["state"] == "empty"
    await u.post(START, u.ids())
    rec = await _chat_rec(u, "cardio", "cardio_cap", "active")
    note = (await u.get("/api/v1/dashboard"))["cards"]["coach_note"]
    assert note["recommendation"]["ref"] == str(rec)


@needs_db
async def test_chat_never_replaces_the_recommendation_of_a_plan(user, owner, redis, settings):
    """S9 replaces the last recommendation of a type, but one that belongs to a plan follows only the plan, even if a
    later version gave both the same type."""
    u = await user()
    await u.post(START, u.ids())
    async with owner.transaction():
        await owner.execute("SET LOCAL session_replication_role = replica")
        await owner.execute("UPDATE recommendations SET rec_type = 'substitution' WHERE plan_id = $1::uuid", u.plan["ref"])
    p = ScriptedProvider(fast=[extraction(["log_workout"], [_pain("knee hurts 6/10")])], reasoning=grounded_composer)
    out = await run_chat_turn(Deps(db=u.db, redis=redis, provider=p, status=StatusBus(redis), settings=settings), u.uid,
                              "Did squats, my knee hurts 6/10", "k-1")
    assert [r["type"] for r in out["recommendations"]] == ["substitution"]
    row = await u.one("SELECT status::text FROM recommendations WHERE plan_id = $1::uuid", u.plan["ref"])
    assert row["status"] == "active" and (await u.status())["workout_plans"] == ["active"]


@needs_db
async def test_start_waits_for_a_health_fact_being_saved(user):
    """A form or card can save a fact without the user lock: start waits for it, then sees it."""
    u = await user()
    async with user_tx(u.db.api, u.uid) as c:
        await c.execute("INSERT INTO health_constraints (user_id, constraint_type, description_enc, status, capture_method) "
                        "VALUES ($1,'pregnancy','\\x00','active','form')", u.uid)
        going = asyncio.create_task(u.client.post(START, json=u.ids(), headers=u.h))
        await asyncio.sleep(0.4)
        assert not going.done()
    r = await going
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "pregnancy")
    assert "active" not in (await u.status())["workout_plans"]


@needs_db
@pytest.mark.parametrize("role", ["api", "engine"])
async def test_the_database_refuses_any_drift(user, role):
    u = await user()
    pool = getattr(u.db, role)
    before = await u.rows()
    for table, status in itertools.product(("workout_plans", "nutrition_targets", "recommendations"),
                                           ("active", "rejected", "superseded", "expired", "modified")):
        with pytest.raises(asyncpg.CheckViolationError):
            async with user_tx(pool, u.uid) as c:
                await c.execute(f"UPDATE {table} SET status = $1::rec_status", status)
    assert await u.rows() == before
    async with user_tx(pool, u.uid) as c:                                    # together, in any order, is fine
        for table in ("recommendations", "nutrition_targets", "workout_plans"):
            await c.execute(f"UPDATE {table} SET status = 'expired'")


@needs_db
async def test_links_and_start_dates_are_guarded(user, owner):
    u, other = await user(), await user()
    ev = (await u.one("SELECT id FROM coaching_events LIMIT 1"))["id"]
    insert = ("INSERT INTO recommendations (user_id, event_id, domain, rec_type, payload, rationale, based_on, status, plan_id, "
              "nutrition_target_id) VALUES ($1,$2,'training','x','{}','x',$3,'proposed',$4,$5)")
    mine, target, theirs = UUID(u.plan["ref"]), UUID(u.targets["ref"]), UUID(other.plan["ref"])
    for args, error in (((mine, None), asyncpg.UniqueViolationError), ((None, target), asyncpg.UniqueViolationError),
                        ((mine, target), asyncpg.CheckViolationError)):
        with pytest.raises(error):
            async with user_tx(u.db.engine, u.uid) as c:
                await c.execute(insert, u.uid, ev, [ev], *args)
    with pytest.raises((asyncpg.CheckViolationError, asyncpg.UniqueViolationError)):          # someone else's plan
        async with user_tx(u.db.engine, u.uid) as c:
            await c.execute(insert, u.uid, ev, [ev], theirs, None)
    for sql in ("UPDATE workout_plans SET valid_from = current_date", "UPDATE nutrition_targets SET valid_from = current_date"):
        with pytest.raises(asyncpg.CheckViolationError):                     # before it starts
            async with user_tx(u.db.api, u.uid) as c:
                await c.execute(sql)
    await u.post(START, u.ids())
    for table in ("workout_plans", "nutrition_targets"):
        with pytest.raises(asyncpg.CheckViolationError):                     # and never again after
            async with user_tx(u.db.api, u.uid) as c:
                await c.execute(f"UPDATE {table} SET valid_from = current_date + 9")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with user_tx(u.db.engine, u.uid) as c:
                await c.execute(f"UPDATE {table} SET valid_from = NULL")
    with pytest.raises(asyncpg.CheckViolationError):                         # not by way of `proposed` either
        async with user_tx(u.db.api, u.uid) as c:
            for sql in ("status = 'proposed'", "status = 'active', valid_from = current_date + 9"):
                await c.execute(f"UPDATE workout_plans SET {sql}")
                await c.execute("UPDATE recommendations SET status = (SELECT status FROM workout_plans) WHERE plan_id IS NOT NULL")
    with pytest.raises(asyncpg.CheckViolationError):                         # row security aside, one user's link to another's plan
        async with owner.transaction():
            plan = await owner.fetchval("INSERT INTO workout_plans (user_id, version, split_type, status, rationale, provenance) "
                                        "VALUES ($1, 99, 'full_body', 'proposed', 'x', 'recommendation') RETURNING id", other.uid)
            await owner.execute(insert, u.uid, ev, [ev], plan, None)
