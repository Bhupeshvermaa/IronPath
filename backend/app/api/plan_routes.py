"""Onboarding stage 6 (spec §3 Screen 1). Built so far: the energy and targets preview, and the training plan. Adjust and
Start my plan come in a later slice.

No `recommendations` row is written yet: POST /recommendations/{id}/respond would mark one active without starting
anything. The proposal is the nutrition_targets row (a REC in memory_index) with status `proposed`.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ..db import user_tx
from ..domain import health, library
from ..domain import plan as planner
from ..domain.assessment import OUTDATED_NOTE, Assessment, Facts, assess
from ..domain.foods import MEDICAL_CONSTRAINTS
from ..llm.prompts import PROMPT_VERSION
from ..lock import LockBusy, user_lock
from ..pipeline.orchestrator import Deps
from ..pipeline.retrieve import _age, profile_value_ok
from ..pipeline.stages import active_pain
from ..pipeline.writeback import supersede
from .routes import ONBOARDING_STAGES, GoalType, _save_profile_fact, _value, current_user, deps

router = APIRouter(prefix="/api/v1/plan")
ASKED = ("occupation_activity", "avg_steps")
MACROS = ("kcal", "protein_g", "fat_g", "carbs_g")


class AssessmentIn(BaseModel):
    """Both answers every time, as an onboarding stage does: leaving avg_steps out takes back an earlier one."""
    model_config = ConfigDict(extra="forbid")
    occupation_activity: Literal["sedentary", "light", "moderate", "heavy"]
    avg_steps: int | None = Field(default=None, ge=0, le=60000, strict=True)


@dataclass
class _Read:
    onboarding_stage: int
    facts: Facts | None                       # None when something is missing
    missing: list[str]
    inputs: dict[str, Any]                    # the two answers, as the API shows them
    used: list[UUID] = field(default_factory=list)      # the rows the figures rest on


async def _read(conn, user: UUID) -> _Read:
    u = await conn.fetchrow("SELECT birth_date, onboarding_stage, nutrition_mode = 'supportive' AS supportive, "
                            "(now() AT TIME ZONE timezone)::date AS today FROM users WHERE id = $1", user)
    if u is None:
        raise HTTPException(404)
    profile = {r["attribute"]: r for r in await conn.fetch(
        "SELECT id, attribute, value, recorded_at FROM profile_current WHERE user_id = $1", user)}
    goal = await conn.fetchrow("SELECT id, goal_type FROM goals WHERE user_id = $1 AND voided_at IS NULL "
                               "AND status = 'active' ORDER BY priority, recorded_at LIMIT 1", user)
    weight = await conn.fetchrow(
        "SELECT id, value FROM measurements WHERE user_id = $1 AND voided_at IS NULL AND metric = 'body_weight' "
        "ORDER BY local_date DESC, measured_at DESC, id DESC LIMIT 1", user)
    constraints = await conn.fetch(
        "SELECT id, constraint_type FROM health_constraints WHERE user_id = $1 AND voided_at IS NULL "
        "AND status <> 'resolved' AND constraint_type = ANY($2::text[])", user,
        [*MEDICAL_CONSTRAINTS, "parq_positive"])

    # The onboarding form's own bounds: chat can store a value the form would refuse, and none is ever guessed.
    ok = {"goal": goal is not None and goal["goal_type"] in GoalType.__args__,
          "weight_kg": weight is not None and 30 <= weight["value"] <= 300}
    checks = {"height_cm": lambda v: type(v) in (int, float) and 120 <= v <= 230,
              "sex_for_energy": lambda v: v in ("female", "male", "undisclosed"),
              "training_days": lambda v: type(v) is int and 1 <= v <= 7,
              "parq_answers": health.parq_ok,
              "occupation_activity": lambda v: profile_value_ok("occupation_activity", v)}
    ok |= {k: k in profile and check(profile[k]["value"]) for k, check in checks.items()}
    steps = profile.get("avg_steps")
    if steps is not None and not profile_value_ok("avg_steps", steps["value"]):
        steps = None
    shown = {"occupation_activity": profile["occupation_activity"] if ok["occupation_activity"] else None,
             "avg_steps": steps}
    out = _Read(u["onboarding_stage"], None, sorted(k for k, good in ok.items() if not good),
                {k: _value(r["value"], "FACT", r["id"], r["recorded_at"]) if r else None for k, r in shown.items()})
    if out.missing:
        return out
    kinds = {c["constraint_type"] for c in constraints}
    out.facts = Facts(
        goal_type=goal["goal_type"], weight_kg=float(weight["value"]), height_cm=float(profile["height_cm"]["value"]),
        age=_age(u["birth_date"], u["today"]), sex_for_energy=profile["sex_for_energy"]["value"],
        occupation_activity=profile["occupation_activity"]["value"], avg_steps=steps["value"] if steps else None,
        training_days=profile["training_days"]["value"], medical=frozenset(kinds - {"parq_positive"}),
        parq_yes=any(profile["parq_answers"]["value"].values()), clearance_pending="parq_positive" in kinds,
        supportive=u["supportive"])
    out.used = [goal["id"], weight["id"], *(profile[k]["id"] for k in checks), *([steps["id"]] if steps else [])]
    if out.facts.supportive or out.facts.clearance_pending or out.facts.medical:
        out.used += [c["id"] for c in constraints]
    return out


async def _stored(conn, user: UUID) -> dict[str, Any]:
    rows = {r["estimate_type"]: r for r in await conn.fetch(
        "SELECT id, estimate_type, value, low, high, unit, method, computed_at FROM estimates WHERE user_id = $1 "
        "AND superseded_by IS NULL AND estimate_type IN ('bmr','tdee_formula') ORDER BY computed_at, id", user)}
    target = await conn.fetchrow(
        "SELECT t.id, t.kcal, t.protein_g, t.fat_g, t.carbs_g, t.floor_applied, t.rationale, t.status::text AS status, "
        "e.occurred_at FROM nutrition_targets t JOIN coaching_events e ON e.id = t.event_id "
        "WHERE t.user_id = $1 AND t.status = 'proposed' ORDER BY e.occurred_at DESC, t.id DESC LIMIT 1", user)
    return {"bmr": rows.get("bmr"), "tdee": rows.get("tdee_formula"), "target": target}


def _current(stored: dict[str, Any], a: Assessment) -> bool:
    """The stored rows are what today's facts give."""
    for name, est in (("bmr", a.bmr), ("tdee", a.tdee)):
        row = stored[name]
        if row is None or est is None or [float(row[k]) for k in ("value", "low", "high")] != [est.value, est.low, est.high]:
            return False
    if a.targets is None:
        return True                           # a leftover proposal is never shown in this state
    t = stored["target"]
    return t is not None and all(t[k] == getattr(a.targets, k) for k in (*MACROS, "floor_applied"))


