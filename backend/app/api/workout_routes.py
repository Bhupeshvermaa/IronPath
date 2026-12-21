"""The workout logger, slice 1 (spec §3 Screen 3; decided 22 Dec 2026): today's planned session, starting it, logging sets,
finishing or abandoning it. No model is called.

Offline from the start: the phone makes every id and key and sends its queue in order. The same id or key again answers
as the first time and writes nothing; the same id with different content is a 409. A set is edited by sending a new set
with `replaces_set_id`: the old one is voided and the new one stored in one transaction. Pain on a set and session notes
come in slice 2, with their safety checks.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from ..db import user_tx
from ..domain import plan as planner
from ..domain import training
from ..pipeline.orchestrator import Deps
from .plan_routes import _exercises, _plan_view, _read_plan, _started, _stored_plan
from .routes import current_user, deps

router = APIRouter(prefix="/api/v1/workouts")

# † How far a phone's clock may run ahead, how old a session started offline may be, and how long one may last.
RULES = {"clock_skew": timedelta(minutes=5), "oldest_start": timedelta(days=7), "longest_session": timedelta(hours=12)}
SET_FIELDS = ("session_exercise_id", "set_index", "is_warmup", "load_kg", "load_unit", "stack_slab", "reps",
              "duration_seconds", "rir", "completed")
BLOCKED = ("on_hold", "clearance_pending", "pregnancy", "no_safe_exercises")
START_FIRST = "Start your plan first."
NOT_YET = "Pain on a set and session notes come in a later version: tell the coach in chat for now."


def _refuse(code: str, message: str, status: int = 409, **more: Any) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message, **more})


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _when(t: datetime, name: str) -> datetime:
    if t.tzinfo is None:
        raise _refuse("bad_time", f"{name} needs its timezone, like 2026-12-22T07:30:00+05:30.", 422)
    if t > _now() + RULES["clock_skew"]:
        raise _refuse("bad_time", f"{name} is in the future.", 422)
    return t


# ---------- reading ----------
async def _plan_state(conn, user: UUID) -> dict[str, Any]:
    """The plan screen's own answer: a session starts only when it would show the started plan. A plan that is not
    started yet (proposed, outdated, none) is not_started here, whatever the plan screen calls it."""
    v = _plan_view(await _read_plan(conn, user), await _stored_plan(conn, user), await _exercises(conn),
                   await _started(conn, user))
    if v["state"] in BLOCKED or v["state"] == "started":
        return v
    return {**v, "state": "not_started", "notes": [START_FIRST]}


async def _plan_session(conn, user: UUID, plan_session_id: UUID) -> list[asyncpg.Record]:
    """The exercises of a session of the user's active plan, in order; [] when it is not one."""
    return await conn.fetch(
        "SELECT pe.id AS plan_exercise_id, pe.exercise_id, pe.position, pe.sets, pe.rep_low, pe.rep_high, pe.target_seconds, "
        "pe.target_rir, pe.rest_seconds, e.name, e.library_key, e.load_type, e.load_mode, e.implement_count, "
        "ps.name AS session_name, ps.est_minutes FROM plan_sessions ps JOIN workout_plans wp ON wp.id = ps.plan_id "
        "JOIN plan_exercises pe ON pe.plan_session_id = ps.id JOIN exercises e ON e.id = pe.exercise_id "
        "WHERE ps.id = $1 AND wp.user_id = $2 AND wp.status = 'active' ORDER BY pe.position", plan_session_id, user)


def _shown_load(s: Any) -> dict[str, Any]:
    """A set's weight as it is marked: kg, lb (from the stored kg) or a slab number. A slab is never a weight."""
    if s["load_unit"] == "slab":
        return {"load": None, "load_unit": "slab", "stack_slab": s["stack_slab"]}
    if s["load_kg"] is None:
        return {"load": None, "load_unit": None, "stack_slab": None}
    kg = float(s["load_kg"])
    return {"load": round(kg / training.KG_PER_LB, 1) if s["load_unit"] == "lb" else kg, "load_unit": s["load_unit"],
            "stack_slab": None}


def _set_view(s: Any) -> dict[str, Any]:
    return {"id": str(s["id"]), "set_index": s["set_index"], "is_warmup": s["is_warmup"], **_shown_load(s),
            "load_kg": float(s["load_kg"]) if s["load_kg"] is not None else None, "reps": s["reps"],
            "duration_seconds": s["duration_seconds"], "rir": s["rir"], "completed": s["completed"]}


