"""HTTP-level smoke test of the routes (dev header auth, scripted model)."""
from __future__ import annotations

import asyncio
import dataclasses
from datetime import date, datetime, timedelta, timezone
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest

from app.api import routes
from app.db import user_tx
from app.llm.dev_provider import dev_provider
from app.main import app
from app.pipeline.orchestrator import Deps, run_chat_turn
from app.status import StatusBus

from .conftest import make_user, needs_db

pytestmark = needs_db


async def test_routes_end_to_end(db, redis, settings):
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True))
    uid = await make_user(db)
    h = {"X-User-Id": str(uid)}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        r = await client.post("/api/v1/coach/chat", json={"message": "hi coach", "idempotency_key": "api-key-1"}, headers=h)
        assert r.status_code == 202
        eid = r.json()["event_id"]
        async with client.stream("GET", f"/api/v1/coach/stream/{eid}", headers={**h, "Origin": "http://localhost:3000"}) as s:
            assert s.headers["access-control-allow-origin"] == "http://localhost:3000"       # a browser page may read it
            body = ""
            async for chunk in s.aiter_text():
                body += chunk
                if "event: done" in body or "event: error" in body:
                    break
        assert "event: done" in body and "event: context_ready" in body

        other = await make_user(db)
        r = await client.get(f"/api/v1/coach/stream/{eid}", headers={"X-User-Id": str(other)})
        assert r.status_code == 404                      # someone else's event

        async with user_tx(db.api, uid) as c:
            mid = await c.fetchval(
                "INSERT INTO measurements (user_id, metric, value, unit, measured_at, local_date, series, capture_method) "
                "VALUES ($1,'body_weight',81.9,'kg',$2,$3,'morning_fasted','form') RETURNING id",
                uid, datetime.now(timezone.utc), date.today())
        r = await client.post(f"/api/v1/facts/measurements/{mid}/correct", json={"changes": {"value": 81.4}}, headers=h)
        assert r.status_code == 200
        new_id = r.json()["id"]
        r = await client.post(f"/api/v1/facts/measurements/{new_id}/correct", json={"changes": {"lineage_id": "x"}}, headers=h)
        assert r.status_code == 400                      # envelope columns are not editable
        assert (await client.delete(f"/api/v1/facts/measurements/{new_id}", headers=h)).status_code == 204
        assert (await client.delete(f"/api/v1/facts/measurements/{new_id}", headers=h)).status_code == 404

        r = await client.post(f"/api/v1/confirmations/{eid}", headers=h)
        assert r.status_code == 410                      # not a confirmation id


async def test_second_card_for_a_lifted_hold_is_a_conflict(db, redis, settings):
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True))
    uid = await make_user(db)
    async with user_tx(db.engine, uid) as c:
        ev = await c.fetchval(
            "INSERT INTO coaching_events (user_id, trigger_type, safety_level, primary_decision, domain_decisions, "
            "context_hash, prompt_version, engine_version, rules_version) "
            "VALUES ($1,'chat','red','escalate','[]','x','t','t','t') RETURNING id", uid)
        hold = await c.fetchval(
            "INSERT INTO movement_restrictions (user_id, restriction, reason_code, event_id, status) "
            "VALUES ($1,'safety_hold','S1_CHEST_PAIN',$2,'active') RETURNING id", uid, ev)
        cards = [await c.fetchval(
            "INSERT INTO pending_confirmations (user_id, event_id, kind, payload) VALUES ($1,$2,'lift_hold',$3) "
            "RETURNING id", uid, ev, {"restriction_id": str(hold)}) for _ in range(2)]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        codes = [(await client.post(f"/api/v1/confirmations/{i}", headers={"X-User-Id": str(uid)})).status_code
                 for i in cards]
    assert codes == [200, 409]


async def test_corrections_cannot_write_raw_description_bytes(db, redis, settings):
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True))
    uid = await make_user(db)
    async with user_tx(db.api, uid) as c:
        sid = await c.fetchval(
            "INSERT INTO symptom_reports (user_id, reported_at, body_region, kind, capture_method) "
            "VALUES ($1, now(), 'knee', 'pain', 'form') RETURNING id", uid)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        r = await client.post(f"/api/v1/facts/symptom_reports/{sid}/correct",
                              json={"changes": {"description_enc": "\\x706c61696e"}}, headers={"X-User-Id": str(uid)})
    assert r.status_code == 400


async def test_chat_history_pages_back_and_stays_private(db, redis, settings):
    d = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
             settings=dataclasses.replace(settings, dev_auth=True))
    app.state.deps = d
    uid = await make_user(db)
    first = await run_chat_turn(d, uid, "hi coach", "hist-key-1")
    second = await run_chat_turn(d, uid, "thanks coach", "hist-key-2")
    h = {"X-User-Id": str(uid)}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        r = await client.get("/api/v1/coach/history", headers=h)
        assert r.status_code == 200
        body = r.json()
        msgs = body["messages"]
        assert [m["role"] == "user" for m in msgs] == [True, False, True, False]   # oldest first
        assert [msgs[0]["text"], msgs[2]["text"]] == ["hi coach", "thanks coach"]
        assert msgs[0]["reply"] is None
        assert [msgs[1]["reply"]["event_id"], msgs[3]["reply"]["event_id"]] == [first["event_id"], second["event_id"]]
        assert msgs[3]["text"] == second["message_markdown"]
        assert body["next_before"] is None

        page = (await client.get("/api/v1/coach/history", params={"limit": 3}, headers=h)).json()
        assert [m["id"] for m in page["messages"]] == [m["id"] for m in msgs[1:]]
        assert page["next_before"] == msgs[1]["id"]
        older = (await client.get("/api/v1/coach/history", params={"limit": 3, "before": page["next_before"]},
                                  headers=h)).json()
        assert [m["id"] for m in older["messages"]] == [msgs[0]["id"]]
        assert older["next_before"] is None

        other = {"X-User-Id": str(await make_user(db))}
        assert (await client.get("/api/v1/coach/history", headers=other)).json() == {"messages": [], "next_before": None}
        r = await client.get("/api/v1/coach/history", params={"before": msgs[1]["id"]}, headers=other)
        assert r.status_code == 404                      # someone else's message is not a cursor
        assert (await client.get("/api/v1/coach/history")).status_code == 401
        assert (await client.get("/api/v1/coach/history", params={"limit": 51}, headers=h)).status_code == 422


async def _event_with_cards(c, uid, cards, level="red", reason_codes=()):
    """A coach event plus its cards and the reply that offered them, as S9 writes them (coach_engine)."""
    ev = await c.fetchval(
        "INSERT INTO coaching_events (user_id, trigger_type, safety_level, primary_decision, domain_decisions, "
        "context_hash, prompt_version, engine_version, rules_version) "
        "VALUES ($1,'chat',$2,'modify',$3,'x','t','t','t') RETURNING id",
        uid, level, [{"domain": "nutrition", "decision": "modify", "reason_codes": list(reason_codes)}])
    ids, shown = [], []
    for kind, payload, summary, expires in cards:
        cid = await c.fetchval(
            "INSERT INTO pending_confirmations (user_id, event_id, kind, payload, expires_at) "
            "VALUES ($1,$2,$3,$4, coalesce($5, now() + interval '24 hours')) RETURNING id",
            uid, ev, kind, payload, expires)
        ids.append(cid)
        shown.append({"confirm_id": str(cid), "kind": kind, "summary": summary})
    conv = await c.fetchval("INSERT INTO coaching_conversations (user_id) VALUES ($1) RETURNING id", uid)
    await c.execute("INSERT INTO coaching_messages (conversation_id, user_id, role, content, structured) "
                    "VALUES ($1,$2,'assistant','reply',$3)", conv, uid, {"event_id": str(ev), "confirmations": shown})
    return ev, ids


async def test_open_confirmations_lists_only_cards_that_still_work(db, redis, settings):
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True))
    uid = await make_user(db)
    h = {"X-User-Id": str(uid)}
    async with user_tx(db.engine, uid) as c:
        ev = await c.fetchval(
            "INSERT INTO coaching_events (user_id, trigger_type, safety_level, primary_decision, domain_decisions, "
            "context_hash, prompt_version, engine_version, rules_version) "
            "VALUES ($1,'chat','red','escalate','[]','x','t','t','t') RETURNING id", uid)
        hold = await c.fetchval(
            "INSERT INTO movement_restrictions (user_id, restriction, reason_code, event_id, status) "
            "VALUES ($1,'safety_hold','S1_CHEST_PAIN',$2,'active') RETURNING id", uid, ev)
        lift = ("lift_hold", {"restriction_id": str(hold)}, "Lift the safety hold?", None)
        _, (first, second, _expired) = await _event_with_cards(c, uid, [
            lift, lift, ("change_goal", {"goal_type": "fat_loss"}, "Change goal?",
            datetime.now(timezone.utc) - timedelta(hours=1))])

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        cards = (await client.get("/api/v1/confirmations", headers=h)).json()["confirmations"]
        # one transaction gives both cards the same created_at, so the route's id tie-break decides their order
        assert [(x["confirm_id"], x["kind"], x["summary"]) for x in cards] == [
            (str(i), "lift_hold", "Lift the safety hold?") for i in sorted([first, second])]
        assert (await client.post(f"/api/v1/confirmations/{first}", headers=h)).status_code == 200
        # the first card is used and the second one's hold is lifted: POST would answer 409, so neither is open
        assert (await client.get("/api/v1/confirmations", headers=h)).json() == {"confirmations": []}

        other = await make_user(db)
        async with user_tx(db.engine, other) as c:
            assert await c.fetchval("SELECT enter_supportive_mode($1)", other) is True
            _, (end_card,) = await _event_with_cards(c, other, [("end_supportive_mode", {}, "End?", None)], "none")
        oh = {"X-User-Id": str(other)}
        assert [x["confirm_id"] for x in (await client.get("/api/v1/confirmations", headers=oh)).json()["confirmations"]] \
            == [str(end_card)]
        async with user_tx(db.engine, other) as c:        # a newer signal overtakes the card
            await _event_with_cards(c, other, [], "none", ["DISORDERED_EATING_SIGNAL"])
        assert (await client.get("/api/v1/confirmations", headers=oh)).json() == {"confirmations": []}
        assert (await client.post(f"/api/v1/confirmations/{end_card}", headers=oh)).status_code == 409

        assert (await client.get("/api/v1/confirmations")).status_code == 401


