"""The workout logger, slice 1 (0027, decided 22 Dec 2026): today's session, starting it, sets made offline and sent again,
finishing and abandoning. No model is called."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import asyncpg
import pytest

from app.api import workout_routes as wr
from app.db import user_tx
from app.domain import training
from app.domain.plan import BLOCKED_NOTES
from app.llm.provider import ScriptedProvider

from . import test_start_plan
from .conftest import make_user, needs_db
from .test_assessment import _onboard
from .test_plan import _constraint, _hold
from .test_start_plan import START, U

client = test_start_plan.client                     # the fixture
TABLES = ("workout_sessions", "session_exercises", "exercise_sets")


async def rows(u):
    async with user_tx(u.db.api, u.uid) as c:
        return {t: [tuple(r.values()) for r in await c.fetch(f"SELECT * FROM {t} ORDER BY id")] for t in TABLES}
W = "/api/v1/workouts"
TZ = ZoneInfo("Asia/Kolkata")
# One of each kind of exercise, so every set rule meets a real row.
KINDS = ("goblet_squat", "wide_grip_lat_pulldown", "plank", "farmers_carry", "push_up", "band_row", "barbell_bench_press")


def now(**delta):
    return (datetime.now(timezone.utc) + timedelta(**delta)).isoformat()


def key():
    return f"key-{uuid4()}"


# ---------- the set rules, no database ----------
EX = {"timed": {"name": "Plank", "load_type": "timed", "load_mode": None},
      "carry": {"name": "Farmer's carry", "load_type": "timed", "load_mode": "dumbbell"},
      "stack": {"name": "Lat pulldown", "load_type": "external", "load_mode": "stack"},
      "dumbbell": {"name": "Goblet squat", "load_type": "external", "load_mode": "dumbbell"},
      "bodyweight": {"name": "Push-up", "load_type": "bodyweight", "load_mode": None},
      "band": {"name": "Band row", "load_type": "band", "load_mode": None}}


def row(kind, **body):
    return wr._row(wr.SetIn(idempotency_key="k" * 8, session_exercise_id=uuid4(), set_index=1, **body), EX[kind])


def bad(kind, code="bad_set", **body):
    with pytest.raises(Exception) as e:
        row(kind, **body)
    assert e.value.status_code == 422 and e.value.detail["code"] == code, e.value.detail
    return e.value.detail["message"]


def test_each_kind_of_exercise_stores_what_it_is():
    r = row("dumbbell", load=16, load_unit="kg", reps=10, rir=2)
    assert (r["load_kg"], r["load_unit"], r["stack_slab"], r["reps"], r["duration_seconds"]) == (16, "kg", None, 10, None)
    r = row("dumbbell", load=35, load_unit="lb", reps=10)
    assert (r["load_kg"], r["load_unit"]) == (round(35 * training.KG_PER_LB, 2), "lb")
    r = row("stack", load_unit="slab", stack_slab=7, reps=12)
    assert (r["load_kg"], r["load_unit"], r["stack_slab"]) == (None, "slab", 7)            # a slab is never a weight
    assert row("stack", load=40, load_unit="kg", reps=12)["load_kg"] == 40
    r = row("timed", duration_seconds=45)
    assert (r["load_kg"], r["reps"], r["duration_seconds"]) == (None, None, 45)
    r = row("carry", load=32, load_unit="kg", duration_seconds=40)
    assert (r["load_kg"], r["duration_seconds"], r["reps"]) == (32, 40, None)                # weight and time
    for kind in ("bodyweight", "band"):
        assert row(kind, reps=15)["load_kg"] is None
    assert row("bodyweight", reps=0, completed=False)["completed"] is False


@pytest.mark.parametrize("kind, body", [
    ("dumbbell", {"reps": 10}), ("dumbbell", {"load": 16, "reps": 10}), ("dumbbell", {"load": 16, "load_unit": "stone", "reps": 10}),
    ("dumbbell", {"load_unit": "slab", "stack_slab": 3, "reps": 10}), ("stack", {"load_unit": "slab", "reps": 10}),
    ("stack", {"load": 40, "load_unit": "slab", "stack_slab": 3, "reps": 10}), ("stack", {"load": 40, "load_unit": "kg", "stack_slab": 3, "reps": 10}),
    ("dumbbell", {"load": 16, "load_unit": "kg", "duration_seconds": 30}), ("dumbbell", {"load": 16, "load_unit": "kg", "reps": 8, "duration_seconds": 30}),
    ("dumbbell", {"load": 16, "load_unit": "kg"}),
    ("timed", {"reps": 10}), ("timed", {"duration_seconds": 30, "reps": 2}), ("timed", {"duration_seconds": 30, "load": 5, "load_unit": "kg"}),
    ("carry", {"load_unit": "slab", "stack_slab": 2, "duration_seconds": 30}), ("carry", {"duration_seconds": 30}),
    ("bodyweight", {"reps": 10, "load": 10, "load_unit": "kg"}), ("band", {"reps": 10, "load_unit": "kg"}),
    ("dumbbell", {"load": 1200, "load_unit": "lb", "reps": 1})])
def test_a_set_that_does_not_fit_its_exercise_is_refused(kind, body):
    bad(kind, **body)


@pytest.mark.parametrize("body", [{"reps": 101}, {"reps": -1}, {"rir": 6}, {"duration_seconds": 601}, {"load": 0, "load_unit": "kg"},
                                  {"set_index": 0}, {"set_index": 51}, {"reps": 10.0}, {"reps": "10"}, {"stack_slab": 51}, {"extra": 1}])
def test_numbers_outside_the_ranges_are_refused(body):
    with pytest.raises(Exception):
        wr.SetIn(**{"idempotency_key": "k" * 8, "session_exercise_id": uuid4(), "set_index": 1, "reps": 10, **body})


def test_pain_waits_for_slice_2():
    assert bad("bodyweight", "pain_not_yet", reps=10, pain_score=5) == wr.NOT_YET
    bad("bodyweight", "pain_not_yet", reps=10, pain_region="knee")


# ---------- the endpoints ----------
@pytest.fixture
def user(db, client, owner):
    """A made-up user with a started plan whose session today has one exercise of each kind."""
    async def make(start=True, today_session=True, **kw):
        uid = await make_user(db, birth=date(date.today().year - 35, 1, 1))
        u = U(db, client, uid)
        await _onboard(client, u.h, **kw)
        await u.propose()
        if start:
            await u.post(START, u.ids())
        if today_session:
            day = datetime.now(TZ).isoweekday()
            async with owner.transaction():
                await owner.execute("SET LOCAL session_replication_role = replica")
                await owner.execute("UPDATE plan_sessions SET day_of_week = NULL WHERE plan_id = $1::uuid AND day_of_week = $2",
                                    u.plan["ref"], day)
                ps = await owner.fetchval("INSERT INTO plan_sessions (user_id, plan_id, day_of_week, name, position, est_minutes) "
                                          "VALUES ($1, $2::uuid, $3, 'Test day', 9, 50) RETURNING id", uid, u.plan["ref"], day)
                for n, k in enumerate(KINDS, 1):
                    await owner.execute(
                        "INSERT INTO plan_exercises (user_id, plan_session_id, exercise_id, position, sets, rep_low, rep_high, "
                        "target_seconds, target_rir, rest_seconds) SELECT $1, $2, id, $3, 3, CASE WHEN load_type = 'timed' THEN NULL "
                        "ELSE 8 END, CASE WHEN load_type = 'timed' THEN NULL ELSE 12 END, CASE WHEN load_type = 'timed' THEN 40 END, "
                        "2, 90 FROM exercises WHERE library_key = $4", uid, ps, n, k)
        return u
    return make


class S:
    """A session started the way a phone does it."""
    def __init__(self, u, today):
        self.u, self.id, self.key = u, str(uuid4()), key()
        self.planned = today["planned"]
        self.ex = {e["name"]: str(uuid4()) for e in self.planned["exercises"]}

    def body(self, **kw):
        return {"id": self.id, "idempotency_key": self.key, "plan_session_id": self.planned["plan_session_id"],
                "started_at": self.started, "exercises": [{"id": self.ex[e["name"]], "plan_exercise_id": e["plan_exercise_id"]}
                                                          for e in self.planned["exercises"]], **kw}

    def se(self, name):
        return self.ex[name]

    async def set(self, name, n=1, set_id=None, want=200, **body):
        set_id = set_id or str(uuid4())
        got = await self.u.client.put(f"{W}/{self.id}/sets/{set_id}", headers=self.u.h, json={
            "idempotency_key": body.pop("idempotency_key", key()), "session_exercise_id": self.se(name), "set_index": n, **body})
        assert got.status_code == want, got.text
        return got.json() if want == 200 else got.json()["detail"]


async def _old_plan_session(owner, u):
    """A session of an older plan of the user's (superseded)."""
    async with owner.transaction():
        await owner.execute("SET LOCAL session_replication_role = replica")
        pid = await owner.fetchval("INSERT INTO workout_plans (user_id, version, split_type, status, rationale, provenance) "
                                   "VALUES ($1, 0, 'x', 'superseded', 'x', 'recommendation') RETURNING id", u.uid)
        ps = await owner.fetchval("INSERT INTO plan_sessions (user_id, plan_id, day_of_week, name, position) "
                                  "VALUES ($1, $2, NULL, 'Old', 1) RETURNING id", u.uid, pid)
        await owner.execute("INSERT INTO plan_exercises (user_id, plan_session_id, exercise_id, position, sets, rep_low, rep_high, "
                            "target_rir, rest_seconds) SELECT $1, $2, id, 1, 3, 8, 12, 2, 90 FROM exercises LIMIT 1", u.uid, ps)
    return str(ps)


