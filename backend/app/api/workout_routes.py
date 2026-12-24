"""The workout logger (spec §3 Screen 3; decided 22 Dec 2026): today's planned session, starting it, logging sets, pain on
a set, swapping, adding and removing exercises, notes, finishing or abandoning it. No model is called.

Offline from the start: the phone makes every id and key and sends its queue in order. The same id or key again answers
as the first time and writes nothing; the same id with different content is a 409. A set is edited by sending a new set
with `replaces_set_id`: the old one is voided and the new one stored in one transaction.

A set that was done is a fact: it is stored even after a safety hold (its answer says `after_hold`). A new choice
(starting a session, swapping or adding an exercise) is refused while the plan screen would block it.

Pain on a set (slice 2) is an ordinary pain report (symptom_reports, linked by source_set_id), so chat's pain rules read
it. † 9/10 or more (safety.SEVERE_PAIN_FROM), or pain in the chest or head at any score, adds a safety hold through
workout_safety_event() (0028); 4/10 or more, or sharp or joint pain, lists the swaps. Notes are stored encrypted and
read by the S1 lexicon and the eating cues, with no S2: a live red cue or a possible 9 beside a pain adds a hold, a
strong eating cue enters supportive mode. A note is never read as a fact.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from ..db import user_tx
from ..domain import coach_note, eating, health, library, safety, training
from ..domain import plan as planner
from ..pipeline import compose
from ..pipeline.orchestrator import Deps
from . import workout_targets as targets
from .plan_routes import _exercises, _plan_view, _read_plan, _started, _stored_plan
from .routes import current_user, deps

router = APIRouter(prefix="/api/v1/workouts")

# † How far a phone's clock may run ahead, how old a session started offline may be, and how long one may last.
RULES = {"clock_skew": timedelta(minutes=5), "oldest_start": timedelta(days=7), "longest_session": timedelta(hours=12)}
SET_FIELDS = ("session_exercise_id", "set_index", "is_warmup", "load_kg", "load_unit", "stack_slab", "reps",
              "duration_seconds", "rir", "completed", "pain_score", "pain_region", "pain_quality")
BLOCKED = ("on_hold", "clearance_pending", "pregnancy", "no_safe_exercises")
START_FIRST = "Start your plan first."

# † Pain in these is a red-flag question, never a swap: a hold at any score (decided 22 Dec 2026).
RED_REGIONS = ("chest", "head")
PAIN_REGIONS = (*health.BODY_REGIONS, *RED_REGIONS)
SIDED = ("shoulder", "elbow", "wrist", "hand", "hip", "knee", "ankle", "foot")
# What the phone needs to show the same advice offline, before it syncs. Never its own copy of the numbers.
PAIN_RULES = {"flag_from": health.PAIN_FLAG_FROM, "flag_qualities": list(health.FLAGGING_QUALITIES),
              "severe_from": safety.SEVERE_PAIN_FROM, "red_regions": list(RED_REGIONS), "regions": list(PAIN_REGIONS),
              "sided": list(SIDED)}
NOTE_MAX = 1000
# † Fixed texts, awaiting the doctor's review; never written by a model.
STOP_TEXT = ("Stop this workout now. Pain this strong, or pain in your chest or head, needs a doctor's check before you "
             "exercise again, so training and cardio are paused until then. If it is severe, spreading, or comes with "
             "breathlessness, dizziness or sweating, get urgent medical help now.")
NOTE_STOP_TEXT = ("Something in your note may need a doctor's check, so training and cardio are paused until then. If you "
                  "have symptoms now or they get worse, get urgent medical help.")
CHAT_HINT = "Notes are not read as facts: to save a pain or a symptom, tell the coach in chat."
SAFETY_ACTION = {"label": "Arrange a medical check", "type": "safety"}
_PAIN_WORD = re.compile(r"\b(?:pain\w*|hurt\w*|ach(?:e|es|ed|ing|y)|sore\w*|injur\w*|sharp)\b", re.I)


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


async def _lock(conn, user: UUID) -> str:
    """One writer per user at a time (two copies of one request arrive together offline). Returns the timezone."""
    return await conn.fetchval("SELECT timezone FROM users WHERE id = $1 FOR UPDATE", user)


# ---------- reading ----------
async def _plan_state(conn, user: UUID) -> dict[str, Any]:
    """The plan screen's own answer: a session starts only when it would show the started plan. A plan that is not
    started yet (proposed, outdated, none) is not_started here, whatever the plan screen calls it."""
    v = _plan_view(await _read_plan(conn, user), await _stored_plan(conn, user), await _exercises(conn),
                   await _started(conn, user))
    if v["state"] in BLOCKED or v["state"] == "started":
        return v
    return {**v, "state": "not_started", "notes": [START_FIRST]}


async def _hold_active(conn, user: UUID) -> bool:
    return await conn.fetchval("SELECT EXISTS (SELECT 1 FROM movement_restrictions WHERE user_id = $1 AND status = 'active' "
                               "AND restriction = 'safety_hold')", user)


async def _plan_session(conn, user: UUID, plan_session_id: UUID) -> list[asyncpg.Record]:
    """The exercises of a session of the user's active plan, in order; [] when it is not one."""
    return await conn.fetch(
        "SELECT pe.id AS plan_exercise_id, pe.exercise_id, pe.position, pe.sets, pe.rep_low, pe.rep_high, pe.target_seconds, "
        "pe.target_rir, pe.rest_seconds, e.name, e.library_key, e.load_type, e.load_mode, e.implement_count, e.load_increment_kg, "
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
    pain = None if s["pain_score"] is None else {"score": s["pain_score"], "region": s["pain_region"], "quality": s["pain_quality"]}
    return {"id": str(s["id"]), "set_index": s["set_index"], "is_warmup": s["is_warmup"], **_shown_load(s),
            "load_kg": float(s["load_kg"]) if s["load_kg"] is not None else None, "reps": s["reps"],
            "duration_seconds": s["duration_seconds"], "rir": s["rir"], "completed": s["completed"], "pain": pain}


async def _last_time(conn, user: UUID, e: Any, planned: set[UUID], plan_session_id: UUID | None, day: date,
                     tz: str, before: UUID | None = None) -> dict[str, Any] | None:
    """The newest completed session with this exercise that is comparable (training.is_comparable). Abandoned ones never
    count. e: the exercise, a row with library_key and implement_count."""
    rows = await conn.fetch(
        "SELECT ws.id, ws.plan_session_id, (ws.started_at AT TIME ZONE $4)::date AS day, se.id AS se_id FROM workout_sessions ws "
        "JOIN session_exercises se ON se.session_id = ws.id AND se.voided_at IS NULL AND se.exercise_id = $2 "
        "WHERE ws.user_id = $1 AND ws.status = 'completed' AND ws.voided_at IS NULL AND ws.id IS DISTINCT FROM $3 "
        "ORDER BY ws.started_at DESC LIMIT 20", user, e["exercise_id"], before, tz)
    for r in rows:
        others = {x["exercise_id"] for x in await conn.fetch(
            "SELECT exercise_id FROM session_exercises WHERE session_id = $1 AND voided_at IS NULL", r["id"])}
        same = plan_session_id is not None and r["plan_session_id"] == plan_session_id
        if not training.is_comparable(planned, others, day, r["day"], same_template=same):
            continue
        sets = await conn.fetch("SELECT * FROM exercise_sets WHERE session_exercise_id = $1 AND voided_at IS NULL "
                                "AND NOT is_warmup ORDER BY set_index", r["se_id"])
        if sets:
            shown = [_set_view(s) for s in sets]
            return {"session_id": str(r["id"]), "date": r["day"].isoformat(), "sets": shown,
                    "text": coach_note.last_time(r["day"], shown, hands=e["implement_count"] or 1,
                                                 per_side=e["library_key"] in planner.PER_SIDE)}
    return None


def _target(r: Any) -> dict[str, Any]:
    """The plan's target. Its weight is always blank: the coach's next weight is `next` (workout_targets), never this."""
    return {"plan_exercise_id": str(r["plan_exercise_id"]), "exercise_id": str(r["exercise_id"]), "name": r["name"],
            "load_type": r["load_type"], "load_mode": r["load_mode"], "implement_count": r["implement_count"],
            "per_side": r["library_key"] in planner.PER_SIDE, "sets": r["sets"], "rep_low": r["rep_low"],
            "rep_high": r["rep_high"], "target_seconds": r["target_seconds"], "target_rir": r["target_rir"],
            "rest_seconds": r["rest_seconds"], "load_kg": None}


def _notes(ws: Any, cipher: Any) -> str | None:
    return cipher.decrypt(ws["notes_enc"]) if ws["notes_enc"] is not None and cipher is not None else None


async def _session_view(conn, user: UUID, session_id: UUID, tz: str, cipher: Any = None) -> dict[str, Any] | None:
    ws = await conn.fetchrow("SELECT * FROM workout_sessions WHERE id = $1 AND voided_at IS NULL", session_id)
    if ws is None:
        return None
    exercises = await conn.fetch(
        "SELECT se.id, se.position, se.plan_exercise_id, se.substituted_for_id, se.substitution_reason, pe.sets, pe.rep_low, "
        "pe.rep_high, pe.target_seconds, pe.target_rir, pe.rest_seconds, e.id AS exercise_id, e.name, e.library_key, "
        "e.load_type, e.load_mode, e.implement_count, e.load_increment_kg FROM session_exercises se JOIN exercises e ON e.id = se.exercise_id "
        "LEFT JOIN plan_exercises pe ON pe.id = se.plan_exercise_id "
        "WHERE se.session_id = $1 AND se.voided_at IS NULL ORDER BY se.position, se.recorded_at", session_id)
    sets: dict[UUID, list[Any]] = {}
    for s in await conn.fetch("SELECT s.* FROM exercise_sets s JOIN session_exercises se ON se.id = s.session_exercise_id "
                              "WHERE se.session_id = $1 AND s.voided_at IS NULL ORDER BY s.set_index", session_id):
        sets.setdefault(s["session_exercise_id"], []).append(s)
    planned = {e["exercise_id"] for e in exercises}
    day = (ws["started_at"].astimezone(ZoneInfo(tz))).date()
    ctx = await targets.context(conn, user, datetime.now(ZoneInfo(tz)).date()) if ws["status"] == "in_progress" else None
    from . import cardio_routes             # here: it imports this module
    cardio = await cardio_routes.session_cardio(conn, session_id, cipher)
    return {"id": str(ws["id"]), "status": ws["status"], "plan_session_id": ws["plan_session_id"] and str(ws["plan_session_id"]),
            "started_at": ws["started_at"].isoformat(), "ended_at": ws["ended_at"] and ws["ended_at"].isoformat(),
            "session_rpe": ws["session_rpe"], "notes": _notes(ws, cipher), "cardio": cardio,
            "exercises": [{"id": str(e["id"]), "position": e["position"],
                           "exercise": {"id": str(e["exercise_id"]), "name": e["name"], "load_type": e["load_type"],
                                        "load_mode": e["load_mode"], "implement_count": e["implement_count"],
                                        "per_side": e["library_key"] in planner.PER_SIDE},
                           "substituted_for_id": e["substituted_for_id"] and str(e["substituted_for_id"]),
                           "substitution_reason": e["substitution_reason"],
                           "target": _target(e) if e["plan_exercise_id"] else None,
                           "next": await targets.next_target(conn, user, ctx, e, planned, ws["plan_session_id"], day, tz,
                                                             before=ws["id"]) if ctx and e["plan_exercise_id"]
                           else targets.ruled_out(ctx, e["exercise_id"]) if ctx else None,
                           "sets": [_set_view(s) for s in sets.get(e["id"], [])],
                           "last_time": await _last_time(conn, user, e, planned, ws["plan_session_id"], day, tz,
                                                         before=ws["id"])}
                          for e in exercises]}


@router.get("/today")
async def today(user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """States: in_progress (a session is open, from any day: resume it), done (one was finished today), ready (today's
    planned session), rest_day, not_started (no started plan), and the plan screen's blocked states (on_hold,
    clearance_pending, pregnancy, no_safe_exercises), which show no session to start. `blocked` says one of those also
    while a session is open (it can still be finished)."""
    async with user_tx(d.db.api, user) as conn:
        t = await _today(conn, user)
        if t is None:
            raise HTTPException(404)
        out: dict[str, Any] = {"local_date": t.day.isoformat(), "state": t.state, "notes": t.notes, "blocked": t.blocked,
                               "pain_rules": {**PAIN_RULES, "stop_text": STOP_TEXT, "relief_text": compose.PAIN_RELIEF_TEXT,
                                              "emergency_number": d.emergency_number}, "planned": None, "open_session": None,
                               "today_sessions": [{"id": str(r["id"]), "status": r["status"]} for r in t.sessions]}
        if t.opened:
            out["open_session"] = await _session_view(conn, user, t.opened["id"], t.tz, d.cipher)
        if t.planned:
            ps = t.planned
            items = await _plan_session(conn, user, UUID(ps["id"]))
            planned = {i["exercise_id"] for i in items}
            ctx = await targets.context(conn, user, t.day)
            out["planned"] = {
                "plan_session_id": ps["id"], "name": ps["name"], "est_minutes": ps["est_minutes"],
                "exercises": [{**_target(i), "last_time": await _last_time(
                    conn, user, i, planned, UUID(ps["id"]), t.day, t.tz),
                               "next": await targets.next_target(conn, user, ctx, i, planned, UUID(ps["id"]), t.day, t.tz)}
                              for i in items]}
        return out


@dataclass(frozen=True)
class _Today:
    day: date
    tz: str
    state: str
    notes: list[str]
    blocked: str | None
    planned: dict[str, Any] | None      # the plan screen's session for today
    opened: Any                         # the session that is open, from any day
    sessions: list[Any]


async def _today(conn, user: UUID) -> _Today | None:
    """What today is, for the logger and the dashboard's card alike. None: no such user."""
    u = await conn.fetchrow("SELECT timezone, (now() AT TIME ZONE timezone)::date AS today FROM users WHERE id = $1", user)
    if u is None:
        return None
    plan = await _plan_state(conn, user)
    rows = await conn.fetch(
        "SELECT id, status, started_at FROM workout_sessions WHERE user_id = $1 AND voided_at IS NULL AND (status = 'in_progress' "
        "OR (started_at AT TIME ZONE $2)::date = $3) ORDER BY started_at", user, u["timezone"], u["today"])
    opened = next((r for r in rows if r["status"] == "in_progress"), None)
    state, planned = plan["state"], None
    if state == "started":
        planned = next((s for s in plan["plan"]["value"]["sessions"] if s["day_of_week"] == u["today"].isoweekday()), None)
        state = "ready" if planned else "rest_day"
    if opened:
        state = "in_progress"
    elif any(r["status"] == "completed" for r in rows):
        state = "done"
    return _Today(u["today"], u["timezone"], state, plan["notes"], plan["state"] if plan["state"] in BLOCKED else None, planned,
                  opened, rows)


async def today_card(conn, user: UUID) -> dict[str, Any]:
    """The dashboard's Today card: GET /workouts/today in short. The exercises' targets and weights stay on that screen."""
    t = await _today(conn, user)
    assert t is not None                                        # the dashboard has read the user
    return {"state": t.state, "blocked": t.blocked, "notes": t.notes,
            "planned": {"kind": "REC", "ref": t.planned["id"], "name": t.planned["name"], "est_minutes": t.planned["est_minutes"],
                        "exercise_count": len(t.planned["exercises"])} if t.planned else None,
            "open_session": {"kind": "FACT", "ref": str(t.opened["id"]), "started_at": t.opened["started_at"].isoformat()}
            if t.opened else None}


@router.get("/{session_id}")
async def get_session(session_id: UUID, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    async with user_tx(d.db.api, user) as conn:
        tz = await conn.fetchval("SELECT timezone FROM users WHERE id = $1", user)
        got = await _session_view(conn, user, session_id, tz, d.cipher)
        if got is not None and got["status"] == "completed":
            got |= await _stored_review(conn, user, session_id)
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
        "SELECT id, plan_exercise_id FROM session_exercises WHERE session_id = $1 AND supersedes_id IS NULL "
        "AND substituted_for_id IS NULL AND plan_exercise_id IS NOT NULL ORDER BY position, recorded_at", ws["id"])]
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
        tz = await _lock(conn, user)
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
        return await _session_view(conn, user, body.id, tz, d.cipher)


# ---------- sets ----------
class PainIn(BaseModel):
    """The pain toggle: a score is always given (it is a form, so the coach never has to ask), a region from the picker
    (PAIN_RULES), its side where it has one, and how it feels when the user says."""
    model_config = ConfigDict(extra="forbid")
    score: int = Field(ge=0, le=10, strict=True)
    region: str
    side: Literal["left", "right"] | None = None
    quality: Literal["sharp", "joint", "dull"] | None = None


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
    pain: PainIn | None = None


def _pain_row(p: PainIn | None) -> dict[str, Any]:
    if p is None:
        return {"pain_score": None, "pain_region": None, "pain_quality": None}
    if p.region not in PAIN_REGIONS:
        raise _refuse("bad_pain", f"Pick the region from the list: {', '.join(PAIN_REGIONS)}.", 422)
    if p.side and p.region not in SIDED:
        raise _refuse("bad_pain", f"{p.region.replace('_', ' ')} has no side.", 422)
    words = p.region.replace("_", " ")
    return {"pain_score": p.score, "pain_region": f"{p.side} {words}" if p.side else words, "pain_quality": p.quality}


def _row(body: SetIn, ex: Any) -> dict[str, Any]:
    """The set as stored, after the exercise's own rules, or a 422."""
    bad = lambda why: _refuse("bad_set", why, 422)          # noqa: E731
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
            "duration_seconds": body.duration_seconds, "rir": body.rir, "completed": body.completed, **_pain_row(body.pain)}