async def test_memory_items_resolve_ids_and_hold_back_calories_in_supportive_mode(db, redis, settings):
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True))
    uid, other = await make_user(db), await make_user(db)
    h = {"X-User-Id": str(uid)}
    async with user_tx(db.api, uid) as c:
        weight = await c.fetchval(
            "INSERT INTO measurements (user_id, metric, value, unit, measured_at, local_date, series, capture_method) "
            "VALUES ($1,'body_weight',81.9,'kg',$2,$3,'morning_fasted','form') RETURNING id",
            uid, datetime.now(timezone.utc), date.today())
        knee = await c.fetchval(
            "INSERT INTO health_constraints (user_id, constraint_type, body_region, description_enc, status, capture_method) "
            "VALUES ($1,'pain','knee',$2,'active','form') RETURNING id", uid, b"ciphertext")
    async with user_tx(db.engine, uid) as c:
        est = "INSERT INTO estimates (user_id, estimate_type, value, low, high, unit, method, method_version, inputs) " \
              "VALUES ($1,$2,$3,$4,$5,$6,'m','1','{}') RETURNING id"
        tdee = await c.fetchval(est, uid, "tdee_formula", 2400, 2200, 2600, "kcal")
        e1rm = await c.fetchval(est, uid, "e1rm", 100, 95, 105, "kg")
    async with user_tx(db.api, other) as c:
        theirs = await c.fetchval(
            "INSERT INTO measurements (user_id, metric, value, unit, measured_at, local_date, series, capture_method) "
            "VALUES ($1,'body_weight',70,'kg',$2,$3,'morning_fasted','form') RETURNING id",
            other, datetime.now(timezone.utc), date.today())
    unknown = "00000000-0000-0000-0000-000000000001"

    async def get(ids):
        return await client.get("/api/v1/memory/items", params={"ids": ",".join(map(str, ids))}, headers=h)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        body = (await get([tdee, weight, knee, e1rm, theirs, unknown, weight])).json()
        items = {x["id"]: x for x in body["items"]}
        assert list(items) == [str(tdee), str(weight), str(knee), str(e1rm)]     # in the order asked, once each
        assert body["missing"] == [str(theirs), unknown]                         # not theirs to see
        w = items[str(weight)]
        assert (w["kind"], w["src_table"], w["voided"], w["withheld"]) == ("FACT", "measurements", False, False)
        assert w["values"]["value"] == 81.9 and "user_id" not in w["values"] and "lineage_id" not in w["values"]
        assert items[str(knee)]["values"]["body_region"] == "knee"
        assert "description_enc" not in items[str(knee)]["values"]               # ciphertext never leaves
        assert items[str(tdee)]["kind"] == "EST" and items[str(tdee)]["values"]["value"] == 2400

        assert (await client.delete(f"/api/v1/facts/measurements/{weight}", headers=h)).status_code == 204
        assert (await get([weight])).json()["items"][0]["voided"] is True        # Undo shows at once

        async with user_tx(db.engine, uid) as c:
            assert await c.fetchval("SELECT enter_supportive_mode($1)", uid) is True
        items = {x["id"]: x for x in (await get([tdee, e1rm])).json()["items"]}
        assert (items[str(tdee)]["values"], items[str(tdee)]["withheld"]) == (None, True)
        assert items[str(e1rm)]["values"]["value"] == 100                        # not a calorie figure

        for bad in ("nope", "", ",".join(str(uuid4()) for _ in range(51))):
            assert (await client.get("/api/v1/memory/items", params={"ids": bad}, headers=h)).status_code == 422
        assert (await client.get("/api/v1/memory/items", params={"ids": str(weight)})).status_code == 401


async def test_dashboard_safety_banner_and_readiness(db, redis, settings):
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True))
    uid = await make_user(db, tz="Asia/Kolkata")
    h = {"X-User-Id": str(uid)}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        body = (await client.get("/api/v1/dashboard", headers=h)).json()
        async with user_tx(db.api, uid) as c:
            today = await c.fetchval("SELECT (now() AT TIME ZONE 'Asia/Kolkata')::date")
        assert body == {"local_date": today.isoformat(), "cards": {
            "safety": None, "readiness": {"state": "check_in", "estimate": None, "sleep_hours": None},
            "today": {"state": "not_started", "blocked": None, "notes": ["Start your plan first."], "planned": None, "open_session": None},
            "coach_note": {"state": "empty", "recommendation": None, "based_on": []},
            "food": {"state": "empty", "meals_logged": 0, "estimated": None, "uncounted_count": 0, "target_state": "not_started",
                     "remaining": None, "notes": ["Nothing is logged for this day yet."]},
            "progress": {"weight": {"state": "no_readings", "series": None, "trend": None, "readings": 0,
                                    "readings_needed": 4, "days_covered": 0, "days_needed": 10, "latest": None},
                         "waist": None}}}

        async with user_tx(db.engine, uid) as c:
            ev = await c.fetchval(
                "INSERT INTO coaching_events (user_id, trigger_type, safety_level, primary_decision, domain_decisions, "
                "context_hash, prompt_version, engine_version, rules_version) "
                "VALUES ($1,'chat','red','escalate','[]','x','t','t','t') RETURNING id", uid)
            restrict = ("INSERT INTO movement_restrictions (user_id, pattern, restriction, reason_code, event_id, status) "
                        "VALUES ($1,$2,$3,$4,$5,$6) RETURNING id")
            hold = await c.fetchval(restrict, uid, None, "safety_hold", "S1_CHEST_PAIN", ev, "active")
            await c.fetchval(restrict, uid, None, "safety_hold", "S1_FAINTING", ev, "expired")     # lifted
            await c.fetchval(restrict, uid, "squat", "avoid", "PAIN_KNEE", ev, "active")           # not a hold
            est = ("INSERT INTO estimates (user_id, estimate_type, value_json, method, method_version, inputs, computed_at) "
                   "VALUES ($1,'readiness',$2,'readiness_rules','t','{}', now() - $3::interval) RETURNING id")
            await c.fetchval(est, uid, {"level": "red", "reasons": ["SAFETY_RED"]}, timedelta(days=2))       # not today
            ready = await c.fetchval(est, uid, {"level": "yellow", "reasons": ["SLEEP_LT_6H"]}, timedelta(0))
        async with user_tx(db.api, uid) as c:
            sleep = await c.fetchval(
                "INSERT INTO recovery_logs (user_id, local_date, sleep_hours, capture_method) "
                "VALUES ($1,$2,4.5,'form') RETURNING id", uid, today)

        cards = (await client.get("/api/v1/dashboard", headers=h)).json()["cards"]
        assert [(x["value"]["reason_code"], x["kind"], x["ref"]) for x in cards["safety"]["holds"]] == [
            ("S1_CHEST_PAIN", "REC", str(hold))]
        assert cards["safety"]["emergency_number"] == "112"
        r = cards["readiness"]
        assert r["state"] == "ready"
        assert (r["estimate"]["value"], r["estimate"]["kind"], r["estimate"]["ref"]) == (
            {"level": "yellow", "reasons": ["SLEEP_LT_6H"]}, "EST", str(ready))
        assert r["sleep_hours"] == {"value": 4.5, "kind": "FACT", "ref": str(sleep), "as_of": today.isoformat()}

        assert (await client.delete(f"/api/v1/facts/recovery_logs/{sleep}", headers=h)).status_code == 204
        assert (await client.get("/api/v1/dashboard", headers=h)).json()["cards"]["readiness"]["sleep_hours"] is None
        assert (await client.get("/api/v1/dashboard")).status_code == 401


async def test_dashboard_coach_note_shows_the_latest_open_recommendation(db, redis, settings):
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True))
    uid = await make_user(db)
    h = {"X-User-Id": str(uid)}
    async with user_tx(db.engine, uid) as c:
        ev = await c.fetchval(
            "INSERT INTO coaching_events (user_id, trigger_type, safety_level, primary_decision, domain_decisions, "
            "context_hash, prompt_version, engine_version, rules_version) "
            "VALUES ($1,'chat','none','modify','[]','x','t','t','t') RETURNING id", uid)
        basis = await c.fetchval("INSERT INTO estimates (user_id, estimate_type, value_json, method, method_version, "
                                 "inputs) VALUES ($1,'readiness','{}','readiness_rules','t','{}') RETURNING id", uid)
        rec = ("INSERT INTO recommendations (user_id, event_id, domain, rec_type, payload, rationale, based_on, status, "
               "valid_from, valid_until) VALUES ($1,$2,$3,$4,$5,$6,$7,$8, now() - $9::interval, $10) RETURNING id")
        hour = timedelta(hours=1)
        training = await c.fetchval(rec, uid, ev, "training", "session_modification", {"sets_change_pct": -40},
                                    "Short sleep, so fewer sets today.", [basis], "active", 3 * hour, None)
        nutrition = await c.fetchval(rec, uid, ev, "nutrition", "target_change", {"kcal": 1750},
                                     "Intake target for the week.", [basis], "proposed", 2 * hour, None)
        await c.fetchval(rec, uid, ev, "cardio", "cardio_cap", {}, "rejected", [basis], "rejected", hour, None)
        await c.fetchval(rec, uid, ev, "cardio", "cardio_cap", {}, "ended", [basis], "active", hour,
                         datetime.now(timezone.utc) - hour)                               # past valid_until

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        async def note():
            return (await client.get("/api/v1/dashboard", headers=h)).json()["cards"]["coach_note"]

        n = await note()
        assert n["state"] == "ready" and n["based_on"] == [str(basis)]
        assert (n["recommendation"]["ref"], n["recommendation"]["kind"]) == (str(nutrition), "REC")
        assert n["recommendation"]["value"] == {"domain": "nutrition", "type": "target_change", "status": "proposed",
                                                "payload": {"kcal": 1750}, "rationale": "Intake target for the week."}

        async with user_tx(db.engine, uid) as c:       # supportive mode shows no calorie target
            assert await c.fetchval("SELECT enter_supportive_mode($1)", uid) is True
        assert (await note())["recommendation"]["ref"] == str(training)

        async with user_tx(db.engine, uid) as c:       # replaced by a newer one (S9 supersedes, then inserts)
            await c.execute("UPDATE recommendations SET status = 'superseded' WHERE id = $1", training)
        assert await note() == {"state": "empty", "recommendation": None, "based_on": []}