async def started(u, **kw):
    today = await u.get(f"{W}/today")
    assert today["state"] == "ready", today
    s = S(u, today)
    s.started = kw.pop("started_at", now(minutes=-30))
    s.view = await u.post(W, s.body(**kw))
    return s


async def names(db):
    async with user_tx(db.api, uuid4()) as c:
        return {r["library_key"]: r["name"] for r in await c.fetch("SELECT library_key, name FROM exercises WHERE library_key = ANY($1)",
                                                                  list(KINDS))}


@needs_db
async def test_today_shows_the_coachs_targets_and_no_weight(user, db):
    u = await user()
    t = await u.get(f"{W}/today")
    by = {e["name"]: e for e in t["planned"]["exercises"]}
    assert t["state"] == "ready" and t["open_session"] is None and t["today_sessions"] == [] and len(by) == len(KINDS)
    n = await names(db)
    squat, plank = by[n["goblet_squat"]], by[n["plank"]]
    assert (squat["sets"], squat["rep_low"], squat["rep_high"], squat["target_rir"], squat["rest_seconds"], squat["load_kg"]) == (3, 8, 12, 2, 90, None)
    assert (plank["target_seconds"], plank["rep_low"], plank["load_type"]) == (40, None, "timed")
    assert by[n["farmers_carry"]]["load_mode"] == "dumbbell" and by[n["farmers_carry"]]["implement_count"] == 2
    assert by[n["wide_grip_lat_pulldown"]]["load_mode"] == "stack" and all(e["last_time"] is None for e in by.values())


