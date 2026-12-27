"""The facts a started target rests on, read one way for the plan screen (api/plan_routes.py), for chat (retrieve.py) and for
"based on" (GET /memory/items), so the three never disagree about what may be shown (decided 22 Dec 2026)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal
from uuid import UUID

import asyncpg

from ..config import doctor_step
from ..domain import health
from ..domain.assessment import Facts, still_fits
from ..domain.energy import RULES as ENERGY_RULES
from ..domain.foods import MEDICAL_CONSTRAINTS

ENERGY_ESTIMATES = ("bmr", "tdee_formula", "tdee_adaptive")


def _age(birth: date, today: date) -> int:
    return today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))


# The schemas in profile_attributes (0009, 0015) for the attributes onboarding's food stage writes. Chat
# (record_extracted_fact) does not check them yet, so readers drop a value outside them.
FOOD_PROFILE_VALUES = {"who_cooks": {"self", "family_or_cook", "mess_or_tiffin", "order_in"},
                       "food_budget": {"low", "medium", "high"}}


def profile_value_ok(attribute: str, value: Any) -> bool:
    if attribute in FOOD_PROFILE_VALUES:
        return value in FOOD_PROFILE_VALUES[attribute]
    if attribute == "meal_frequency":
        return type(value) is int and 1 <= value <= 8
    if attribute == "parq_answers":
        return health.parq_ok(value)
    if attribute == "occupation_activity":
        return isinstance(value, str) and value in ENERGY_RULES["occupation_pal"]
    if attribute == "avg_steps":
        return type(value) is int and 0 <= value <= 60000
    return True


@dataclass
class PlanFacts:
    onboarding_stage: int
    facts: Facts | None                       # None when something is missing
    missing: list[str]
    answers: dict[str, Any]                   # stage 6's own two answers: the profile rows, or None
    supportive: bool                          # known also when a fact is missing
    used: list[UUID] = field(default_factory=list)      # the rows the figures rest on


async def read_facts(conn: asyncpg.Connection, user: UUID) -> PlanFacts | None:
    """None: no such user."""
    u = await conn.fetchrow("SELECT birth_date, onboarding_stage, nutrition_mode = 'supportive' AS supportive, "
                            "(now() AT TIME ZONE timezone)::date AS today FROM users WHERE id = $1", user)
    if u is None:
        return None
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
    ok = {"goal": goal is not None and goal["goal_type"] in ENERGY_RULES["protein_g_per_kg"],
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
    out = PlanFacts(u["onboarding_stage"], None, sorted(k for k, good in ok.items() if not good), shown, u["supportive"])
    if out.missing:
        return out
    kinds = {c["constraint_type"] for c in constraints}
    out.facts = Facts(
        goal_type=goal["goal_type"], weight_kg=float(weight["value"]), height_cm=float(profile["height_cm"]["value"]),
        age=_age(u["birth_date"], u["today"]), sex_for_energy=profile["sex_for_energy"]["value"],
        occupation_activity=profile["occupation_activity"]["value"], avg_steps=steps["value"] if steps else None,
        training_days=profile["training_days"]["value"], medical=frozenset(kinds - {"parq_positive"}),
        parq_yes=any(profile["parq_answers"]["value"].values()), clearance_pending="parq_positive" in kinds and doctor_step(),
        supportive=u["supportive"])
    out.used = [goal["id"], weight["id"], *(profile[k]["id"] for k in checks), *([steps["id"]] if steps else [])]
    if out.facts.supportive or out.facts.clearance_pending or out.facts.medical:
        out.used += [c["id"] for c in constraints]
    return out


Shown = Literal["all", "calories_only", "none"]


def shown_part(r: PlanFacts, kcal: int, payload: dict[str, Any] | None) -> Shown:
    """How much of a started target may be shown on today's facts (assessment.still_fits). payload: its recommendation's,
    None when it has none, and then nothing says which limits it was made under."""
    if payload is None:
        return "none"
    return {"yes": "all", "calories_only": "calories_only", "no": "none"}[still_fits(r.facts, kcal, payload["max_deficit"])]


async def started_target(conn: asyncpg.Connection, user: UUID) -> tuple[asyncpg.Record, Shown] | None:
    """The started nutrition target and how much of it may be shown, or None when none was started."""
    t = await conn.fetchrow(
        "SELECT t.id, t.kcal, t.protein_g, t.fat_g, t.carbs_g, t.valid_from, r.payload FROM nutrition_targets t "
        "LEFT JOIN recommendations r ON r.nutrition_target_id = t.id WHERE t.user_id = $1 AND t.status = 'active'", user)
    return t and (t, shown_part(await read_facts(conn, user), t["kcal"], t["payload"]))


def without_macros(rationale: str) -> str:
    return rationale.split(" Protein is ")[0]