def _same_set(stored: Any, row: dict[str, Any], key: str, replaces: UUID | None) -> bool:
    got = {k: (float(stored[k]) if k == "load_kg" and stored[k] is not None else stored[k]) for k in SET_FIELDS}
    return got == row and stored["idempotency_key"] == key and stored["supersedes_id"] == replaces


def red_reason(score: int | None, region: str | None) -> str | None:
    """The hold a pain on a set adds, or None. Chest or head at any score (†), else SEVERE_PAIN_FROM or more."""
    if score is None:
        return None
    where = health.canonical_region(region)
    if where in RED_REGIONS:
        return f"SET_{where.upper()}_PAIN"
    return "SET_SEVERE_PAIN" if score >= safety.SEVERE_PAIN_FROM else None


def flags(score: int | None, quality: str | None) -> bool:
    """Spec §1B: † 4/10 or more, or sharp or joint pain at any score, swaps the movement (health.active_pain's rule)."""
    return score is not None and (score >= health.PAIN_FLAG_FROM or quality in health.FLAGGING_QUALITIES)


async def _open_exercise(conn, user: UUID, session_id: UUID, session_exercise_id: UUID) -> Any:
    ws = await conn.fetchrow("SELECT status FROM workout_sessions WHERE id = $1 AND voided_at IS NULL", session_id)
    if ws is None:
        raise _refuse("session_unknown", "This session has not arrived yet: send the queue in order.")
    if ws["status"] != "in_progress":
        raise _refuse("session_closed", f"This session is {ws['status']}: sets can no longer change.")
    ex = await conn.fetchrow(
        "SELECT se.id, e.name, e.load_type, e.load_mode, e.movement_pattern FROM session_exercises se "
        "JOIN exercises e ON e.id = se.exercise_id WHERE se.id = $1 AND se.session_id = $2 AND se.voided_at IS NULL",
        session_exercise_id, session_id)
    if ex is None:
        raise _refuse("exercise_unknown", "This exercise is not in the session.", 422)
    return ex