@needs_db
async def test_no_session_to_start_when_the_plan_screen_shows_none(user, owner):
    u = await user(start=False)
    t = await u.get(f"{W}/today")
    assert (t["state"], t["planned"], t["notes"]) == ("not_started", None, [wr.START_FIRST])
    s = S(u, {"planned": {"plan_session_id": str(uuid4()), "exercises": []}})
    s.started = now()
    assert (await u.post(W, s.body(exercises=[{"id": str(uuid4()), "plan_exercise_id": str(uuid4())}]), 409))["code"] == "not_started"
    u = await user(start=False, today_session=False)            # a proposed plan that is still current
    assert (await u.get(f"{W}/today"))["state"] == "not_started"
    u = await user(today_session=False)
    async with owner.transaction():
        await owner.execute("SET LOCAL session_replication_role = replica")
        await owner.execute("UPDATE plan_sessions SET day_of_week = NULL WHERE user_id = $1 AND day_of_week = $2", u.uid,
                            datetime.now(TZ).isoweekday())
    assert (await u.get(f"{W}/today"))["state"] == "rest_day"


@needs_db
@pytest.mark.parametrize("why", ["on_hold", "clearance_pending", "pregnancy", "no_safe_exercises"])
async def test_start_is_refused_when_health_says_wait(user, why):
    u = await user()
    s = S(u, await u.get(f"{W}/today"))
    s.started = now(minutes=-5)
    if why == "on_hold":
        await _hold(u.db, u.uid)
    else:
        await _constraint(u.db, u.uid, *{"clearance_pending": ("parq_positive",), "pregnancy": ("pregnancy",),
                                         "no_safe_exercises": ("pain", "shin", (), 5)}[why])
    t = await u.get(f"{W}/today")
    assert (t["state"], t["planned"], t["notes"]) == (why, None, [BLOCKED_NOTES[why]])
    before = await rows(u)
    got = await u.post(W, s.body(), 409)
    assert (got["code"], got["message"]) == (why, BLOCKED_NOTES[why]) and await rows(u) == before


