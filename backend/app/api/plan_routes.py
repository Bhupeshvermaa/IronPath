"""Onboarding stage 6 (spec §3 Screen 1): the energy and targets preview, the training plan, adjusting the targets and
starting both.

A proposal is a nutrition_targets or workout_plans row with its own recommendation, always in the same status (0026
checks it at commit). Adjusting marks the coach's recommendation `modified`, with the user's change in user_edit, and
puts a new pair in its place; starting makes every row active in one transaction, or none.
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
from ..domain import energy, health, library
from ..domain import plan as planner
from ..domain.assessment import (MEDICAL_NOTE, OUTDATED_NOTE, REVIEW_NOTE, SUPPORTIVE_NOTE, Assessment, Facts, adjust, assess,
                                 max_deficit, still_fits)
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
CHOSEN = ("kcal", "protein_g", "fat_g")           # what the user may set; carbs are the rest


def _refuse(code: str, message: str, **more: Any) -> HTTPException:
    return HTTPException(409, {"code": code, "message": message, **more})


def _missing(missing: list[str]) -> HTTPException:
    return _refuse("missing_facts", "Tell the coach these in chat, then try again.", missing=missing)


UNFINISHED = ("onboarding_unfinished", "Finish the first five stages.")
STARTED = ("plan_started", "Your plan has already started.")
BUSY = ("busy", "Still working on your last message. Try again in a moment.")
CHANGED = ("changed", "This is no longer the one on your screen. Load it again.")


async def _started(conn, user: UUID) -> dict[str, Any] | None:
    """The active plan and targets (either may be missing), or None when nothing has started."""
    row = await conn.fetchrow(
        "SELECT p.id AS plan_id, t.id AS targets_id, coalesce(p.valid_from, t.valid_from) AS started_on FROM "
        "(SELECT id, valid_from FROM workout_plans WHERE user_id = $1 AND status = 'active') p FULL JOIN "
        "(SELECT id, valid_from FROM nutrition_targets WHERE user_id = $1 AND status = 'active') t ON true", user)
    return dict(row) if row else None


async def _recommend(conn, user: UUID, event: UUID, domain: str, link: str, linked: UUID, payload: dict[str, Any],
                     rationale: str, based_on: list[UUID], old: UUID | None) -> None:
    """The proposed recommendation of a plan or target (link: its column). Its own rec_type, never one chat uses."""
    await conn.execute(
        f"INSERT INTO recommendations (user_id, event_id, domain, rec_type, payload, rationale, based_on, status, "
        f"supersedes_id, {link}) VALUES ($1,$2,$3,$4,$5,$6,$7,'proposed',$8,$9)",
        user, event, domain, "training_plan" if link == "plan_id" else "nutrition_target", payload, rationale, based_on,
        old, linked)


async def _close(conn, table: str, row: dict[str, Any], status: str) -> None:
    """A proposal that is replaced or may no longer be started, with its recommendation."""
    if status == "superseded":
        await supersede(conn, table, row["id"])
        await supersede(conn, "recommendations", row["rec_id"])
        return
    for t, i in ((table, row["id"]), ("recommendations", row["rec_id"])):
        await conn.execute(f"UPDATE {t} SET status = $2::rec_status WHERE id = $1 AND status = 'proposed'", i, status)


async def _event(conn, user: UUID, domain: str, codes: list[str], used: list[UUID], digest: str, versions: tuple[str, str],
                 ref: UUID | None = None) -> UUID:
    return await conn.fetchval(
        "INSERT INTO coaching_events (user_id, trigger_type, trigger_ref, safety_level, primary_decision, domain_decisions, "
        "context_item_ids, context_hash, prompt_version, engine_version, rules_version) "
        "VALUES ($1,'plan_request',$2,'none','none',$3,$4,$5,$6,$7,$8) RETURNING id",
        user, ref, [{"domain": domain, "decision": "none", "reason_codes": codes}], used, digest, PROMPT_VERSION, *versions)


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
    supportive: bool                          # known also when a fact is missing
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
                {k: _value(r["value"], "FACT", r["id"], r["recorded_at"]) if r else None for k, r in shown.items()}, u["supportive"])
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
    target = await conn.fetchrow(                  # the started one, else the proposal
        "SELECT t.id, t.kcal, t.protein_g, t.fat_g, t.carbs_g, t.floor_applied, t.rationale, t.status::text AS status, "
        "t.basis_estimate_ids, r.id AS rec_id, r.payload, r.based_on, e.occurred_at FROM nutrition_targets t "
        "JOIN recommendations r ON r.nutrition_target_id = t.id JOIN coaching_events e ON e.id = t.event_id "
        "WHERE t.user_id = $1 AND t.status IN ('proposed','active') "
        "ORDER BY t.status = 'active' DESC, e.occurred_at DESC, t.id DESC LIMIT 1", user)
    return {"bmr": rows.get("bmr"), "tdee": rows.get("tdee_formula"), "target": target}


def _figures(t: Any) -> dict[str, Any]:
    get = t.__getitem__ if hasattr(t, "keys") else lambda k: getattr(t, k)
    return {k: get(k) for k in (*MACROS, "floor_applied")}


def _current(stored: dict[str, Any], a: Assessment, f: Facts) -> bool:
    """The stored rows are what today's facts give: the coach's own suggestion is compared, never the user's edit, and an
    edit must still be inside today's limits (the same suggestion can come with a stricter limit)."""
    for name, est in (("bmr", a.bmr), ("tdee", a.tdee)):
        row = stored[name]
        if row is None or est is None or [float(row[k]) for k in ("value", "low", "high")] != [est.value, est.low, est.high]:
            return False
    if a.targets is None:
        return True                           # a leftover proposal is never shown in this state
    t = stored["target"]
    if t is None or t["payload"]["suggested"] != _figures(a.targets):
        return False
    if t["payload"]["chosen"] is None:
        return _figures(t) == _figures(a.targets)
    try:
        return _figures(adjust(f, a, **t["payload"]["chosen"])) == _figures(t)
    except ValueError:                        # energy.OutOfRange too
        return False