async def _last_time(conn, user: UUID, exercise_id: UUID, planned: set[UUID], plan_session_id: UUID | None, day: date,
                     tz: str, before: UUID | None = None) -> dict[str, Any] | None:
    """The newest completed session with this exercise that is comparable (training.is_comparable). Abandoned ones never
    count."""
    rows = await conn.fetch(
        "SELECT ws.id, ws.plan_session_id, (ws.started_at AT TIME ZONE $4)::date AS day, se.id AS se_id FROM workout_sessions ws "
        "JOIN session_exercises se ON se.session_id = ws.id AND se.voided_at IS NULL AND se.exercise_id = $2 "
        "WHERE ws.user_id = $1 AND ws.status = 'completed' AND ws.voided_at IS NULL AND ws.id IS DISTINCT FROM $3 "
        "ORDER BY ws.started_at DESC LIMIT 20", user, exercise_id, before, tz)
    for r in rows:
        others = {x["exercise_id"] for x in await conn.fetch(
            "SELECT exercise_id FROM session_exercises WHERE session_id = $1 AND voided_at IS NULL", r["id"])}
        same = plan_session_id is not None and r["plan_session_id"] == plan_session_id
        if not training.is_comparable(planned, others, day, r["day"], same_template=same):
            continue
        sets = await conn.fetch("SELECT * FROM exercise_sets WHERE session_exercise_id = $1 AND voided_at IS NULL "
                                "AND NOT is_warmup ORDER BY set_index", r["se_id"])
        if sets:
            return {"session_id": str(r["id"]), "date": r["day"].isoformat(), "sets": [_set_view(s) for s in sets]}
    return None


def _target(r: Any) -> dict[str, Any]:
    """The coach's target. No weight yet (slice 3 works it out from history), and never the last session's."""
    return {"plan_exercise_id": str(r["plan_exercise_id"]), "exercise_id": str(r["exercise_id"]), "name": r["name"],
            "load_type": r["load_type"], "load_mode": r["load_mode"], "implement_count": r["implement_count"],
            "per_side": r["library_key"] in planner.PER_SIDE, "sets": r["sets"], "rep_low": r["rep_low"],
            "rep_high": r["rep_high"], "target_seconds": r["target_seconds"], "target_rir": r["target_rir"],
            "rest_seconds": r["rest_seconds"], "load_kg": None}


async def _session_view(conn, user: UUID, session_id: UUID, tz: str) -> dict[str, Any] | None:
    ws = await conn.fetchrow("SELECT * FROM workout_sessions WHERE id = $1 AND voided_at IS NULL", session_id)
    if ws is None:
        return None
    exercises = await conn.fetch(
        "SELECT se.id, se.position, se.plan_exercise_id, pe.sets, pe.rep_low, pe.rep_high, pe.target_seconds, pe.target_rir, "
        "pe.rest_seconds, e.id AS exercise_id, e.name, e.library_key, e.load_type, e.load_mode, e.implement_count "
        "FROM session_exercises se JOIN exercises e ON e.id = se.exercise_id LEFT JOIN plan_exercises pe ON pe.id = se.plan_exercise_id "
        "WHERE se.session_id = $1 AND se.voided_at IS NULL ORDER BY se.position", session_id)
    sets: dict[UUID, list[Any]] = {}
    for s in await conn.fetch("SELECT s.* FROM exercise_sets s JOIN session_exercises se ON se.id = s.session_exercise_id "
                              "WHERE se.session_id = $1 AND s.voided_at IS NULL ORDER BY s.set_index", session_id):
        sets.setdefault(s["session_exercise_id"], []).append(s)
    planned = {e["exercise_id"] for e in exercises}
    day = (ws["started_at"].astimezone(ZoneInfo(tz))).date()
    return {"id": str(ws["id"]), "status": ws["status"], "plan_session_id": ws["plan_session_id"] and str(ws["plan_session_id"]),
            "started_at": ws["started_at"].isoformat(), "ended_at": ws["ended_at"] and ws["ended_at"].isoformat(),
            "session_rpe": ws["session_rpe"],
            "exercises": [{"id": str(e["id"]), "position": e["position"], "target": _target(e) if e["plan_exercise_id"] else None,
                           "sets": [_set_view(s) for s in sets.get(e["id"], [])],
                           "last_time": await _last_time(conn, user, e["exercise_id"], planned, ws["plan_session_id"], day, tz,
                                                         before=ws["id"])}
                          for e in exercises]}