@needs_db
async def test_starting_stores_the_phones_ids_and_answers_the_same_again(user):
    u = await user()
    s = await started(u)
    v = s.view
    assert (v["id"], v["status"], v["ended_at"]) == (s.id, "in_progress", None)
    assert [e["id"] for e in v["exercises"]] == [s.ex[e["name"]] for e in s.planned["exercises"]]
    assert all(e["sets"] == [] and e["target"]["sets"] == 3 for e in v["exercises"])
    before = await rows(u)
    assert await u.post(W, s.body()) == v and await rows(u) == before
    t = await u.get(f"{W}/today")
    assert t["state"] == "in_progress" and t["open_session"] == v and t["today_sessions"] == [{"id": s.id, "status": "in_progress"}]
    assert await u.get(f"{W}/{s.id}") == v
    for change in ({"started_at": now(minutes=-31)}, {"idempotency_key": key()}, {"exercises": s.body()["exercises"][:1]}):
        got = await u.post(W, s.body(**change), 409 if "exercises" not in change else 409)
        assert got["code"] == "id_conflict"
    other = S(u, {"planned": s.planned})
    other.started, other.key = now(minutes=-1), s.key                         # someone else's id, the same key
    assert (await u.post(W, other.body(), 409))["code"] == "id_conflict"
    other.key = key()
    got = await u.post(W, other.body(), 409)
    assert (got["code"], got["session_id"]) == ("session_open", s.id)


@needs_db
async def test_bad_starts_write_nothing(user, owner):
    u = await user()
    s = S(u, await u.get(f"{W}/today"))
    before = await rows(u)
    for when in (now(minutes=6), now(days=-8), "2026-12-22T07:30:00"):
        s.started = when
        assert (await u.post(W, s.body(), 422))["code"] == "bad_time"
    s.started = now(minutes=-1)
    ex = s.body()["exercises"]
    assert (await u.post(W, s.body(exercises=ex[::-1]), 422))["code"] == "exercises_differ"
    assert (await u.post(W, s.body(exercises=[{**ex[0], "id": s.id}, *ex[1:]]), 422))["code"] == "id_conflict"
    assert (await u.post(W, s.body(plan_session_id=str(uuid4())), 409))["code"] == "not_in_plan"
    old = await _old_plan_session(owner, u)
    assert (await u.post(W, s.body(plan_session_id=old), 409))["code"] == "not_in_plan"
    other = await user()
    other_day = (await other.get(f"{W}/today"))["planned"]["plan_session_id"]
    assert (await u.post(W, s.body(plan_session_id=other_day), 409))["code"] == "not_in_plan"
    assert await rows(u) == before


@needs_db
async def test_sets_of_every_kind_are_stored_and_shown(user, db):
    u = await user()
    n = await names(db)
    s = await started(u)
    await s.set(n["goblet_squat"], 1, load=16, load_unit="kg", reps=12, rir=3)
    await s.set(n["goblet_squat"], 2, load=35, load_unit="lb", reps=10)
    await s.set(n["wide_grip_lat_pulldown"], 1, load_unit="slab", stack_slab=7, reps=12)
    await s.set(n["plank"], 1, duration_seconds=45)
    await s.set(n["farmers_carry"], 1, load=32, load_unit="kg", duration_seconds=40)
    await s.set(n["push_up"], 1, reps=15, is_warmup=True)
    await s.set(n["band_row"], 1, reps=15, completed=False)
    v = {e["target"]["name"]: e["sets"] for e in (await u.get(f"{W}/{s.id}"))["exercises"]}
    squat = v[n["goblet_squat"]]
    assert [(x["load"], x["load_unit"], x["load_kg"], x["reps"], x["rir"]) for x in squat] == [
        (16, "kg", 16, 12, 3), (35, "lb", round(35 * training.KG_PER_LB, 2), 10, None)]
    [pull] = v[n["wide_grip_lat_pulldown"]]
    assert (pull["load"], pull["load_kg"], pull["load_unit"], pull["stack_slab"]) == (None, None, "slab", 7)
    [carry] = v[n["farmers_carry"]]
    assert (carry["load_kg"], carry["duration_seconds"], carry["reps"]) == (32, 40, None)
    assert v[n["plank"]][0]["load_kg"] is None and v[n["push_up"]][0]["is_warmup"] and not v[n["band_row"]][0]["completed"]
    d = await s.set(n["barbell_bench_press"], 1, reps=8, want=422)
    assert d["code"] == "bad_set" and "weight" in d["message"]