def _estimates(stored: dict[str, Any]) -> dict[str, Any]:
    return {name: e and _value({**{k: float(e[k]) for k in ("value", "low", "high")}, "unit": e["unit"], "method": e["method"]},
                               "EST", e["id"], e["computed_at"]) for name, e in ((n, stored[n]) for n in ("bmr", "tdee"))}


def _target_view(t: Any, macros: bool = True) -> dict[str, Any]:
    """`suggested` is the coach's own figures when the user changed them, else null."""
    shown = {k: t[k] if macros or k == "kcal" else None for k in MACROS}
    first = t["payload"]["suggested"] if t["payload"]["chosen"] else None
    if first and not macros:
        first = {**first, **dict.fromkeys(MACROS[1:])}
    rationale = t["rationale"] if macros else t["rationale"].split(" Protein is ")[0]
    return _value({**shown, "floor_applied": t["floor_applied"], "status": t["status"], "rationale": rationale,
                   "suggested": first}, "REC", t["id"], t["occurred_at"])


def _view(r: _Read, stored: dict[str, Any], started: dict[str, Any] | None) -> dict[str, Any]:
    out: dict[str, Any] = {"state": "not_started", "inputs": r.inputs, "estimates": {"bmr": None, "tdee": None},
                           "targets": None, "notes": [], "based_on": [],
                           "started_on": started and started["started_on"] and started["started_on"].isoformat()}
    if r.onboarding_stage < ONBOARDING_STAGES:
        return out
    if r.supportive:
        return {**out, "state": "supportive", "notes": [SUPPORTIVE_NOTE]}
    a = assess(r.facts) if r.facts else None
    if started:
        t = stored["target"]
        if started["targets_id"] is None:     # started in supportive mode: the plan alone
            return {**out, "state": "started"}
        fits = still_fits(r.facts, t["kcal"], t["payload"]["max_deficit"])
        if fits == "no":
            return {**out, "state": "started", "notes": [REVIEW_NOTE]}
        medical = fits == "calories_only"
        return {**out, "state": "started", "estimates": _estimates(stored), "targets": _target_view(t, not medical),
                "notes": [MEDICAL_NOTE] if medical else [], "based_on": [str(i) for i in t["based_on"]]}
    if stored["bmr"] is None and stored["tdee"] is None:
        return out
    if a is None or not _current(stored, a, r.facts):
        return {**out, "state": "outdated", "notes": [OUTDATED_NOTE]}
    return {**out, "state": a.state, "notes": list(a.notes), "based_on": [str(i) for i in r.used],
            "estimates": _estimates(stored), "targets": _target_view(stored["target"]) if a.targets else None}