@router.get("/today")
async def today(user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """States: in_progress (a session is open, from any day: resume it), done (one was finished today), ready (today's
    planned session), rest_day, not_started (no started plan), and the plan screen's blocked states (on_hold,
    clearance_pending, pregnancy, no_safe_exercises), which show no session to start."""
    async with user_tx(d.db.api, user) as conn:
        u = await conn.fetchrow("SELECT timezone, (now() AT TIME ZONE timezone)::date AS today FROM users WHERE id = $1", user)
        if u is None:
            raise HTTPException(404)
        plan = await _plan_state(conn, user)
        rows = await conn.fetch(
            "SELECT id, status FROM workout_sessions WHERE user_id = $1 AND voided_at IS NULL AND (status = 'in_progress' "
            "OR (started_at AT TIME ZONE $2)::date = $3) ORDER BY started_at", user, u["timezone"], u["today"])
        out: dict[str, Any] = {"local_date": u["today"].isoformat(), "state": plan["state"], "notes": plan["notes"],
                               "planned": None, "open_session": None,
                               "today_sessions": [{"id": str(r["id"]), "status": r["status"]} for r in rows]}
        opened = next((r for r in rows if r["status"] == "in_progress"), None)
        if opened:
            out["open_session"] = await _session_view(conn, user, opened["id"], u["timezone"])
        if plan["state"] == "started":
            day = u["today"].isoweekday()
            ps = next((s for s in plan["plan"]["value"]["sessions"] if s["day_of_week"] == day), None)
            if ps is None:
                out["state"] = "rest_day"
            else:
                items = await _plan_session(conn, user, UUID(ps["id"]))
                planned = {i["exercise_id"] for i in items}
                out["state"], out["planned"] = "ready", {
                    "plan_session_id": ps["id"], "name": ps["name"], "est_minutes": ps["est_minutes"],
                    "exercises": [{**_target(i), "last_time": await _last_time(
                        conn, user, i["exercise_id"], planned, UUID(ps["id"]), u["today"], u["timezone"])} for i in items]}
        if opened:
            out["state"] = "in_progress"
        elif any(r["status"] == "completed" for r in rows):
            out["state"] = "done"
        return out


@router.get("/{session_id}")
async def get_session(session_id: UUID, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    async with user_tx(d.db.api, user) as conn:
        tz = await conn.fetchval("SELECT timezone FROM users WHERE id = $1", user)
        got = await _session_view(conn, user, session_id, tz)
    if got is None:
        raise HTTPException(404)
    return got


# ---------- starting ----------
class StartExercise(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    plan_exercise_id: UUID


class StartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    idempotency_key: str = Field(min_length=8, max_length=200)
    plan_session_id: UUID
    started_at: datetime
    exercises: list[StartExercise] = Field(min_length=1, max_length=30)


async def _same_start(conn, user: UUID, body: StartIn) -> bool | None:
    """None: nothing stored under this id or key. True: the same start was stored. False: something else was."""
    ws = await conn.fetchrow("SELECT * FROM workout_sessions WHERE user_id = $1 AND (id = $2 OR idempotency_key = $3) "
                             "ORDER BY id = $2 DESC LIMIT 1", user, body.id, body.idempotency_key)
    if ws is None:
        return None
    ex = [(r["id"], r["plan_exercise_id"]) for r in await conn.fetch(
        "SELECT id, plan_exercise_id FROM session_exercises WHERE session_id = $1 AND supersedes_id IS NULL ORDER BY position", ws["id"])]
    return (ws["id"], ws["idempotency_key"], ws["plan_session_id"], ws["started_at"], ex) == (
        body.id, body.idempotency_key, body.plan_session_id, body.started_at, [(e.id, e.plan_exercise_id) for e in body.exercises])


@router.post("")
async def start(body: StartIn, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """Starts a session of the started plan. The phone sends the ids of the session and of each exercise, in the plan's
    order, so sets made offline can point at them."""
    _when(body.started_at, "started_at")
    if body.started_at < _now() - RULES["oldest_start"]:
        raise _refuse("bad_time", "started_at is more than 7 days ago.", 422)
    async with user_tx(d.db.api, user) as conn:
        tz = await conn.fetchval("SELECT timezone FROM users WHERE id = $1 FOR UPDATE", user)
        same = await _same_start(conn, user, body)
        if same is False:
            raise _refuse("id_conflict", "This id or key was already used for something else.")
        if same is None:
            plan = await _plan_state(conn, user)
            if plan["state"] != "started":
                raise _refuse(plan["state"], plan["notes"][0])
            items = await _plan_session(conn, user, body.plan_session_id)
            if not items:
                raise _refuse("not_in_plan", "This session is not in your plan.")
            if [e.plan_exercise_id for e in body.exercises] != [i["plan_exercise_id"] for i in items]:
                raise _refuse("exercises_differ", "Send the session's exercises in the plan's order.", 422)
            if len({e.id for e in body.exercises} | {body.id}) != len(body.exercises) + 1:
                raise _refuse("id_conflict", "Every id must be new.", 422)
            opened = await conn.fetchval("SELECT id FROM workout_sessions WHERE user_id = $1 AND status = 'in_progress' "
                                         "AND voided_at IS NULL", user)
            if opened:
                raise _refuse("session_open", "Finish or abandon the open session first.", session_id=str(opened))
            try:
                async with conn.transaction():
                    await conn.execute(
                        "INSERT INTO workout_sessions (id, user_id, plan_session_id, started_at, status, idempotency_key, "
                        "capture_method) VALUES ($1,$2,$3,$4,'in_progress',$5,'form')", body.id, user, body.plan_session_id,
                        body.started_at, body.idempotency_key)
                    for e, i in zip(body.exercises, items):
                        await conn.execute(
                            "INSERT INTO session_exercises (id, user_id, session_id, exercise_id, plan_exercise_id, position, "
                            "capture_method) VALUES ($1,$2,$3,$4,$5,$6,'form')", e.id, user, body.id, i["exercise_id"],
                            e.plan_exercise_id, i["position"])
            except asyncpg.UniqueViolationError:   # an id someone else's row has
                raise _refuse("id_conflict", "This id or key was already used for something else.")
        return await _session_view(conn, user, body.id, tz)


# ---------- sets ----------
class SetIn(BaseModel):
    """load is in load_unit (kg or lb); a weight stack marked only with numbers sends load_unit "slab" and stack_slab."""
    model_config = ConfigDict(extra="forbid")
    idempotency_key: str = Field(min_length=8, max_length=200)
    session_exercise_id: UUID
    set_index: int = Field(ge=1, le=50, strict=True)
    replaces_set_id: UUID | None = None
    is_warmup: bool = False
    load: float | None = Field(default=None, gt=0, le=1200)
    load_unit: str | None = None
    stack_slab: int | None = Field(default=None, ge=1, le=50, strict=True)
    reps: int | None = Field(default=None, ge=0, le=100, strict=True)
    duration_seconds: int | None = Field(default=None, ge=1, le=600, strict=True)
    rir: int | None = Field(default=None, ge=0, le=5, strict=True)
    completed: bool = True
    pain_score: Any = None
    pain_region: Any = None


def _row(body: SetIn, ex: Any) -> dict[str, Any]:
    """The set as stored, after the exercise's own rules, or a 422."""
    bad = lambda why: _refuse("bad_set", why, 422)          # noqa: E731
    if body.pain_score is not None or body.pain_region is not None:
        raise _refuse("pain_not_yet", NOT_YET, 422)
    timed, weighted = ex["load_type"] == "timed", ex["load_mode"] is not None
    if timed and (body.duration_seconds is None or body.reps is not None):
        raise bad(f"{ex['name']} is held for time: send duration_seconds and no reps.")
    if not timed and (body.reps is None or body.duration_seconds is not None):
        raise bad(f"{ex['name']} is counted in reps: send reps and no duration_seconds.")
    if not weighted:
        if body.load is not None or body.load_unit is not None or body.stack_slab is not None:
            raise bad(f"{ex['name']} takes no weight.")
        load_kg, unit, slab = None, "kg", None
    elif body.load_unit == "slab":
        if ex["load_mode"] != "stack" or body.stack_slab is None or body.load is not None:
            raise bad("A slab number is only for a weight stack, and is sent as stack_slab with no load.")
        load_kg, unit, slab = None, "slab", body.stack_slab
    elif body.load_unit in ("kg", "lb") and body.load is not None and body.stack_slab is None:
        load_kg = round(body.load * (training.KG_PER_LB if body.load_unit == "lb" else 1), 2)
        if load_kg > 500:
            raise bad("That weight is more than 500 kg.")
        unit, slab = body.load_unit, None
    else:
        raise bad(f"{ex['name']} needs its weight: load with load_unit kg or lb" +
                  (", or load_unit slab with stack_slab." if ex["load_mode"] == "stack" else "."))
    return {"session_exercise_id": body.session_exercise_id, "set_index": body.set_index, "is_warmup": body.is_warmup,
            "load_kg": load_kg, "load_unit": unit, "stack_slab": slab, "reps": body.reps,
            "duration_seconds": body.duration_seconds, "rir": body.rir, "completed": body.completed}


def _same_set(stored: Any, row: dict[str, Any], key: str, replaces: UUID | None) -> bool:
    got = {k: (float(stored[k]) if k == "load_kg" and stored[k] is not None else stored[k]) for k in SET_FIELDS}
    return got == row and stored["idempotency_key"] == key and stored["supersedes_id"] == replaces


async def _open_exercise(conn, user: UUID, session_id: UUID, session_exercise_id: UUID) -> Any:
    ws = await conn.fetchrow("SELECT status FROM workout_sessions WHERE id = $1 AND voided_at IS NULL", session_id)
    if ws is None:
        raise _refuse("session_unknown", "This session has not arrived yet: send the queue in order.")
    if ws["status"] != "in_progress":
        raise _refuse("session_closed", f"This session is {ws['status']}: sets can no longer change.")
    ex = await conn.fetchrow(
        "SELECT se.id, e.name, e.load_type, e.load_mode FROM session_exercises se JOIN exercises e ON e.id = se.exercise_id "
        "WHERE se.id = $1 AND se.session_id = $2 AND se.voided_at IS NULL", session_exercise_id, session_id)
    if ex is None:
        raise _refuse("exercise_unknown", "This exercise is not in the session.", 422)
    return ex


@router.put("/{session_id}/sets/{set_id}")
async def put_set(session_id: UUID, set_id: UUID, body: SetIn, user: UUID = Depends(current_user),
                  d: Deps = Depends(deps)) -> dict[str, Any]:
    """Stores a set under the phone's id. To change a set, send a new id with replaces_set_id: a set is never changed in
    place. The same id and content again answers the same and writes nothing; the same id or key with other content is
    a 409."""
    async with user_tx(d.db.api, user) as conn:
        await conn.fetchval("SELECT id FROM users WHERE id = $1 FOR UPDATE", user)       # one writer per user at a time
        stored = await conn.fetchrow(
            "SELECT s.*, se.session_id FROM exercise_sets s JOIN session_exercises se ON se.id = s.session_exercise_id "
            "WHERE s.user_id = $1 AND (s.id = $2 OR s.idempotency_key = $3) ORDER BY s.id = $2 DESC LIMIT 1",
            user, set_id, body.idempotency_key)
        if stored is not None:
            ex = await conn.fetchrow("SELECT e.name, e.load_type, e.load_mode FROM session_exercises se JOIN exercises e "
                                     "ON e.id = se.exercise_id WHERE se.id = $1", body.session_exercise_id)
            if (stored["id"] != set_id or stored["session_id"] != session_id or ex is None
                    or not _same_set(stored, _row(body, ex), body.idempotency_key, body.replaces_set_id)):
                raise _refuse("id_conflict", "This set id or key was already used for a different set.")
            return _set_view(stored)
        ex = await _open_exercise(conn, user, session_id, body.session_exercise_id)
        row = _row(body, ex)
        if body.replaces_set_id is not None:
            old = await conn.fetchrow("SELECT * FROM exercise_sets WHERE id = $1 AND user_id = $2", body.replaces_set_id, user)
            if old is None or old["session_exercise_id"] != body.session_exercise_id:
                raise _refuse("replaces_unknown", "The set to replace is not in this exercise.", 422)
            if old["voided_at"] is not None:
                raise _refuse("replaces_gone", "The set to replace was already removed or replaced.")
            if old["set_index"] != body.set_index:
                raise _refuse("bad_set", "A replacement keeps the set's number.", 422)
        elif await conn.fetchval("SELECT EXISTS (SELECT 1 FROM exercise_sets WHERE session_exercise_id = $1 AND set_index = $2 "
                                 "AND voided_at IS NULL)", body.session_exercise_id, body.set_index):
            raise _refuse("set_number_taken", "This set number is taken: send replaces_set_id to change that set.")
        try:
            async with conn.transaction():
                if body.replaces_set_id is not None:
                    await conn.execute("UPDATE exercise_sets SET voided_at = now() WHERE id = $1", body.replaces_set_id)
                await conn.execute(
                    "INSERT INTO exercise_sets (id, user_id, session_exercise_id, set_index, is_warmup, load_kg, load_unit, "
                    "stack_slab, reps, duration_seconds, rir, completed, idempotency_key, capture_method, supersedes_id) "
                    "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,'form',$14)", set_id, user, *row.values(),
                    body.idempotency_key, body.replaces_set_id)
        except asyncpg.UniqueViolationError:            # an id someone else's row has
            raise _refuse("id_conflict", "This set id or key was already used for a different set.")
        return _set_view(await conn.fetchrow("SELECT * FROM exercise_sets WHERE id = $1", set_id))


@router.delete("/{session_id}/sets/{set_id}", status_code=204)
async def delete_set(session_id: UUID, set_id: UUID, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> Response:
    """Removes a set (it is voided, never deleted). Removing it again answers the same."""
    async with user_tx(d.db.api, user) as conn:
        s = await conn.fetchrow("SELECT s.id, s.voided_at, se.session_id, ws.status FROM exercise_sets s "
                                "JOIN session_exercises se ON se.id = s.session_exercise_id JOIN workout_sessions ws ON ws.id = se.session_id "
                                "WHERE s.id = $1 AND s.user_id = $2", set_id, user)
        if s is None or s["session_id"] != session_id:
            raise HTTPException(404)
        if s["voided_at"] is None:
            if s["status"] != "in_progress":
                raise _refuse("session_closed", f"This session is {s['status']}: sets can no longer change.")
            await conn.execute("UPDATE exercise_sets SET voided_at = now() WHERE id = $1", set_id)
    return Response(status_code=204)


# ---------- finishing ----------
class FinishIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    finished_at: datetime | None = None
    session_rpe: int | None = Field(default=None, ge=1, le=10, strict=True)
    notes: Any = None


class AbandonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    abandoned_at: datetime | None = None


async def _close(conn, user: UUID, session_id: UUID, status: str, at: datetime | None, rpe: int | None) -> dict[str, Any]:
    ws = await conn.fetchrow("SELECT * FROM workout_sessions WHERE id = $1 AND voided_at IS NULL FOR UPDATE", session_id)
    if ws is None:
        raise _refuse("session_unknown", "This session has not arrived yet: send the queue in order.")
    tz = await conn.fetchval("SELECT timezone FROM users WHERE id = $1", user)
    if ws["status"] != "in_progress":
        if ws["status"] == status and (at is None or at == ws["ended_at"]) and rpe == ws["session_rpe"]:
            return await _session_view(conn, user, session_id, tz)          # the same call again
        raise _refuse("session_closed", f"This session is already {ws['status']}.")
    end = _when(at, "finished_at" if status == "completed" else "abandoned_at") if at else _now()
    if end < ws["started_at"]:
        raise _refuse("bad_time", "The end time is before the start.", 422)
    if at and end > ws["started_at"] + RULES["longest_session"]:
        raise _refuse("bad_time", "That is more than 12 hours after the start.", 422)
    if status == "completed" and not await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM exercise_sets s JOIN session_exercises se ON se.id = s.session_exercise_id "
            "WHERE se.session_id = $1 AND s.voided_at IS NULL)", session_id):
        raise _refuse("no_sets", "No sets are logged. To stop without any, abandon the session instead.",
                      use=f"/api/v1/workouts/{session_id}/abandon")
    await conn.execute("UPDATE workout_sessions SET status = $2, ended_at = $3, session_rpe = $4 WHERE id = $1",
                       session_id, status, end, rpe)
    return await _session_view(conn, user, session_id, tz)


@router.post("/{session_id}/finish")
async def finish(session_id: UUID, body: FinishIn, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """Finished at the phone's time (offline) or now. The phone sends it only after its queue is empty."""
    if body.notes is not None:
        raise _refuse("notes_not_yet", NOT_YET, 422)
    async with user_tx(d.db.api, user) as conn:
        return await _close(conn, user, session_id, "completed", body.finished_at, body.session_rpe)


@router.post("/{session_id}/abandon")
async def abandon(session_id: UUID, body: AbandonIn | None = None, user: UUID = Depends(current_user),
                  d: Deps = Depends(deps)) -> dict[str, Any]:
    """Stops the session and keeps its sets; it never counts as the last session."""
    async with user_tx(d.db.api, user) as conn:
        return await _close(conn, user, session_id, "abandoned", body.abandoned_at if body else None, None)