@needs_db
async def test_a_set_sent_again_or_replaced(user, db):
    u = await user()
    squat = (await names(db))["goblet_squat"]
    s = await started(u)
    sid, k = str(uuid4()), key()
    first = await s.set(squat, 1, sid, idempotency_key=k, load=16, load_unit="kg", reps=12)
    before = await rows(u)
    assert await s.set(squat, 1, sid, idempotency_key=k, load=16, load_unit="kg", reps=12) == first and await rows(u) == before
    for change in ({"reps": 11}, {"idempotency_key": key()}, {"rir": 2}, {"load": 35, "load_unit": "lb"}):
        body = {"idempotency_key": k, "load": 16, "load_unit": "kg", "reps": 12, **change}
        assert (await s.set(squat, 1, sid, want=409, **body))["code"] == "id_conflict"
    assert (await s.set(squat, 1, idempotency_key=k, load=16, load_unit="kg", reps=12, want=409))["code"] == "id_conflict"
    assert (await s.set(squat, 1, load=16, load_unit="kg", reps=11, want=409))["code"] == "set_number_taken"
    # a replacement: the old one voided, the new one linked to it, both in one go, and the same again is the same
    new, k2 = str(uuid4()), key()
    fixed = await s.set(squat, 1, new, idempotency_key=k2, replaces_set_id=sid, load=16, load_unit="kg", reps=11)
    assert fixed["reps"] == 11
    assert await s.set(squat, 1, new, idempotency_key=k2, replaces_set_id=sid, load=16, load_unit="kg", reps=11) == fixed
    row = await u.one("SELECT supersedes_id, lineage_id FROM exercise_sets WHERE id = $1::uuid", new)
    assert str(row["supersedes_id"]) == sid == str(row["lineage_id"])
    assert [x["id"] for e in (await u.get(f"{W}/{s.id}"))["exercises"] for x in e["sets"]] == [new]
    assert (await s.set(squat, 1, replaces_set_id=sid, load=16, load_unit="kg", reps=10, want=409))["code"] == "replaces_gone"
    assert (await s.set(squat, 2, replaces_set_id=new, load=16, load_unit="kg", reps=10, want=422))["code"] == "bad_set"
    assert (await s.set(squat, 1, replaces_set_id=str(uuid4()), load=16, load_unit="kg", reps=10, want=422))["code"] == "replaces_unknown"
    plank = (await names(db))["plank"]
    held = (await s.set(plank, 1, duration_seconds=30))["id"]
    assert (await s.set(squat, 1, replaces_set_id=held, load=16, load_unit="kg", reps=10, want=422))["code"] == "replaces_unknown"
    # removing it, twice
    for _ in range(2):
        assert (await u.client.delete(f"{W}/{s.id}/sets/{new}", headers=u.h)).status_code == 204
    assert (await u.client.delete(f"{W}/{s.id}/sets/{uuid4()}", headers=u.h)).status_code == 404
    assert (await u.client.delete(f"{W}/{uuid4()}/sets/{held}", headers=u.h)).status_code == 404       # not its session
    assert (await u.client.get(f"{W}/{s.id}", headers=u.h)).json()["exercises"][2]["sets"][0]["id"] == held
    assert await s.set(squat, 1, load=16, load_unit="kg", reps=9)                    # the number is free again