async def _write(conn, user: UUID, r: _Read, a: Assessment, stored: dict[str, Any], versions: tuple[str, str]) -> None:
    """One audit event, then the estimates and (when there are any) the proposed targets, replacing the last ones."""
    reason = "TARGETS_PROPOSED" if a.targets else "CLEARANCE_PENDING"
    digest = hashlib.sha256(json.dumps({**asdict(r.facts), "medical": sorted(r.facts.medical)}, sort_keys=True)
                            .encode()).hexdigest()
    event = await _event(conn, user, "nutrition", [reason], r.used, digest, versions)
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
        await _close(conn, "nutrition_targets", old, "superseded")
    await _propose_target(conn, user, event, r, a, a.targets, None, basis, old)


async def _propose_target(conn, user: UUID, event: UUID, r: _Read, a: Assessment, t: energy.NutritionTargets,
                          chosen: dict[str, int | None] | None, basis: list[UUID], old: Any) -> None:
    """A proposed target and its recommendation, which keeps the coach's own figures (`suggested`), what the user set
    (`chosen`, null when nothing) and the largest deficit their health allowed."""
    new = await conn.fetchval(
        "INSERT INTO nutrition_targets (user_id, kcal, protein_g, fat_g, carbs_g, floor_applied, basis_estimate_ids, "
        "rationale, status, supersedes_id, event_id) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,'proposed',$9,$10) RETURNING id",
        user, t.kcal, t.protein_g, t.fat_g, t.carbs_g, t.floor_applied, basis, t.rationale, old and old["id"], event)
    await _recommend(conn, user, event, "nutrition", "nutrition_target_id", new,
                     {**_figures(t), "suggested": _figures(a.targets), "chosen": chosen, "max_deficit": max_deficit(r.facts)},
                     t.rationale, r.used, old and old["rec_id"])


@router.get("/assessment")
async def get_assessment(user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """The stored starting point. States: not_started, ready, clearance_pending (estimates only), supportive (no
    figures), outdated (a fact changed since: no figures until the answers are sent again), started (what was started; a
    new weight does not change it, a health fact that no longer allows it hides the figures)."""
    async with user_tx(d.db.api, user) as conn:
        return _view(await _read(conn, user), await _stored(conn, user), await _started(conn, user))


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
                    raise _refuse(*UNFINISHED)
                if await _started(conn, user):
                    raise _refuse(*STARTED)
                for attribute in ASKED:
                    await _save_profile_fact(conn, user, attribute, getattr(body, attribute), u["today"])
            async with user_tx(d.db.engine, user) as conn:        # estimates and targets: the engine's
                r = await _read(conn, user)
                if r.facts is None:
                    raise _missing(r.missing)
                a, stored = assess(r.facts), await _stored(conn, user)
                if a.targets is None and stored["target"] is not None:      # may no longer be started
                    await _close(conn, "nutrition_targets", stored["target"], "expired")
                if a.state != "supportive" and not _current(stored, a, r.facts):
                    await _write(conn, user, r, a, stored, (s.engine_version, s.rules_version))
                return _view(r, await _stored(conn, user), None)
    except LockBusy:
        raise _refuse(*BUSY)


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
    """The started plan, else the proposed one, with its sessions in _shape's form."""
    row = await conn.fetchrow(
        "SELECT p.id, p.split_type, p.rationale, p.goal_id, p.created_at, p.status::text AS status, r.id AS rec_id, r.payload, "
        "r.based_on FROM workout_plans p JOIN recommendations r ON r.plan_id = p.id WHERE p.user_id = $1 "
        "AND p.status IN ('proposed','active') ORDER BY p.status = 'active' DESC, p.version DESC LIMIT 1", user)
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
            and stored["rationale"] == p.rationale and stored["shape"] == _shape(p) and stored["payload"] == _plan_payload(p))