async def test_dashboard_progress_card(db, redis, settings):
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True))
    uid = await make_user(db, tz="Asia/Kolkata")
    h = {"X-User-Id": str(uid)}
    async with user_tx(db.api, uid) as c:
        today = await c.fetchval("SELECT (now() AT TIME ZONE 'Asia/Kolkata')::date")

    async def measure(metric, value, unit, days_ago, series=None):
        async with user_tx(db.api, uid) as c:
            return await c.fetchval(
                "INSERT INTO measurements (user_id, metric, value, unit, measured_at, local_date, series, capture_method) "
                "VALUES ($1,$2,$3,$4, now() - $5::interval, $6, $7,'form') RETURNING id",
                uid, metric, value, unit, timedelta(days=days_ago), today - timedelta(days=days_ago), series)

    for i, days_ago in enumerate((14, 11, 8, 5, 2)):       # five post-workout weights, a full trend's worth
        await measure("body_weight", 84 - i * 0.1, "kg", days_ago, "post_workout")
    for kg, days_ago in ((82.0, 12), (81.8, 9)):           # only two morning weights so far
        await measure("body_weight", kg, "kg", days_ago, "morning_fasted")

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        async def card():
            return (await client.get("/api/v1/dashboard", headers=h)).json()["cards"]["progress"]

        w = (await card())["weight"]           # morning weights win, as in S5, even with fewer of them
        latest = w.pop("latest")
        assert (latest["value"], latest["series"], latest["as_of"]) == (81.8, "morning_fasted", (today - timedelta(days=9)).isoformat())
        assert w == {"state": "insufficient_data", "series": "morning_fasted", "trend": None,
                     "readings": 2, "readings_needed": 4, "days_covered": 3, "days_needed": 10}

        for kg, days_ago in ((81.7, 6), (81.5, 3), (81.4, 1)):
            await measure("body_weight", kg, "kg", days_ago, "morning_fasted")
        w = (await card())["weight"]
        assert (w["state"], w["series"], w["readings"], w["days_covered"]) == ("ok", "morning_fasted", 5, 11)
        assert w["trend"]["value"] < 0 and w["trend"]["unit"] == "%/week"
        assert (w["trend"]["kind"], w["trend"]["ref"]) == ("DERIVED", None)
        assert w["trend"]["as_of"] == (today - timedelta(days=1)).isoformat()

        await measure("waist", 89.0, "cm", 10)
        newest = await measure("waist", 88.0, "cm", 4)
        waist = (await card())["waist"]
        assert (waist["value"], waist["unit"], waist["kind"], waist["ref"]) == (88.0, "cm", "FACT", str(newest))
        assert (await client.delete(f"/api/v1/facts/measurements/{newest}", headers=h)).status_code == 204
        assert (await card())["waist"]["value"] == 89.0     # Undo shows the earlier reading again

        async with user_tx(db.engine, uid) as c:
            assert await c.fetchval("SELECT enter_supportive_mode($1)", uid) is True
        p = await card()
        assert p["weight"] == {"state": "withheld", "series": None, "trend": None, "readings": None,
                               "readings_needed": None, "days_covered": None, "days_needed": None, "latest": None}
        assert p["waist"]["value"] == 89.0                  # the packet drops only the weight trend; same here


async def test_onboarding_goal_stage_saves_corrects_and_resumes(db, redis, settings):
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True))
    uid = await make_user(db, tz="Asia/Kolkata")
    h = {"X-User-Id": str(uid)}
    async with user_tx(db.api, uid) as c:
        today = await c.fetchval("SELECT (now() AT TIME ZONE 'Asia/Kolkata')::date")
    target = (today + timedelta(days=90)).isoformat()

    async def goal_rows():
        async with user_tx(db.api, uid) as c:
            return await c.fetch("SELECT id, goal_type, priority, target_date, started_on, lineage_id, supersedes_id, "
                                 "voided_at FROM goals ORDER BY recorded_at, priority")

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        assert (await client.get("/api/v1/profile", headers=h)).json() == {
            "onboarding_stage": 0, "onboarding_stages": 5, "goal": None, "body": None, "training": None, "food": None, "health": None}

        first = {"stage": "goal", "primary_goal": "fat_loss", "secondary_goals": ["strength"],
                 "success": ["smaller_waist", "stronger"], "target_date": target}
        r = await client.patch("/api/v1/profile", json=first, headers=h)
        assert r.status_code == 200
        saved = {"onboarding_stage": 1, "onboarding_stages": 5, "goal": {
            "primary_goal": "fat_loss", "target_date": target, "secondary_goals": ["strength"],
            "success": ["smaller_waist", "stronger"]}, "body": None, "training": None, "food": None, "health": None}
        assert r.json() == saved
        assert (await client.get("/api/v1/profile", headers=h)).json() == saved          # resume
        rows = await goal_rows()
        assert [(g["goal_type"], g["priority"], g["started_on"]) for g in rows] == [
            ("fat_loss", 1, today), ("strength", 2, today)]                               # the user's local date

        assert (await client.patch("/api/v1/profile", json=first, headers=h)).json() == saved
        assert len(await goal_rows()) == 2                                                 # same answers: no new rows

        r = await client.patch("/api/v1/profile", json={"stage": "goal", "primary_goal": "recomposition"}, headers=h)
        assert r.json()["goal"] == {"primary_goal": "recomposition", "target_date": None, "secondary_goals": [],
                                    "success": []}
        rows = {g["goal_type"]: g for g in await goal_rows()}
        fat, strength, recomp = rows["fat_loss"], rows["strength"], rows["recomposition"]
        assert fat["voided_at"] and strength["voided_at"] and recomp["voided_at"] is None
        assert (recomp["supersedes_id"], recomp["lineage_id"]) == (fat["id"], fat["lineage_id"])   # a correction

        async with user_tx(db.api, uid) as c:
            await c.execute("UPDATE users SET onboarding_stage = 3 WHERE id = $1", uid)
        r = await client.patch("/api/v1/profile", json={"stage": "goal", "primary_goal": "strength"}, headers=h)
        assert r.json()["onboarding_stage"] == 3                                           # going back never moves it back

        for bad in ({"stage": "goal", "primary_goal": "strength", "target_date": today.isoformat()},
                    {"stage": "goal", "primary_goal": "strength", "secondary_goals": ["strength"]},
                    {"stage": "goal", "primary_goal": "lose_10kg"},
                    {"stage": "goal", "primary_goal": "strength", "success": ["thinner"]},
                    {"stage": "body", "primary_goal": "strength"}):
            assert (await client.patch("/api/v1/profile", json=bad, headers=h)).status_code == 422, bad

        async with user_tx(db.api, uid) as c:
            await c.execute("UPDATE users SET onboarding_stage = 5 WHERE id = $1", uid)
        r = await client.patch("/api/v1/profile", json={"stage": "goal", "primary_goal": "endurance"}, headers=h)
        assert r.status_code == 409                                                        # after onboarding: chat + Confirm
        assert (await client.patch("/api/v1/profile", json=first)).status_code == 401


async def test_onboarding_body_stage(db, redis, settings):
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True))
    uid = await make_user(db, tz="Asia/Kolkata")
    h = {"X-User-Id": str(uid)}
    async with user_tx(db.api, uid) as c:
        today = await c.fetchval("SELECT (now() AT TIME ZONE 'Asia/Kolkata')::date")

    async def rows(table):
        async with user_tx(db.api, uid) as c:
            return await c.fetch(f"SELECT * FROM {table} ORDER BY recorded_at, id")

    body = {"stage": "body", "sex_for_energy": "female", "height_cm": 160.5, "weight_kg": 62.4,
            "weighed": "morning_before_food", "waist_cm": 78}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        r = await client.patch("/api/v1/profile", json=body, headers=h)
        assert (r.status_code, r.json()["detail"]) == (409, "finish stage 1 first")
        assert (await client.patch("/api/v1/profile", json={"stage": "goal", "primary_goal": "fat_loss"},
                                   headers=h)).status_code == 200

        r = await client.patch("/api/v1/profile", json=body, headers=h)
        assert r.status_code == 200
        saved = {"sex_for_energy": "female", "height_cm": 160.5, "weight_kg": 62.4, "weighed": "morning_before_food",
                 "waist_cm": 78.0}
        assert (r.json()["onboarding_stage"], r.json()["body"]) == (2, saved)
        assert (await client.get("/api/v1/profile", headers=h)).json()["body"] == saved          # resume
        w = [m for m in await rows("measurements") if m["metric"] == "body_weight"]
        assert [(float(m["value"]), m["unit"], m["series"], m["local_date"]) for m in w] == [
            (62.4, "kg", "morning_fasted", today)]
        progress = (await client.get("/api/v1/dashboard", headers=h)).json()["cards"]["progress"]["weight"]
        assert (progress["series"], progress["readings"]) == ("morning_fasted", 1)              # the card sees it

        counts = (len(await rows("measurements")), len(await rows("profile_facts")))
        assert (await client.patch("/api/v1/profile", json=body, headers=h)).json()["body"] == saved
        assert (len(await rows("measurements")), len(await rows("profile_facts"))) == counts    # nothing new

        async with user_tx(db.api, uid) as c:          # a weight logged later, e.g. in chat: not onboarding's
            later = await c.fetchval(
                "INSERT INTO measurements (user_id, metric, value, unit, measured_at, local_date, series, capture_method) "
                "VALUES ($1,'body_weight',62.1,'kg', now(), $2,'morning_fasted','form') RETURNING id", uid, today)
        changed = {**body, "weight_kg": 62.0, "weighed": "other", "waist_cm": None, "sex_for_energy": "undisclosed"}
        r = await client.patch("/api/v1/profile", json=changed, headers=h)
        assert r.json()["body"] == {"sex_for_energy": "undisclosed", "height_cm": 160.5, "weight_kg": 62.0,
                                    "weighed": "other", "waist_cm": None}
        ms = {m["id"]: m for m in await rows("measurements")}
        first = next(m for m in ms.values() if float(m["value"]) == 62.4)
        fixed = next(m for m in ms.values() if float(m["value"]) == 62.0)
        assert first["voided_at"] and (fixed["supersedes_id"], fixed["lineage_id"]) == (first["id"], first["lineage_id"])
        assert fixed["series"] == "unspecified"
        assert ms[later]["voided_at"] is None                                                  # left alone
        assert all(m["voided_at"] for m in ms.values() if m["metric"] == "waist")              # waist taken off
        async with user_tx(db.api, uid) as c:
            assert await c.fetchval("SELECT value FROM profile_current WHERE user_id = $1 "
                                    "AND attribute = 'sex_for_energy'", uid) == "undisclosed"

        for bad in ({**body, "height_cm": 300}, {**body, "weight_kg": 10}, {**body, "sex_for_energy": "other"},
                    {k: v for k, v in body.items() if k != "weighed"}, {**body, "waist_cm": 5}):
            assert (await client.patch("/api/v1/profile", json=bad, headers=h)).status_code == 422, bad