@needs_db
async def test_the_queue_must_arrive_in_order(user, db):
    u = await user()
    squat = (await names(db))["goblet_squat"]
    t = await u.get(f"{W}/today")
    s = S(u, t)
    s.started = now(minutes=-20)
    early = await s.set(squat, 1, load=16, load_unit="kg", reps=12, want=409)          # before its session
    assert early["code"] == "session_unknown"
    await u.post(W, s.body())
    await s.set(squat, 1, load=16, load_unit="kg", reps=12)
    s2 = await started(await user())
    s.ex[squat] = s2.ex[squat]                                                          # an exercise of another session
    assert (await s.set(squat, 2, load=16, load_unit="kg", reps=12, want=422))["code"] == "exercise_unknown"


@needs_db
async def test_two_copies_of_one_set_at_once_store_one(user, db):
    u = await user()
    squat = (await names(db))["goblet_squat"]
    s = await started(u)
    sid, k = str(uuid4()), key()
    got = await asyncio.gather(*[s.set(squat, 1, sid, idempotency_key=k, load=16, load_unit="kg", reps=12) for _ in range(4)])
    assert len({str(g) for g in got}) == 1
    # four different sets with one number at once: one is stored, the others are told the number is taken
    puts = [u.client.put(f"{W}/{s.id}/sets/{uuid4()}", headers=u.h, json={"idempotency_key": key(), "session_exercise_id": s.se(squat),
                                                                           "set_index": 2, "reps": 10, "load": 16, "load_unit": "kg"})
            for _ in range(4)]
    codes = sorted(str(r.status_code) if r.status_code == 200 else r.json()["detail"]["code"] for r in await asyncio.gather(*puts))
    assert codes == ["200", "set_number_taken", "set_number_taken", "set_number_taken"]
    async with user_tx(u.db.api, u.uid) as c:
        assert await c.fetchval("SELECT count(*) FROM exercise_sets") == 2


@needs_db
async def test_finishing(user, db):
    u = await user()
    squat = (await names(db))["goblet_squat"]
    s = await started(u, started_at=now(minutes=-50))
    got = await u.post(f"{W}/{s.id}/finish", {"session_rpe": 7}, 409)
    assert (got["code"], got["use"]) == ("no_sets", f"{W}/{s.id}/abandon")
    sid = (await s.set(squat, 1, load=16, load_unit="kg", reps=12))["id"]
    assert (await u.client.delete(f"{W}/{s.id}/sets/{sid}", headers=u.h)).status_code == 204
    assert (await u.post(f"{W}/{s.id}/finish", {}, 409))["code"] == "no_sets"               # a removed set does not count
    await s.set(squat, 1, load=16, load_unit="kg", reps=12)
    for body in ({"finished_at": now(minutes=6)}, {"finished_at": now(minutes=-51)}, {"finished_at": "2026-12-22T07:30:00"},
                 {"session_rpe": 11}, {"session_rpe": 0}, {"notes": "felt fine"}):
        assert (await u.client.post(f"{W}/{s.id}/finish", json=body, headers=u.h)).status_code == 422
    at = now(minutes=-2)
    done = await u.post(f"{W}/{s.id}/finish", {"finished_at": at, "session_rpe": 7})
    assert (done["status"], done["session_rpe"], datetime.fromisoformat(done["ended_at"])) == ("completed", 7, datetime.fromisoformat(at))
    before = await rows(u)
    assert await u.post(f"{W}/{s.id}/finish", {"finished_at": at, "session_rpe": 7}) == done
    assert await u.post(f"{W}/{s.id}/finish", {"session_rpe": 7}) == done and await rows(u) == before
    assert (await u.post(f"{W}/{s.id}/finish", {"session_rpe": 8}, 409))["code"] == "session_closed"
    assert (await u.post(f"{W}/{s.id}/abandon", {}, 409))["code"] == "session_closed"
    assert (await s.set(squat, 2, load=16, load_unit="kg", reps=12, want=409))["code"] == "session_closed"
    t = await u.get(f"{W}/today")
    assert (t["state"], t["open_session"], t["today_sessions"]) == ("done", None, [{"id": s.id, "status": "completed"}])
    # with no time given it ends now
    u2 = await user()
    s2 = await started(u2)
    await s2.set(squat, 1, load=16, load_unit="kg", reps=12)
    end = datetime.fromisoformat((await u2.post(f"{W}/{s2.id}/finish", {}))["ended_at"])
    assert abs((end - datetime.now(timezone.utc)).total_seconds()) < 30