async def _record_pain(conn, user: UUID, set_id: UUID, row: dict[str, Any], ex: Any, d: Deps, old: Any = None) -> None:
    """The set's pain as a pain report chat reads, and its hold when it is red. The movement it came on in is the
    exercise's pattern (spec §1B "reproduced by a movement"), except where pain is never a swap. old: the set this one
    replaces. The same pain sent again with an edit adds no second hold, also when a doctor's check has lifted the first."""
    if row["pain_score"] is None:
        return
    where = health.canonical_region(row["pain_region"])
    moves = [] if where in RED_REGIONS else [ex["movement_pattern"]]
    await conn.execute(
        "INSERT INTO symptom_reports (user_id, reported_at, body_region, kind, intensity, quality, provoking_movements, "
        "capture_method, source_set_id) VALUES ($1, now(), $2, 'pain', $3, $4, $5, 'form', $6)",
        user, row["pain_region"], row["pain_score"], row["pain_quality"], moves, set_id)
    reason = red_reason(row["pain_score"], row["pain_region"])
    told = old is not None and all(old[k] == row[k] for k in ("pain_score", "pain_region", "pain_quality"))
    if reason and not told:
        await conn.fetchval("SELECT workout_safety_event($1, $2, $3, NULL, $4, $5)", user, set_id, reason,
                            d.settings.engine_version, d.settings.rules_version)