async def test_onboarding_training_stage(db, redis, settings):
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True))
    uid = await make_user(db)
    h = {"X-User-Id": str(uid)}

    async def facts():
        async with user_tx(db.api, uid) as c:
            return {r["attribute"]: r["value"] for r in await c.fetch("SELECT attribute, value FROM profile_current")}

    home = {"stage": "training", "experience": "beginner", "training_days": 3, "session_minutes": 45,
            "training_location": "home", "equipment": ["dumbbells", "bench"]}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        async def patch(body):
            return await client.patch("/api/v1/profile", json=body, headers=h)

        assert (await patch(home)).json()["detail"] == "finish stage 1 first"
        assert (await patch({"stage": "goal", "primary_goal": "strength"})).status_code == 200
        assert (await patch({"stage": "body", "sex_for_energy": "male", "height_cm": 175, "weight_kg": 80,
                             "weighed": "other"})).status_code == 200

        r = await patch(home)
        assert r.status_code == 200 and r.json()["onboarding_stage"] == 3
        assert r.json()["training"] == {"experience": "beginner", "training_days": 3, "session_minutes": 45,
                                        "training_location": "home", "equipment": ["bench", "dumbbell", "dumbbells"]}
        f = await facts()
        assert (f["experience_level"], f["training_days"], f["session_minutes"], f["training_location"]) == (
            "beginner", 3, 45, "home")
        assert f["equipment"] == ["bench", "dumbbell", "dumbbells"]          # a pair also counts as one dumbbell

        r = await patch({**home, "equipment": []})                             # nothing ticked: bodyweight only
        assert r.json()["training"]["equipment"] == [] and (await facts())["equipment"] == ["none"]

        r = await patch({**home, "training_location": "gym", "equipment": [], "training_days": 4})
        assert r.json()["training"]["training_location"] == "gym" and "equipment" not in await facts()

        for bad in ({**home, "equipment": ["kettlebell"]},                    # not in the exercise library
                    {**home, "training_location": "gym"},                     # a gym needs no checklist
                    {**home, "training_days": 8}, {**home, "session_minutes": 5},
                    {**home, "experience": "expert"}):
            assert (await patch(bad)).status_code == 422, bad


async def test_onboarding_food_stage_guards_allergies_from_the_first_chat(db, redis, settings):
    from app.pipeline.retrieve import build_packet
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True))
    uid = await make_user(db)
    h = {"X-User-Id": str(uid)}

    async def rules():
        async with user_tx(db.api, uid) as c:
            return await c.fetch("SELECT id, rule_type, value, strictness, capture_method, supersedes_id, lineage_id, "
                                 "voided_at FROM diet_rules ORDER BY recorded_at, id")

    def named(r):
        return (r["rule_type"], r["value"].get("food") or r["value"].get("pattern"))

    async def guards():
        async with user_tx(db.engine, uid) as c:       # the coach's own read: S8 check 15 gets these guards
            return (await build_packet(c, uid, ["nutrition_question"], date.today())).guards

    food = {"stage": "food", "diet_pattern": "vegetarian", "has_allergies": True,
            "allergies": ["Peanuts", "  Prawns ", "peanuts"], "excluded_foods": ["mushroom", "prawns"]}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        async def patch(body):
            return await client.patch("/api/v1/profile", json=body, headers=h)

        assert (await patch(food)).json()["detail"] == "finish stage 1 first"
        for earlier in ({"stage": "goal", "primary_goal": "fat_loss"},
                        {"stage": "body", "sex_for_energy": "male", "height_cm": 170, "weight_kg": 70, "weighed": "other"},
                        {"stage": "training", "experience": "beginner", "training_days": 3, "session_minutes": 45,
                         "training_location": "gym"}):
            assert (await patch(earlier)).status_code == 200

        # a double tap: two saves at once write one set of rules (the users row lock serialises them)
        first, second = await asyncio.gather(patch(food), patch(food))
        assert (first.status_code, second.status_code) == (200, 200)
        r = first
        assert r.json()["onboarding_stage"] == 4
        saved = {"diet_pattern": "vegetarian", "has_allergies": True, "allergies": ["peanuts", "prawns"],
                 "excluded_foods": ["mushroom"],             # prawns is an allergy, which already excludes it
                 "weekday_rules": [], "supplements": [],
                 "from_chat": {"diet_patterns": [], "weekday_rules": [], "allergies": [], "excluded_foods": [],
                               "supplements": []},
                 "who_cooks": None, "meals_per_day": None, "food_budget": None}
        assert r.json()["food"] == saved and second.json()["food"] == saved
        assert (await client.get("/api/v1/profile", headers=h)).json()["food"] == saved            # resume
        rows = await rules()
        assert sorted((*named(x), x["strictness"]) for x in rows) == [
            ("allergy", "peanuts", "medical"), ("allergy", "prawns", "medical"),
            ("exclude_food", "mushroom", "strict"), ("pattern", "vegetarian", "strict")]
        g = await guards()
        assert {"peanuts", "prawns"} <= set(g["allergies"])
        assert "mushroom" in g["excluded_foods"] and g["diet_patterns"] == {"vegetarian"}

        assert (await patch(food)).json()["food"] == saved
        assert len(await rules()) == 4                                                              # same answers

        async with user_tx(db.engine, uid) as c:       # learned in chat: the form never touches it
            conv = await c.fetchval("INSERT INTO coaching_conversations (user_id) VALUES ($1) RETURNING id", uid)
            msg = await c.fetchval("INSERT INTO coaching_messages (conversation_id, user_id, role, content) "
                                   "VALUES ($1,$2,'user','I am allergic to sesame') RETURNING id", conv, uid)
            await c.fetchval("SELECT record_extracted_fact($1,'diet_rules',$2,$3,'allergic to sesame')", uid,
                             {"rule_type": "allergy", "value": {"food": "sesame"}, "strictness": "medical"}, msg)
            # a "remove this diet rule?" card offered in chat for the vegetarian pattern, not yet tapped
            veg = next(x for x in await c.fetch("SELECT lineage_id, value FROM diet_rules WHERE voided_at IS NULL "
                                                "AND rule_type = 'pattern'"))
            ev = await c.fetchval(
                "INSERT INTO coaching_events (user_id, trigger_type, safety_level, primary_decision, domain_decisions, "
                "context_hash, prompt_version, engine_version, rules_version) "
                "VALUES ($1,'chat','none','modify','[]','x','t','t','t') RETURNING id", uid)
            card = await c.fetchval("INSERT INTO pending_confirmations (user_id, event_id, kind, payload) "
                                    "VALUES ($1,$2,'remove_diet_rule',$3) RETURNING id",
                                    uid, ev, {"rule_lineage_id": str(veg["lineage_id"])})

        changed = {**food, "diet_pattern": "eggetarian", "allergies": ["peanuts", "sesame"], "excluded_foods": []}
        r = await patch(changed)
        assert r.json()["food"] == {"diet_pattern": "eggetarian", "has_allergies": True, "allergies": ["peanuts"],
                                    "excluded_foods": [], "weekday_rules": [], "supplements": [],
                                    "from_chat": {"diet_patterns": [], "weekday_rules": [], "allergies": ["sesame"],
                                                  "excluded_foods": [], "supplements": []},
                                    "who_cooks": None, "meals_per_day": None, "food_budget": None}
        rows = {(*named(x), x["voided_at"] is None): x for x in await rules()}
        egg, old_veg = rows[("pattern", "eggetarian", True)], rows[("pattern", "vegetarian", False)]
        assert egg["supersedes_id"] is None and egg["lineage_id"] != old_veg["lineage_id"]          # a new lineage
        assert ("allergy", "prawns", False) in rows and ("exclude_food", "mushroom", False) in rows   # taken off
        assert rows[("allergy", "sesame", True)]["capture_method"] == "chat_extraction"               # left alone,
        assert sum(1 for k in rows if k[:2] == ("allergy", "sesame")) == 1                          # not doubled

        # the stale card now finds no current vegetarian rule: refused, and eggetarian stays
        assert (await client.post(f"/api/v1/confirmations/{card}", headers=h)).status_code == 409
        assert (await guards())["diet_patterns"] == {"eggetarian"}

        r = await patch({**food, "has_allergies": False, "allergies": [], "excluded_foods": []})
        assert r.json()["food"]["allergies"] == [] and r.json()["food"]["from_chat"]["allergies"] == ["sesame"]
        assert "sesame" in (await guards())["allergies"]                     # still guarding the coach

        r = await patch({**food, "excluded_foods": ["starve myself"]})       # an eating-disorder cue: chat's job
        assert (r.status_code, r.json()["detail"]["code"]) == (422, "say_it_in_chat")
        assert (await patch({**food, "allergies": ["chest pain"]})).json()["detail"]["code"] == "say_it_in_chat"
        for bad in ({**food, "has_allergies": False},                         # said no, listed some
                    {**food, "allergies": []},                                # said yes, listed none
                    {**food, "diet_pattern": "keto"},
                    {**food, "allergies": ["pea<nut>"]}, {**food, "excluded_foods": ["x" * 41]},
                    {**food, "excluded_foods": ["one two three four five"]}):
            assert (await patch(bad)).status_code == 422, bad