def _plan_payload(p: planner.Plan) -> dict[str, Any]:
    return {"split_type": p.split_type, "weekly_sets": p.weekly_sets, "left_out": list(p.left_out), "notes": list(p.notes)}


def _plan_view(r: _PlanRead, stored: dict[str, Any] | None, rows: list[library.Exercise],
               started: dict[str, Any] | None) -> dict[str, Any]:
    out: dict[str, Any] = {"state": "not_started", "plan": None, "left_out": [], "notes": [], "based_on": [],
                           "started_on": started and started["started_on"] and started["started_on"].isoformat()}
    if r.onboarding_stage < ONBOARDING_STAGES:
        return out
    p = planner.build(r.facts, rows) if r.facts else None
    if p and p.state != "ready":
        return {**out, "state": p.state, "notes": list(p.notes)}
    if stored is None:
        return out
    if not started and (p is None or not _plan_current(stored, p, r)):
        return {**out, "state": "outdated", "notes": [planner.OUTDATED_NOTE]}
    by_id, extra = {e.id: e for e in rows}, stored["payload"]
    sessions = [{"id": str(sid), "day_of_week": day, "name": name, "est_minutes": minutes, "exercises": [
        {"exercise_id": str(eid), "name": by_id[eid].name, "sets": sets, "rep_low": low, "rep_high": high,
         "target_seconds": seconds, "per_side": by_id[eid].key in planner.PER_SIDE, "target_rir": rir, "rest_seconds": rest,
         "load_kg": None, "substitutes": [{"exercise_id": str(x), "name": by_id[x].name} for x in subs]}
        for eid, sets, low, high, seconds, rir, rest, subs in items]}
        for sid, (day, name, minutes, items) in zip(stored["session_ids"], stored["shape"])]
    return {**out, "state": "started" if started else "ready",
            "plan": _value({"status": stored["status"], "split_type": stored["split_type"], "rationale": stored["rationale"],
                            "weekly_sets": extra["weekly_sets"], "sessions": sessions}, "REC", stored["id"], stored["created_at"]),
            "left_out": extra["left_out"], "notes": extra["notes"], "based_on": [str(i) for i in stored["based_on"]]}


async def _write_plan(conn, user: UUID, r: _PlanRead, p: planner.Plan, old: dict[str, Any] | None,
                      versions: tuple[str, str]) -> None:
    """One audit event, then the proposed plan in place of the last proposal. Weights stay blank."""
    f = r.facts
    digest = hashlib.sha256(json.dumps([f.goal_type, f.level, f.days, f.minutes, sorted(f.kit), sorted(f.pain)]).encode()).hexdigest()
    codes = ["PLAN_PROPOSED", *(["PLAN_PAIN_LEFT_OUT"] if any(x["reason"] == "pain" for x in p.left_out) else [])]
    event = await _event(conn, user, "training", codes, r.used, digest, versions)
    if old is not None:
        await _close(conn, "workout_plans", old, "superseded")
    plan_id = await conn.fetchval(
        "INSERT INTO workout_plans (user_id, version, goal_id, split_type, status, rationale, supersedes_id, event_id, provenance) "
        "SELECT $1, coalesce(max(version), 0) + 1, $2, $3, 'proposed', $4, $5, $6, 'recommendation' "
        "FROM workout_plans WHERE user_id = $1 RETURNING id",
        user, r.goal_lineage, p.split_type, p.rationale, old and old["id"], event)
    await _recommend(conn, user, event, "training", "plan_id", plan_id, _plan_payload(p), p.rationale, r.used,
                     old and old["rec_id"])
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
    """The week. States: not_started, ready, outdated (a fact changed since), started (as it was started), and those that
    show no plan at all, also after the start: on_hold, clearance_pending, pregnancy, no_safe_exercises."""
    async with user_tx(d.db.api, user) as conn:
        return _plan_view(await _read_plan(conn, user), await _stored_plan(conn, user), await _exercises(conn),
                          await _started(conn, user))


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
                    raise _refuse(*UNFINISHED)
                if await _started(conn, user):
                    raise _refuse(*STARTED)
                if r.facts is None:
                    raise _missing(r.missing)
                rows, stored = await _exercises(conn), await _stored_plan(conn, user)
                p = planner.build(r.facts, rows)
                if p.state != "ready":
                    if stored is not None:                        # may no longer be started
                        await _close(conn, "workout_plans", stored, "expired")
                elif not _plan_current(stored, p, r):
                    await _write_plan(conn, user, r, p, stored, (s.engine_version, s.rules_version))
                return _plan_view(r, await _stored_plan(conn, user), rows, None)
    except LockBusy:
        raise _refuse(*BUSY)