async def _void_pain(conn, set_id: UUID) -> None:
    """A removed or replaced set takes its pain report with it. Its hold stays: only a Confirm card lifts one."""
    await conn.execute("UPDATE symptom_reports SET voided_at = now() WHERE source_set_id = $1 AND voided_at IS NULL", set_id)


async def _kit(conn, user: UUID) -> planner.PlanFacts | None:
    """Kit, level and pain now (the plan screen's reading), or None when the plan screen would block."""
    r = await _read_plan(conn, user)
    return r.facts if r.facts and not r.facts.blocked else None


async def _options(conn, se: Any, facts: planner.PlanFacts, rows: list[library.Exercise]) -> list[dict[str, Any]]:
    """What may replace an exercise now: the plan's own substitutes first, then training.substitute(); only exercises
    library.allowed() gives this user (kit, level, pain)."""
    ok = {e.id: e for e in library.allowed(rows, facts.kit, facts.level, facts.pain)}
    by_id = {e.id: e for e in rows}
    subs = []
    if se["plan_exercise_id"]:
        subs = list(await conn.fetchval("SELECT substitute_ids FROM plan_exercises WHERE id = $1", se["plan_exercise_id"]))
    found = [ok[i] for i in subs if i in ok and i != se["exercise_id"]]
    found += [e for e in training.substitute(by_id[se["exercise_id"]], rows, facts.kit, facts.level, facts.pain, limit=5)
              if e not in found]
    return [{"exercise_id": str(e.id), "name": e.name, "load_type": e.load_type} for e in found[:5]]