@needs_db
async def test_last_time_is_the_last_completed_session_never_an_abandoned_one(user, db):
    u = await user()
    squat = (await names(db))["goblet_squat"]
    s = await started(u, started_at=now(hours=-30))
    await s.set(squat, 1, load=14, load_unit="kg", reps=12)
    await s.set(squat, 2, load=14, load_unit="kg", reps=11)
    await s.set(squat, 3, load=8, load_unit="kg", reps=15, is_warmup=True)
    await u.post(f"{W}/{s.id}/finish", {"finished_at": now(hours=-29)})
    s2 = await started(u, started_at=now(hours=-6))
    await s2.set(squat, 1, load=20, load_unit="kg", reps=3)
    assert (await u.post(f"{W}/{s2.id}/abandon", {}))["status"] == "abandoned"
    assert await u.post(f"{W}/{s2.id}/abandon", {}) and (await u.get(f"{W}/{s2.id}"))["status"] == "abandoned"
    t = await u.get(f"{W}/today")
    last = next(e for e in t["planned"]["exercises"] if e["name"] == squat)["last_time"]
    assert last["session_id"] == s.id and [(x["load_kg"], x["reps"]) for x in last["sets"]] == [(14, 12), (14, 11)]
    assert t["state"] == "ready"                              # an abandoned session leaves today's to do
    s3 = await started(u)
    shown = next(e for e in s3.view["exercises"] if e["target"]["name"] == squat)
    assert shown["last_time"]["session_id"] == s.id and shown["sets"] == []


@needs_db
async def test_nothing_reaches_another_user(user, db):
    u, other = await user(), await user()
    squat = (await names(db))["goblet_squat"]
    s = await started(u)
    sid = (await s.set(squat, 1, load=16, load_unit="kg", reps=12))["id"]
    s.u = other
    assert (await s.set(squat, 2, load=16, load_unit="kg", reps=12, want=409))["code"] == "session_unknown"
    assert (await other.client.get(f"{W}/{s.id}", headers=other.h)).status_code == 404
    assert (await other.client.delete(f"{W}/{s.id}/sets/{sid}", headers=other.h)).status_code == 404
    assert (await other.client.post(f"{W}/{s.id}/finish", json={}, headers=other.h)).status_code == 409
    assert (await u.client.get(f"{W}/today")).status_code == 401


@needs_db
async def test_the_database_holds_the_rules_whatever_writes(user, db, owner):
    u = await user()
    squat = (await names(db))["goblet_squat"]
    s = await started(u)
    se = UUID(s.ex[squat])
    insert = ("INSERT INTO exercise_sets (user_id, session_exercise_id, set_index, load_kg, load_unit, stack_slab, reps, "
              "duration_seconds, capture_method) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,'form')")
    for args in ((1, None, "kg", None, None, None), (0, 10, "kg", None, 5, None), (1, 501, "kg", None, 5, None),
                 (1, 10, "kg", None, 101, None), (1, 10, "kg", None, 5, 601), (1, None, "lb", None, 5, None)):
        with pytest.raises(asyncpg.CheckViolationError):
            async with user_tx(u.db.api, u.uid) as c:
                await c.execute(insert, u.uid, se, *args)
    async with user_tx(u.db.api, u.uid) as c:
        await c.execute(insert, u.uid, se, 1, 10, "kg", None, 5, None)
    with pytest.raises(asyncpg.UniqueViolationError):                           # two current sets with one number
        async with user_tx(u.db.api, u.uid) as c:
            await c.execute(insert, u.uid, se, 1, 12, "kg", None, 5, None)
    with pytest.raises(asyncpg.UniqueViolationError):                           # two open sessions
        async with user_tx(u.db.api, u.uid) as c:
            await c.execute("INSERT INTO workout_sessions (user_id, started_at, status, capture_method) "
                            "VALUES ($1, now(), 'in_progress', 'form')", u.uid)
    async with user_tx(u.db.api, u.uid) as c:
        await c.execute("UPDATE workout_sessions SET status = 'abandoned', ended_at = now() WHERE id = $1::uuid", s.id)
    for sql, args in ((insert, (u.uid, se, 2, 10, "kg", None, 5, None)),
                      ("INSERT INTO session_exercises (user_id, session_id, exercise_id, position, capture_method) "
                       "SELECT $1, $2::uuid, id, 9, 'form' FROM exercises LIMIT 1", (u.uid, s.id))):
        with pytest.raises(asyncpg.CheckViolationError):                       # nothing goes into a closed session
            async with user_tx(u.db.api, u.uid) as c:
                await c.execute(sql, *args)
    for change in ("status = 'completed'", "ended_at = started_at - interval '1 minute', status = 'completed'"):
        with pytest.raises(asyncpg.CheckViolationError):
            async with owner.transaction():
                await owner.execute("SET LOCAL session_replication_role = replica")     # past the fact trigger, not the CHECKs
                await owner.execute(f"UPDATE workout_sessions SET {change}, ended_at = NULL WHERE id = $1::uuid"
                                    if change == "status = 'completed'" else f"UPDATE workout_sessions SET {change} WHERE id = $1::uuid", s.id)


