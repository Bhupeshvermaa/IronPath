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

from ..config import doctor_step
from ..domain import foods, health, meals, supplements
from ..domain.diet import PATTERN_EXCLUDES, rule_foods
from ..domain.energy import RULES as ENERGY_RULES
from .packet import Packet
from .plan_facts import ENERGY_ESTIMATES, _age, profile_value_ok, started_target


def supportive_past_decisions(decisions: Any) -> Any:
    """A past event's decisions without the nutrition domain's proposed changes (kcal deltas)."""
    if not isinstance(decisions, list):
        return decisions
    return [{**d, "proposed_changes": []} if isinstance(d, dict) and d.get("domain") == "nutrition" else d
            for d in decisions]


async def build_packet(conn: asyncpg.Connection, user_id: UUID, intents: list[str], today: date,
                       entering_supportive: bool = False, text: str = "") -> Packet:
    """entering_supportive: this turn carries a disordered-eating signal, so S9 will switch the user
    to supportive mode; the packet is built as if it already were.
    text: the user's message, used only to find the foods it names."""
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
    for key in ("height_cm", "equipment", "training_location", "training_days", "who_cooks", "meal_frequency",
                "food_budget"):
        if key == "meal_frequency" and supportive:
            continue                          # "regular meals and snacks" in this mode, whatever the usual count
        if key in profile and not profile_value_ok(key, profile[key]["value"]):
            continue                          # a chat value outside its schema (0009, 0015) never reaches S7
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

    constraints = await conn.fetch(
            "SELECT id, constraint_type, body_region, provoking_movements, status, recorded_at "
            "FROM health_constraints WHERE user_id = $1 AND voided_at IS NULL AND status <> 'resolved'", user_id)
    if not doctor_step():                                      # prompt rule 20 would hold back what S6 no longer does
        constraints = [r for r in constraints if r["constraint_type"] != "parq_positive"]
    # a PAR-Q+ yes not yet cleared by a doctor: S6 adds no training or cardio (decide.CLEARANCE_REASON)
    pkt.guards["clearance_pending"] = any(r["constraint_type"] == "parq_positive" for r in constraints)
    pkt.guards["pregnant"] = any(r["constraint_type"] == "pregnancy" for r in constraints)     # S6: PREGNANCY_REVIEW
    parq = profile.get("parq_answers")
    if pkt.guards["clearance_pending"] and parq and health.parq_ok(parq["value"]) and any(parq["value"].values()):
        # which PAR-Q+ questions were answered yes, while a doctor's clearance is pending (prompt rule 20)
        pkt.add("FACT", parq["id"], "health_screen_yes", sorted(k for k, v in parq["value"].items() if v is True),
                as_of=parq["recorded_at"].date().isoformat())
    for r in constraints:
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
    excluded, allergies, diet_patterns, disliked = set(), set(), set(), set()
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
            if r["rule_type"] != "exclude_food" or r["strictness"] == "medical":
                allergies.update(rule_foods(v))
        elif r["rule_type"] == "dislike":
            disliked.update(rule_foods(v))
        if v.get("pattern") in PATTERN_EXCLUDES:
            diet_patterns.add(v["pattern"])
    pkt.guards.update(excluded_foods=excluded, allergies=allergies, diet_patterns=diet_patterns)

    # The started target as the plan screen shows it: after a health change calories alone, or nothing (decided 22 Dec).
    started = None if supportive else await started_target(conn, user_id)
    hidden = False
    if started:
        tgt, part = started
        hidden = part == "none"
        if part != "all":
            pkt.user["targets_hidden"] = "all" if hidden else "macros"            # prompt rule 15, S8 check 21
        if hidden:
            pkt.guards["hidden_kcal"] = {float(tgt["kcal"])}
        else:
            pkt.add("REC", tgt["id"], "nutrition_target",
                    {k: tgt[k] for k in (("kcal", "protein_g", "fat_g", "carbs_g") if part == "all" else ("kcal",))
                     if tgt[k] is not None},   # 0023
                    status="active", since=tgt["valid_from"].isoformat() if tgt["valid_from"] else None)

    # Calorie floor (spec §1B †): the higher of the BMR estimate and the sex-based floor. The sex
    # floor applies on its own when there is no BMR estimate; an unknown sex uses the undisclosed one.
    floors = ENERGY_RULES["floor_kcal"]
    sex = pkt.user.get("sex_for_energy")
    pkt.guards["kcal_floor"] = float(floors.get(sex if isinstance(sex, str) else "undisclosed", floors["undisclosed"]))
    for r in await conn.fetch(
            "SELECT id, estimate_type, value, low, high, unit, method, computed_at FROM estimates "
            "WHERE user_id = $1 AND superseded_by IS NULL AND estimate_type = ANY($2::text[]) "
            "ORDER BY computed_at DESC", user_id, list(ENERGY_ESTIMATES)):
        if hidden:
            pkt.guards["hidden_kcal"].add(float(r["value"]))
        elif not supportive:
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
    if plan_session and not any(r["constraint_type"] == "pregnancy" for r in constraints):   # no plan then (domain/plan.py)
        pkt.add("REC", plan_session["id"], "planned_session", plan_session["name"], **{"for": today.isoformat()})

    if {"recovery_check", "log_workout", "review_workout"} & set(intents):
        await _recovery(conn, pkt, user_id, today)
    if {"log_meal", "nutrition_question"} & set(intents):
        await _food_today(conn, pkt, user_id, today)
        if not supportive:                    # no food figures at all in supportive mode (S8 check 13)
            medical = any(i["type"] == "constraint" and i["value"]["type"] in foods.MEDICAL_CONSTRAINTS for i in pkt.items)
            await _food_reference(conn, pkt, text, diet_patterns, excluded | disliked, bool(allergies),
                                  suggest="nutrition_question" in intents and not medical)
    if "progress_question" in intents:
        await _weights(conn, pkt, user_id, today, weeks=8)
    if "supplement_question" in intents:
        await _supplements(conn, pkt, user_id, supportive)
    return pkt


