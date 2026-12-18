"""HTTP-level smoke test of the routes (dev header auth, scripted model)."""
from __future__ import annotations

import dataclasses
from datetime import date, datetime, timezone

import httpx

from app.db import user_tx
from app.llm.dev_provider import dev_provider
from app.main import app
from app.pipeline.orchestrator import Deps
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
        async with client.stream("GET", f"/api/v1/coach/stream/{eid}", headers=h) as s:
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
