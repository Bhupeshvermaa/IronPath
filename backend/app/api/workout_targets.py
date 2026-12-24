"""The coach's next targets and the review of a finished session (workout logger slice 3; decided 22 Dec 2026). Fixed rules
only, no model.

A target is worked out again on every request from finished sessions only (open and abandoned ones never count), so a
corrected set changes it at once; the review keeps the copy made at finish. It is the coach's (REC, with the sets it rests
on), never a fact: the phone shows it beside the input and never puts it in a set. With no finished session the weight is
None: a starting weight is never guessed.

Today's state can only hold or lower a target (training.held_target): readiness not green, a PAR-Q+ yes (also once cleared)
or a medical constraint (†). An exercise the user's pain now rules out gets no target (its swaps are the answer), and while
the plan screen blocks (hold, pending clearance, pregnancy, no safe exercises) there are none at all.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from ..domain import coach_note, library, recovery, training
from ..domain import plan as planner
from ..domain.foods import MEDICAL_CONSTRAINTS
from ..domain.types import Readiness
from ..pipeline.plan_facts import read_facts
from ..pipeline.retrieve import today_recovery
from .plan_routes import _exercises, _read_plan

# The fields of a target the phone shows. Plain words for the reasons are the phone's (a code per reason).
REASON_WORDS = {
    "NO_HISTORY": "No finished session yet, so there is no weight to suggest: start light.",
    "TOP_OF_RANGE": "You reached the top of the range, so the weight goes up a step.",
    "RIR_NOT_LOGGED": "You reached the top of the range twice, so the weight goes up a step.",
    "FIRST_SET_AT_TOP": "Your first set reached the top of the range, so it goes up a step; the others stay.",
    "BELOW_TARGET_LOAD": "Last time was lighter than the coach's weight, so the weight stays.",
    "PAIN_FLAG": "You had pain last time, so the weight stays.",
    "READINESS_NOT_GREEN": "You're not fully recovered today, so the weight stays.",
    "CAUTIOUS": "Your health screen asks for small steps, so the weight goes up by the smallest step at most.",
    "ADD_ONE_REP_WEAKEST_SET": "Same weight: try one more rep on your weakest set.",
}
# The same codes where no weight goes up: these grow by reps, or by time (a carry too, whose weight stays).
_NOTHING_UP = {"PAIN_FLAG": "You had pain last time, so nothing goes up.",
               "READINESS_NOT_GREEN": "You're not fully recovered today, so nothing goes up."}
REP_WORDS = _NOTHING_UP | {
    "NO_HISTORY": "No finished session yet: start with the plan's reps.",
    "TOP_OF_RANGE": "You reached the top of the range, so the range goes up.",
    "RIR_NOT_LOGGED": "You reached the top of the range twice, so the range goes up.",
    "ADD_ONE_REP_WEAKEST_SET": "Try one more rep on your weakest set.",
}
TIME_WORDS = _NOTHING_UP | {
    "TOP_OF_RANGE": "You reached the full time in every set, so the time goes up.",
    "RIR_NOT_LOGGED": "You reached the full time in every set twice, so the time goes up.",
    "ADD_ONE_REP_WEAKEST_SET": "Same time: aim for all of it in every set.",
}
TOPPED = "You reached the top of the range: aim for the same again."
AT_CEILING = "You reached the most this exercise asks for, so the target stays."


def reason_words(codes: tuple[str, ...], load_type: str, weighted: bool, tired: bool = False, topped: bool = False) -> list[str]:
    """The reasons in words that are true for this kind of exercise. A code with no words says nothing. tired: on a day that is
    not green nobody is asked for one more rep, nor is anyone who reached the top in every set (topped)."""
    if tired:
        codes = tuple("READINESS_NOT_GREEN" if c == "ADD_ONE_REP_WEAKEST_SET" else c for c in codes)
    if "NEXT_VARIATION" in codes:
        return [AT_CEILING]
    words = REASON_WORDS
    if topped and "ADD_ONE_REP_WEAKEST_SET" in codes:
        return [TOPPED]
    if load_type != "external":
        words = TIME_WORDS if load_type == "timed" else REP_WORDS
        if "NO_HISTORY" not in words:
            words = words | {"NO_HISTORY": REASON_WORDS["NO_HISTORY"] if weighted else "No finished session yet: start with the plan's time."}
    return [words[c] for c in codes if c in words]


@dataclass
class Context:
    """What today allows, read once per request."""
    blocked: bool
    level: str
    kit: frozenset[str]
    pain: frozenset[str]
    allowed: set[Any]
    readiness: Readiness
    cautious: bool
    in_deficit: bool


async def context(conn, user: UUID, today: date) -> Context:
    r = await _read_plan(conn, user)
    f = r.facts
    blocked = f is None or f.blocked is not None
    rows = await _exercises(conn)
    # pain alone: every kit and level, so an exercise the plan chose is ruled out here only by the user's pain
    allowed = set() if blocked else {e.id for e in library.allowed(rows, frozenset(library.EQUIPMENT), library.LEVELS[-1], f.pain)}
    ready = recovery.of_day(await today_recovery(conn, user, today)).level
    health = await read_facts(conn, user)
    hf = health.facts if health else None
    cautious = hf is None or hf.parq_yes or bool(hf.medical & MEDICAL_CONSTRAINTS)        # unknown health: careful
    in_deficit = False
    if hf is not None and not hf.supportive:
        kcal = await conn.fetchval("SELECT kcal FROM nutrition_targets WHERE user_id = $1 AND status = 'active'", user)
        tdee = await conn.fetchval("SELECT value FROM estimates WHERE user_id = $1 AND estimate_type = 'tdee_formula' "
                                   "ORDER BY computed_at DESC LIMIT 1", user)
        in_deficit = kcal is not None and tdee is not None and kcal < tdee
    return Context(blocked, f.level if f else "beginner", f.kit if f else frozenset(), f.pain if f else frozenset(),
                   allowed, ready, cautious, in_deficit)


async def _history(conn, user: UUID, exercise_id: UUID, planned: set[UUID], plan_session_id: UUID | None, day: date,
                   tz: str, before: UUID | None) -> tuple[list[training.SessionLog], list[UUID], str]:
    """Comparable finished sessions with this exercise in the window, oldest first; the newest one's set ids; and how
    the equipment was marked in it (kg, lb or slab). A change between a slab number and a weight starts the history again."""
    since = datetime.now(timezone.utc) - timedelta(days=training.RULES["comparable_window_days"])
    rows = await conn.fetch(
        "SELECT ws.id, ws.plan_session_id, (ws.started_at AT TIME ZONE $5)::date AS day, se.id AS se_id FROM workout_sessions ws "
        "JOIN session_exercises se ON se.session_id = ws.id AND se.voided_at IS NULL AND se.exercise_id = $2 "
        "WHERE ws.user_id = $1 AND ws.status = 'completed' AND ws.voided_at IS NULL AND ws.id IS DISTINCT FROM $3 "
        "AND ws.started_at >= $4 ORDER BY ws.started_at DESC", user, exercise_id, before, since, tz)
    out: list[training.SessionLog] = []
    newest: list[UUID] = []
    unit: str | None = None
    for r in rows:
        others = {x["exercise_id"] for x in await conn.fetch(
            "SELECT exercise_id FROM session_exercises WHERE session_id = $1 AND voided_at IS NULL", r["id"])}
        same = plan_session_id is not None and r["plan_session_id"] == plan_session_id
        if not training.is_comparable(planned, others, day, r["day"], same_template=same):
            continue
        sets = await conn.fetch("SELECT * FROM exercise_sets WHERE session_exercise_id = $1 AND voided_at IS NULL "
                                "ORDER BY set_index", r["se_id"])
        if not sets:
            continue
        marked = next((s["load_unit"] for s in sets if not s["is_warmup"] and s["load_unit"]), None)
        if unit is None:
            unit = marked or "kg"
        elif marked is not None and (marked == "slab") != (unit == "slab"):
            break
        if not newest:
            newest = [s["id"] for s in sets if not s["is_warmup"]] or [s["id"] for s in sets]
        out.append(training.SessionLog(r["day"], tuple(training.SetLog(
            reps=s["reps"], load_kg=float(s["load_kg"]) if s["load_kg"] is not None else None, rir=s["rir"],
            duration_s=s["duration_seconds"], pain_score=s["pain_score"], is_warmup=s["is_warmup"],
            completed=s["completed"], slab=s["stack_slab"]) for s in sets)))
    return out[::-1], newest, unit or "kg"


def _shown(t: training.Target) -> dict[str, Any]:
    if t.load_unit == "slab":
        return {"load_kg": None, "load": None, "load_unit": "slab" if t.slab is not None else None, "stack_slab": t.slab}
    if t.load_kg is None:
        return {"load_kg": None, "load": None, "load_unit": None, "stack_slab": None}
    shown = round(t.load_kg / training.KG_PER_LB, 1) if t.load_unit == "lb" else t.load_kg
    return {"load_kg": t.load_kg, "load": shown, "load_unit": t.load_unit, "stack_slab": None}


def ruled_out(ctx: Context, exercise_id: UUID) -> dict[str, Any] | None:
    """What stands in the target's place when the user's pain now rules an exercise out, else None. Also for one with no
    plan target, such as a swapped-in exercise that is counted in another way."""
    if ctx.blocked or exercise_id in ctx.allowed:
        return None
    return {"kind": "REC", "decision": "swap", "reasons": ["PAIN_SWAP"], "words": [
        "This exercise doesn't suit your pain right now: swap it."],
        "text": "doesn't suit your pain right now, so swap it", "effort": None, "based_on": []}


async def next_target(conn, user: UUID, ctx: Context, item: Any, planned: set[UUID], plan_session_id: UUID | None,
                      day: date, tz: str, before: UUID | None = None) -> dict[str, Any] | None:
    """The coach's next target for a planned exercise (item: a plan_exercises row joined with its exercise), or None when
    today allows none (blocked, or the user's pain now rules the exercise out)."""
    if ctx.blocked:
        return None
    if out := ruled_out(ctx, item["exercise_id"]):
        return out
    history, based_on, unit = await _history(conn, user, item["exercise_id"], planned, plan_session_id, day, tz, before)
    plan = training.Target(
        load_type=item["load_type"], sets=item["sets"], rep_low=item["rep_low"], rep_high=item["rep_high"],
        target_rir=item["target_rir"], target_seconds=item["target_seconds"], load_mode=item["load_mode"],
        implements=item["implement_count"] or 1, load_unit=unit,
        increment_kg=float(item["load_increment_kg"]) if item["load_increment_kg"] is not None else None)
    p, faced = training.logged_target(plan, history, ctx.level, ctx.in_deficit)
    p = training.held_target(p, faced, history[-1] if history else None, readiness=ctx.readiness, cautious=ctx.cautious)
    t = p.next_target
    shown_sets = None
    if t.set_loads is not None:
        shown_sets = [round(x / training.KG_PER_LB, 1) if t.load_unit == "lb" else x for x in t.set_loads]
    out = {"kind": "REC", "decision": p.decision.value, "reasons": list(p.reason_codes),
           "words": reason_words(p.reason_codes, t.load_type, t.load_mode is not None, ctx.readiness is not Readiness.GREEN,
                                 bool(history) and training.topped(t, history[-1])),
           "sets": t.sets, "rep_low": t.rep_low, "rep_high": t.rep_high, "target_seconds": t.target_seconds,
           "target_rir": t.target_rir, **_shown(t), "set_loads": shown_sets, "based_on": [str(i) for i in based_on]}
    return {**out, "text": coach_note.target(out, hands=t.implements, per_side=item["library_key"] in planner.PER_SIDE),
            "effort": coach_note.effort(out)}


# ---------- the review of a finished session ----------
PAUSED_TEXT = coach_note.NO_NEXT        # a hold, a clearance, pregnancy or an incomplete profile: never a guessed cause


async def review(conn, user: UUID, session_id: UUID, tz: str, today: date) -> tuple[dict[str, Any], list[UUID]]:
    """The review of a finished session and the sets and cardio it rests on: per exercise the sets done against the plan, the volume
    (kg × reps; slab sets are counted apart, never as kg), the reps left against the target, pain and swaps, and the next
    targets as /today would give them now (none while the plan screen blocks)."""
    ws = await conn.fetchrow("SELECT plan_session_id FROM workout_sessions WHERE id = $1", session_id)
    exercises = await conn.fetch(
        "SELECT se.id, se.plan_exercise_id, se.substitution_reason, old.name AS replaced, pe.sets, pe.rep_low, pe.rep_high, "
        "pe.target_seconds, pe.target_rir, e.id AS exercise_id, e.name, e.library_key, e.load_type, e.load_mode, e.implement_count, "
        "e.load_increment_kg FROM session_exercises se JOIN exercises e ON e.id = se.exercise_id "
        "LEFT JOIN plan_exercises pe ON pe.id = se.plan_exercise_id "
        "LEFT JOIN session_exercises os ON os.id = se.supersedes_id LEFT JOIN exercises old ON old.id = os.exercise_id "
        "WHERE se.session_id = $1 AND se.voided_at IS NULL ORDER BY se.position, se.recorded_at", session_id)
    ctx = await context(conn, user, today)
    planned = {e["exercise_id"] for e in exercises}
    out, based_on, total_kg, total_sets = [], [], 0.0, 0
    for e in exercises:
        sets = await conn.fetch("SELECT * FROM exercise_sets WHERE session_exercise_id = $1 AND voided_at IS NULL "
                                "ORDER BY set_index", e["id"])
        work = [s for s in sets if not s["is_warmup"] and s["completed"]]
        if not sets:
            continue
        based_on += [s["id"] for s in sets]
        kg = sum(float(s["load_kg"]) * (s["reps"] or 0) for s in work if s["load_kg"] is not None and s["load_unit"] != "slab")
        rirs = [s["rir"] for s in work if s["rir"] is not None]
        effort = None
        if rirs and e["target_rir"] is not None:
            left = round(sum(rirs) / len(rirs))
            effort = {"reps_left": left, "target": e["target_rir"],
                      "words": (f"You stopped with about {left} reps left; aim for about {e['target_rir']}."
                                if abs(left - e["target_rir"]) >= 1 else "Your effort was on target.")}
        total_kg += kg
        total_sets += len(work)
        out.append({
            "name": e["name"], "sets_done": len(work), "sets_planned": e["sets"],
            "volume_kg": round(kg, 1), "slab_sets": sum(1 for s in work if s["load_unit"] == "slab"),
            "reps_left_logged": bool(work) and len(rirs) == len(work), "effort": effort,
            "pain": [{"set_index": s["set_index"], "score": s["pain_score"], "region": s["pain_region"]}
                     for s in sets if s["pain_score"] is not None],
            "swap": ({"replaced": e["replaced"], "reason": e["substitution_reason"]} if e["replaced"] else None),
            "added": e["plan_exercise_id"] is None and e["replaced"] is None,
            "next": (await next_target(conn, user, ctx, e, planned, ws["plan_session_id"], today, tz)
                     if e["plan_exercise_id"] else None)})
    cardio = await conn.fetch("SELECT id, modality, duration_min, intensity FROM cardio_sessions WHERE workout_session_id = $1 "
                              "AND voided_at IS NULL ORDER BY started_at, id", session_id)
    based_on += [c["id"] for c in cardio]
    payload = {"session_id": str(session_id), "sets": total_sets, "volume_kg": round(total_kg, 1), "exercises": out,
               "cardio": [{"modality": c["modality"], "minutes": float(c["duration_min"]), "intensity": c["intensity"]}
                          for c in cardio],
               "cardio_minutes": round(sum(float(c["duration_min"]) for c in cardio), 1),
               "paused": ctx.blocked, "words": [PAUSED_TEXT] if ctx.blocked else []}
    return payload, based_on


def shown_review(payload: dict[str, Any], blocked: bool) -> dict[str, Any]:
    """A stored review as it may be shown now: once the plan screen blocks, its targets for next time are hidden."""
    if not blocked:
        return payload
    return {**payload, "paused": True, "words": [PAUSED_TEXT],
            "exercises": [{**x, "next": None} for x in payload.get("exercises", [])]}


async def blocked_now(conn, user: UUID) -> bool:
    r = await _read_plan(conn, user)
    return r.facts is None or r.facts.blocked is not None