async def _pain_effect(conn, user: UUID, session_id: UUID, s: Any) -> dict[str, Any] | None:
    """What a set's pain means now, worked out again each time it is asked, so a set sent again answers the same."""
    if s["pain_score"] is None:
        return None
    if red_reason(s["pain_score"], s["pain_region"]):
        return {"level": "red", "text": STOP_TEXT, "next_action": SAFETY_ACTION, "swaps": []}
    if await _hold_active(conn, user):
        return {"level": "on_hold", "text": compose.HOLD_TEXT, "next_action": SAFETY_ACTION, "swaps": []}
    if not flags(s["pain_score"], s["pain_quality"]):
        return {"level": "noted", "text": None, "next_action": None, "swaps": []}
    facts, rows = await _kit(conn, user), await _exercises(conn)
    swaps = []
    if facts:
        ok = {e.id for e in library.allowed(rows, facts.kit, facts.level, facts.pain)}
        for se in await conn.fetch("SELECT se.id, se.exercise_id, se.plan_exercise_id, e.name FROM session_exercises se "
                                   "JOIN exercises e ON e.id = se.exercise_id WHERE se.session_id = $1 AND se.voided_at IS NULL "
                                   "ORDER BY se.position, se.recorded_at", session_id):
            if se["exercise_id"] not in ok:
                swaps.append({"session_exercise_id": str(se["id"]), "name": se["name"],
                              "options": await _options(conn, se, facts, rows)})
    return {"level": "swap", "text": compose.PAIN_RELIEF_TEXT, "next_action": None, "swaps": swaps}


async def _set_answer(conn, user: UUID, session_id: UUID, s: Any) -> dict[str, Any]:
    own = red_reason(s["pain_score"], s["pain_region"]) is not None
    return {**_set_view(s), "after_hold": not own and await _hold_active(conn, user),
            "pain_effect": await _pain_effect(conn, user, session_id, s)}