# ---------- adjust and start (slice 4) ----------
class AdjustIn(BaseModel):
    """The targets on the user's screen and their own figures. Carbs are never taken: they are what is left."""
    model_config = ConfigDict(extra="forbid")
    targets_id: UUID
    kcal: int = Field(ge=1, le=20000, strict=True)
    protein_g: int | None = Field(default=None, ge=0, le=2000, strict=True)
    fat_g: int | None = Field(default=None, ge=0, le=2000, strict=True)


RANGE_TEXT = {"kcal": "Choose between {low} and {high} calories.", "protein_g": "Choose between {low} and {high} g of protein.",
              "fat_g": "Choose between {low} and {high} g of fat.",
              "carbs_g": "Protein and fat alone are more than these calories. Lower one of them or raise the calories."}


@router.post("/targets/adjust")
async def adjust_targets(body: AdjustIn, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """Puts the user's own figures in place of the proposed targets. A figure outside the limits is refused with the
    range, never moved. The same figures again write nothing."""
    s = d.settings
    try:
        async with user_lock(d.redis, str(user), s.lock_ttl_ms, s.lock_renew_s, s.lock_wait_s):
            async with user_tx(d.db.engine, user) as conn:
                r, stored = await _read(conn, user), await _stored(conn, user)
                if r.onboarding_stage < ONBOARDING_STAGES:
                    raise _refuse(*UNFINISHED)
                if r.supportive:
                    raise _refuse("supportive", SUPPORTIVE_NOTE)
                if await _started(conn, user):
                    raise _refuse(*STARTED)
                if await conn.fetchval("SELECT EXISTS (SELECT 1 FROM movement_restrictions WHERE user_id = $1 "
                                       "AND status = 'active' AND restriction = 'safety_hold')", user):
                    raise _refuse("on_hold", planner.BLOCKED_NOTES["on_hold"])
                a = assess(r.facts) if r.facts else None
                if a and a.state != "ready":
                    raise _refuse(a.state, a.notes[0])
                old = stored["target"]
                if old is None:
                    raise _refuse("not_started", "Work out your targets first.")
                if a is None or not _current(stored, a, r.facts):
                    raise _refuse("outdated", OUTDATED_NOTE)
                if old["id"] != body.targets_id:
                    raise _refuse(*CHANGED)
                chosen = {k: getattr(body, k) for k in CHOSEN}
                if a.targets.protein_g is None and (body.protein_g is not None or body.fat_g is not None):
                    raise HTTPException(422, {"code": "calories_only", "message": MEDICAL_NOTE})
                try:
                    new = adjust(r.facts, a, **chosen)
                except energy.OutOfRange as e:
                    raise HTTPException(422, {"code": "out_of_range", "field": e.field, "low": e.low, "high": e.high,
                                              "message": RANGE_TEXT[e.field].format(low=e.low, high=e.high)})
                diff = {k: {"from": old[k], "to": getattr(new, k)} for k in MACROS if old[k] != getattr(new, k)}
                if diff:
                    event = await _event(conn, user, "nutrition", ["TARGETS_ADJUSTED"], r.used, _digest([str(old["id"]), chosen]),
                                         (s.engine_version, s.rules_version))
                    await supersede(conn, "nutrition_targets", old["id"])
                    await conn.execute("UPDATE recommendations SET status = 'modified', responded_at = now(), user_edit = $2 "
                                       "WHERE id = $1", old["rec_id"], diff)
                    own = a.targets if all(getattr(new, k) == getattr(a.targets, k) for k in MACROS) else new
                    await _propose_target(conn, user, event, r, a, own, None if own is a.targets else chosen,
                                          old["basis_estimate_ids"], old)
                return _view(r, await _stored(conn, user), None)
    except LockBusy:
        raise _refuse(*BUSY)


def _digest(x: Any) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True).encode()).hexdigest()


