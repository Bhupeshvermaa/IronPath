"""S4: deterministic SQL retrieval recipes (spec §1C). Runs as coach_engine under RLS.

Every packet carries the core (profile, goal, holds, constraints, diet rules for today,
active targets, last 3 decisions); intents add their own recipe. Missing data is listed in
`unknowns`, never invented.

Supportive nutrition mode (spec §1B disordered-eating signals) hides calorie targets: the active
nutrition target, the BMR/TDEE estimates and the numbers of past nutrition changes stay out of the
packet, so the model has no figure to repeat (S8 check 13 rejects one anyway). The calorie floor
guard is still computed: it is server-side only.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from uuid import UUID

import asyncpg

from ..domain.diet import PATTERN_EXCLUDES, rule_foods
from ..domain.energy import RULES as ENERGY_RULES
from .packet import Packet


def _age(birth: date, today: date) -> int:
    return today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))


def supportive_past_decisions(decisions: Any) -> Any:
    """A past event's decisions without the nutrition domain's proposed changes (kcal deltas)."""
    if not isinstance(decisions, list):
        return decisions
    return [{**d, "proposed_changes": []} if isinstance(d, dict) and d.get("domain") == "nutrition" else d
            for d in decisions]


async def build_packet(conn: asyncpg.Connection, user_id: UUID, intents: list[str], today: date,
                       entering_supportive: bool = False) -> Packet:
    """entering_supportive: this turn carries a disordered-eating signal, so S9 will switch the user
    to supportive mode; the packet is built as if it already were."""
    u = await conn.fetchrow("SELECT birth_date, nutrition_mode FROM users WHERE id = $1", user_id)
    supportive = entering_supportive or u["nutrition_mode"] == "supportive"
    profile = {r["attribute"]: r for r in await conn.fetch(
        "SELECT id, attribute, value, recorded_at FROM profile_current WHERE user_id = $1", user_id)}
    pkt = Packet(
        user={"age": _age(u["birth_date"], today),
              "sex_for_energy": profile["sex_for_energy"]["value"] if "sex_for_energy" in profile else None,
              "experience": profile["experience_level"]["value"] if "experience_level" in profile else None,
              "local_date": today.isoformat(), "nutrition_mode": "supportive" if supportive else u["nutrition_mode"]},
        intents=intents, safety={"level": "none", "flags": [], "holds": []},
    )
    for key in ("height_cm", "equipment", "training_location", "training_days", "who_cooks"):
        if key in profile:
            r = profile[key]
            pkt.add("FACT", r["id"], key, r["value"], as_of=r["recorded_at"].date().isoformat())
        elif key == "height_cm":
            pkt.unknowns.append("height_cm")

    goal = await conn.fetchrow(
        "SELECT id, goal_type, started_on FROM goals WHERE user_id = $1 AND voided_at IS NULL AND status = 'active' "
        "ORDER BY priority LIMIT 1", user_id)
    if goal:
        pkt.add("FACT", goal["id"], "goal", goal["goal_type"], as_of=goal["started_on"].isoformat())
    else:
        pkt.unknowns.append("goal")

    for r in await conn.fetch(
            "SELECT id, constraint_type, body_region, provoking_movements, status, recorded_at "
            "FROM health_constraints WHERE user_id = $1 AND voided_at IS NULL AND status <> 'resolved'", user_id):
        pkt.add("FACT", r["id"], "constraint",
                {"type": r["constraint_type"], "region": r["body_region"], "provoking": r["provoking_movements"]},
                status=r["status"], as_of=r["recorded_at"].date().isoformat())

    holds = await conn.fetch(
        "SELECT id, pattern, restriction, reason_code FROM movement_restrictions "
        "WHERE user_id = $1 AND status = 'active'", user_id)
    for r in holds:
        a = pkt.add("REC", r["id"], "restriction", {"pattern": r["pattern"] or "all", "restriction": r["restriction"]})
        if r["restriction"] == "safety_hold":
            pkt.safety["holds"].append(a)

    weekday = today.isoweekday()
    excluded, diet_patterns = set(), set()
    for r in await conn.fetch(
            "SELECT id, rule_type, value, strictness FROM diet_rules "
            "WHERE user_id = $1 AND voided_at IS NULL AND active", user_id):
        v = r["value"] if isinstance(r["value"], dict) else {}
        applies = r["rule_type"] != "weekday_pattern" or weekday in v.get("weekdays", [])
        if not applies:
            continue
        pkt.add("FACT", r["id"], "diet_rule", v, rule_type=r["rule_type"], strictness=r["strictness"])
        if r["rule_type"] in ("exclude_food", "allergy", "intolerance"):
            excluded.update(rule_foods(v))
        if v.get("pattern") in PATTERN_EXCLUDES:
            diet_patterns.add(v["pattern"])
    pkt.guards.update(excluded_foods=excluded, diet_patterns=diet_patterns)

    tgt = await conn.fetchrow(
        "SELECT id, kcal, protein_g, fat_g, carbs_g, valid_from FROM nutrition_targets "
        "WHERE user_id = $1 AND status = 'active'", user_id)
    if tgt and not supportive:
        pkt.add("REC", tgt["id"], "nutrition_target",
                {"kcal": tgt["kcal"], "protein_g": tgt["protein_g"], "fat_g": tgt["fat_g"], "carbs_g": tgt["carbs_g"]},
                status="active", since=tgt["valid_from"].isoformat() if tgt["valid_from"] else None)

    # Calorie floor (spec §1B †): the higher of the BMR estimate and the sex-based floor. The sex
    # floor applies on its own when there is no BMR estimate; an unknown sex uses the undisclosed one.
    floors = ENERGY_RULES["floor_kcal"]
    sex = pkt.user.get("sex_for_energy")
    pkt.guards["kcal_floor"] = float(floors.get(sex if isinstance(sex, str) else "undisclosed", floors["undisclosed"]))
    for r in await conn.fetch(
            "SELECT id, estimate_type, value, low, high, unit, method, computed_at FROM estimates "
            "WHERE user_id = $1 AND superseded_by IS NULL AND estimate_type IN ('bmr','tdee_formula','tdee_adaptive') "
            "ORDER BY computed_at DESC", user_id):
        if not supportive:
            pkt.add("EST", r["id"], r["estimate_type"], float(r["value"]), low=float(r["low"]), high=float(r["high"]),
                    method=r["method"], as_of=r["computed_at"].date().isoformat())
        if r["estimate_type"] == "bmr":
            pkt.guards["kcal_floor"] = max(pkt.guards["kcal_floor"], float(r["value"]))

    for r in await conn.fetch(
            "SELECT id, occurred_at, primary_decision, domain_decisions FROM coaching_events "
            "WHERE user_id = $1 ORDER BY occurred_at DESC LIMIT 3", user_id):
        past = supportive_past_decisions(r["domain_decisions"]) if supportive else r["domain_decisions"]
        pkt.add("REC", r["id"], "past_decision", past, as_of=r["occurred_at"].date().isoformat())

    plan_session = await conn.fetchrow(
        "SELECT ps.id, ps.name, ps.est_minutes FROM plan_sessions ps JOIN workout_plans wp ON wp.id = ps.plan_id "
        "WHERE wp.user_id = $1 AND wp.status = 'active' AND ps.day_of_week = $2", user_id, weekday)
    if plan_session:
        pkt.add("REC", plan_session["id"], "planned_session", plan_session["name"], **{"for": today.isoformat()})

    if {"recovery_check", "log_workout", "review_workout"} & set(intents):
        await _recovery(conn, pkt, user_id, today)
    if {"log_meal", "nutrition_question"} & set(intents):
        await _food_today(conn, pkt, user_id, today)
    if "progress_question" in intents:
        await _weights(conn, pkt, user_id, today, weeks=8)
    return pkt


async def _recovery(conn, pkt: Packet, user_id: UUID, today: date) -> None:
    # Symptom free text stays encrypted and is never sent to the model in v0.9 (spec §1A).
    rows = await conn.fetch(
        "SELECT id, local_date, sleep_hours, sleep_quality, sleep_fragmented, energy, stress FROM recovery_logs "
        "WHERE user_id = $1 AND voided_at IS NULL AND local_date >= $2 ORDER BY local_date DESC", user_id,
        today - timedelta(days=7))
    for r in rows:
        value = {k: (float(r[k]) if k == "sleep_hours" else r[k])
                 for k in ("sleep_hours", "energy", "stress", "sleep_quality") if r[k] is not None}
        pkt.add("FACT", r["id"], "recovery_log", value, as_of=r["local_date"].isoformat(),
                fragmented=r["sleep_fragmented"])
    if not any(r["local_date"] == today for r in rows):
        pkt.unknowns.append("sleep_today")
    for r in await conn.fetch(
            "SELECT id, body_region, kind, intensity, reported_at FROM symptom_reports "
            "WHERE user_id = $1 AND voided_at IS NULL AND reported_at >= $2 ORDER BY reported_at DESC",
            user_id, today - timedelta(days=7)):
        pkt.add("FACT", r["id"], "symptom", {"region": r["body_region"], "kind": r["kind"], "intensity": r["intensity"]},
                as_of=r["reported_at"].date().isoformat())


async def _food_today(conn, pkt: Packet, user_id: UUID, today: date) -> None:
    for r in await conn.fetch(
            "SELECT id, meal_slot, raw_text FROM food_logs WHERE user_id = $1 AND voided_at IS NULL "
            "AND local_date = $2 ORDER BY eaten_at", user_id, today):
        pkt.add("FACT", r["id"], "meal", r["raw_text"], meal_slot=r["meal_slot"])


async def _weights(conn, pkt: Packet, user_id: UUID, today: date, weeks: int) -> None:
    for r in await conn.fetch(
            "SELECT id, value, series, local_date FROM measurements WHERE user_id = $1 AND voided_at IS NULL "
            "AND metric = 'body_weight' AND local_date >= $2 ORDER BY series, local_date",
            user_id, today - timedelta(weeks=weeks)):
        pkt.add("FACT", r["id"], "body_weight", float(r["value"]), unit="kg", series=r["series"],
                as_of=r["local_date"].isoformat())


async def weight_points(conn, user_id: UUID, today: date, days: int = 21) -> dict[str, list[tuple[date, float]]]:
    out: dict[str, list[tuple[date, float]]] = {}
    for r in await conn.fetch(
            "SELECT value, series, local_date FROM measurements WHERE user_id = $1 AND voided_at IS NULL "
            "AND metric = 'body_weight' AND local_date >= $2 ORDER BY local_date", user_id, today - timedelta(days=days)):
        out.setdefault(r["series"], []).append((r["local_date"], float(r["value"])))
    return out


async def today_recovery(conn, user_id: UUID, today: date) -> dict[str, Any]:
    r = await conn.fetchrow(
        "SELECT sleep_hours, sleep_fragmented, energy, stress FROM recovery_logs WHERE user_id = $1 "
        "AND voided_at IS NULL AND local_date = $2 ORDER BY recorded_at DESC LIMIT 1", user_id, today)
    sore = await conn.fetchval(
        "SELECT max(intensity) FROM symptom_reports WHERE user_id = $1 AND voided_at IS NULL AND kind = 'doms' "
        "AND reported_at::date = $2", user_id, today)
    return {**(dict(r) if r else {}), "max_soreness": sore}