async def _supplements(conn, pkt: Packet, user_id: UUID, supportive: bool) -> None:
    """Spec §1A supplement_question: supplement facts with doses, and declined ones (not raised again).
    Medication flags are constraints, which every packet carries. timing holds how often for a dose the form
    wrote (daily, weekly, monthly ...). In supportive mode a laxative, diuretic or weight-control product
    (supplements.WEIGHT_CONTROL, †) is left out: the coach does not discuss it there."""
    for r in await conn.fetch(
            "SELECT id, product_name, compound, dose_amount, dose_unit, elemental_amount, elemental_unit, timing, "
            "status, label_verified, recorded_at FROM supplements WHERE user_id = $1 AND voided_at IS NULL "
            "ORDER BY recorded_at, id", user_id):
        if supportive and supplements.weight_control(r["product_name"], r["compound"]):
            continue
        num = (lambda x: float(x) if x is not None else None)
        pkt.add("FACT", r["id"], "supplement",
                {"product_name": r["product_name"], "compound": r["compound"], "dose_amount": num(r["dose_amount"]),
                 "dose_unit": r["dose_unit"], "elemental_amount": num(r["elemental_amount"]),
                 "elemental_unit": r["elemental_unit"], "timing": r["timing"], "label_verified": r["label_verified"]},
                status=r["status"], as_of=r["recorded_at"].date().isoformat())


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
            "SELECT id, body_region, kind, intensity, quality, provoking_movements, reported_at FROM symptom_reports "
            "WHERE user_id = $1 AND voided_at IS NULL AND reported_at >= $2 ORDER BY reported_at DESC",
            user_id, today - timedelta(days=7)):
        pkt.add("FACT", r["id"], "symptom", {"region": r["body_region"], "kind": r["kind"], "intensity": r["intensity"],
                                            **({"quality": r["quality"]} if r["quality"] else {}),
                                            **({"movements": list(r["provoking_movements"])}
                                               if r["provoking_movements"] else {})},
                as_of=r["reported_at"].date().isoformat())


async def _food_today(conn, pkt: Packet, user_id: UUID, today: date) -> None:
    rows = await conn.fetch(
            "SELECT id, meal_slot, raw_text FROM food_logs WHERE user_id = $1 AND voided_at IS NULL "
            "AND local_date = $2 ORDER BY eaten_at", user_id, today)
    phone = await meal_foods(conn, [r["id"] for r in rows], names_only=pkt.user["nutrition_mode"] == "supportive")
    for r in rows:
        pkt.add("FACT", r["id"], "meal", phone.get(r["id"], r["raw_text"]), meal_slot=r["meal_slot"])


async def meal_foods(conn, meal_ids: list[UUID], names_only: bool = False) -> dict[UUID, str]:
    """What a meal logged on the phone was, in words (meals.in_words), for chat's packet and GET /memory/items. Only the
    plain columns are read: food_name_enc and notes_enc never leave the meal routes. Chat's meals have no foods and are
    not in the answer. A removed meal still says what it was."""
    out: dict[UUID, list[Any]] = {}
    for r in await conn.fetch(
            "SELECT i.food_log_id, i.food_name, i.quantity, i.unit, i.quantity_provenance, f.household_units "
            "FROM food_log_items i JOIN food_logs l ON l.id = i.food_log_id LEFT JOIN foods f ON f.id = i.food_id "
            "WHERE i.food_log_id = ANY($1::uuid[]) AND (i.voided_at IS NULL OR l.voided_at IS NOT NULL) "
            "ORDER BY i.position, i.id", meal_ids):
        out.setdefault(r["food_log_id"], []).append(r)
    return {k: meals.in_words(v, names_only) for k, v in out.items()}


async def _food_reference(conn, pkt: Packet, text: str, patterns: set[str], excluded: set[str], food_allergy: bool,
                          suggest: bool) -> None:
    rows = [dict(r) for r in await conn.fetch(
        "SELECT id, name, aliases, category, kind, state, food_groups, contains, per_100g, household_units, note "
        "FROM foods WHERE source <> 'custom' ORDER BY name")]
    for r in foods.for_packet(rows, text, patterns, excluded, food_allergy, suggest):
        pkt.add_food(r["id"], foods.packet_value(r))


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
    """The newest current value of each, from every entry of the day: "energy 4" told later never hides a short night.
    <name>_id is the row it came from."""
    newest = ", ".join(f"(array_agg({v} ORDER BY recorded_at DESC, id DESC) FILTER (WHERE {c} IS NOT NULL))[1] AS {name}"
                       for c in ("sleep_hours", "sleep_quality", "sleep_fragmented", "energy", "stress")
                       for v, name in ((c, c), ("id", f"{c}_id")))
    r = await conn.fetchrow(f"SELECT {newest} FROM recovery_logs WHERE user_id = $1 AND voided_at IS NULL AND local_date = $2",
                            user_id, today)
    sore = await conn.fetchrow(
        "SELECT id, intensity FROM symptom_reports WHERE user_id = $1 AND voided_at IS NULL AND kind = 'doms' AND intensity IS NOT NULL "
        "AND (reported_at AT TIME ZONE (SELECT timezone FROM users WHERE id = $1))::date = $2 "
        "ORDER BY intensity DESC, reported_at DESC, id DESC LIMIT 1", user_id, today)
    return {**dict(r), "max_soreness": sore and sore["intensity"], "max_soreness_id": sore and sore["id"]}