async def test_onboarding_food_stage_who_cooks_meals_and_budget(db, redis, settings):
    from app.pipeline.retrieve import build_packet
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True))
    uid = await make_user(db)
    h = {"X-User-Id": str(uid)}

    async def facts():
        async with user_tx(db.api, uid) as c:
            return await c.fetch("SELECT attribute, value, capture_method, supersedes_id, voided_at FROM profile_facts "
                                 "WHERE attribute IN ('who_cooks','meal_frequency','food_budget') ORDER BY recorded_at, id")

    def current(rows):
        return {r["attribute"]: r["value"] for r in rows if r["voided_at"] is None}

    food = {"stage": "food", "diet_pattern": "jain", "has_allergies": False}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        async def patch(body):
            return await client.patch("/api/v1/profile", json=body, headers=h)

        for earlier in ({"stage": "goal", "primary_goal": "general_fitness"},
                        {"stage": "body", "sex_for_energy": "female", "height_cm": 160, "weight_kg": 58, "weighed": "other"},
                        {"stage": "training", "experience": "beginner", "training_days": 2, "session_minutes": 30,
                         "training_location": "home"}):
            assert (await patch(earlier)).status_code == 200

        r = await patch(food)                                                       # all three skipped
        assert (r.json()["food"]["who_cooks"], r.json()["food"]["meals_per_day"], r.json()["food"]["food_budget"]) \
            == (None, None, None)
        assert await facts() == []

        answers = {**food, "who_cooks": "mess_or_tiffin", "meals_per_day": 3, "food_budget": "low"}
        r = await patch(answers)
        assert {k: r.json()["food"][k] for k in ("who_cooks", "meals_per_day", "food_budget")} == \
            {"who_cooks": "mess_or_tiffin", "meals_per_day": 3, "food_budget": "low"}
        assert current(await facts()) == {"who_cooks": "mess_or_tiffin", "meal_frequency": 3, "food_budget": "low"}
        assert {x["capture_method"] for x in await facts()} == {"form"}
        assert (await client.get("/api/v1/profile", headers=h)).json()["food"]["meals_per_day"] == 3    # resume

        assert (await patch(answers)).status_code == 200
        assert len(await facts()) == 3                                              # same answers: nothing new

        async with user_tx(db.engine, uid) as c:       # the coach sees all three
            items = (await build_packet(c, uid, ["nutrition_question"], date.today())).items
        assert {i["type"]: i["value"] for i in items if i["type"] in ("who_cooks", "meal_frequency", "food_budget")} \
            == {"who_cooks": "mess_or_tiffin", "meal_frequency": 3, "food_budget": "low"}

        r = await patch({**answers, "meals_per_day": 2})                            # a correction supersedes
        rows = await facts()
        old = next(x for x in rows if x["attribute"] == "meal_frequency" and x["voided_at"] is not None)
        new = next(x for x in rows if x["attribute"] == "meal_frequency" and x["voided_at"] is None)
        assert (old["value"], new["value"]) == (3, 2)
        async with user_tx(db.api, uid) as c:
            assert new["supersedes_id"] == await c.fetchval(
                "SELECT id FROM profile_facts WHERE attribute = 'meal_frequency' AND voided_at IS NOT NULL")

        async with user_tx(db.engine, uid) as c:       # learned in chat later: a skipped field leaves it alone
            conv = await c.fetchval("INSERT INTO coaching_conversations (user_id) VALUES ($1) RETURNING id", uid)
            msg = await c.fetchval("INSERT INTO coaching_messages (conversation_id, user_id, role, content) "
                                   "VALUES ($1,$2,'user','my mum cooks for me now') RETURNING id", conv, uid)
            await c.fetchval("SELECT record_extracted_fact($1,'profile_facts',$2,$3,'my mum cooks for me now')", uid,
                             {"attribute": "who_cooks", "value": "family_or_cook"}, msg)
        r = await patch(food)
        assert (r.json()["food"]["who_cooks"], r.json()["food"]["meals_per_day"], r.json()["food"]["food_budget"]) \
            == ("family_or_cook", 2, "low")
        assert current(await facts()) == {"who_cooks": "family_or_cook", "meal_frequency": 2, "food_budget": "low"}

        async with user_tx(db.engine, uid) as c:       # supportive mode: regular meals, whatever the usual count
            items = (await build_packet(c, uid, ["nutrition_question"], date.today(), entering_supportive=True)).items
        assert "meal_frequency" not in {i["type"] for i in items} and "food_budget" in {i["type"] for i in items}

        async with user_tx(db.engine, uid) as c:       # chat stores a value outside the schema (not checked yet)
            msg = await c.fetchval("INSERT INTO coaching_messages (conversation_id, user_id, role, content) "
                                   "VALUES ($1,$2,'user','I eat 3-4 times a day') RETURNING id", conv, uid)
            await c.fetchval("SELECT record_extracted_fact($1,'profile_facts',$2,$3,'3-4 times a day')", uid,
                             {"attribute": "meal_frequency", "value": "3-4"}, msg)
            items = (await build_packet(c, uid, ["nutrition_question"], date.today())).items
        assert "meal_frequency" not in {i["type"] for i in items}                  # never reaches the coach
        resume = (await client.get("/api/v1/profile", headers=h)).json()["food"]
        assert resume["meals_per_day"] is None                                      # never prefilled
        prefilled = {"stage": "food", **{k: resume[k] for k in ("diet_pattern", "has_allergies", "allergies",
                                                                "excluded_foods", "who_cooks", "meals_per_day",
                                                                "food_budget", "weekday_rules", "supplements")}}
        assert (await patch(prefilled)).status_code == 200                         # so saving it back works

        for bad in ({**food, "meals_per_day": 0}, {**food, "meals_per_day": 9}, {**food, "meals_per_day": 2.5},
                    {**food, "food_budget": "cheap"}, {**food, "who_cooks": "nobody"}):
            assert (await patch(bad)).status_code == 422, bad


async def test_onboarding_food_stage_weekday_rules(db, redis, settings):
    from app.pipeline.retrieve import build_packet
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True))
    uid = await make_user(db)
    h = {"X-User-Id": str(uid)}
    monday, tuesday, thursday = date(2026, 12, 21), date(2026, 12, 22), date(2026, 12, 24)

    async def weekday_rows():
        async with user_tx(db.api, uid) as c:
            return await c.fetch("SELECT id, value, strictness, capture_method, supersedes_id, lineage_id, voided_at "
                                 "FROM diet_rules WHERE rule_type = 'weekday_pattern' ORDER BY recorded_at, id")

    async def patterns_on(day):
        async with user_tx(db.engine, uid) as c:       # S4: a weekday rule applies only on its days
            return (await build_packet(c, uid, ["nutrition_question"], day)).guards["diet_patterns"]

    food = {"stage": "food", "diet_pattern": "non_vegetarian", "has_allergies": False,
            "weekday_rules": [{"pattern": "vegetarian", "weekdays": [4, 2]}, {"pattern": "vegetarian", "weekdays": [2]},
                              {"pattern": "jain", "weekdays": [1]}]}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        async def patch(body):
            return await client.patch("/api/v1/profile", json=body, headers=h)

        for earlier in ({"stage": "goal", "primary_goal": "muscle_gain"},
                        {"stage": "body", "sex_for_energy": "male", "height_cm": 175, "weight_kg": 72, "weighed": "other"},
                        {"stage": "training", "experience": "beginner", "training_days": 3, "session_minutes": 45,
                         "training_location": "gym"}):
            assert (await patch(earlier)).status_code == 200

        r = await patch(food)                                         # two vegetarian rules merge into one
        expected = [{"pattern": "jain", "weekdays": [1]}, {"pattern": "vegetarian", "weekdays": [2, 4]}]
        assert r.json()["food"]["weekday_rules"] == expected
        assert (await client.get("/api/v1/profile", headers=h)).json()["food"]["weekday_rules"] == expected
        rows = await weekday_rows()
        assert sorted((x["value"]["pattern"], x["value"]["weekdays"], x["strictness"], x["capture_method"])
                      for x in rows) == [("jain", [1], "strict", "form"), ("vegetarian", [2, 4], "strict", "form")]
        assert await patterns_on(monday) == {"non_vegetarian", "jain"}
        assert await patterns_on(tuesday) == {"non_vegetarian", "vegetarian"}
        assert await patterns_on(date(2026, 12, 23)) == {"non_vegetarian"}               # Wednesday: no rule

        assert (await patch(food)).status_code == 200
        assert len(await weekday_rows()) == 2                                             # same answers

        moved = {**food, "weekday_rules": [{"pattern": "vegetarian", "weekdays": [2, 5]}]}
        r = await patch(moved)                       # Thursday moves to Friday; jain is taken off
        assert r.json()["food"]["weekday_rules"] == [{"pattern": "vegetarian", "weekdays": [2, 5]}]
        rows = await weekday_rows()
        live = [x for x in rows if x["voided_at"] is None]
        assert [x["value"]["weekdays"] for x in live] == [[2, 5]]
        old = next(x for x in rows if x["value"] == {"pattern": "vegetarian", "weekdays": [2, 4]})
        assert old["voided_at"] is not None
        assert live[0]["supersedes_id"] is None and live[0]["lineage_id"] != old["lineage_id"]   # its own lineage
        assert await patterns_on(thursday) == {"non_vegetarian"} and await patterns_on(monday) == {"non_vegetarian"}

        async with user_tx(db.engine, uid) as c:       # learned in chat: shown, never changed by the form
            conv = await c.fetchval("INSERT INTO coaching_conversations (user_id) VALUES ($1) RETURNING id", uid)
            msg = await c.fetchval("INSERT INTO coaching_messages (conversation_id, user_id, role, content) "
                                   "VALUES ($1,$2,'user','no eggs on Saturdays') RETURNING id", conv, uid)
            await c.fetchval("SELECT record_extracted_fact($1,'diet_rules',$2,$3,'no eggs on Saturdays')", uid,
                             {"rule_type": "weekday_pattern", "value": {"pattern": "vegetarian", "weekdays": [6]},
                              "strictness": "strict"}, msg)
        r = await patch({**food, "weekday_rules": []})
        assert r.json()["food"]["weekday_rules"] == []
        assert r.json()["food"]["from_chat"]["weekday_rules"] == [{"pattern": "vegetarian", "weekdays": [6]}]
        assert [x["value"] for x in await weekday_rows() if x["voided_at"] is None] == \
            [{"pattern": "vegetarian", "weekdays": [6]}]
        assert await patterns_on(tuesday) == {"non_vegetarian"}
        assert await patterns_on(date(2026, 12, 26)) == {"non_vegetarian", "vegetarian"}  # Saturday, from chat

        for bad in ({**food, "diet_pattern": "vegetarian"},                       # vegetarian on Tue adds nothing
                    {**food, "weekday_rules": [{"pattern": "non_vegetarian", "weekdays": [1]}]},
                    {**food, "weekday_rules": [{"pattern": "vegan", "weekdays": [1, 2, 3, 4]},
                                               {"pattern": "vegan", "weekdays": [5, 6, 7]}]},   # every day
                    {**food, "weekday_rules": [{"pattern": "vegan", "weekdays": [0]}]},
                    {**food, "weekday_rules": [{"pattern": "vegan", "weekdays": [8]}]},
                    {**food, "weekday_rules": [{"pattern": "vegan", "weekdays": []}]},
                    {**food, "weekday_rules": [{"pattern": "keto", "weekdays": [1]}]},
                    {**food, "weekday_rules": [{"pattern": "vegan", "weekdays": ["tuesday"]}]}):
            assert (await patch(bad)).status_code == 422, bad