@router.put("/{session_id}/sets/{set_id}")
async def put_set(session_id: UUID, set_id: UUID, body: SetIn, user: UUID = Depends(current_user),
                  d: Deps = Depends(deps)) -> dict[str, Any]:
    """Stores a set under the phone's id. To change a set, send a new id with replaces_set_id: a set is never changed in
    place. The same id and content again answers the same and writes nothing; the same id or key with other content is
    a 409. A set is stored during a safety hold too (it was done): its answer says after_hold."""
    async with user_tx(d.db.api, user) as conn:
        await _lock(conn, user)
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
            return await _set_answer(conn, user, session_id, stored)
        ex = await _open_exercise(conn, user, session_id, body.session_exercise_id)
        row, old = _row(body, ex), None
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
                    await _void_pain(conn, body.replaces_set_id)
                await conn.execute(
                    "INSERT INTO exercise_sets (id, user_id, session_exercise_id, set_index, is_warmup, load_kg, load_unit, "
                    "stack_slab, reps, duration_seconds, rir, completed, pain_score, pain_region, pain_quality, "
                    "idempotency_key, capture_method, supersedes_id) "
                    "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,'form',$17)", set_id, user, *row.values(),
                    body.idempotency_key, body.replaces_set_id)
        except asyncpg.UniqueViolationError:            # an id someone else's row has
            raise _refuse("id_conflict", "This set id or key was already used for a different set.")
        await _record_pain(conn, user, set_id, row, ex, d, old)
        return await _set_answer(conn, user, session_id, await conn.fetchrow("SELECT * FROM exercise_sets WHERE id = $1", set_id))