@needs_db
async def test_a_finished_session_is_corrected_only_through_the_corrections_route(user, db):
    u = await user()
    squat = (await names(db))["goblet_squat"]
    s = await started(u)
    sid = (await s.set(squat, 1, load=16, load_unit="kg", reps=12))["id"]
    await u.post(f"{W}/{s.id}/finish", {})
    assert (await s.set(squat, 1, replaces_set_id=sid, load=16, load_unit="kg", reps=10, want=409))["code"] == "session_closed"
    assert (await u.client.delete(f"{W}/{s.id}/sets/{sid}", headers=u.h)).status_code == 409
    got = await u.client.post(f"/api/v1/facts/exercise_sets/{sid}/correct", json={"changes": {"reps": 10}}, headers=u.h)
    assert got.status_code == 200, got.text
    [shown] = [x for e in (await u.get(f"{W}/{s.id}"))["exercises"] for x in e["sets"]]
    assert (shown["id"], shown["reps"]) == (got.json()["id"], 10)


@needs_db
async def test_no_model_is_ever_asked(user, db):
    from app.main import app
    app.state.deps.provider = spy = ScriptedProvider(fast=[], reasoning=[])
    u = await user()
    squat = (await names(db))["goblet_squat"]
    s = await started(u)
    await s.set(squat, 1, load=16, load_unit="kg", reps=12)
    await u.post(f"{W}/{s.id}/finish", {"session_rpe": 6})
    await u.get(f"{W}/today")
    assert spy.calls == []


@needs_db
async def test_an_abandoned_session_leaves_today_to_do(user, db):
    u = await user()
    s = await started(u, started_at=now(seconds=-30))
    await u.post(f"{W}/{s.id}/abandon", {})
    t = await u.get(f"{W}/today")
    assert (t["state"], t["open_session"], t["today_sessions"]) == ("ready", None, [{"id": s.id, "status": "abandoned"}])


@needs_db
async def test_a_session_too_long_ago_is_not_last_time(user, db, owner):
    u = await user()
    squat = (await names(db))["goblet_squat"]
    s = await started(u)
    await s.set(squat, 1, load=14, load_unit="kg", reps=12)
    await u.post(f"{W}/{s.id}/finish", {})
    last = lambda t: next(e for e in t["planned"]["exercises"] if e["name"] == squat)["last_time"]     # noqa: E731
    async with owner.transaction():
        await owner.execute("SET LOCAL session_replication_role = replica")
        await owner.execute("UPDATE workout_sessions SET started_at = started_at - $2::interval, ended_at = ended_at - $2::interval "
                            "WHERE id = $1::uuid", s.id, timedelta(days=training.RULES["comparable_window_days"]))
    assert last(await u.get(f"{W}/today"))["session_id"] == s.id                  # 21 days: still comparable
    async with owner.transaction():
        await owner.execute("SET LOCAL session_replication_role = replica")
        await owner.execute("UPDATE workout_sessions SET started_at = started_at - interval '1 day', ended_at = ended_at - interval '1 day' "
                            "WHERE id = $1::uuid", s.id)
    assert last(await u.get(f"{W}/today")) is None
