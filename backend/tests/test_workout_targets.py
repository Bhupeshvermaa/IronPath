"""The workout logger, slice 3 (0029, decided 22 Dec 2026): the coach's next targets from finished sessions only, the
review stored at finish, and what today's state does to both. No model is called."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from uuid import UUID

import asyncpg
import pytest

from app.api import workout_targets as wt
from app.db import user_tx
from app.domain import training
from app.domain.training import SessionLog, SetLog, Target
from app.domain.types import Decision, Readiness

from . import test_workout_logger as tl
from .conftest import needs_db
from .test_plan import _constraint, _hold
from .test_workout_logger import W, names, now, started

client = tl.client                  # the fixtures
user = tl.user
D = date(2026, 12, 1)


# ---------- the rules, no database ----------
def plan(kind="barbell", **kw):
    base = {"barbell": dict(load_type="external", load_mode="barbell", increment_kg=2.5),
            "dumbbell": dict(load_type="external", load_mode="dumbbell", increment_kg=2.5),
            "pair": dict(load_type="external", load_mode="dumbbell", increment_kg=2.5, implements=2),
            "stack": dict(load_type="external", load_mode="stack", increment_kg=5.0),
            "slab": dict(load_type="external", load_mode="stack", increment_kg=5.0, load_unit="slab"),
            "bodyweight": dict(load_type="bodyweight"), "band": dict(load_type="band"),
            "plank": dict(load_type="timed", target_seconds=40, rep_low=None, rep_high=None),
            "carry": dict(load_type="timed", load_mode="dumbbell", implements=2, target_seconds=40, rep_low=None, rep_high=None)}[kind]
    return Target(**{"sets": 3, "rep_low": 8, "rep_high": 12, "target_rir": 2, **base, **kw})


def sess(day, *sets):
    return SessionLog(date(2026, 12, day), tuple(sets))


def reps(n, kg=None, rir=2, slab=None, pain=None):
    return SetLog(reps=n, load_kg=kg, rir=rir, slab=slab, pain_score=pain)


def secs(n, kg=None):
    return SetLog(reps=None, duration_s=n, load_kg=kg, rir=None)


def run(t, *sessions, level="beginner", readiness=Readiness.GREEN, cautious=False):
    p, faced = training.logged_target(t, list(sessions), level, False)
    return training.held_target(p, faced, sessions[-1] if sessions else None, readiness=readiness, cautious=cautious)


def test_no_finished_session_names_no_weight_but_keeps_the_plan():
    for kind in ("barbell", "slab", "carry", "plank", "bodyweight"):
        p = run(plan(kind))
        t = p.next_target
        assert (p.decision, p.reason_codes, t.load_kg, t.slab) == (Decision.MAINTAIN, ("NO_HISTORY",), None, None)
        assert (t.sets, t.rep_high, t.target_rir, t.target_seconds) == (3, plan(kind).rep_high, 2, plan(kind).target_seconds)


@pytest.mark.parametrize("kind, sets, unit, load, slab, extra", [
    ("barbell", [reps(12, 60)] * 3, "kg", 62.5, None, {}),
    ("barbell", [reps(12, 61.23)] * 3, "lb", 63.5, None, {}),                 # 135 lb -> 140 lb, stored in kg
    ("dumbbell", [reps(12, 16)] * 3, "kg", 17.5, None, {}),                   # the nearest real dumbbell
    ("pair", [reps(12, 32)] * 3, "kg", 35, None, {}),                         # 2 x 16 -> 2 x 17.5
    ("stack", [reps(12, 40)] * 3, "kg", 45, None, {}),
    ("slab", [reps(12, slab=7)] * 3, "slab", None, 8, {}),                    # one slab up, never a weight
    ("bodyweight", [reps(12)] * 3, "kg", None, None, {"rep_high": 14}),
    ("band", [reps(12)] * 3, "kg", None, None, {"rep_high": 14}),
    ("plank", [secs(40)] * 3, "kg", None, None, {"target_seconds": 50}),
    ("carry", [secs(40, 32)] * 3, "kg", 32, None, {"target_seconds": 50}),   # grows by time; the weight is never raised
])
def test_each_kind_of_equipment_steps_its_own_way(kind, sets, unit, load, slab, extra):
    t = plan(kind, **({"load_unit": unit} if unit != "kg" else {}))
    timed = kind in ("plank", "carry")                                      # no reps left logged: two sessions at the top
    p = run(t, *([sess(1, *sets)] if not timed else [sess(1, *sets), sess(3, *sets)]))
    n = p.next_target
    assert p.decision is Decision.PROGRESS
    assert (n.load_kg, n.slab) == (pytest.approx(load, abs=0.01) if load else load, slab)
    assert all(getattr(n, k) == v for k, v in extra.items())
    if unit == "slab":
        assert n.load_kg is None


def test_a_session_under_the_top_keeps_the_weight_it_used():
    p = run(plan(), sess(1, reps(10, 60), reps(9, 60), reps(9, 62.5)))
    assert (p.decision, p.reason_codes, p.next_target.load_kg) == (Decision.MAINTAIN, ("ADD_ONE_REP_WEAKEST_SET",), 60)


def test_each_session_is_judged_against_the_target_it_was_given():
    first = sess(1, *[reps(12, 60)] * 3)                                     # earns 62.5
    lighter = sess(3, *[reps(12, 60)] * 3)                                   # full reps, but under the coach's weight
    p = run(plan(), first, lighter)
    assert (p.reason_codes, p.next_target.load_kg) == (("BELOW_TARGET_LOAD",), 62.5)
    p = run(plan(), first, sess(3, *[reps(12, 62.5)] * 3))
    assert p.next_target.load_kg == 65
    p = run(plan(), first, sess(3, *[reps(12, 62.5)] * 3), level="intermediate")     # an intermediate needs two
    assert (p.decision, p.next_target.load_kg) == (Decision.PROGRESS, 65)        # 60 kept, 62.5 is over it: up from there
    p = run(plan(), sess(1, *[reps(12, 60)] * 3), level="intermediate")
    assert (p.decision, p.next_target.load_kg) == (Decision.MAINTAIN, 60)


def test_pain_last_time_holds_the_weight():
    p = run(plan(), sess(1, *[reps(12, 60)] * 2, reps(12, 60, pain=3)))
    assert (p.reason_codes, p.next_target.load_kg) == (("PAIN_FLAG",), 60)


@pytest.mark.parametrize("level, sets", [(Readiness.YELLOW, 2), (Readiness.RED, 3)])
def test_not_recovered_today_never_steps_up(level, sets):
    p = run(plan(), sess(1, *[reps(12, 60)] * 3), readiness=level)
    t = p.next_target
    assert (p.decision, p.reason_codes, t.load_kg, t.target_rir, t.sets) == (
        Decision.MAINTAIN, ("READINESS_NOT_GREEN",), 60, 3, sets)


def test_cautious_takes_the_smallest_step_and_never_a_first_set_jump():
    t = plan(increment_kg=5.0)
    assert run(t, sess(1, *[reps(12, 60)] * 3)).next_target.load_kg == 65                      # the usual step
    p = run(t, sess(1, *[reps(12, 60)] * 3), cautious=True)
    assert (p.decision, p.next_target.load_kg, p.next_target.target_rir) == (Decision.PROGRESS, 62.5, 3)
    assert "CAUTIOUS" in p.reason_codes
    jump = sess(1, reps(12, 60), reps(10, 60), reps(9, 60))
    assert run(t, jump).reason_codes == ("FIRST_SET_AT_TOP",)
    p = run(t, jump, cautious=True)
    assert (p.decision, p.reason_codes, p.next_target.set_loads, p.next_target.load_kg) == (
        Decision.MAINTAIN, ("CAUTIOUS",), None, 60)
    p = run(plan("slab", load_unit="slab"), sess(1, *[reps(12, slab=7)] * 3), cautious=True)
    assert (p.next_target.slab, p.next_target.load_kg) == (8, None)
    p = run(plan("bodyweight"), sess(1, *[reps(12)] * 3), cautious=True)
    assert (p.next_target.rep_high, p.next_target.target_rir) == (14, 3)


def test_the_words_have_no_numbers_of_their_own():
    for words in (wt.REASON_WORDS, wt.REP_WORDS, wt.TIME_WORDS):
        assert all(not any(ch.isdigit() for ch in w) for w in words.values())


@pytest.mark.parametrize("kind, sessions, words", [
    ("plank", [[secs(30)] * 3], ["Same time: aim for all of it in every set."]),
    ("plank", [[secs(40)] * 3] * 2, ["You reached the full time in every set twice, so the time goes up."]),
    ("carry", [[secs(40, 32)] * 3] * 2, ["You reached the full time in every set twice, so the time goes up."]),
    ("plank", [], ["No finished session yet: start with the plan's time."]),
    ("carry", [], [wt.REASON_WORDS["NO_HISTORY"]]),
    ("bodyweight", [], ["No finished session yet: start with the plan's reps."]),
    ("bodyweight", [[reps(9)] * 3], ["Try one more rep on your weakest set."]),
    ("band", [[reps(12)] * 3], ["You reached the top of the range, so the range goes up."]),
    ("band", [[reps(12, rir=None)] * 3] * 2, ["You reached the top of the range twice, so the range goes up."]),
    ("bodyweight", [[reps(12, pain=2)] * 3], ["You had pain last time, so nothing goes up."]),
    ("barbell", [[reps(9, 60)] * 3], ["Same weight: try one more rep on your weakest set."])])
def test_the_reason_is_true_for_the_kind_of_exercise(kind, sessions, words):
    p = run(plan(kind), *[sess(i + 1, *x) for i, x in enumerate(sessions)])
    assert wt.reason_words(p.reason_codes, p.next_target.load_type, p.next_target.load_mode is not None) == words


def test_a_tired_day_never_asks_for_one_more_rep():
    codes = ("ADD_ONE_REP_WEAKEST_SET",)
    assert wt.reason_words(codes, "external", True, tired=True) == ["You're not fully recovered today, so the weight stays."]
    for kind in ("bodyweight", "timed"):
        assert wt.reason_words(codes, kind, False, tired=True) == ["You're not fully recovered today, so nothing goes up."]
    assert wt.reason_words(("PAIN_FLAG",), "external", True, tired=True) == [wt.REASON_WORDS["PAIN_FLAG"]]


@pytest.mark.parametrize("t, sets, topped", [
    (plan(load_kg=60), [reps(12, 60)] * 3, True), (plan(load_kg=60), [reps(12, 60)] * 2 + [reps(11, 60)], False),
    (plan(load_kg=60), [reps(12, 60)] * 2, False), (plan(load_kg=60), [reps(12, 55)] * 3, False),        # two sets of three; under the weight
    (plan("bodyweight"), [reps(12)] * 3, True), (plan("plank"), [secs(40)] * 3, False)])
def test_who_reached_the_top_is_not_asked_for_one_more_rep(t, sets, topped):
    assert training.topped(t, sess(1, *sets)) is topped
    codes = ("ADD_ONE_REP_WEAKEST_SET",)
    assert wt.reason_words(codes, "external", True, topped=True) == [wt.TOPPED]
    assert wt.reason_words(codes, "external", True, tired=True, topped=True) == [wt.REASON_WORDS["READINESS_NOT_GREEN"]]
    assert wt.reason_words(("TOP_OF_RANGE",), "external", True, topped=True) == [wt.REASON_WORDS["TOP_OF_RANGE"]]


@needs_db
async def test_the_top_reached_once_when_it_takes_two_aims_for_the_same(user, db):
    u = await user()
    n = await names(db)
    await finished(u, n, {"goblet_squat": dict(load=16, load_unit="kg", reps=12)}, 1)     # no reps left logged: the step needs two sessions
    x = nexts(await u.get(f"{W}/today"))[n["goblet_squat"]]
    assert (x["decision"], x["load_kg"], x["words"]) == ("maintain", 16, [wt.TOPPED])


def test_an_exercise_at_its_ceiling_is_not_said_to_go_up():
    for t, s in ((plan("bodyweight", rep_high=20), [reps(20)] * 3), (plan("plank", target_seconds=90), [secs(90)] * 3)):
        p = run(t, sess(1, *s), sess(3, *s))
        assert "NEXT_VARIATION" in p.reason_codes and p.next_target == t
        assert wt.reason_words(p.reason_codes, t.load_type, False) == [wt.AT_CEILING]


# ---------- over the API ----------
SETS = {"goblet_squat": dict(load=16, load_unit="kg", reps=12, rir=2),
        "wide_grip_lat_pulldown": dict(load_unit="slab", stack_slab=7, reps=12, rir=2),
        "plank": dict(duration_seconds=40), "farmers_carry": dict(load=32, load_unit="kg", duration_seconds=40),
        "push_up": dict(reps=12, rir=2), "band_row": dict(reps=12, rir=2),
        "barbell_bench_press": dict(load=40, load_unit="kg", reps=12, rir=2)}


async def finished(u, n, sets, days, finish=True):
    """A session started `days` ago with three sets of each named exercise (sets: library_key -> one set's body)."""
    s = await started(u, started_at=now(days=-days))
    s.set_ids = {}
    for k, body in sets.items():
        s.set_ids[k] = [(await s.set(n[k], i, **body))["id"] for i in (1, 2, 3)]
    if finish:
        s.done = await u.post(f"{W}/{s.id}/finish", {"finished_at": now(days=-days, minutes=20)})
    return s


def nexts(today):
    return {e["name"]: e["next"] for e in today["planned"]["exercises"]}


@needs_db
async def test_with_no_finished_session_no_weight_is_guessed(user, db):
    u = await user()
    n = await names(db)
    got = nexts(await u.get(f"{W}/today"))
    for k in SETS:
        x = got[n[k]]
        assert (x["kind"], x["decision"], x["reasons"], x["load_kg"], x["stack_slab"], x["based_on"]) == (
            "REC", "maintain", ["NO_HISTORY"], None, None, [])
        assert x["target_rir"] == 2 and x["sets"] == 3
    assert got[n["goblet_squat"]]["rep_high"] == 12 and got[n["plank"]]["target_seconds"] == 40


@needs_db
async def test_each_kind_gets_its_next_target_from_the_finished_session(user, db):
    u = await user()
    n = await names(db)
    s = await finished(u, n, SETS, 3)
    got = nexts(await u.get(f"{W}/today"))
    pick = lambda k, *f: tuple(got[n[k]][x] for x in f)                    # noqa: E731
    assert pick("goblet_squat", "decision", "load_kg", "load_unit") == ("progress", 17.5, "kg")
    assert pick("barbell_bench_press", "load_kg") == (42.5,)
    assert pick("wide_grip_lat_pulldown", "load_kg", "load", "stack_slab", "load_unit") == (None, None, 8, "slab")
    assert pick("plank", "decision", "target_seconds", "load_kg") == ("maintain", 40, None)    # one session, no reps left
    assert pick("farmers_carry", "target_seconds", "load_kg") == (40, 32)                      # the weight used, kept
    assert pick("push_up", "rep_high", "load_kg") == (14, None) and pick("band_row", "rep_high") == (14,)
    assert got[n["goblet_squat"]]["based_on"] == s.set_ids["goblet_squat"]
    assert got[n["goblet_squat"]]["words"] == [wt.REASON_WORDS["TOP_OF_RANGE"]]
    assert pick("plank", "words", "text") == (["Same time: aim for all of it in every set."], "3 sets of 40 seconds")
    assert pick("plank", "effort") == (None,) and pick("goblet_squat", "effort") == ("Stop each set with about 2 reps left in you.",)
    day = datetime.now(tl.TZ).date() - timedelta(days=3)
    last = {e["name"]: e["last_time"]["text"] for e in (await u.get(f"{W}/today"))["planned"]["exercises"]}
    assert last[n["farmers_carry"]] == f"Last time, {day:%A} {day.day} {day:%B}: 32 kg in total, 16 kg in each hand for 40, 40 and 40 seconds."

    items = await u.get(f"/api/v1/memory/items?ids={','.join(s.set_ids['goblet_squat'])}")     # "based on" resolves
    assert [(i["kind"], i["src_table"], i["values"]["reps"]) for i in items["items"]] == [("FACT", "exercise_sets", 12)] * 3


@needs_db
async def test_only_finished_sessions_count(user, db):
    u = await user()
    n = await names(db)
    await finished(u, n, {"goblet_squat": SETS["goblet_squat"]}, 3)
    second = await finished(u, n, {"goblet_squat": dict(load=17.5, load_unit="kg", reps=10, rir=2)}, 1)
    want = nexts(await u.get(f"{W}/today"))[n["goblet_squat"]]
    assert (want["decision"], want["reasons"], want["load_kg"]) == ("maintain", ["ADD_ONE_REP_WEAKEST_SET"], 17.5)
    assert want["based_on"] == second.set_ids["goblet_squat"]                    # the newest finished session

    heavy = await finished(u, n, {"goblet_squat": dict(load=30, load_unit="kg", reps=12, rir=3)}, 0, finish=False)
    view = await u.get(f"{W}/{heavy.id}")
    assert next(e for e in view["exercises"] if e["exercise"]["name"] == n["goblet_squat"])["next"] == want    # open: not read
    await u.post(f"{W}/{heavy.id}/abandon", {})
    assert nexts(await u.get(f"{W}/today"))[n["goblet_squat"]] == want                                      # abandoned: not read


@needs_db
async def test_a_change_between_slabs_and_kg_starts_over(user, db):
    u = await user()
    n = await names(db)
    await finished(u, n, {"wide_grip_lat_pulldown": SETS["wide_grip_lat_pulldown"]}, 3)
    s = await finished(u, n, {"wide_grip_lat_pulldown": dict(load=40, load_unit="kg", reps=10, rir=2)}, 1)
    x = nexts(await u.get(f"{W}/today"))[n["wide_grip_lat_pulldown"]]
    assert (x["load_kg"], x["stack_slab"], x["load_unit"], x["based_on"]) == (40, None, "kg", s.set_ids["wide_grip_lat_pulldown"])


@needs_db
async def test_lb_targets_are_shown_in_lb(user, db):
    u = await user()
    n = await names(db)
    await finished(u, n, {"barbell_bench_press": dict(load=95, load_unit="lb", reps=12, rir=2)}, 2)
    x = nexts(await u.get(f"{W}/today"))[n["barbell_bench_press"]]
    assert (x["load"], x["load_unit"]) == (100, "lb") and x["load_kg"] == pytest.approx(100 * training.KG_PER_LB, abs=0.01)


@needs_db
async def test_todays_state_only_holds_or_lowers(user, db):
    u = await user()
    n = await names(db)
    await finished(u, n, {"goblet_squat": SETS["goblet_squat"], "barbell_bench_press": SETS["barbell_bench_press"]}, 2)
    async with user_tx(u.db.api, u.uid) as c:                            # 5 h of sleep: not fully recovered
        await c.execute("INSERT INTO recovery_logs (user_id, local_date, sleep_hours, capture_method) VALUES "
                        "($1, (now() AT TIME ZONE 'Asia/Kolkata')::date, 5, 'form')", u.uid)
    x = nexts(await u.get(f"{W}/today"))[n["goblet_squat"]]
    assert (x["decision"], x["reasons"], x["load_kg"], x["target_rir"], x["sets"]) == ("maintain", ["READINESS_NOT_GREEN"], 16, 3, 2)
    assert x["effort"] == "Stop each set with about 3 reps left in you."
    await finished(u, n, {"goblet_squat": dict(load=17.5, load_unit="kg", reps=9, rir=2)}, 1)
    x = nexts(await u.get(f"{W}/today"))[n["goblet_squat"]]
    assert (x["reasons"], x["words"]) == (["ADD_ONE_REP_WEAKEST_SET"], [wt.REASON_WORDS["READINESS_NOT_GREEN"]])
    async with user_tx(u.db.api, u.uid) as c:
        await c.execute("UPDATE recovery_logs SET voided_at = now()")

    await _constraint(u.db, u.uid, "condition")                             # † a medical constraint: careful steps
    x = nexts(await u.get(f"{W}/today"))[n["barbell_bench_press"]]
    assert (x["decision"], x["load_kg"], x["target_rir"]) == ("progress", 42.5, 3) and "CAUTIOUS" in x["reasons"]


@needs_db
async def test_an_exercise_the_pain_rules_out_gets_no_target(user, db):
    u = await user()
    n = await names(db)
    s = await started(u, started_at=now(days=-2))
    await s.set(n["goblet_squat"], 1, load=16, load_unit="kg", reps=12, pain={"score": 5, "region": "knee", "side": "left"})
    await u.post(f"{W}/{s.id}/finish", {"finished_at": now(days=-2, minutes=20)})
    got = nexts(await u.get(f"{W}/today"))
    assert (got[n["goblet_squat"]]["decision"], got[n["goblet_squat"]]["reasons"]) == ("swap", ["PAIN_SWAP"])
    assert "load_kg" not in got[n["goblet_squat"]] and got[n["barbell_bench_press"]]["decision"] == "maintain"


@needs_db
async def test_finish_stores_one_review(user, db):
    u = await user()
    n = await names(db)
    s = await started(u, started_at=now(days=-1))
    for i in (1, 2, 3):
        await s.set(n["goblet_squat"], i, load=16, load_unit="kg", reps=12, rir=0)
        await s.set(n["wide_grip_lat_pulldown"], i, load_unit="slab", stack_slab=7, reps=10, rir=2)
    await s.set(n["push_up"], 1, reps=10, rir=2, pain={"score": 2, "region": "wrist", "side": "right"})
    body = {"finished_at": now(days=-1, minutes=30), "session_rpe": 7}
    done = await u.post(f"{W}/{s.id}/finish", body)
    r = done["review"]
    assert r["kind"] == "REC"
    v = r["value"]
    ex = {x["name"]: x for x in v["exercises"]}
    assert (v["sets"], v["volume_kg"], v["paused"]) == (7, 576, False)
    squat, pull, push = ex[n["goblet_squat"]], ex[n["wide_grip_lat_pulldown"]], ex[n["push_up"]]
    assert (squat["sets_done"], squat["sets_planned"], squat["volume_kg"], squat["slab_sets"]) == (3, 3, 576, 0)
    assert squat["effort"] == {"reps_left": 0, "target": 2, "words": "You stopped with about 0 reps left; aim for about 2."}
    assert (pull["volume_kg"], pull["slab_sets"], pull["effort"]["words"]) == (0, 3, "Your effort was on target.")
    assert push["pain"] == [{"set_index": 1, "score": 2, "region": "right wrist"}]
    assert squat["next"]["load_kg"] == 16 and pull["next"]["stack_slab"] == 7     # 0 reps left / 10 reps: no step up
    assert pull["next"]["load_unit"] == "slab" and n["plank"] not in ex                    # nothing logged, not reviewed

    assert (await u.post(f"{W}/{s.id}/finish", body))["review"] == r                        # sent again: the same
    assert (await u.get(f"{W}/{s.id}"))["review"] == r
    rows = await u.one("SELECT count(*) AS n, min(status::text) AS st, min(rec_type) AS t FROM recommendations "
                       "WHERE session_id = $1", UUID(s.id))
    assert (rows["n"], rows["st"], rows["t"]) == (1, "active", "session_review")
    note = (await u.get("/api/v1/dashboard"))["cards"]["coach_note"]
    assert (note["note"]["type"], note["note"]["ref"]) == ("session", r["id"])
    assert {x["name"]: x["target"] for x in note["note"]["next"]} == {x["name"]: x["next"] for x in v["exercises"]}
    got = await u.client.post(f"/api/v1/recommendations/{r['id']}/respond", headers=u.h, json={"action": "accept"})
    assert got.status_code == 409


@needs_db
async def test_a_hold_hides_the_reviews_targets(user, db):
    u = await user()
    n = await names(db)
    s = await finished(u, n, {"goblet_squat": SETS["goblet_squat"]}, 1)
    assert s.done["review"]["value"]["exercises"][0]["next"]["load_kg"] == 17.5
    await _hold(u.db, u.uid)                                                       # a hold arrives later
    note = (await u.get("/api/v1/dashboard"))["cards"]["coach_note"]["note"]
    assert note["next"] == [] and note["lines"][-1] == wt.PAUSED_TEXT
    shown = (await u.get(f"{W}/{s.id}"))["review"]["value"]
    item = (await u.get(f"/api/v1/memory/items?ids={s.done['review']['id']}"))["items"][0]["values"]["payload"]
    for v in (shown, item):
        assert v["paused"] is True and v["words"] == [wt.PAUSED_TEXT] and v["exercises"][0]["next"] is None
        assert v["exercises"][0]["volume_kg"] == 576                                 # what was done stays

    u2 = await user()
    s2 = await started(u2, started_at=now(minutes=-40))
    await s2.set(n["goblet_squat"], 1, load=16, load_unit="kg", reps=10)
    await _hold(u2.db, u2.uid)                                                    # a hold before finishing
    v = (await u2.post(f"{W}/{s2.id}/finish", {}))["review"]["value"]
    assert v["paused"] is True and v["exercises"][0]["next"] is None
    assert (await u2.get(f"{W}/today"))["planned"] is None


@needs_db
async def test_a_review_replaces_nothing_and_chat_cannot_make_one(user, db, owner):
    u = await user()
    n = await names(db)
    ev = await owner.fetchval("INSERT INTO coaching_events (user_id, trigger_type, safety_level, primary_decision, domain_decisions, "
                              "context_hash, prompt_version, engine_version, rules_version) "
                              "VALUES ($1,'chat','none','modify','[]','x','t','t','t') RETURNING id", u.uid)
    chat = await owner.fetchval("INSERT INTO recommendations (user_id, event_id, domain, rec_type, payload, rationale, based_on, status) "
                                "VALUES ($1,$2,'referral','referral','{}','PAIN_LASTING',ARRAY[$2::uuid],'active') RETURNING id", u.uid, ev)
    s = await finished(u, n, {"goblet_squat": SETS["goblet_squat"]}, 1)
    assert await owner.fetchval("SELECT status::text FROM recommendations WHERE id = $1", chat) == "active"
    for sql in ("INSERT INTO recommendations (user_id, event_id, domain, rec_type, payload, rationale, based_on, status) "
                "VALUES ($1,$2,'training','session_review','{}','x',ARRAY[$2::uuid],'active')",
                f"INSERT INTO recommendations (user_id, event_id, domain, rec_type, payload, rationale, based_on, status, session_id) "
                f"VALUES ($1,$2,'training','next_targets','{{}}','x',ARRAY[$2::uuid],'active','{s.id}')"):
        with pytest.raises(asyncpg.CheckViolationError):
            await owner.execute(sql, u.uid, ev)


@needs_db
async def test_the_review_door(user, db):
    u, other = await user(), await user()
    n = await names(db)
    s = await finished(u, n, {"goblet_squat": SETS["goblet_squat"]}, 2)
    theirs = await finished(other, n, {"goblet_squat": SETS["goblet_squat"]}, 2)
    open_ = await finished(u, n, {"goblet_squat": SETS["goblet_squat"]}, 0, finish=False)
    call = "SELECT workout_review($1, $2, $3, $4, 'e', 'r')"
    mine = [UUID(i) for i in s.set_ids["goblet_squat"]]
    cases = [(asyncpg.InsufficientPrivilegeError, (other.uid, UUID(theirs.id), {}, [UUID(i) for i in theirs.set_ids["goblet_squat"]])),
             (asyncpg.InsufficientPrivilegeError, (u.uid, UUID(theirs.id), {}, mine)),
             (asyncpg.InsufficientPrivilegeError, (u.uid, UUID(open_.id), {}, [UUID(i) for i in open_.set_ids["goblet_squat"]])),
             (asyncpg.UniqueViolationError, (u.uid, UUID(s.id), {}, mine)),                               # one per session
             (asyncpg.CheckViolationError, (u.uid, UUID(s.id), {}, [UUID(open_.set_ids["goblet_squat"][0])])),
             (asyncpg.CheckViolationError, (u.uid, UUID(s.id), {}, [])),
             (asyncpg.CheckViolationError, (u.uid, UUID(s.id), [1], mine))]
    for err, args in cases:
        with pytest.raises(err):
            async with user_tx(u.db.api, u.uid) as c:
                await c.fetchval(call, *args)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        async with user_tx(u.db.api, u.uid) as c:
            await c.execute("INSERT INTO recommendations (user_id, event_id, domain, rec_type, payload, rationale, based_on, "
                            "status) SELECT $1, event_id, 'training', 'x', '{}', 'x', based_on, 'active' FROM recommendations "
                            "LIMIT 1", u.uid)


def test_a_review_shows_its_targets_until_a_block():
    p = {"exercises": [{"name": "x", "next": {"load_kg": 20}}], "paused": False, "words": []}
    assert wt.shown_review(p, False) == p
    assert wt.shown_review(p, True) == {"exercises": [{"name": "x", "next": None}], "paused": True, "words": [wt.PAUSED_TEXT]}