@router.delete("/{session_id}/sets/{set_id}", status_code=204)
async def delete_set(session_id: UUID, set_id: UUID, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> Response:
    """Removes a set (it is voided, never deleted), with its pain report. Removing it again answers the same."""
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
            await _void_pain(conn, set_id)
    return Response(status_code=204)


# ---------- swapping, adding, removing ----------
class ExerciseIn(BaseModel):
    """A swap (replaces: the session exercise it takes the place of, with its reason) or an added exercise (no replaces)."""
    model_config = ConfigDict(extra="forbid")
    id: UUID
    exercise_id: UUID
    replaces: UUID | None = None
    reason: Literal["pain", "equipment", "preference"] | None = None


async def _session_open(conn, session_id: UUID) -> None:
    ws = await conn.fetchrow("SELECT status FROM workout_sessions WHERE id = $1 AND voided_at IS NULL", session_id)
    if ws is None:
        raise _refuse("session_unknown", "This session has not arrived yet: send the queue in order.")
    if ws["status"] != "in_progress":
        raise _refuse("session_closed", f"This session is {ws['status']}: exercises can no longer change.")


async def _choice_allowed(conn, user: UUID) -> tuple[planner.PlanFacts, list[library.Exercise]]:
    """A new choice is made only when the plan screen would show the plan (no hold, clearance, pregnancy)."""
    state = (await _plan_state(conn, user))["state"]
    facts = await _kit(conn, user)
    if state in BLOCKED or facts is None:
        raise _refuse(state if state in BLOCKED else "not_started", "Nothing can be swapped or added now: "
                      + ((await _plan_state(conn, user))["notes"] or [START_FIRST])[0])
    return facts, await _exercises(conn)


@router.get("/{session_id}/exercises/{session_exercise_id}/swaps")
async def swaps(session_id: UUID, session_exercise_id: UUID, user: UUID = Depends(current_user),
                d: Deps = Depends(deps)) -> dict[str, Any]:
    async with user_tx(d.db.api, user) as conn:
        se = await conn.fetchrow("SELECT id, exercise_id, plan_exercise_id FROM session_exercises WHERE id = $1 "
                                 "AND session_id = $2 AND voided_at IS NULL", session_exercise_id, session_id)
        if se is None:
            raise HTTPException(404)
        facts, rows = await _choice_allowed(conn, user)
        return {"options": await _options(conn, se, facts, rows)}


@router.post("/{session_id}/exercises")
async def add_exercise(session_id: UUID, body: ExerciseIn, user: UUID = Depends(current_user),
                       d: Deps = Depends(deps)) -> dict[str, Any]:
    """Swaps an exercise (replaces) or adds one. Only an exercise library.allowed() gives this user now. A swapped exercise
    with no sets is replaced in its place and keeps its targets when it is counted the same way; one with sets keeps them
    (they were done) and the new one comes after it."""
    if (body.replaces is None) != (body.reason is None):
        raise _refuse("bad_exercise", "A swap names the exercise it replaces and why; an added exercise names neither.", 422)
    async with user_tx(d.db.api, user) as conn:
        tz = await _lock(conn, user)
        old = body.replaces and await conn.fetchrow(
            "SELECT * FROM session_exercises WHERE id = $1 AND session_id = $2", body.replaces, session_id)
        stored = await conn.fetchrow("SELECT * FROM session_exercises WHERE id = $1", body.id)
        if stored is not None:
            same = (stored["session_id"] == session_id and stored["exercise_id"] == body.exercise_id
                    and stored["substitution_reason"] == body.reason
                    and (stored["substituted_for_id"] == old["exercise_id"] if old else stored["substituted_for_id"] is None)
                    and stored["supersedes_id"] in ((None, old["id"]) if old else (None,)))
            if not same:
                raise _refuse("id_conflict", "This id was already used for something else.")
            return await _session_view(conn, user, session_id, tz, d.cipher)
        await _session_open(conn, session_id)
        if body.replaces is not None and (old is None or old["voided_at"] is not None):
            raise _refuse("exercise_unknown", "The exercise to replace is not in the session.", 422)
        facts, rows = await _choice_allowed(conn, user)
        ok = {e.id: e for e in library.allowed(rows, facts.kit, facts.level, facts.pain)}
        if body.exercise_id not in ok:
            raise _refuse("not_allowed", "That exercise is not one you can do safely with your kit and level now: "
                                         "pick one from the swap list.", 422)
        if old and old["exercise_id"] == body.exercise_id:
            raise _refuse("bad_exercise", "That is the same exercise.", 422)
        last = await conn.fetchval("SELECT COALESCE(max(position), 0) FROM session_exercises WHERE session_id = $1 "
                                   "AND voided_at IS NULL", session_id)
        position, plan_exercise, supersedes = last + 1, None, None
        if old:
            by_id = {e.id: e for e in rows}
            if by_id[old["exercise_id"]].load_type == ok[body.exercise_id].load_type:
                plan_exercise = old["plan_exercise_id"]
            if not await conn.fetchval("SELECT EXISTS (SELECT 1 FROM exercise_sets WHERE session_exercise_id = $1 "
                                       "AND voided_at IS NULL)", old["id"]):
                await conn.execute("UPDATE session_exercises SET voided_at = now() WHERE id = $1", old["id"])
                position, supersedes = old["position"], old["id"]
        try:
            async with conn.transaction():
                await conn.execute(
                    "INSERT INTO session_exercises (id, user_id, session_id, exercise_id, plan_exercise_id, substituted_for_id, "
                    "substitution_reason, position, capture_method, supersedes_id) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,'form',$9)",
                    body.id, user, session_id, body.exercise_id, plan_exercise, old and old["exercise_id"], body.reason,
                    position, supersedes)
        except asyncpg.UniqueViolationError:
            raise _refuse("id_conflict", "This id was already used for something else.")
        return await _session_view(conn, user, session_id, tz, d.cipher)


@router.delete("/{session_id}/exercises/{session_exercise_id}", status_code=204)
async def remove_exercise(session_id: UUID, session_exercise_id: UUID, user: UUID = Depends(current_user),
                          d: Deps = Depends(deps)) -> Response:
    """Removes an exercise with no sets. One with sets stays: they were done (remove a set to take it back)."""
    async with user_tx(d.db.api, user) as conn:
        await _lock(conn, user)
        se = await conn.fetchrow("SELECT id, voided_at FROM session_exercises WHERE id = $1 AND session_id = $2",
                                 session_exercise_id, session_id)
        if se is None:
            raise HTTPException(404)
        if se["voided_at"] is None:
            await _session_open(conn, session_id)
            if await conn.fetchval("SELECT EXISTS (SELECT 1 FROM exercise_sets WHERE session_exercise_id = $1 "
                                   "AND voided_at IS NULL)", session_exercise_id):
                raise _refuse("has_sets", "This exercise has sets logged, so it stays: skip the rest, or remove a set to "
                                          "take it back.")
            await conn.execute("UPDATE session_exercises SET voided_at = now() WHERE id = $1", session_exercise_id)
    return Response(status_code=204)


# ---------- notes ----------
def note_checks(text: str) -> tuple[str | None, tuple[str, ...]]:
    """(the hold a note adds, the eating codes it signals). No S2 reads a note: a live S1 red cue holds (a negated one
    or about someone else does not), so does a possible 9 or 10 beside a pain or a body part ("if unsure, stop"), and a
    strong eating cue signals alone (eating.ed_gate with S2 failed)."""
    codes = list(dict.fromkeys(f"S1_{f.code}" for f in safety.s1_flags(text)
                               if f.level == "red" and not f.negated and f.subject == "self"))
    severe = bool(_PAIN_WORD.search(text) or health.names_body_part(text)) and safety.could_be_severe(text)
    hold = ",".join(["NOTE", *codes, *(["NOTE_SEVERE_PAIN"] if severe else [])]) if codes or severe else None
    ed = eating.ed_gate(eating.ed_cues(text), None, s2_failed=True)
    return hold, ed.codes if ed.signal else ()


def _note_effect(hold: str | None, eating_codes: tuple[str, ...], d: Deps) -> dict[str, Any]:
    return {"level": "red" if hold else "support" if eating_codes else "none",
            "text": NOTE_STOP_TEXT if hold else compose.SIGNAL_TEXT if eating_codes else None,
            "support": d.settings.support_resources_text if eating_codes else None,
            "next_action": SAFETY_ACTION if hold else None, "hint": CHAT_HINT}


async def _save_notes(conn, user: UUID, ws: Any, text: str, d: Deps) -> dict[str, Any]:
    """Stores the note encrypted, and its hold or eating signal once (the same note again adds nothing)."""
    if d.cipher is None:
        raise _refuse("notes_unavailable", "Notes cannot be saved on this server (no encryption key).", 503)
    hold, codes = note_checks(text)
    if _notes(ws, d.cipher) != text:
        await conn.execute("UPDATE workout_sessions SET notes_enc = $2 WHERE id = $1", ws["id"], d.cipher.encrypt(text))
        if hold or codes:
            await conn.fetchval("SELECT workout_safety_event($1, $2, $3, $4, $5, $6)", user, ws["id"], hold, list(codes),
                                d.settings.engine_version, d.settings.rules_version)
    return _note_effect(hold, codes, d)


class NotesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=NOTE_MAX)