class StartIn(BaseModel):
    """The plan and targets on the user's screen, so another tab's proposal is never started. targets_id is null when
    no targets are shown (supportive mode)."""
    model_config = ConfigDict(extra="forbid")
    plan_id: UUID
    targets_id: UUID | None = None


@router.post("/start")
async def start_plan(body: StartIn, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """Makes the proposed plan and targets active together, or changes nothing: everything is checked again on today's
    facts in the one transaction that writes. In supportive mode the plan starts alone. The same call again answers the
    same and writes nothing."""
    s = d.settings
    try:
        async with user_lock(d.redis, str(user), s.lock_ttl_ms, s.lock_renew_s, s.lock_wait_s):
            async with user_tx(d.db.api, user) as conn:           # the user's own act, as a Confirm card is
                today = await conn.fetchval("SELECT (now() AT TIME ZONE timezone)::date FROM users WHERE id = $1 FOR UPDATE", user)
                r, pr = await _read(conn, user), await _read_plan(conn, user)
                if r.onboarding_stage < ONBOARDING_STAGES:
                    raise _refuse(*UNFINISHED)
                done = await _started(conn, user)
                if done:
                    if done["plan_id"] != body.plan_id or not (r.supportive or done["targets_id"] == body.targets_id):
                        raise _refuse(*STARTED)
                    return _start_view(done, r.supportive)
                if pr.facts is None:
                    raise _missing(pr.missing)
                p = planner.build(pr.facts, await _exercises(conn))
                if p.state != "ready":
                    raise _refuse(p.state, p.notes[0])
                plan, stored = await _stored_plan(conn, user), await _stored(conn, user)
                target = stored["target"]
                if plan is None:
                    raise _refuse("plan_missing", "Make your training plan first.")
                if target is None and not r.supportive:
                    raise _refuse("targets_missing", "Work out your targets first.")
                old = [] if _plan_current(plan, p, pr) else ["plan"]
                if not r.supportive and (r.facts is None or not _current(stored, assess(r.facts), r.facts)):
                    old.append("targets")
                if old:
                    raise _refuse("outdated", OUTDATED_NOTE, outdated=old)
                if plan["id"] != body.plan_id or not (r.supportive or target["id"] == body.targets_id):
                    raise _refuse(*CHANGED)
                pairs = [("workout_plans", plan)]
                if target is not None and r.supportive:           # made before the mode began: never started later
                    await _close(conn, "nutrition_targets", target, "expired")
                elif target is not None:
                    pairs.append(("nutrition_targets", target))
                await _event(conn, user, "training", ["PLAN_STARTED", *(["TARGETS_STARTED"] if len(pairs) > 1 else [])],
                             list(dict.fromkeys([*pr.used, *(r.used if len(pairs) > 1 else [])])),
                             _digest([str(x["id"]) for _, x in pairs]), (s.engine_version, s.rules_version), plan["id"])
                for table, x in pairs:
                    await conn.execute(f"UPDATE {table} SET status = 'active', valid_from = $2 WHERE id = $1", x["id"], today)
                    await conn.execute("UPDATE recommendations SET status = 'active', responded_at = now() WHERE id = $1",
                                       x["rec_id"])
                return _start_view(await _started(conn, user), r.supportive)
    except LockBusy:
        raise _refuse(*BUSY)


def _start_view(done: dict[str, Any], supportive: bool) -> dict[str, Any]:
    return {"state": "started", "started_on": done["started_on"].isoformat(), "plan_id": str(done["plan_id"]),
            "targets_id": str(done["targets_id"]) if done["targets_id"] and not supportive else None}