async def test_onboarding_food_stage_supplements_with_their_label_dose(db, redis, settings):
    from app.pipeline.retrieve import build_packet
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True))
    uid = await make_user(db)
    h = {"X-User-Id": str(uid)}

    async def rows():
        async with user_tx(db.api, uid) as c:
            return await c.fetch("SELECT id, lineage_id, product_name, compound, dose_amount, dose_amount::text AS dose_text, "
                                 "dose_unit, timing, status, capture_method, supersedes_id, voided_at FROM supplements "
                                 "ORDER BY recorded_at, id")

    def live(all_rows):
        return [x for x in all_rows if x["voided_at"] is None]

    async def packet_supplements(intents=("supplement_question",), supportive=False):
        async with user_tx(db.engine, uid) as c:
            items = (await build_packet(c, uid, list(intents), date.today(), entering_supportive=supportive)).items
        return sorted((i["value"]["product_name"], i["value"]["dose_amount"], i["value"]["dose_unit"],
                       i["value"]["timing"], i["status"]) for i in items if i["type"] == "supplement")

    async def chat_supplement(text, span, payload):
        async with user_tx(db.engine, uid) as c:
            conv = await c.fetchval("INSERT INTO coaching_conversations (user_id) VALUES ($1) RETURNING id", uid)
            msg = await c.fetchval("INSERT INTO coaching_messages (conversation_id, user_id, role, content) "
                                   "VALUES ($1,$2,'user',$3) RETURNING id", conv, uid, text)
            return await c.fetchval("SELECT record_extracted_fact($1,'supplements',$2,$3,$4)", uid, payload, msg, span)

    whey = {"product_name": "  MuscleBlaze   Biozyme Whey ", "compound": "Whey Protein", "dose_amount": 1,
            "dose_unit": "scoop", "how_often": "daily"}
    d3 = {"product_name": "Vitamin D3 60K", "compound": "cholecalciferol", "dose_amount": 60000, "dose_unit": "IU",
          "how_often": "monthly"}
    food = {"stage": "food", "diet_pattern": "vegetarian", "has_allergies": False, "supplements": [whey, d3]}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        async def patch(body):
            return await client.patch("/api/v1/profile", json=body, headers=h)

        for earlier in ({"stage": "goal", "primary_goal": "muscle_gain"},
                        {"stage": "body", "sex_for_energy": "female", "height_cm": 158, "weight_kg": 55, "weighed": "other"},
                        {"stage": "training", "experience": "beginner", "training_days": 3, "session_minutes": 45,
                         "training_location": "gym"}):
            assert (await patch(earlier)).status_code == 200

        r = await patch(food)
        saved = [{"product_name": "MuscleBlaze Biozyme Whey", "compound": "whey protein", "dose_amount": 1.0,
                  "dose_unit": "scoop", "how_often": "daily"},
                 {"product_name": "Vitamin D3 60K", "compound": "cholecalciferol", "dose_amount": 60000.0,
                  "dose_unit": "IU", "how_often": "monthly"}]
        assert r.json()["food"]["supplements"] == saved
        assert (await client.get("/api/v1/profile", headers=h)).json()["food"]["supplements"] == saved   # resume
        assert {(x["status"], x["capture_method"]) for x in await rows()} == {("taking", "form")}
        assert await packet_supplements() == [("MuscleBlaze Biozyme Whey", 1.0, "scoop", "daily", "taking"),
                                              ("Vitamin D3 60K", 60000.0, "IU", "monthly", "taking")]
        assert await packet_supplements(("nutrition_question",)) == []        # only for a supplement question

        assert (await patch(food)).status_code == 200
        assert len(await rows()) == 2                                          # same answers: nothing written

        r = await patch({**food, "supplements": [{**d3, "dose_amount": 0.0025, "dose_unit": "mg", "how_often": "daily"}]})
        assert r.json()["food"]["supplements"] == [{**saved[1], "dose_amount": 0.0025, "dose_unit": "mg",
                                                    "how_often": "daily"}]
        all_rows = await rows()
        [new] = live(all_rows)
        old = next(x for x in all_rows if x["product_name"] == "Vitamin D3 60K" and x["voided_at"] is not None)
        assert (new["supersedes_id"], new["lineage_id"]) == (old["id"], old["lineage_id"])    # a new dose supersedes
        assert new["dose_text"] == "0.0025"                       # the decimal typed: not rounded, no float tail
        assert next(x for x in all_rows if x["compound"] == "whey protein")["voided_at"] is not None   # taken off
        assert (await patch({**food, "supplements": [{**d3, "dose_amount": 0.0025, "dose_unit": "mg",
                                                       "how_often": "daily"}]})).status_code == 200
        assert len(await rows()) == 3                                          # and it reads back as the same answer

        # learned in chat: kept, and shown read-only, unless the form names that product
        await chat_supplement("I take 5 g creatine daily", "5 g creatine",
                              {"product_name": "Creatine", "compound": "creatine monohydrate", "dose_amount": 5,
                               "dose_unit": "g", "status": "taking"})
        r = await patch(food)
        assert r.json()["food"]["from_chat"]["supplements"] == [
            {"product_name": "Creatine", "compound": "creatine monohydrate", "dose_amount": 5.0, "dose_unit": "g",
             "how_often": None}]
        chat_row = next(x for x in live(await rows()) if x["product_name"] == "Creatine")
        creatine = {"product_name": "creatine", "compound": "creatine monohydrate", "dose_amount": 3, "dose_unit": "g",
                    "how_often": "daily"}
        r = await patch({**food, "supplements": [creatine]})                   # the form names it: replaced
        assert r.json()["food"]["from_chat"]["supplements"] == []
        [form_row] = [x for x in live(await rows()) if x["product_name"].lower() == "creatine"]
        assert (form_row["supersedes_id"], form_row["lineage_id"], float(form_row["dose_amount"])) == \
            (chat_row["id"], chat_row["lineage_id"], 3.0)
        assert await packet_supplements() == [("creatine", 3.0, "g", "daily", "taking")]

        # chat said "declined" (and twice, in two rows): the form's "taking" replaces both, one current row is left
        await chat_supplement("I don't want ashwagandha", "ashwagandha",
                              {"product_name": "Ashwagandha", "compound": "ashwagandha", "status": "declined"})
        await chat_supplement("no ashwagandha for me", "ashwagandha",
                              {"product_name": "ashwagandha ", "compound": "ashwagandha", "status": "declined"})
        ash = {"product_name": "Ashwagandha", "compound": "ashwagandha root", "dose_amount": 1, "dose_unit": "capsule",
               "how_often": "daily"}
        r = await patch({**food, "supplements": [creatine, ash]})
        assert [(x["product_name"], x["status"], x["capture_method"]) for x in live(await rows())
                if "ashwagandha" in x["product_name"].lower()] == [("Ashwagandha", "taking", "form")]
        assert ("Ashwagandha", 1.0, "capsule", "daily", "taking") in await packet_supplements()

        # an identical chat row becomes the form's own, so taking it off the form removes it
        await chat_supplement("I take 1 fish oil capsule daily", "fish oil",
                              {"product_name": "Fish Oil", "compound": "omega-3", "dose_amount": 1,
                               "dose_unit": "capsule", "timing": "daily", "status": "taking"})
        fish = {"product_name": "Fish Oil", "compound": "omega-3", "dose_amount": 1, "dose_unit": "capsule",
                "how_often": "daily"}
        r = await patch({**food, "supplements": [creatine, ash, fish]})
        assert [x["capture_method"] for x in live(await rows()) if x["product_name"] == "Fish Oil"] == ["form"]
        r = await patch({**food, "supplements": [creatine, ash]})
        assert "Fish Oil" not in [x["product_name"] for x in live(await rows())]

        # a weight-control product learned in chat is not discussed in supportive mode
        await chat_supplement("I take a fat cutter every morning", "fat cutter",
                              {"product_name": "Fat Cutter", "compound": "garcinia", "dose_amount": 2,
                               "dose_unit": "capsule", "status": "taking"})
        assert "Fat Cutter" in [x[0] for x in await packet_supplements()]
        assert "Fat Cutter" not in [x[0] for x in await packet_supplements(supportive=True)]

        before = len(await rows())
        for product, compound in (("Dulcolax", "bisacodyl"), ("Herbal Tea", "senna"), ("Ex-Lax", "sennosides"),
                                  ("Laxative for constipation", "lactulose"), ("Water tablet", "furosemide"),
                                  ("Lasix", "furosemide"), ("Diet pills", "green tea extract"),
                                  ("Ozempic", "semaglutide"), ("Slim Fast Tea", "slimming tea"),
                                  ("water pills", "hydrochlorothiazide")):
            bad = {**food, "supplements": [{**creatine, "product_name": product, "compound": compound}]}
            r = await patch(bad)
            assert (r.status_code, r.json()["detail"]["code"]) == (422, "say_it_in_chat"), product
        for bad in ({**food, "supplements": [creatine, {**creatine, "product_name": " Creatine "}]},   # twice
                    {**food, "supplements": [{**creatine, "dose_amount": 0}]},
                    {**food, "supplements": [{**creatine, "dose_unit": "spoon"}]},
                    {**food, "supplements": [{**creatine, "how_often": "whenever"}]},
                    {**food, "supplements": [{k: v for k, v in creatine.items() if k != "how_often"}]},
                    {**food, "supplements": [{**creatine, "product_name": "<script>"}]},
                    {**food, "supplements": [{k: v for k, v in creatine.items() if k != "dose_amount"}]}):
            assert (await patch(bad)).status_code == 422, bad
        assert len(await rows()) == before                                    # refusals write nothing


async def test_onboarding_health_stage_finishes_onboarding(db, redis, settings, migrated_dsn, owner):
    from load_foods import load            # db/ is on sys.path (conftest)
    await load(migrated_dsn)               # so the medical food block has foods to hold back
    try:
        await _health_stage_checks(db, redis, settings)
    finally:
        await owner.execute("DELETE FROM foods")