def _view(r: _Read, stored: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"state": "not_started", "inputs": r.inputs, "estimates": {"bmr": None, "tdee": None},
                           "targets": None, "notes": [], "based_on": []}
    if r.onboarding_stage < ONBOARDING_STAGES:
        return out
    a = assess(r.facts) if r.facts else None
    if a and a.state == "supportive":
        return {**out, "state": "supportive", "notes": list(a.notes)}
    if stored["bmr"] is None and stored["tdee"] is None:
        return out
    if a is None or not _current(stored, a):
        return {**out, "state": "outdated", "notes": [OUTDATED_NOTE]}
    out.update(state=a.state, notes=list(a.notes), based_on=[str(i) for i in r.used])
    for name in ("bmr", "tdee"):
        e = stored[name]
        out["estimates"][name] = _value({**{k: float(e[k]) for k in ("value", "low", "high")}, "unit": e["unit"],
                                         "method": e["method"]}, "EST", e["id"], e["computed_at"])
    if a.targets is not None:
        t = stored["target"]
        out["targets"] = _value({k: t[k] for k in (*MACROS, "floor_applied", "status", "rationale")},
                                "REC", t["id"], t["occurred_at"])
    return out


async def _write(conn, user: UUID, r: _Read, a: Assessment, stored: dict[str, Any], versions: tuple[str, str]) -> None:
    """One audit event, then the estimates and (when there are any) the proposed targets, replacing the last ones."""
    reason = "TARGETS_PROPOSED" if a.targets else "CLEARANCE_PENDING"
    digest = hashlib.sha256(json.dumps({**asdict(r.facts), "medical": sorted(r.facts.medical)}, sort_keys=True)
                            .encode()).hexdigest()
    event = await conn.fetchval(
        "INSERT INTO coaching_events (user_id, trigger_type, safety_level, primary_decision, domain_decisions, "
        "context_item_ids, context_hash, prompt_version, engine_version, rules_version) "
        "VALUES ($1,'plan_request','none','none',$2,$3,$4,$5,$6,$7) RETURNING id",
        user, [{"domain": "nutrition", "decision": "none", "reason_codes": [reason]}], r.used, digest,
        PROMPT_VERSION, *versions)
    basis = []
    for kind, name, est in (("bmr", "bmr", a.bmr), ("tdee_formula", "tdee", a.tdee)):
        basis.append(await conn.fetchval(
            "INSERT INTO estimates (user_id, estimate_type, value, low, high, unit, method, method_version, inputs, event_id) "
            "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10) RETURNING id",
            user, kind, est.value, est.low, est.high, est.unit, est.method, versions[1], est.inputs, event))
        await conn.execute("UPDATE estimates SET superseded_by = $3 WHERE user_id = $1 AND estimate_type = $2 "
                           "AND superseded_by IS NULL AND id <> $3", user, kind, basis[-1])
    if a.targets is None:
        return
    old = stored["target"]
    if old is not None:
        await supersede(conn, "nutrition_targets", old["id"])
    t = a.targets
    await conn.execute(
        "INSERT INTO nutrition_targets (user_id, kcal, protein_g, fat_g, carbs_g, floor_applied, basis_estimate_ids, "
        "rationale, status, supersedes_id, event_id) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,'proposed',$9,$10)",
        user, t.kcal, t.protein_g, t.fat_g, t.carbs_g, t.floor_applied, basis, t.rationale, old and old["id"], event)


