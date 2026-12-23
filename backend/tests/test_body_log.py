"""Sleep and weight logged without chat, and the day's readiness reading every current entry (decided 23 Dec 2026).
No model is called."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from app.db import user_tx
from app.domain import recovery
from app.domain.types import Readiness
from app.pipeline.retrieve import today_recovery, weight_points

from . import test_workout_logger as wl
from .conftest import needs_db
from .test_workout_logger import TZ

client = wl.client                   # the fixtures
user = wl.user
pytestmark = needs_db
LOG = "/api/v1/log"


def day(ago=0):
    return (datetime.now(TZ) - timedelta(days=ago)).date()


async def told(u, minutes_ago=0, ago=0, **cols):
    """A recovery entry as chat or a form stores it, recorded some minutes ago."""
    async with user_tx(u.db.api, u.uid) as c:
        names = list(cols)
        return await c.fetchval(
            f"INSERT INTO recovery_logs (user_id, local_date, recorded_at, capture_method, {', '.join(names)}) VALUES "
            f"($1, $2, now() - $3::interval, 'form', {', '.join(f'${i + 4}' for i in range(len(names)))}) RETURNING id",
            u.uid, day(ago), timedelta(minutes=minutes_ago), *cols.values())


async def level(u):
    async with user_tx(u.db.api, u.uid) as c:
        return recovery.of_day(await today_recovery(c, u.uid, day()))


# ---------- the day's readiness ----------
async def test_a_later_entry_never_hides_a_short_night(user):
    u = await user()
    await told(u, 60, sleep_hours=4)
    await told(u, 5, energy=4)
    r = await level(u)
    assert (r.level, r.reasons) == (Readiness.YELLOW, ("SLEEP_LT_6H",))


async def test_the_newest_value_of_each_counts_and_removed_or_other_days_do_not(user):
    u = await user()
    await told(u, 90, sleep_hours=4, energy=1, stress=5, sleep_fragmented=True)
    await told(u, 60, sleep_hours=8, energy=4)
    await told(u, 30, ago=1, sleep_hours=3)
    async with user_tx(u.db.api, u.uid) as c:
        r = await today_recovery(c, u.uid, day())
        assert (float(r["sleep_hours"]), r["energy"], r["stress"], r["sleep_fragmented"]) == (8, 4, 5, True)
    gone = await told(u, 1, sleep_hours=2)
    async with user_tx(u.db.api, u.uid) as c:
        await c.execute("UPDATE recovery_logs SET voided_at = now() WHERE id = $1", gone)
        assert float((await today_recovery(c, u.uid, day()))["sleep_hours"]) == 8


async def test_soreness_belongs_to_the_users_own_day(user):
    u = await user()
    async with user_tx(u.db.api, u.uid) as c:
        for local, score in ((datetime(2026, 12, 22, 1, 0, tzinfo=TZ), 7), (datetime(2026, 12, 23, 2, 0, tzinfo=TZ), 9)):
            await c.execute("INSERT INTO symptom_reports (user_id, reported_at, kind, body_region, intensity, capture_method) "
                            "VALUES ($1,$2,'doms','quads',$3,'form')", u.uid, local, score)
        assert (await today_recovery(c, u.uid, datetime(2026, 12, 22).date()))["max_soreness"] == 7
        assert (await today_recovery(c, u.uid, datetime(2026, 12, 21).date()))["max_soreness"] is None


# ---------- weight ----------
def at(ago=0, hour=0, minute=1):
    return datetime.combine(day(ago), datetime.min.time(), TZ).replace(hour=hour, minute=minute).isoformat()


def kg(value=71.4, series="morning_fasted", ago=1, **kw):
    return {"kg": value, "series": series, "measured_at": at(ago), **kw}


def night(hours=7.5, ago=0, **kw):
    return {"hours": hours, "date": day(ago).isoformat(), **kw}


async def put(u, what, body, eid=None, want=200):
    eid = eid or str(uuid4())
    r = await u.client.put(f"{LOG}/{what}/{eid}", headers=u.h, json=body)
    assert r.status_code == want, r.text
    return r.json() if want == 200 else r.json()["detail"]


async def rows(u, table, extra=""):
    async with user_tx(u.db.api, u.uid) as c:
        return await c.fetch(f"SELECT * FROM {table} WHERE voided_at IS NULL {extra} ORDER BY recorded_at")


async def weights(u):
    return [(float(r["value"]), r["series"], (day() - r["local_date"]).days) for r in
            await rows(u, "measurements", "AND metric = 'body_weight' AND conditions = '{}'")]


async def progress(u):
    return (await u.get("/api/v1/dashboard"))["cards"]["progress"]["weight"]


async def set_mode(u):
    async with user_tx(u.db.engine, u.uid) as c:
        await c.fetchval("SELECT enter_supportive_mode($1)", u.uid)


async def test_a_weight_is_a_fact_and_feeds_its_own_series(user):
    u = await user()
    got = await put(u, "weight", kg(71.456))
    assert {k: got[k] for k in ("kg", "series", "date", "voided")} == {
        "kg": 71.46, "series": "morning_fasted", "date": day(1).isoformat(), "voided": False}
    r = (await rows(u, "measurements", "AND series = 'morning_fasted' AND conditions = '{}'"))[0]
    assert (r["provenance"], r["capture_method"], r["unit"], r["source_message_id"]) == ("user_fact", "form", "kg", None)
    await put(u, "weight", kg(72, "evening"))
    await put(u, "weight", kg(72.3, "post_workout"))
    async with user_tx(u.db.api, u.uid) as c:
        s = await weight_points(c, u.uid, day())
    assert (s["morning_fasted"][-1], s["post_workout"]) == ((day(1), 71.46), [(day(1), 72.3)])


async def test_the_same_request_again_writes_nothing_and_other_content_is_refused(user):
    u = await user()
    for what, body, other in (("weight", kg(), [kg(71.5), kg(series="evening"), kg(ago=2), kg(replaces_id=str(uuid4()))]),
                              ("sleep", night(), [night(7), night(ago=1), night(replaces_id=str(uuid4()))])):
        eid = str(uuid4())
        first = await put(u, what, body, eid)
        assert await put(u, what, body, eid) == first
        for o in other:
            assert (await put(u, what, o, eid, 409))["code"] == "id_conflict"
    assert len(await weights(u)) == 1 and len(await rows(u, "recovery_logs")) == 1
    for what, body in (("weight", kg(71.456, ago=2)), ("sleep", night(7.44, ago=2))):       # stored rounded, still the same request
        eid = str(uuid4())
        assert await put(u, what, body, eid) == await put(u, what, body, eid)


async def test_two_copies_at_once_store_one(user):
    u = await user()
    for what, body in (("weight", kg()), ("sleep", night())):
        eid = str(uuid4())
        a, b = await asyncio.gather(put(u, what, body, eid), put(u, what, body, eid))
        assert a == b
    got = await asyncio.gather(*(u.client.put(f"{LOG}/weight/{uuid4()}", headers=u.h, json=kg(ago=3)) for _ in range(2)))
    assert sorted(r.status_code for r in got) == [200, 409]


@pytest.mark.parametrize("what, body", [
    ("weight", {"kg": 24.9}), ("weight", {"kg": 350.1}), ("weight", {"series": None}), ("weight", {"series": "night"}),
    ("weight", {"note": "x"}), ("weight", {"measured_at": "2026-12-22T07:00:00"}), ("weight", {"kg": None}),
    ("sleep", {"hours": -0.5}), ("sleep", {"hours": 16.5}), ("sleep", {"date": "soon"}), ("sleep", {"energy": 3}), ("sleep", {"hours": None})])
async def test_what_is_not_taken(user, what, body):
    u = await user()
    await put(u, what, {**(kg() if what == "weight" else night()), **body}, want=422)
    assert not await weights(u) and not await rows(u, "recovery_logs")


async def test_a_weight_with_no_kind_is_refused_not_guessed(user):
    u = await user()
    body = kg()
    del body["series"]
    await put(u, "weight", body, want=422)


async def test_the_edges_are_taken(user):
    u = await user()
    assert [(await put(u, "weight", kg(v, ago=n)))["kg"] for n, v in ((1, 25), (2, 350))] == [25, 350]
    assert [(await put(u, "sleep", night(v, ago=n)))["hours"] for n, v in ((0, 0), (1, 16))] == [0, 16]


async def test_today_and_the_six_days_before_in_the_users_timezone(user):
    u = await user()
    await put(u, "weight", kg(ago=6))
    await put(u, "sleep", night(ago=6))
    assert (await put(u, "weight", kg(ago=7), want=422))["code"] == "bad_time"
    assert (await put(u, "sleep", night(ago=7), want=422))["code"] == "bad_time"
    assert (await put(u, "sleep", night(ago=-1), want=422))["code"] == "bad_time"
    later = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    assert (await put(u, "weight", kg(measured_at=later), want=422))["code"] == "bad_time"
    # 00:01 in India is still the day before in UTC
    assert (await put(u, "weight", kg(ago=2)))["date"] == day(2).isoformat()


async def test_one_weight_a_day_of_each_kind(user):
    u = await user()
    first = await put(u, "weight", kg())
    no = await put(u, "weight", kg(71.2), want=409)
    assert (no["code"], no["existing"]) == ("already_logged", first) and "morning weight" in no["message"]
    await put(u, "weight", kg(71.2, "post_workout"))
    await put(u, "weight", kg(71.2, ago=2))
    new = await put(u, "weight", kg(71.2, replaces_id=first["id"]))
    assert sorted(await weights(u)) == [(71.2, "morning_fasted", 1), (71.2, "morning_fasted", 2), (71.2, "post_workout", 1)]
    # an edit onto a day or kind that is taken is refused too, and changes nothing
    for body in (kg(70, "post_workout", replaces_id=new["id"]), kg(70, ago=2, replaces_id=new["id"])):
        assert (await put(u, "weight", body, want=409))["code"] == "already_logged"
    assert len(await weights(u)) == 3
    assert (await put(u, "weight", kg(70, "evening", ago=4, replaces_id=new["id"])))["series"] == "evening"


async def test_what_chat_stored_counts_as_logged(user):
    u = await user()
    async with user_tx(u.db.engine, u.uid) as c:
        conv = await c.fetchval("INSERT INTO coaching_conversations (user_id) VALUES ($1) RETURNING id", u.uid)
        msg = await c.fetchval("INSERT INTO coaching_messages (conversation_id, user_id, role, content) VALUES ($1,$2,'user',$3) "
                               "RETURNING id", conv, u.uid, "71.4 this morning, slept 5 hours, energy 2")
        for table, payload, span in (
                ("measurements", {"metric": "body_weight", "value": 71.4, "unit": "kg", "series": "morning_fasted",
                                  "measured_at": at(1), "local_date": day(1).isoformat()}, "71.4 this morning"),
                ("recovery_logs", {"local_date": day().isoformat(), "sleep_hours": 5, "energy": 2}, "slept 5 hours")):
            await c.fetchval("SELECT record_extracted_fact($1,$2,$3::jsonb,$4,$5)", u.uid, table, payload, msg, span)
    w = (await put(u, "weight", kg(71), want=409))["existing"]
    s = (await put(u, "sleep", night(7), want=409))["existing"]
    assert (w["kg"], s["hours"]) == (71.4, 5)
    await put(u, "weight", kg(71, replaces_id=w["id"]))
    await put(u, "sleep", night(7, replaces_id=s["id"]))
    assert await weights(u) == [(71, "morning_fasted", 1)]
    assert [(float(r["sleep_hours"]), r["energy"]) for r in await rows(u, "recovery_logs")] == [(7, 2)]


async def test_replacing_what_is_gone_or_not_there(user):
    u, v = await user(), await user()
    for what, body in (("weight", kg), ("sleep", night)):
        a = await put(u, what, body())
        b = await put(u, what, body(replaces_id=a["id"]))
        assert (await put(u, what, body(replaces_id=a["id"]), want=409))["code"] == "replaces_gone"
        assert (await put(u, what, body(replaces_id=str(uuid4())), want=422))["code"] == "replaces_unknown"
        assert (await put(v, what, body(replaces_id=b["id"]), want=422))["code"] == "replaces_unknown"    # someone else's
        assert (await put(v, what, body(), b["id"], want=409))["code"] == "id_conflict"
    waist = str(uuid4())
    async with user_tx(u.db.api, u.uid) as c:
        await c.execute("INSERT INTO measurements (id, user_id, metric, value, unit, measured_at, local_date, capture_method) "
                        "VALUES ($1,$2,'waist',88,'cm',now(),$3,'form')", UUID(waist), u.uid, day())
    assert (await put(u, "weight", kg(replaces_id=waist), want=422))["code"] == "replaces_unknown"


async def test_the_sign_up_weight_stays_the_sign_up_weight_when_edited(user):
    u = await user()
    old = (await rows(u, "measurements", "AND metric = 'body_weight'"))[0]
    new = await put(u, "weight", {"kg": 66, "series": old["series"], "measured_at": old["measured_at"].isoformat(), "replaces_id": str(old["id"])})
    r = (await rows(u, "measurements", "AND metric = 'body_weight'"))[0]
    assert (str(r["id"]), r["conditions"]) == (new["id"], old["conditions"]) and old["conditions"]
    assert (await u.get("/api/v1/profile"))["body"]["weight_kg"] == 66


# ---------- sleep ----------
async def test_one_night_a_day_and_an_entry_without_sleep_is_not_one(user):
    u = await user()
    await told(u, 5, energy=4)
    first = await put(u, "sleep", night(4))
    no = await put(u, "sleep", night(8), want=409)
    assert (no["code"], no["existing"]) == ("already_logged", first)
    assert (await level(u)).reasons == ("SLEEP_LT_6H",)
    energy_only = (await rows(u, "recovery_logs", "AND sleep_hours IS NULL"))[0]["id"]
    assert (await put(u, "sleep", night(8, replaces_id=str(energy_only)), want=422))["code"] == "replaces_unknown"


async def test_editing_the_hours_keeps_what_was_told_with_them(user):
    u = await user()
    old = await told(u, 30, sleep_hours=6.5, sleep_quality=2, sleep_fragmented=True, energy=2, stress=4)
    await put(u, "sleep", night(6.8, replaces_id=str(old)))
    r = (await rows(u, "recovery_logs"))[0]
    assert [r[k] for k in ("sleep_quality", "sleep_fragmented", "energy", "stress")] == [2, True, 2, 4]


async def test_an_edit_never_brings_back_a_value_told_again_since(user):
    u = await user()
    old = await told(u, 30, sleep_hours=8, energy=1, stress=2)
    await told(u, 10, energy=4)
    await put(u, "sleep", night(7.5, replaces_id=str(old)))
    async with user_tx(u.db.api, u.uid) as c:
        r = await today_recovery(c, u.uid, day())
    assert (float(r["sleep_hours"]), r["energy"], r["stress"]) == (7.5, 4, 2)


async def test_an_edited_night_stays_on_its_day(user):
    u = await user()
    a = await put(u, "sleep", night(5))
    assert (await put(u, "sleep", night(5, ago=1, replaces_id=a["id"]), want=422))["code"] == "bad_day"
    assert len(await rows(u, "recovery_logs")) == 1


async def test_a_removed_entry_makes_room_and_stays_removed(user):
    u = await user()
    for what, body, table in (("weight", kg(), "measurements"), ("sleep", night(), "recovery_logs")):
        eid = str(uuid4())
        await put(u, what, body, eid)
        assert (await u.client.delete(f"/api/v1/facts/{table}/{eid}", headers=u.h)).status_code == 204
        assert (await put(u, what, body, eid))["voided"] is True            # the late copy of the request brings nothing back
        await put(u, what, body)
    assert len(await weights(u)) == 1


async def test_a_logged_short_night_reaches_the_workout_logger_and_the_dashboard(user):
    u = await user()
    s = await put(u, "sleep", night(4))
    card = (await u.get("/api/v1/dashboard"))["cards"]["readiness"]
    assert (card["told"]["sleep_hours"]["value"], card["told"]["sleep_hours"]["ref"]) == (4, s["id"])
    from app.api.workout_targets import context
    async with user_tx(u.db.api, u.uid) as c:
        assert (await context(c, u.uid, day())).readiness is Readiness.YELLOW


# ---------- never blocked, never commented on ----------
async def test_stored_during_a_hold_and_in_supportive_mode_without_a_word(user):
    u = await user()
    async with user_tx(u.db.engine, u.uid) as c:
        ev = await c.fetchval("INSERT INTO coaching_events (user_id, trigger_type, safety_level, primary_decision, domain_decisions, "
                              "context_hash, prompt_version, engine_version, rules_version) "
                              "VALUES ($1,'chat','red','escalate','[]','x','t','t','t') RETURNING id", u.uid)
        await c.execute("INSERT INTO movement_restrictions (user_id, restriction, reason_code, event_id, status) "
                        "VALUES ($1,'safety_hold','S1_CHEST_PAIN',$2,'active')", u.uid, ev)
    await set_mode(u)
    w, s = await put(u, "weight", kg()), await put(u, "sleep", night())
    assert set(w) == {"id", "kg", "measured_at", "date", "series", "voided"} and set(s) == {"id", "hours", "date", "voided"}
    no = await put(u, "weight", kg(70), want=409)
    assert no["existing"]["id"] == w["id"] and "kg" not in no["existing"] and "71" not in no["message"]
    p = await progress(u)
    assert p["state"] == "withheld" and set(p.values()) == {"withheld", None} and p["latest"] is None


async def test_the_dashboard_sends_the_latest_weight_of_the_trends_series(user):
    u = await user()
    async with user_tx(u.db.api, u.uid) as c:                                # sign-up only: still shown, with its kind
        await c.execute("UPDATE measurements SET voided_at = now()")
    assert (await progress(u))["latest"] is None
    e = await put(u, "weight", kg(72, "evening", ago=3))
    p = await progress(u)
    assert (p["state"], p["latest"]) == ("no_readings", {"value": 72, "kind": "FACT", "ref": e["id"], "as_of": day(3).isoformat(),
                                                         "unit": "kg", "series": "evening"})
    async with user_tx(u.db.api, u.uid) as c:                                # a newer waist is no weight
        await c.execute("INSERT INTO measurements (user_id, metric, value, unit, measured_at, local_date, capture_method) "
                        "VALUES ($1,'waist',88,'cm',now(),$2,'form')", u.uid, day())
    assert (await progress(u))["latest"]["ref"] == e["id"]
    await put(u, "weight", kg(71.4, ago=5))
    newest = await put(u, "weight", kg(71.2, ago=4))
    await put(u, "weight", kg(73, "post_workout", ago=1))
    assert ((await progress(u))["latest"]["ref"], (await progress(u))["series"]) == (newest["id"], "morning_fasted")


# ---------- the readiness card ----------
async def ready_card(u):
    """The card, after checking that its verdict is the one the workout logger and chat work with."""
    from app.api.workout_targets import context
    from app.pipeline.stages import s5_compute
    card = (await u.get("/api/v1/dashboard"))["cards"]["readiness"]
    async with user_tx(u.db.api, u.uid) as c:
        levels = {(await context(c, u.uid, day())).readiness.value, (await s5_compute(c, u.uid, day(), "beginner")).readiness.level.value}
    if card["state"] == "ready":
        assert levels == {card["estimate"]["value"]["level"]} and (card["estimate"]["kind"], card["estimate"]["ref"]) == ("EST", None)
    else:
        assert card["estimate"] is None and card["lighter_session"] is False
    return card


async def sore(u, score, kind="doms", region="quads"):
    async with user_tx(u.db.api, u.uid) as c:
        return await c.fetchval("INSERT INTO symptom_reports (user_id, reported_at, kind, body_region, intensity, capture_method) "
                                "VALUES ($1,now(),$2,$3,$4,'form') RETURNING id", u.uid, kind, region, score)


async def test_silence_is_not_green(user):
    u = await user()
    await told(u, ago=1, sleep_hours=4)                                   # yesterday's says nothing about today
    card = await ready_card(u)
    assert card["state"] == "check_in" and set(card["told"].values()) == {None}
    await told(u, 5, energy=4)
    card = await ready_card(u)
    assert (card["state"], card["estimate"]["value"]) == ("ready", {"level": "green", "reasons": []})
    assert [k for k, v in card["told"].items() if v] == ["energy"]


async def test_a_logged_night_changes_the_card_at_once_and_names_every_fact(user):
    u = await user()
    e = await told(u, 60, energy=4, stress=2)
    s = await put(u, "sleep", night(5.5))
    m = await sore(u, 7)
    await sore(u, 3, region="calves")
    card = await ready_card(u)
    assert card["estimate"]["value"] == {"level": "yellow", "reasons": ["SLEEP_LT_6H", "SORE_PLANNED_MUSCLE"]} and card["lighter_session"] is True
    assert {k: (v["value"], v["kind"], v["ref"], v["as_of"]) for k, v in card["told"].items() if v} == {
        "sleep_hours": (5.5, "FACT", s["id"], day().isoformat()), "energy": (4, "FACT", str(e), day().isoformat()),
        "stress": (2, "FACT", str(e), day().isoformat()), "max_soreness": (7, "FACT", str(m), day().isoformat())}
    await put(u, "sleep", night(8, replaces_id=s["id"]))
    async with user_tx(u.db.api, u.uid) as c:
        await c.execute("UPDATE symptom_reports SET voided_at = now() WHERE id = $1", m)
    card = await ready_card(u)
    assert (card["estimate"]["value"]["level"], card["lighter_session"], card["told"]["max_soreness"]["value"]) == ("green", False, 3)


@pytest.mark.parametrize("low", [{"sleep_quality": 2}, {"sleep_quality": 4, "sleep_fragmented": True}, {"stress": 4}])
async def test_no_all_clear_when_something_low_is_not_counted_by_the_rules(user, low):
    u = await user()
    await told(u, 5, sleep_hours=8, **low)
    assert (await ready_card(u))["state"] == "told_only"
    await told(u, 1, energy=1)                                            # an easier day is still said
    assert (await ready_card(u))["estimate"]["value"]["reasons"] == ["LOW_ENERGY"]


async def test_every_value_told_reaches_the_verdict(user):
    u = await user()
    await told(u, 9, sleep_hours=6.5, stress=4)
    assert (await ready_card(u))["estimate"]["value"]["reasons"] == ["HIGH_STRESS_SHORT_SLEEP"]
    await told(u, 5, sleep_fragmented=True, energy=2)
    await sore(u, 6)
    assert (await ready_card(u))["estimate"]["value"]["reasons"] == [
        "FRAGMENTED_SLEEP_LT_7H", "LOW_ENERGY", "SORE_PLANNED_MUSCLE", "HIGH_STRESS_SHORT_SLEEP"]


async def test_the_edges_of_what_is_low(user):
    u = await user()
    await told(u, 5, sleep_hours=6, sleep_quality=3, sleep_fragmented=False, energy=3, stress=3)
    card = await ready_card(u)
    assert card["state"] == "ready" and card["told"]["sleep_fragmented"]["value"] is False


async def test_no_all_clear_with_an_active_pain(user):
    u = await user()
    await told(u, 5, sleep_hours=8)
    p = await sore(u, 5, "pain", "knee")
    assert (await ready_card(u))["state"] == "told_only"
    await told(u, 1, energy=2)
    assert (await ready_card(u))["state"] == "ready"                      # an easier day is still said
    await told(u, 0, energy=4)
    async with user_tx(u.db.api, u.uid) as c:
        await c.execute("UPDATE symptom_reports SET voided_at = now() WHERE id = $1", p)
    assert (await ready_card(u))["estimate"]["value"]["level"] == "green"


@pytest.mark.parametrize("why", ["safety_hold", "parq_positive", "pregnancy", "no_profile", "no_safe_exercises"])
async def test_no_verdict_either_way_while_training_is_blocked(user, why):
    u = await user()
    await told(u, 5, sleep_hours=8)
    if why == "safety_hold":
        async with user_tx(u.db.engine, u.uid) as c:
            ev = await c.fetchval("INSERT INTO coaching_events (user_id, trigger_type, safety_level, primary_decision, domain_decisions, "
                                  "context_hash, prompt_version, engine_version, rules_version) "
                                  "VALUES ($1,'chat','red','escalate','[]','x','t','t','t') RETURNING id", u.uid)
            await c.execute("INSERT INTO movement_restrictions (user_id, restriction, reason_code, event_id, status) "
                            "VALUES ($1,'safety_hold','S1_CHEST_PAIN',$2,'active')", u.uid, ev)
    else:
        async with user_tx(u.db.api, u.uid) as c:
            if why == "no_profile":
                await c.execute("UPDATE profile_facts SET voided_at = now() WHERE attribute = 'parq_answers'")
            elif why == "no_safe_exercises":
                await sore(u, 5, "pain", "shin")
            else:
                await c.execute("INSERT INTO health_constraints (user_id, constraint_type, description_enc, status, capture_method) "
                                "VALUES ($1,$2,$3,'active','form')", u.uid, why, b"x")
    assert (await ready_card(u))["state"] == "told_only"
    await told(u, 1, energy=1)
    card = await ready_card(u)
    assert card["state"] == "told_only" and card["told"]["energy"]["value"] == 1


async def test_lighter_targets_are_only_named_while_a_session_is_left(user):
    from .test_workout_logger import started
    u = await user()
    await told(u, 5, sleep_hours=4)
    assert (await ready_card(u))["lighter_session"] is True
    await started(u, started_at=wl.now())
    assert (await ready_card(u))["lighter_session"] is True               # open: its targets are the lighter ones
    async with user_tx(u.db.api, u.uid) as c:
        await c.execute("UPDATE workout_sessions SET status = 'completed', ended_at = now()")
    card = await ready_card(u)
    assert (card["state"], card["lighter_session"]) == ("ready", False)


# ---------- a day's entries ----------
async def the_day(u, ago=None):
    return await u.get(f"{LOG}/day" + ("" if ago is None else f"?date={day(ago)}"))


async def test_the_days_entries_with_what_chat_stored_and_without_other_days(user):
    u, v = await user(), await user()
    async with user_tx(u.db.api, u.uid) as c:
        await c.execute("UPDATE measurements SET voided_at = now()")                 # the sign-up weight, which is today's
    assert await the_day(u) == {"date": day().isoformat(), "today": day().isoformat(), "timezone": "Asia/Kolkata",
                                "limits": {"kg": [25, 350], "sleep_hours": [0, 16]}, "sleep": [], "weights": [],
                                "feeling": {"energy": None, "stress": None, "sleep_fragmented": None}}
    first = await told(u, 90, ago=1, sleep_hours=5, energy=2, sleep_fragmented=False)
    second = await told(u, 60, ago=1, sleep_hours=6)                                 # chat can store a night twice
    await told(u, 30, ago=1, stress=3)                                               # no night
    gone = await put(u, "weight", kg(70))
    m = await put(u, "weight", kg(71.4, replaces_id=gone["id"]))
    e = await put(u, "weight", {**kg(72, "evening"), "measured_at": at(1, 20)})
    await put(u, "weight", kg(73, ago=2))
    await put(v, "weight", kg(99))
    async with user_tx(u.db.api, u.uid) as c:
        await c.execute("INSERT INTO measurements (user_id, metric, value, unit, measured_at, local_date, capture_method) "
                        "VALUES ($1,'waist',88,'cm',now(),$2,'form')", u.uid, day(1))
    got = await the_day(u, 1)
    assert got["weights"] == [e, m]
    assert [(s["id"], s["hours"], s["told_with"]) for s in got["sleep"]] == [
        (str(second), 6, []), (str(first), 5, ["broken sleep", "energy"])]
    assert (got["date"], got["today"]) == (day(1).isoformat(), day().isoformat())


# ---------- how the user feels ----------
def feel(ago=0, **kw):
    return {"date": day(ago).isoformat(), **kw}


async def feeling(u, ago=None):
    return {k: v and v["value"] for k, v in (await the_day(u, ago))["feeling"].items()}


async def take_out(u, name, ref=None, want=204):
    ref = ref or (await the_day(u))["feeling"][name]["id"]
    assert (await u.client.delete(f"{LOG}/feeling/{ref}/{name}", headers=u.h)).status_code == want


async def test_an_answer_is_a_fact_the_newest_counts_and_the_card_follows(user):
    u = await user()
    s = await put(u, "sleep", night(8))
    got = await put(u, "feeling", feel(energy=1))
    assert {k: v for k, v in got.items() if k != "id"} == {"date": day().isoformat(), "energy": 1, "stress": None, "sleep_fragmented": None, "voided": False}
    r = (await rows(u, "recovery_logs", "AND energy IS NOT NULL"))[0]
    assert (r["provenance"], r["capture_method"], r["sleep_hours"], str(r["id"])) == ("user_fact", "form", None, got["id"])
    assert (await ready_card(u))["estimate"]["value"]["reasons"] == ["LOW_ENERGY"]
    await put(u, "feeling", feel(stress=2))                                 # touches nothing else
    await put(u, "feeling", feel(energy=4))
    assert await feeling(u) == {"energy": 4, "stress": 2, "sleep_fragmented": None}
    assert (await ready_card(u))["estimate"]["value"]["level"] == "green"
    await put(u, "sleep", night(6.5, replaces_id=s["id"]))
    await put(u, "feeling", feel(sleep_fragmented=True))
    assert (await ready_card(u))["estimate"]["value"]["reasons"] == ["FRAGMENTED_SLEEP_LT_7H"]
    await put(u, "feeling", feel(sleep_fragmented=False))
    assert (await feeling(u))["sleep_fragmented"] is False and (await ready_card(u))["estimate"]["value"]["level"] == "green"


async def test_an_answer_sent_again_writes_nothing_and_never_wins_over_a_newer_one(user):
    u, v = await user(), await user()
    eid = str(uuid4())
    first = await put(u, "feeling", feel(energy=1), eid)
    await put(u, "feeling", feel(energy=4))
    assert await put(u, "feeling", feel(energy=1), eid) == first
    assert (await feeling(u))["energy"] == 4 and len(await rows(u, "recovery_logs")) == 2
    for other in (feel(energy=2), feel(energy=1, stress=1), feel(1, energy=1)):
        assert (await put(u, "feeling", other, eid, want=409))["code"] == "id_conflict"
    assert (await put(v, "feeling", feel(energy=1), eid, want=409))["code"] == "id_conflict"
    s = await put(u, "sleep", night(8))
    assert (await put(u, "feeling", feel(energy=1), s["id"], want=409))["code"] == "id_conflict"
    await told(u, sleep_hours=5, energy=1)
    both = (await the_day(u))["feeling"]["energy"]["id"]
    assert (await put(u, "feeling", feel(energy=1), both, want=409))["code"] == "id_conflict"       # that entry holds a night too


@pytest.mark.parametrize("body", [{}, {"energy": 0}, {"energy": 6}, {"stress": 0}, {"stress": 6}, {"energy": 3.5}, {"energy": "3"}, {"energy": True},
                                  {"sleep_fragmented": 1}, {"sleep_quality": 3}, {"energy": None}])
async def test_answers_that_are_not_taken(user, body):
    u = await user()
    r = await u.client.put(f"{LOG}/feeling/{uuid4()}", headers=u.h, json=feel(**body))
    assert r.status_code == 422 and not await rows(u, "recovery_logs")


async def test_answers_are_taken_for_the_same_days_as_a_night(user):
    u = await user()
    await put(u, "feeling", feel(6, energy=5, stress=1))
    assert (await feeling(u, 6))["energy"] == 5 and (await feeling(u))["energy"] is None
    for ago in (7, -1):
        assert (await put(u, "feeling", feel(ago, energy=5), want=422))["code"] == "bad_time"


async def test_removing_an_answer_loses_nothing_else_and_brings_nothing_back(user):
    u = await user()
    await told(u, 50, energy=3)                                               # an older answer must not come back
    chat = await told(u, 40, sleep_hours=5, sleep_quality=2, energy=2, stress=5, sleep_fragmented=True)
    await told(u, 30, stress=1)                                               # told again since: 5 must not come back
    await told(u, 20, ago=1, energy=2)
    await take_out(u, "energy")
    assert await feeling(u) == {"energy": None, "stress": 1, "sleep_fragmented": True}
    got = (await the_day(u))["sleep"]
    assert [(s["hours"], s["told_with"]) for s in got] == [(5, ["sleep quality", "broken sleep", "stress"])]
    kept = (await rows(u, "recovery_logs", "AND sleep_hours IS NOT NULL"))[0]
    assert (kept["supersedes_id"], kept["provenance"]) == (chat, "user_fact")
    assert len(await rows(u, "recovery_logs")) == 3 and (await feeling(u, 1))["energy"] == 2          # another day is untouched
    await take_out(u, "stress")
    assert await feeling(u) == {"energy": None, "stress": None, "sleep_fragmented": True}
    assert (await the_day(u))["sleep"][0]["hours"] == 5


async def test_an_older_night_is_not_the_newest_after_a_removal(user):
    u = await user()
    await told(u, 40, sleep_hours=5, energy=2)
    await told(u, 30, sleep_hours=8)
    await take_out(u, "energy")
    assert [s["hours"] for s in (await the_day(u))["sleep"]] == [8, 5]
    assert (await ready_card(u))["told"]["sleep_hours"]["value"] == 8


async def test_only_the_answer_that_was_seen_is_removed(user):
    u, v = await user(), await user()
    old = await put(u, "feeling", feel(energy=1, stress=3))
    new = await put(u, "feeling", feel(energy=4))
    await take_out(u, "energy", old["id"], 404)                               # answered again since
    await take_out(u, "sleep_fragmented", new["id"], 404)
    await take_out(u, "energy", str(uuid4()), 404)
    await take_out(v, "energy", new["id"], 404)
    await take_out(u, "energy_level", new["id"], 422)
    assert await feeling(u) == {"energy": 4, "stress": 3, "sleep_fragmented": None}
    await take_out(u, "energy", new["id"])
    await take_out(u, "energy", new["id"], 404)
    assert (await put(u, "feeling", feel(energy=4), new["id"]))["voided"] is True       # a late copy brings nothing back
    assert await feeling(u) == {"energy": None, "stress": 3, "sleep_fragmented": None}


async def test_removing_a_night_keeps_what_was_answered_apart_from_it(user):
    u = await user()
    s = await put(u, "sleep", night(6.5))
    await put(u, "feeling", feel(sleep_fragmented=True))
    assert (await the_day(u))["sleep"][0]["told_with"] == []
    assert (await u.client.delete(f"/api/v1/facts/recovery_logs/{s['id']}", headers=u.h)).status_code == 204
    assert (await feeling(u))["sleep_fragmented"] is True
    assert (await ready_card(u))["state"] == "told_only"                      # no hours yet: no all-clear


async def test_only_the_days_that_can_be_logged_can_be_read(user):
    u = await user()
    assert (await the_day(u, 6))["date"] == day(6).isoformat()
    for ago in (7, -1):
        r = await u.client.get(f"{LOG}/day?date={day(ago)}", headers=u.h)
        assert (r.status_code, r.json()["detail"]["code"]) == (422, "bad_time")


async def test_the_day_has_no_weight_figure_in_supportive_mode(user):
    u = await user()
    w = await put(u, "weight", kg())
    await put(u, "sleep", night(ago=1))
    await set_mode(u)
    got = await the_day(u, 1)
    assert got["weights"] == [{k: v for k, v in w.items() if k != "kg"}]
    assert got["sleep"][0]["hours"] == 7.5


async def test_signed_out(user):
    u = await user()
    assert (await u.client.get(f"{LOG}/day")).status_code == 401
    assert (await u.client.put(f"{LOG}/feeling/{uuid4()}", json=feel(energy=3))).status_code == 401
    assert (await u.client.delete(f"{LOG}/feeling/{uuid4()}/energy")).status_code == 401
    for what, body in (("weight", kg()), ("sleep", night())):
        assert (await u.client.put(f"{LOG}/{what}/{uuid4()}", json=body)).status_code == 401