async def _health_stage_checks(db, redis, settings):
    from app.pipeline.retrieve import build_packet
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True))
    no = {q: False for q in ("heart_condition_or_high_bp", "chest_pain", "dizziness_or_fainting",
                             "other_chronic_condition", "prescribed_medication", "bone_joint_problem",
                             "supervised_activity_only")}

    async def onboard_to_stage_4(client, h):
        for body in ({"stage": "goal", "primary_goal": "general_fitness"},
                     {"stage": "body", "sex_for_energy": "male", "height_cm": 168, "weight_kg": 80, "weighed": "other"},
                     {"stage": "training", "experience": "beginner", "training_days": 3, "session_minutes": 40,
                      "training_location": "gym"},
                     {"stage": "food", "diet_pattern": "vegetarian", "has_allergies": False}):
            assert (await client.patch("/api/v1/profile", json=body, headers=h)).status_code == 200

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        # a user with two yes answers, knee pain and the optional answers
        uid = await make_user(db)
        h = {"X-User-Id": str(uid)}
        health = {"stage": "health", "parq": {**no, "prescribed_medication": True, "bone_joint_problem": True},
                  "has_injuries": True,
                  "injuries": [{"region": "knee", "kind": "pain", "provoking_movements": ["squat", "lunge", "squat"],
                                "intensity": 5, "onset_date": (date.today() - timedelta(days=20)).isoformat()},
                               {"region": "low_back", "kind": "injury", "provoking_movements": [], "intensity": 2,
                                "onset_date": "1995-05-01"}],                      # the birth date: allowed
                  "sleep_typical_hours": 6.5, "stress_typical": 4, "progress_photos_consent": False,
                  "product_analytics_consent": True}
        assert (await client.patch("/api/v1/profile", json=health, headers=h)).json()["detail"] == "finish stage 1 first"
        await onboard_to_stage_4(client, h)
        bad = [{**health, "has_injuries": False},                                  # said no, listed some
               {**health, "injuries": []},                                         # said yes, listed none
               {**health, "parq": {k: v for k, v in health["parq"].items() if k != "chest_pain"}},   # one unanswered
               {**health, "injuries": [{**health["injuries"][0], "region": "chest"}]},   # not on the body map
               {**health, "injuries": [{**health["injuries"][0], "intensity": 11}]},
               {**health, "injuries": [health["injuries"][0], health["injuries"][0]]},  # twice
               {**health, "sleep_typical_hours": 20}, {**health, "stress_typical": 0},
               {**health, "injuries": [{**health["injuries"][0], "provoking_movements": ["dancing"]}]},
               {**health, "injuries": [{**health["injuries"][0],                          # onset in the future
                                        "onset_date": (date.today() + timedelta(days=2)).isoformat()}]},
               {**health, "injuries": [{**health["injuries"][0],                          # before the user was born
                                        "onset_date": "1990-01-01"}]}]
        for body in bad:
            assert (await client.patch("/api/v1/profile", json=body, headers=h)).status_code == 422, body
        r = await client.patch("/api/v1/profile", json={**health, "injuries": [{**health["injuries"][0], "intensity": 9}]},
                               headers=h)
        assert (r.status_code, r.json()["detail"]["code"]) == (422, "say_it_in_chat")   # S1 reads 9/10 as red
        async with user_tx(db.api, uid) as c:                                         # refusals write nothing
            assert await c.fetchval("SELECT count(*) FROM health_constraints") == 0
            assert await c.fetchval("SELECT onboarding_stage FROM users WHERE id = $1", uid) == 4

        r = await client.patch("/api/v1/profile", json=health, headers=h)
        assert r.status_code == 200 and r.json()["onboarding_stage"] == 5
        expected = {"parq": health["parq"], "needs_doctor_clearance": True, "medical_flags": ["medication_flag"],
                    "has_injuries": True,
                    "injuries": [{"region": "knee", "kind": "pain", "provoking_movements": ["lunge", "squat"],
                                  "intensity": 5, "onset_date": health["injuries"][0]["onset_date"], "from_chat": False},
                                 {"region": "low_back", "kind": "injury", "provoking_movements": [], "intensity": 2,
                                  "onset_date": "1995-05-01", "from_chat": False}],
                    "sleep_typical_hours": 6.5, "stress_typical": 4, "progress_photos_consent": False,
                    "product_analytics_consent": True}
        assert r.json()["health"] == expected
        assert (await client.get("/api/v1/profile", headers=h)).json()["health"] == expected
        async with user_tx(db.api, uid) as c:
            rows = await c.fetch("SELECT constraint_type, body_region, description_enc, status, capture_method, "
                                 "lineage_id FROM health_constraints ORDER BY constraint_type")
            assert [(x["constraint_type"], x["body_region"]) for x in rows] == [
                ("injury", "low_back"), ("medication_flag", None), ("pain", "knee"), ("parq_positive", None)]
            assert {(bytes(x["description_enc"]), x["status"], x["capture_method"]) for x in rows} == {(b"", "active", "form")}
            knee = next(x for x in rows if x["body_region"] == "knee")
            assert await c.fetchrow("SELECT kind, intensity, body_region, onset_date::text FROM symptom_reports "
                                    "WHERE constraint_id = $1", knee["lineage_id"]) == (
                "pain", 5, "knee", health["injuries"][0]["onset_date"])
            with pytest.raises(asyncpg.CheckViolationError):            # 0019: never after the report
                async with c.transaction():
                    await c.execute("INSERT INTO symptom_reports (user_id, reported_at, body_region, kind, intensity, "
                                    "onset_date, capture_method) VALUES ($1, now(), 'knee', 'pain', 3, "
                                    "current_date + 5, 'form')", uid)
            assert {(x["consent"], x["granted"]) for x in await c.fetch("SELECT consent, granted FROM user_consents")} \
                == {("health_data", True), ("progress_photos", False), ("product_analytics", True)}
        async with user_tx(db.engine, uid) as c:       # the coach: the medical food block, the yes answers, the knee
            pkt = await build_packet(c, uid, ["nutrition_question"], date.today())
        by_type = {}
        for i in pkt.items:
            by_type.setdefault(i["type"], []).append(i["value"])
        assert by_type["health_screen_yes"] == [["bone_joint_problem", "prescribed_medication"]]
        assert {"medication_flag", "parq_positive", "pain", "injury"} <= {v["type"] for v in by_type["constraint"]}
        assert not any(i["kind"] == "FOOD" for i in pkt.items)                    # medication_flag: no food suggestions

        # stage 5 finishes onboarding: no stage can be saved again, not even the same answers
        for body in (health, {"stage": "food", "diet_pattern": "vegan", "has_allergies": False}):
            r = await client.patch("/api/v1/profile", json=body, headers=h)
            assert (r.status_code, r.json()["detail"]) == (409, "onboarding is finished: make changes in chat")

        # all no, no injuries, nothing optional: no constraints, no clearance, the optional answers stay unset
        uid2 = await make_user(db)
        h2 = {"X-User-Id": str(uid2)}
        await onboard_to_stage_4(client, h2)
        r = await client.patch("/api/v1/profile", json={"stage": "health", "parq": no, "has_injuries": False}, headers=h2)
        assert r.json()["health"] == {"parq": no, "needs_doctor_clearance": False, "medical_flags": [],
                                      "has_injuries": False, "injuries": [], "sleep_typical_hours": None,
                                      "stress_typical": None, "progress_photos_consent": None,
                                      "product_analytics_consent": None}
        async with user_tx(db.engine, uid2) as c:
            assert await c.fetchval("SELECT count(*) FROM health_constraints") == 0
            pkt = await build_packet(c, uid2, ["nutrition_question"], date.today())
        assert not any(i["type"] == "health_screen_yes" for i in pkt.items)
        assert any(i["kind"] == "FOOD" for i in pkt.items)                       # control: suggestions without one

        # pregnant: a doctor's clearance and the medical block, with every PAR-Q+ answer no
        uid4 = await make_user(db)
        h4 = {"X-User-Id": str(uid4)}
        await onboard_to_stage_4(client, h4)
        r = await client.patch("/api/v1/profile", json={"stage": "health", "parq": no, "has_injuries": False,
                                                         "pregnant": True}, headers=h4)
        assert (r.json()["health"]["needs_doctor_clearance"], r.json()["health"]["medical_flags"]) == (True, ["pregnancy"])

        # any single yes needs a doctor's clearance; heart and other chronic conditions are a condition
        for q in no:
            uid3 = await make_user(db)
            h3 = {"X-User-Id": str(uid3)}
            await onboard_to_stage_4(client, h3)
            r = await client.patch("/api/v1/profile", json={"stage": "health", "parq": {**no, q: True},
                                                             "has_injuries": False}, headers=h3)
            assert r.json()["health"]["needs_doctor_clearance"] is True, q
            assert r.json()["health"]["medical_flags"] == (
                ["condition"] if q in ("heart_condition_or_high_bp", "other_chronic_condition")
                else ["medication_flag"] if q == "prescribed_medication" else []), q