@router.put("/{session_id}/notes")
async def put_notes(session_id: UUID, body: NotesIn, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """The session's note, while it is open (it replaces the last one). The answer says what the note meant."""
    async with user_tx(d.db.api, user) as conn:
        await _lock(conn, user)
        ws = await conn.fetchrow("SELECT * FROM workout_sessions WHERE id = $1 AND voided_at IS NULL", session_id)
        if ws is None:
            raise _refuse("session_unknown", "This session has not arrived yet: send the queue in order.")
        if ws["status"] != "in_progress":
            if _notes(ws, d.cipher) == body.text:
                return _note_effect(*note_checks(body.text), d)        # the same call again
            raise _refuse("session_closed", f"This session is {ws['status']}: its note can no longer change.")
        return await _save_notes(conn, user, ws, body.text, d)


# ---------- finishing ----------
class FinishIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    finished_at: datetime | None = None
    session_rpe: int | None = Field(default=None, ge=1, le=10, strict=True)
    notes: str | None = Field(default=None, min_length=1, max_length=NOTE_MAX)


class AbandonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    abandoned_at: datetime | None = None


async def _close(conn, user: UUID, session_id: UUID, status: str, at: datetime | None, rpe: int | None, d: Deps,
                 notes: str | None = None) -> dict[str, Any]:
    tz = await _lock(conn, user)
    ws = await conn.fetchrow("SELECT * FROM workout_sessions WHERE id = $1 AND voided_at IS NULL", session_id)
    if ws is None:
        raise _refuse("session_unknown", "This session has not arrived yet: send the queue in order.")
    if ws["status"] != "in_progress":
        if (ws["status"] == status and (at is None or at == ws["ended_at"]) and rpe == ws["session_rpe"]
                and (notes is None or _notes(ws, d.cipher) == notes)):
            view = await _session_view(conn, user, session_id, tz, d.cipher)     # the same call again
            view = {**view, **await _stored_review(conn, user, session_id)} if status == "completed" else view
            return {**view, "note_effect": _note_effect(*note_checks(notes), d)} if notes else view
        raise _refuse("session_closed", f"This session is already {ws['status']}.")
    end = _when(at, "finished_at" if status == "completed" else "abandoned_at") if at else _now()
    if end < ws["started_at"]:
        raise _refuse("bad_time", "The end time is before the start.", 422)
    if at and end > ws["started_at"] + RULES["longest_session"]:
        raise _refuse("bad_time", "That is more than 12 hours after the start.", 422)
    if status == "completed" and not await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM exercise_sets s JOIN session_exercises se ON se.id = s.session_exercise_id "
            "WHERE se.session_id = $1 AND s.voided_at IS NULL) OR EXISTS (SELECT 1 FROM cardio_sessions "
            "WHERE workout_session_id = $1 AND voided_at IS NULL)", session_id):
        raise _refuse("no_sets", "No sets or cardio are logged. To stop without any, abandon the session instead.",
                      use=f"/api/v1/workouts/{session_id}/abandon")
    effect = await _save_notes(conn, user, ws, notes, d) if notes else None
    await conn.execute("UPDATE workout_sessions SET status = $2, ended_at = $3, session_rpe = $4 WHERE id = $1",
                       session_id, status, end, rpe)
    view = await _session_view(conn, user, session_id, tz, d.cipher)
    if status == "completed":
        payload, based_on = await targets.review(conn, user, session_id, tz, datetime.now(ZoneInfo(tz)).date())
        rec = await conn.fetchval("SELECT workout_review($1, $2, $3, $4, $5, $6)", user, session_id, payload, based_on,
                                  d.settings.engine_version, d.settings.rules_version)
        view = {**view, "review": {"id": str(rec), "kind": "REC", "value": payload}}
    return {**view, "note_effect": effect} if effect else view


async def _stored_review(conn, user: UUID, session_id: UUID) -> dict[str, Any]:
    r = await conn.fetchrow("SELECT id, payload FROM recommendations WHERE session_id = $1", session_id)
    if r is None:                    # finished before slice 3: never worked out afterwards
        return {"review": None}
    return {"review": {"id": str(r["id"]), "kind": "REC",
                       "value": targets.shown_review(r["payload"], await targets.blocked_now(conn, user))}}


@router.post("/{session_id}/finish")
async def finish(session_id: UUID, body: FinishIn, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """Finished at the phone's time (offline) or now, with an optional note. The phone sends it after its queue is empty."""
    async with user_tx(d.db.api, user) as conn:
        return await _close(conn, user, session_id, "completed", body.finished_at, body.session_rpe, d, body.notes)


@router.post("/{session_id}/abandon")
async def abandon(session_id: UUID, body: AbandonIn | None = None, user: UUID = Depends(current_user),
                  d: Deps = Depends(deps)) -> dict[str, Any]:
    """Stops the session and keeps its sets; it never counts as the last session."""
    async with user_tx(d.db.api, user) as conn:
        return await _close(conn, user, session_id, "abandoned", body.abandoned_at if body else None, None, d)