@router.get("/assessment")
async def get_assessment(user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """The stored starting point. States: not_started, ready, clearance_pending (estimates only), supportive (no
    figures), outdated (a fact changed since: no figures until the answers are sent again)."""
    async with user_tx(d.db.api, user) as conn:
        return _view(await _read(conn, user), await _stored(conn, user))


@router.post("/assessment")
async def post_assessment(body: AssessmentIn, user: UUID = Depends(current_user),
                          d: Deps = Depends(deps)) -> dict[str, Any]:
    """Saves how active the user's day is (a changed answer is a correction), then works out BMR, TDEE and proposed
    targets. The same answers and facts again write nothing. Under the chat turn's per-user lock, so a pregnancy or an
    eating signal told in chat at the same moment is either read here or makes this preview outdated."""
    s = d.settings
    try:
        async with user_lock(d.redis, str(user), s.lock_ttl_ms, s.lock_renew_s, s.lock_wait_s):
            async with user_tx(d.db.api, user) as conn:           # facts: only app_api may insert them
                u = await conn.fetchrow("SELECT onboarding_stage, (now() AT TIME ZONE timezone)::date AS today "
                                        "FROM users WHERE id = $1 FOR UPDATE", user)
                if u is None:
                    raise HTTPException(404)
                if u["onboarding_stage"] < ONBOARDING_STAGES:
                    raise HTTPException(409, {"code": "onboarding_unfinished", "message": "Finish the first five stages."})
                if await conn.fetchval("SELECT EXISTS (SELECT 1 FROM nutrition_targets WHERE user_id = $1 "
                                       "AND status = 'active')", user):
                    raise HTTPException(409, {"code": "plan_started", "message": "Your plan has already started."})
                for attribute in ASKED:
                    await _save_profile_fact(conn, user, attribute, getattr(body, attribute), u["today"])
            async with user_tx(d.db.engine, user) as conn:        # estimates and targets: the engine's
                r = await _read(conn, user)
                if r.facts is None:
                    raise HTTPException(409, {"code": "missing_facts", "missing": r.missing,
                                              "message": "Tell the coach these in chat, then try again."})
                a, stored = assess(r.facts), await _stored(conn, user)
                if a.targets is None and stored["target"] is not None:      # may no longer be started
                    await conn.execute("UPDATE nutrition_targets SET status = 'expired' WHERE id = $1 "
                                       "AND status = 'proposed'", stored["target"]["id"])
                if a.state != "supportive" and not _current(stored, a):
                    await _write(conn, user, r, a, stored, (s.engine_version, s.rules_version))
                return _view(r, await _stored(conn, user))
    except LockBusy:
        raise HTTPException(409, {"code": "busy", "message": "Still working on your last message. Try again in a moment."})


# ---------- the training plan (slice 3) ----------
@dataclass
class _PlanRead:
    onboarding_stage: int
    facts: planner.PlanFacts | None           # None when something is missing
    missing: list[str]
    goal_lineage: UUID | None = None
    used: list[UUID] = field(default_factory=list)


async def _read_plan(conn, user: UUID) -> _PlanRead:
    """What the plan is built from. Pain is what chat swaps for (active_pain), and more, because a new plan starts from
    nothing: a movement the user said brings on a pain or injury stays out until it is resolved, and so does the region
    of an injury with no movement named (†)."""
    stage = await conn.fetchval("SELECT onboarding_stage FROM users WHERE id = $1", user)
    if stage is None:
        raise HTTPException(404)
    profile = {r["attribute"]: r for r in await conn.fetch(
        "SELECT id, attribute, value FROM profile_current WHERE user_id = $1", user)}
    goal = await conn.fetchrow("SELECT id, lineage_id, goal_type FROM goals WHERE user_id = $1 AND voided_at IS NULL "
                               "AND status = 'active' ORDER BY priority, recorded_at LIMIT 1", user)
    checks = {"experience_level": lambda v: v in library.LEVELS,
              "training_days": lambda v: type(v) is int and 1 <= v <= 7,
              "session_minutes": lambda v: type(v) is int and 10 <= v <= 180,
              "training_location": lambda v: v in ("gym", "home", "both"),
              "parq_answers": health.parq_ok}
    ok = {"goal": goal is not None and goal["goal_type"] in GoalType.__args__}
    ok |= {k: k in profile and check(profile[k]["value"]) for k, check in checks.items()}
    out = _PlanRead(stage, None, sorted(k for k, good in ok.items() if not good))

    constraints = await conn.fetch(
        "SELECT id, constraint_type, body_region, provoking_movements FROM health_constraints WHERE user_id = $1 "
        "AND voided_at IS NULL AND status <> 'resolved' ORDER BY recorded_at, id", user)
    restrictions = await conn.fetch("SELECT id, pattern, restriction FROM movement_restrictions WHERE user_id = $1 "
                                    "AND status = 'active'", user)
    kinds = {c["constraint_type"] for c in constraints}
    blocked = ("on_hold" if any(r["restriction"] == "safety_hold" or r["pattern"] is None for r in restrictions) else
               "clearance_pending" if "parq_positive" in kinds else "pregnancy" if "pregnancy" in kinds else None)
    active = await active_pain(conn, user)
    pain = {flag for a in active for flag in a["flags"]} | {r["pattern"] for r in restrictions if r["pattern"]}
    used = [i for a in active for i in a["report_ids"]] + [r["id"] for r in restrictions]
    for c in constraints:
        if c["constraint_type"] in ("injury", "pain"):
            named = list(c["provoking_movements"] or [])
            if not named and c["constraint_type"] == "injury":
                named = [health.canonical_region(c["body_region"])]
            pain.update(named)
            used += [c["id"]] if named else []
    if out.missing and not blocked:
        return out
    if blocked:                                # said even when a fact is missing: nothing is built from the facts
        out.facts = planner.PlanFacts("", "beginner", 1, 10, frozenset(), blocked=blocked)
        return out
    value = {k: profile[k]["value"] for k in checks}
    kit = profile.get("equipment") if value["training_location"] != "gym" else None
    out.facts = planner.PlanFacts(
        goal["goal_type"], value["experience_level"], value["training_days"], value["session_minutes"],
        library.available_kit(value["training_location"], kit["value"] if kit else None), frozenset(pain))
    out.goal_lineage = goal["lineage_id"]
    out.used = list(dict.fromkeys([goal["id"], *(profile[k]["id"] for k in checks), *([kit["id"]] if kit else []), *used]))
    return out


async def _exercises(conn) -> list[library.Exercise]:
    return [library.from_row(r) for r in await conn.fetch(library.SELECT)]


async def _stored_plan(conn, user: UUID) -> dict[str, Any] | None:
    """The proposed plan, with its sessions in _shape's form."""
    row = await conn.fetchrow(
        "SELECT id, split_type, rationale, goal_id, created_at FROM workout_plans WHERE user_id = $1 "
        "AND status = 'proposed' AND provenance = 'recommendation' ORDER BY version DESC LIMIT 1", user)
    if row is None:
        return None
    sessions: dict[UUID, list[Any]] = {}
    for r in await conn.fetch(
            "SELECT s.id AS session_id, s.day_of_week, s.name, s.est_minutes, e.exercise_id, e.sets, e.rep_low, e.rep_high, "
            "e.target_seconds, e.target_rir, e.rest_seconds, e.substitute_ids FROM plan_sessions s "
            "JOIN plan_exercises e ON e.plan_session_id = s.id WHERE s.plan_id = $1 ORDER BY s.position, e.position", row["id"]):
        s = sessions.setdefault(r["session_id"], [r["day_of_week"], r["name"], r["est_minutes"], []])
        s[3].append((r["exercise_id"], r["sets"], r["rep_low"], r["rep_high"], r["target_seconds"], r["target_rir"],
                     r["rest_seconds"], tuple(r["substitute_ids"])))
    return {**dict(row), "session_ids": list(sessions), "shape": [tuple([*s[:3], tuple(s[3])]) for s in sessions.values()]}


def _shape(p: planner.Plan) -> list[tuple[Any, ...]]:
    return [(s.day_of_week, s.name, s.est_minutes, tuple(
        (i.exercise.id, i.sets, i.rep_low, i.rep_high, i.target_seconds, i.target_rir, i.rest_seconds,
         tuple(x.id for x in i.substitutes)) for i in s.items)) for s in p.sessions]


def _plan_current(stored: dict[str, Any] | None, p: planner.Plan, r: _PlanRead) -> bool:
    return (stored is not None and stored["goal_id"] == r.goal_lineage and stored["split_type"] == p.split_type
            and stored["rationale"] == p.rationale and stored["shape"] == _shape(p))


def _plan_view(r: _PlanRead, stored: dict[str, Any] | None, rows: list[library.Exercise]) -> dict[str, Any]:
    out: dict[str, Any] = {"state": "not_started", "plan": None, "left_out": [], "notes": [], "based_on": []}
    if r.onboarding_stage < ONBOARDING_STAGES:
        return out
    p = planner.build(r.facts, rows) if r.facts else None
    if p and p.state != "ready":
        return {**out, "state": p.state, "notes": list(p.notes)}
    if stored is None:
        return out
    if p is None or not _plan_current(stored, p, r):
        return {**out, "state": "outdated", "notes": [planner.OUTDATED_NOTE]}
    sessions = [{"id": str(sid), "day_of_week": s.day_of_week, "name": s.name, "est_minutes": s.est_minutes, "exercises": [
        {"exercise_id": str(i.exercise.id), "name": i.exercise.name, "sets": i.sets, "rep_low": i.rep_low, "rep_high": i.rep_high,
         "target_seconds": i.target_seconds, "per_side": i.exercise.key in planner.PER_SIDE, "target_rir": i.target_rir,
         "rest_seconds": i.rest_seconds, "load_kg": None,
         "substitutes": [{"exercise_id": str(x.id), "name": x.name} for x in i.substitutes]} for i in s.items]}
        for sid, s in zip(stored["session_ids"], p.sessions)]
    return {"state": "ready", "plan": _value({"status": "proposed", "split_type": p.split_type, "rationale": p.rationale,
                                              "weekly_sets": p.weekly_sets, "sessions": sessions},
                                             "REC", stored["id"], stored["created_at"]),
            "left_out": list(p.left_out), "notes": list(p.notes), "based_on": [str(i) for i in r.used]}


async def _write_plan(conn, user: UUID, r: _PlanRead, p: planner.Plan, old: dict[str, Any] | None,
                      versions: tuple[str, str]) -> None:
    """One audit event, then the proposed plan in place of the last proposal. Weights stay blank."""
    f = r.facts
    digest = hashlib.sha256(json.dumps([f.goal_type, f.level, f.days, f.minutes, sorted(f.kit), sorted(f.pain)]).encode()).hexdigest()
    codes = ["PLAN_PROPOSED", *(["PLAN_PAIN_LEFT_OUT"] if any(x["reason"] == "pain" for x in p.left_out) else [])]
    event = await conn.fetchval(
        "INSERT INTO coaching_events (user_id, trigger_type, safety_level, primary_decision, domain_decisions, "
        "context_item_ids, context_hash, prompt_version, engine_version, rules_version) "
        "VALUES ($1,'plan_request','none','none',$2,$3,$4,$5,$6,$7) RETURNING id",
        user, [{"domain": "training", "decision": "none", "reason_codes": codes}], r.used, digest, PROMPT_VERSION, *versions)
    if old is not None:
        await supersede(conn, "workout_plans", old["id"])
    plan_id = await conn.fetchval(
        "INSERT INTO workout_plans (user_id, version, goal_id, split_type, status, rationale, supersedes_id, event_id, provenance) "
        "SELECT $1, coalesce(max(version), 0) + 1, $2, $3, 'proposed', $4, $5, $6, 'recommendation' "
        "FROM workout_plans WHERE user_id = $1 RETURNING id",
        user, r.goal_lineage, p.split_type, p.rationale, old and old["id"], event)
    for n, (day, name, minutes, items) in enumerate(_shape(p), 1):
        session = await conn.fetchval(
            "INSERT INTO plan_sessions (user_id, plan_id, day_of_week, name, position, est_minutes) "
            "VALUES ($1,$2,$3,$4,$5,$6) RETURNING id", user, plan_id, day, name, n, minutes)
        await conn.executemany(
            "INSERT INTO plan_exercises (user_id, plan_session_id, position, exercise_id, sets, rep_low, rep_high, "
            "target_seconds, target_rir, rest_seconds, substitute_ids) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)",
            [(user, session, k, *item[:-1], list(item[-1])) for k, item in enumerate(items, 1)])


@router.get("/training")
async def get_training_plan(user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """The proposed week. States: not_started, ready, outdated (a fact changed since), and those with no plan at all:
    on_hold, clearance_pending, pregnancy, no_safe_exercises."""
    async with user_tx(d.db.api, user) as conn:
        return _plan_view(await _read_plan(conn, user), await _stored_plan(conn, user), await _exercises(conn))


@router.post("/training")
async def post_training_plan(user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """Builds the week from today's facts and saves it as proposed. The same facts again write nothing. Under the chat
    turn's per-user lock, so a pain told in chat at the same moment is either read here or makes this plan outdated."""
    s = d.settings
    try:
        async with user_lock(d.redis, str(user), s.lock_ttl_ms, s.lock_renew_s, s.lock_wait_s):
            async with user_tx(d.db.engine, user) as conn:
                r = await _read_plan(conn, user)
                if r.onboarding_stage < ONBOARDING_STAGES:
                    raise HTTPException(409, {"code": "onboarding_unfinished", "message": "Finish the first five stages."})
                if await conn.fetchval("SELECT EXISTS (SELECT 1 FROM workout_plans WHERE user_id = $1 "
                                       "AND status = 'active')", user):
                    raise HTTPException(409, {"code": "plan_started", "message": "Your plan has already started."})
                if r.facts is None:
                    raise HTTPException(409, {"code": "missing_facts", "missing": r.missing,
                                              "message": "Tell the coach these in chat, then try again."})
                rows, stored = await _exercises(conn), await _stored_plan(conn, user)
                p = planner.build(r.facts, rows)
                if p.state != "ready":
                    if stored is not None:                        # may no longer be started
                        await conn.execute("UPDATE workout_plans SET status = 'expired' WHERE id = $1 "
                                           "AND status = 'proposed'", stored["id"])
                elif not _plan_current(stored, p, r):
                    await _write_plan(conn, user, r, p, stored, (s.engine_version, s.rules_version))
                return _plan_view(r, await _stored_plan(conn, user), rows)
    except LockBusy:
        raise HTTPException(409, {"code": "busy", "message": "Still working on your last message. Try again in a moment."})