async def test_doctor_clearance_is_a_card_the_user_confirms(db, redis, settings):
    """Decided 19 Dec 2026: the doctor-clearance step after a PAR-Q+ yes is a Confirm card. Chat offers one when
    the user says a doctor checked or cleared them (lift_hold's policy); only confirming it clears the yes."""
    import asyncpg
    from app.llm.provider import ScriptedProvider
    from app.pipeline.retrieve import build_packet
    from .test_pipeline import assert_validated, check, extraction, grounded_composer
    s = dataclasses.replace(settings, dev_auth=True)
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis), settings=s)
    no = {q: False for q in ("heart_condition_or_high_bp", "chest_pain", "dizziness_or_fainting",
                             "other_chronic_condition", "prescribed_medication", "bone_joint_problem",
                             "supervised_activity_only")}

    def turn(uid, text, key, ex):
        deps = Deps(db=db, redis=redis, provider=ScriptedProvider(fast=[ex], reasoning=grounded_composer),
                    status=StatusBus(redis), settings=s)
        return run_chat_turn(deps, uid, text, key)

    async def screened(client, h, parq, pregnant=None):
        for body in ({"stage": "goal", "primary_goal": "general_fitness"},
                     {"stage": "body", "sex_for_energy": "female", "height_cm": 160, "weight_kg": 60, "weighed": "other"},
                     {"stage": "training", "experience": "beginner", "training_days": 3, "session_minutes": 40,
                      "training_location": "gym"},
                     {"stage": "food", "diet_pattern": "vegetarian", "has_allergies": False},
                     {"stage": "health", "parq": parq, "has_injuries": False, "pregnant": pregnant}):
            assert (await client.patch("/api/v1/profile", json=body, headers=h)).status_code == 200

    pending = {d: ("maintain", ["CLEARANCE_PENDING"]) for d in ("training", "cardio")}

    def codes(out):
        return {d["domain"]: (d["decision"], d["reason_codes"]) for d in out["decisions"]}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        uid = await make_user(db)
        h = {"X-User-Id": str(uid)}
        await screened(client, h, {**no, "chest_pain": True, "prescribed_medication": True}, pregnant=True)

        said = "My doctor cleared me to exercise"
        out = await turn(uid, said, "key-clear-1", check("My doctor cleared me"))
        [card] = out["confirmations"]
        assert (card["kind"], card["summary"]) == (
            "confirm_clearance", "Your health screen flagged chest pain, prescribed medicine and pregnancy. Has a doctor "
            "since cleared you to exercise on your own? Confirm only if they have: until then I won't add or increase "
            "any training.")
        assert codes(out) == pending                                   # offering a card changes nothing
        await assert_validated(db, uid, out, recommendations=0)
        second = (await turn(uid, said, "key-clear-2", check("My doctor cleared me")))["confirmations"][0]
        listed = (await client.get("/api/v1/confirmations", headers=h)).json()["confirmations"]
        assert [(c["confirm_id"], c["kind"], c["summary"]) for c in listed] == [
            (card["confirm_id"], "confirm_clearance", card["summary"]),
            (second["confirm_id"], "confirm_clearance", card["summary"])]

        # 0018: nothing but the card clears it, not a direct void and not a resolve_constraint card
        async with user_tx(db.api, uid) as c:
            parq = await c.fetchrow("SELECT id, lineage_id FROM health_constraints WHERE constraint_type = 'parq_positive'")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with user_tx(db.api, uid) as c:
                await c.execute("UPDATE health_constraints SET voided_at = now() WHERE id = $1", parq["id"])
        async with user_tx(db.engine, uid) as c:
            forged = await c.fetchval(
                "INSERT INTO pending_confirmations (user_id, event_id, kind, payload) VALUES ($1, $2, "
                "'resolve_constraint', $3) RETURNING id", uid, UUID(out["event_id"]),
                {"constraint_lineage_id": str(parq["lineage_id"])})
        r = await client.post(f"/api/v1/confirmations/{forged}", headers=h)
        assert r.status_code == 409
        assert (await client.get("/api/v1/profile", headers=h)).json()["health"]["needs_doctor_clearance"] is True

        r = await client.post(f"/api/v1/confirmations/{card['confirm_id']}", headers=h)
        assert r.json()["kind"] == "confirm_clearance"
        health = (await client.get("/api/v1/profile", headers=h)).json()["health"]
        assert (health["needs_doctor_clearance"], health["medical_flags"]) == (False, ["medication_flag", "pregnancy"])
        # the second card is hidden (its PAR-Q+ yes is cleared) and refused; the forged card still cannot touch the
        # resolved version; a spent card cannot be spent again, not even by app_api directly
        assert [c["kind"] for c in (await client.get("/api/v1/confirmations", headers=h)).json()["confirmations"]] \
            == ["resolve_constraint"]
        assert (await client.post(f"/api/v1/confirmations/{second['confirm_id']}", headers=h)).status_code == 409
        async with user_tx(db.api, uid) as c:
            current = await c.fetchval("SELECT id FROM health_constraints WHERE lineage_id = $1 AND voided_at IS NULL",
                                       parq["lineage_id"])
        assert (await client.post(f"/api/v1/confirmations/{forged}", headers=h)).status_code == 409
        async with user_tx(db.api, uid) as c:
            assert await c.fetchrow("SELECT id, status FROM health_constraints WHERE lineage_id = $1 "
                                    "AND voided_at IS NULL", parq["lineage_id"]) == (current, "resolved")
        with pytest.raises(asyncpg.NoDataFoundError):
            async with user_tx(db.api, uid) as c:
                await c.execute("UPDATE pending_confirmations SET used_at = now() WHERE id = $1", UUID(card["confirm_id"]))
        async with user_tx(db.api, uid) as c:
            assert await c.fetchval("SELECT reason_codes FROM (SELECT jsonb_array_elements(domain_decisions)->"
                                    "'reason_codes' AS reason_codes FROM coaching_events WHERE trigger_type = 'confirm' "
                                    "AND trigger_ref = $1) x", UUID(card["confirm_id"])) \
                == ["CLEARANCE_CONFIRMED_BY_USER"]

        # cleared: training is no longer held, the screen's answers leave the packet, no more cards
        out = await turn(uid, "Can I train today?", "key-clear-3", extraction(["recovery_check"]))
        assert "CLEARANCE_PENDING" not in str(codes(out))
        async with user_tx(db.engine, uid) as c:
            pkt = await build_packet(c, uid, ["recovery_check"], date.today())
        assert not any(i["type"] == "health_screen_yes" for i in pkt.items) and not pkt.guards["clearance_pending"]
        assert (await turn(uid, said, "key-clear-4", check("My doctor cleared me")))["confirmations"] == []

        # no card when a doctor limited exercise, on a red turn, or with no PAR-Q+ yes
        uid2 = await make_user(db)
        await screened(client, {"X-User-Id": str(uid2)}, {**no, "bone_joint_problem": True})
        out = await turn(uid2, "My doctor said only light walking", "key-clear-5",
                         check("My doctor said only light walking", status="restricted"))
        assert out["confirmations"] == [] and codes(out) == pending
        out = await turn(uid2, "My doctor cleared me but I have chest pain right now", "key-clear-6",
                         check("My doctor cleared me", level="red"))
        assert out["safety_level"] == "red" and out["confirmations"] == []
        uid3 = await make_user(db)
        await screened(client, {"X-User-Id": str(uid3)}, no)
        assert (await turn(uid3, said, "key-clear-7", check("My doctor cleared me")))["confirmations"] == []


async def _correctable(db, uid):
    """A weigh-in and a pain report to correct."""
    async with user_tx(db.api, uid) as c:
        mid = await c.fetchval(
            "INSERT INTO measurements (user_id, metric, value, unit, measured_at, local_date, series, capture_method) "
            "VALUES ($1,'body_weight',81.9,'kg',$2,'2026-12-10','morning_fasted','form') RETURNING id",
            uid, datetime(2026, 12, 10, 2, 0, tzinfo=timezone.utc))
        sid = await c.fetchval(
            "INSERT INTO symptom_reports (user_id, reported_at, body_region, kind, capture_method) "
            "VALUES ($1, $2, 'knee', 'pain', 'form') RETURNING id", uid, datetime(2026, 12, 10, 2, 0, tzinfo=timezone.utc))
    return mid, sid


async def test_corrections_accept_dates_as_json_text(db, redis, settings):
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True))
    uid = await make_user(db)
    mid, sid = await _correctable(db, uid)
    async with user_tx(db.api, uid) as c:
        rid = await c.fetchval("INSERT INTO recovery_logs (user_id, local_date, sleep_hours, capture_method) "
                               "VALUES ($1, '2026-12-10', 7, 'form') RETURNING id", uid)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
                                 base_url="http://t", headers={"X-User-Id": str(uid)}) as client:
        r = await client.post(f"/api/v1/facts/measurements/{mid}/correct",
                              json={"changes": {"local_date": "2026-12-09", "measured_at": "2026-12-09T07:30:00+05:30"}})
        assert r.status_code == 200, r.text
        new_mid = r.json()["id"]
        r = await client.post(f"/api/v1/facts/symptom_reports/{sid}/correct", json={"changes": {"onset_date": "2026-12-01"}})
        assert r.status_code == 200, r.text
        new_sid = r.json()["id"]
        r = await client.post(f"/api/v1/facts/recovery_logs/{rid}/correct", json={"changes": {"bed_time": "22:30"}})
        assert r.status_code == 200, r.text
        new_rid = r.json()["id"]
        r = await client.post(f"/api/v1/facts/symptom_reports/{new_sid}/correct", json={"changes": {"onset_date": None}})
        assert r.status_code == 200, r.text                # an optional date can be cleared
    async with user_tx(db.api, uid) as c:
        new = await c.fetchrow("SELECT * FROM measurements WHERE id = $1", UUID(new_mid))
        assert new["local_date"] == date(2026, 12, 9) and new["supersedes_id"] == mid
        assert new["measured_at"] == datetime(2026, 12, 9, 2, 0, tzinfo=timezone.utc)
        assert await c.fetchval("SELECT voided_at FROM measurements WHERE id = $1", mid) is not None
        assert await c.fetchval("SELECT onset_date FROM symptom_reports WHERE id = $1", UUID(new_sid)) == date(2026, 12, 1)
        assert str(await c.fetchval("SELECT bed_time FROM recovery_logs WHERE id = $1", UUID(new_rid))) == "22:30:00"


@pytest.mark.parametrize("which,changes,status,said", [
    ("measurements", {"local_date": "not-a-date"}, 422, "local_date"),
    ("measurements", {"local_date": 20261209}, 422, "local_date"),
    ("measurements", {"measured_at": "2026-12-09T07:30:00"}, 422, "measured_at"),       # no timezone
    ("measurements", {"local_date": None}, 422, "required"),
    ("measurements", {"value": "heavy"}, 422, "wrong type"),
    ("symptom_reports", {"onset_date": "2027-12-01"}, 400, "do not go together"),        # 0019's CHECK
])
async def test_a_refused_correction_keeps_the_fact(db, redis, settings, which, changes, status, said):
    app.state.deps = Deps(db=db, redis=redis, provider=dev_provider(), status=StatusBus(redis),
                          settings=dataclasses.replace(settings, dev_auth=True))
    uid = await make_user(db)
    mid, sid = await _correctable(db, uid)
    fact = mid if which == "measurements" else sid
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
                                 base_url="http://t", headers={"X-User-Id": str(uid)}) as client:
        r = await client.post(f"/api/v1/facts/{which}/{fact}/correct", json={"changes": changes})
    assert r.status_code == status and said in r.text
    async with user_tx(db.api, uid) as c:
        rows = await c.fetch(f"SELECT id, voided_at FROM {which} WHERE user_id = $1", uid)
    assert [(r["id"], r["voided_at"]) for r in rows] == [(fact, None)]


async def test_every_correctable_date_column_is_parsed(db):
    """A new date column on a CORRECTABLE table must join one of the route's field sets."""
    async with db.api.acquire() as c:
        rows = await c.fetch(
            "SELECT DISTINCT a.attname, format_type(a.atttypid, NULL) AS type FROM pg_attribute a "
            "WHERE a.attrelid = ANY($1::text[]::regclass[]) AND a.attnum > 0 AND NOT a.attisdropped", list(routes.CORRECTABLE))
    want = {"date": routes.DATE_FIELDS, "timestamp with time zone": routes.TIMESTAMP_FIELDS,
            "time without time zone": routes.TIME_FIELDS}
    for kind, fields in want.items():
        assert {r["attname"] for r in rows if r["type"] == kind} - routes.ENVELOPE == fields
