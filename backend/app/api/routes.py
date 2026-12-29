"""HTTP routes (spec §3 API additions). Each route runs in a user-scoped transaction."""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import date, datetime, time, timezone
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

import asyncpg
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StringConstraints, model_validator

from ..auth import token_hash
from ..db import user_tx
from ..config import doctor_step
from ..domain import coach_note, diet, eating, health, library, meals, progress, recovery, safety, supplements
from ..domain.types import Readiness
from .auth_routes import NO_USER, bearer
from ..lock import LockBusy
from ..pipeline.orchestrator import Deps, RetryExtractionFailed, emit_error, error_status_emitted, run_chat_turn
from ..pipeline.chat_read import readable
from ..pipeline.plan_facts import ENERGY_ESTIMATES, Shown, profile_value_ok, started_target, without_macros
from ..pipeline.retrieve import meal_foods, today_recovery, weight_points
from ..pipeline.stages import active_pain, pain_referrals

log = logging.getLogger("ironpath")
router = APIRouter(prefix="/api/v1")

# Facts a user may correct or undo from the UI.
CORRECTABLE = {"measurements", "recovery_logs", "symptom_reports", "cardio_sessions", "food_logs",
               "food_log_items", "exercise_sets", "session_exercises", "supplements", "saved_meals"}
ENVELOPE = {"id", "provenance", "capture_method", "source_message_id", "source_span", "lineage_id",
            "supersedes_id", "voided_at", "recorded_at"}


def deps(request: Request) -> Deps:
    return request.app.state.deps


async def current_user(request: Request, authorization: str | None = Header(default=None),
                       x_user_id: str | None = Header(default=None)) -> UUID:
    """The user behind a live bearer session (POST /api/v1/auth/login or /auth/signup).
    X-User-Id is accepted only with IRONPATH_DEV_AUTH=1, which production refuses to start with."""
    token = bearer(authorization)
    if token:
        async with user_tx(request.app.state.deps.db.api, NO_USER) as conn:
            user = await conn.fetchval("SELECT auth_session_user($1)", token_hash(token))
        if user is None:
            raise HTTPException(401, "session expired or signed out", headers={"WWW-Authenticate": "Bearer"})
        return user
    if x_user_id and request.app.state.deps.settings.dev_auth:
        try:
            return UUID(x_user_id)
        except ValueError:
            raise HTTPException(401, "bad X-User-Id")
    raise HTTPException(401, "sign in required", headers={"WWW-Authenticate": "Bearer"})


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    idempotency_key: str = Field(min_length=8, max_length=100)


@router.get("/me")
async def me(user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    async with user_tx(d.db.api, user) as conn:
        u = await conn.fetchrow("SELECT id, email, timezone, onboarding_stage FROM users WHERE id = $1", user)
    if u is None:
        raise HTTPException(404)
    return {"user_id": str(u["id"]), "email": u["email"], "timezone": u["timezone"],
            "onboarding_stage": u["onboarding_stage"], "setup_done": setup_done(u["onboarding_stage"])}


@router.get("/coach/history")
async def history(limit: int = Query(20, ge=1, le=50), before: UUID | None = None,
                  user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """The user's chat, one page at a time, oldest first within the page. Pass `before` = the page's
    `next_before` to get the page before it; null means there is nothing older. Only what a reader is shown, as it may be
    read today (domain/chat_history.py): `hidden` with no text when it may not. No card and no recommendation: what they
    said then may no longer hold, and an open card is in GET /confirmations. key: the user message's own idempotency key."""
    async with user_tx(d.db.api, user) as conn:
        cursor = None
        if before is not None:
            cursor = await conn.fetchrow(
                "SELECT created_at, id FROM coaching_messages WHERE id = $1 AND user_id = $2", before, user)
            if cursor is None:
                raise HTTPException(404, "no such message")
        rows = await conn.fetch(
            "SELECT id, role, content, structured, idempotency_key, created_at FROM coaching_messages "
            "WHERE user_id = $1 AND ($2::timestamptz IS NULL OR (created_at, id) < ($2, $3)) "
            "ORDER BY created_at DESC, id DESC LIMIT $4",
            user, cursor and cursor["created_at"], cursor and cursor["id"], limit + 1)
        page = list(reversed(rows[:limit]))
        may = await readable(conn, user, [r["id"] for r in page if r["role"] == "user"],
                             [r["structured"] or {} for r in page if r["role"] != "user"])
        tz = await conn.fetchval("SELECT timezone FROM users WHERE id = $1", user)
    out = []
    for r in page:
        m: dict[str, Any] = {"id": str(r["id"]), "from": "user" if r["role"] == "user" else "coach", "created_at": r["created_at"].isoformat()}
        if r["role"] == "user":
            text = may.message(r["id"], r["content"])
            m |= {"key": r["idempotency_key"], "hidden": text is None, "text": text}
        else:
            reply = may.reply({**(r["structured"] or {}), "message_markdown": r["content"]})
            m |= {"event_id": reply.get("event_id"), "hidden": reply["hidden"], "text": None if reply["hidden"] else reply["message_markdown"],
                  "question": reply.get("question"), "receipts": [{"summary": x["summary"]} for x in reply["receipts"]],
                  "support": reply.get("support"), "relief": reply.get("relief")}
        out.append(m)
    return {"timezone": tz, "messages": out, "next_before": str(page[0]["id"]) if len(rows) > limit else None}


# ---------- Onboarding (spec §3 Screen 1): five stages, each saved on Next with PATCH /profile ----------
ONBOARDING_STAGES = 5


def setup_done(stage: int) -> bool:
    """Every step is answered (the plan may not be started yet). The app holds back Food and Coach until then; the API
    does not, because this guides the user and protects nothing (decided 29 Dec 2026)."""
    return stage >= ONBOARDING_STAGES


GoalType = Literal["fat_loss", "recomposition", "muscle_gain", "strength", "endurance", "general_fitness"]
SuccessChip = Literal["smaller_waist", "stronger", "more_energy", "better_fitness", "appearance"]


class GoalStage(BaseModel):
    """Stage 1. The spec's free-text "what success looks like" is not taken yet: it would reach the coach's
    packet without the S1 safety and eating-cue checks a chat message gets."""
    stage: Literal["goal"]
    primary_goal: GoalType
    secondary_goals: list[GoalType] = Field(default_factory=list, max_length=3)
    success: list[SuccessChip] = Field(default_factory=list, max_length=5)
    target_date: date | None = None

    @model_validator(mode="after")
    def _distinct(self) -> "GoalStage":
        if self.primary_goal in self.secondary_goals or len(set(self.secondary_goals)) != len(self.secondary_goals):
            raise ValueError("secondary goals must differ from the primary goal and from each other")
        if len(set(self.success)) != len(self.success):
            raise ValueError("success chips must not repeat")
        return self


class BodyStage(BaseModel):
    """Stage 2. Birth date is taken at signup (18+ check), so it is not asked again. Weight and waist are kg
    and cm. "Prefer not to say" is sex_for_energy = undisclosed. The weight and waist bounds only catch typos."""
    stage: Literal["body"]
    sex_for_energy: Literal["female", "male", "undisclosed"]
    height_cm: float = Field(ge=120, le=230)                 # profile_attributes.height_cm schema
    weight_kg: float = Field(ge=30, le=300)
    weighed: Literal["morning_before_food", "other"]
    waist_cm: float | None = Field(default=None, ge=40, le=200)


class TrainingStage(BaseModel):
    """Stage 3. Equipment is the home kit (asked for home or both; a gym has its own), in the exercise
    library's words (library.EQUIPMENT; the route checks them). Ticking nothing means bodyweight only.
    Current routine (free text) and other activity are not taken yet."""
    stage: Literal["training"]
    experience: Literal["beginner", "intermediate", "advanced"]
    training_days: int = Field(ge=1, le=7)                    # profile_attributes schemas
    session_minutes: int = Field(ge=10, le=180)
    training_location: Literal["gym", "home", "both"]
    equipment: list[str] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def _gym_has_its_own(self) -> "TrainingStage":
        if self.training_location == "gym" and self.equipment:
            raise ValueError("equipment is asked only for training at home")
        return self


# A short food name: letters, spaces, hyphens, apostrophes; at most four words ("kidney beans", "groundnut oil").
FoodName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=40,
                                            pattern=r"^[A-Za-z][A-Za-z'-]*(?: +[A-Za-z'-]+){0,3}$")]


DietPattern = Literal["vegetarian", "eggetarian", "vegan", "jain", "pescatarian", "non_vegetarian"]
Weekday = Annotated[int, Field(ge=1, le=7)]                  # ISO: Monday is 1 (diet._weekdays, retrieve's isoweekday)


class WeekdayRule(BaseModel):
    """"Vegetarian on Tue, Thu": a stricter pattern on some days, on top of the diet pattern."""
    pattern: DietPattern
    weekdays: list[Weekday] = Field(min_length=1, max_length=7)


# A product or compound name as printed: letters, digits and the marks labels use ("Vitamin D3 60K",
# "Omega-3", "Zinc + Magnesium", "MuscleBlaze Biozyme (Whey)").
SupplementText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=60,
                                                  pattern=r"^[A-Za-z0-9][A-Za-z0-9 '&+.,()/-]*$")]


class SupplementIn(BaseModel):
    """One supplement the user takes now, with the dose on its label (spec §1B: ask for the label dose) and how
    often they take it (stored in supplements.timing). The dose is per time taken: 60,000 IU vitamin D "monthly"
    and "daily" differ fifteen-fold against an upper limit, so how often is required. Elemental amounts are not
    asked (few people know them)."""
    product_name: SupplementText
    compound: SupplementText                                  # what it is: "whey protein", "magnesium glycinate"
    dose_amount: float = Field(gt=0, le=100000)               # 60,000 IU vitamin D is a common label dose
    dose_unit: Literal["g", "mg", "mcg", "IU", "ml", "capsule", "tablet", "scoop", "sachet", "drop"]
    how_often: Literal["daily", "twice_daily", "alternate_days", "weekly", "fortnightly", "monthly", "as_needed"]


class FoodStage(BaseModel):
    """Stage 4: diet pattern, allergies (asked yes or no, then the list) and foods excluded, then who cooks,
    meals per day and budget. Each food becomes its own diet_rules row in domain/diet.py's shape,
    {"food": name}, so chat can later offer to remove one (remove_diet_rule matches by containment). An
    allergy is strictness = medical (spec); an excluded food is strict. Weekday rules are weekday_pattern rows,
    {"pattern", "weekdays"}, one per pattern (the days of two rules for one pattern are merged). S4 applies one
    only on its days, alongside the diet pattern, so the stricter of the two wins: a weekday rule must therefore
    rule out something the diet pattern allows, and cannot cover every day. Who cooks, meals per day and budget
    are optional (the spec does not star them) and are profile facts in the profile_attributes schemas
    (0009, 0015); left out means skipped, so nothing is written and an earlier answer, from the form or
    from chat, stays. Supplements are the ones taken now (status taking), one row each, keyed by product
    name; a product the form names replaces the current row for it, from the form or from chat (a dose is not a
    restriction, so no Confirm), and one taken off the form is voided only if the form wrote it. Cuisine is not
    taken yet (no column for it)."""
    stage: Literal["food"]
    diet_pattern: DietPattern
    has_allergies: bool
    allergies: list[FoodName] = Field(default_factory=list, max_length=20)
    excluded_foods: list[FoodName] = Field(default_factory=list, max_length=20)
    who_cooks: Literal["self", "family_or_cook", "mess_or_tiffin", "order_in"] | None = None
    meals_per_day: int | None = Field(default=None, ge=1, le=8)            # profile_attributes.meal_frequency
    food_budget: Literal["low", "medium", "high"] | None = None
    weekday_rules: list[WeekdayRule] = Field(default_factory=list, max_length=7)
    supplements: list[SupplementIn] = Field(default_factory=list, max_length=15)

    @model_validator(mode="after")
    def _answered(self) -> "FoodStage":
        if self.has_allergies != bool(self.allergies):
            raise ValueError("list the allergies when has_allergies is true, and none when it is false")
        for pattern, days in self.weekday_days().items():
            if not diet.PATTERN_EXCLUDES[pattern] - diet.PATTERN_EXCLUDES[self.diet_pattern]:
                raise ValueError(f"{pattern} on some days adds nothing to a {self.diet_pattern} diet")
            if len(days) == 7:
                raise ValueError(f"{pattern} every day is a diet pattern, not a weekday rule")
        names = [_product_key(x.product_name) for x in self.supplements]
        if len(set(names)) != len(names):
            raise ValueError("each supplement once: put both doses of one product in chat")
        return self

    def weekday_days(self) -> dict[str, list[int]]:
        """Days per pattern, merged and sorted."""
        days: dict[str, set[int]] = {}
        for r in self.weekday_rules:
            days.setdefault(r.pattern, set()).update(r.weekdays)
        return {p: sorted(d) for p, d in sorted(days.items())}


def _needs_chat(names: list[str]) -> bool:
    """A name that reads as a disordered-eating cue ("starve myself", "no food tomorrow") or a red-flag symptom.
    Typed in chat, the same words would go through the eating gate (support card, supportive mode) or the
    safety gate; the form has neither, so it refuses them and sends the user to chat. Fail closed."""
    return any(any(c.live for c in eating.ed_cues(n))
               or any(not f.negated and f.subject == "self" for f in safety.s1_flags(n)) for n in names)


def _one_space(text: str) -> str:
    return " ".join(text.split())


def _supplement_value(x: SupplementIn) -> dict[str, Any]:
    """The stored columns, in the form _supplement_row reads them back. The dose is not rounded (0.0025 mg is a
    real B12 label dose); it is stored as the decimal the user typed, Decimal(str(x)), not the float's binary
    expansion."""
    return {"product_name": _one_space(x.product_name), "compound": _one_space(x.compound).lower(),
            "dose_amount": x.dose_amount, "dose_unit": x.dose_unit, "how_often": x.how_often}


def _supplement_row(r) -> dict[str, Any]:
    return {"product_name": r["product_name"], "compound": r["compound"],
            "dose_amount": float(r["dose_amount"]) if r["dose_amount"] is not None else None,
            "dose_unit": r["dose_unit"], "how_often": r["timing"]}


def _product_key(name: str) -> str:
    return _one_space(name).lower()


def _food_names(names: list[str]) -> list[str]:
    """Lower case, single spaces, each once, in the order given."""
    return list(dict.fromkeys(" ".join(n.lower().split()) for n in names))


PARQ_QUESTIONS, PARQ_ALSO, BODY_REGIONS = health.PARQ_QUESTIONS, health.PARQ_ALSO, health.BODY_REGIONS
SEVERE_PAIN_FROM = safety.SEVERE_PAIN_FROM    # † a red flag in chat (S1 or S2): the form sends it there


class ParqAnswers(BaseModel):
    """All seven answered, yes or no (spec: needed before a plan)."""
    heart_condition_or_high_bp: bool
    chest_pain: bool
    dizziness_or_fainting: bool
    other_chronic_condition: bool
    prescribed_medication: bool
    bone_joint_problem: bool
    supervised_activity_only: bool


class InjuryIn(BaseModel):
    """One injury or pain from the body map. No free text: a description would need S1 and encryption."""
    region: Literal[BODY_REGIONS]                                  # type: ignore[valid-type]
    kind: Literal["injury", "pain"]
    provoking_movements: list[str] = Field(default_factory=list, max_length=10)   # the library's movement patterns
    intensity: int = Field(ge=0, le=10)
    onset_date: date | None = None     # when it began, if the user says (counts toward the referral's 7 days)


class HealthStage(BaseModel):
    """Stage 5, which finishes onboarding: PAR-Q+ answers and injuries or pain (asked yes or no, then the
    list) are needed; typical sleep, stress and the photo and analytics consents can be skipped. Health-data
    consent was given at signup. Saved once: after it, PATCH /profile refuses (changes go through chat)."""
    stage: Literal["health"]
    parq: ParqAnswers
    has_injuries: bool
    injuries: list[InjuryIn] = Field(default_factory=list, max_length=10)
    # spec §1B: a pregnancy declared at onboarding means no deficit and a doctor's clearance. None: not asked
    # (the client asks unless sex_for_energy is male) or prefer not to say.
    pregnant: bool | None = None
    sleep_typical_hours: float | None = Field(default=None, ge=2, le=14)    # profile_attributes schemas (0009)
    stress_typical: int | None = Field(default=None, ge=1, le=5)
    progress_photos_consent: bool | None = None
    product_analytics_consent: bool | None = None

    @model_validator(mode="after")
    def _answered(self) -> "HealthStage":
        if self.has_injuries != bool(self.injuries):
            raise ValueError("list the injuries when has_injuries is true, and none when it is false")
        regions = [(i.region, i.kind) for i in self.injuries]
        if len(set(regions)) != len(regions):
            raise ValueError("each region and kind once")
        return self


OnboardingStage = Annotated[GoalStage | BodyStage | TrainingStage | FoodStage | HealthStage,
                            Field(discriminator="stage")]
STAGE_NUMBER = {"goal": 1, "body": 2, "training": 3, "food": 4, "health": 5}
FOOD_FACTS = {"who_cooks": "who_cooks", "meals_per_day": "meal_frequency", "food_budget": "food_budget"}  # field: attribute
WEIGHED_SERIES = {"morning_before_food": "morning_fasted", "other": "unspecified"}   # series never mix
ONBOARDING = {"context": "onboarding"}     # marks the onboarding weight and waist rows (measurements.conditions)


async def _save_profile_fact(conn, user: UUID, attribute: str, value: Any, today: date) -> None:
    """Sets one profile attribute as a form fact. The same value writes nothing; a new one voids the current
    fact and supersedes it; None voids it."""
    old = await conn.fetchrow("SELECT id, value FROM profile_current WHERE user_id = $1 AND attribute = $2",
                              user, attribute)
    if (old["value"] if old else None) == value:
        return
    if old and await conn.execute("UPDATE profile_facts SET voided_at = now() WHERE id = $1 AND voided_at IS NULL",
                                  old["id"]) != "UPDATE 1":
        raise HTTPException(409, "changed in chat at the same moment: send it again")   # not a 500
    if value is not None:
        await conn.execute(
            "INSERT INTO profile_facts (user_id, attribute, value, effective_from, capture_method, supersedes_id) "
            "VALUES ($1,$2,$3,$4,'form',$5)", user, attribute, value, today, old and old["id"])


async def _onboarding_measurement(conn, user: UUID, metric: str):
    return await conn.fetchrow(
        "SELECT id, value, unit, series, local_date FROM measurements WHERE user_id = $1 AND metric = $2 "
        "AND voided_at IS NULL AND conditions @> $3 ORDER BY recorded_at DESC LIMIT 1", user, metric, ONBOARDING)


async def _save_onboarding_measurement(conn, user: UUID, metric: str, value: float | None, unit: str,
                                       series: str | None, today: date) -> None:
    """Like _save_profile_fact, for the one weight or waist reading onboarding takes. Later readings (logger,
    chat) are separate rows and are never touched here."""
    old = await _onboarding_measurement(conn, user, metric)
    if old and value is not None and (float(old["value"]), old["series"]) == (round(value, 2), series):
        return
    if old:
        await conn.execute("UPDATE measurements SET voided_at = now() WHERE id = $1", old["id"])
    if value is not None:
        await conn.execute(
            "INSERT INTO measurements (user_id, metric, value, unit, measured_at, local_date, series, conditions, "
            "capture_method, supersedes_id) VALUES ($1,$2,$3,$4, now(), $5, $6, $7, 'form', $8)",
            user, metric, value, unit, today, series, ONBOARDING, old and old["id"])


async def _profile(conn, user: UUID) -> dict[str, Any]:
    u = await conn.fetchrow("SELECT onboarding_stage, nutrition_mode = 'supportive' AS supportive FROM users WHERE id = $1", user)
    stage = u["onboarding_stage"]
    goals = await conn.fetch(
        "SELECT goal_type, target_date FROM goals WHERE user_id = $1 AND voided_at IS NULL AND status = 'active' "
        "ORDER BY priority, recorded_at", user)
    facts = {r["attribute"]: r["value"] for r in await conn.fetch(
        "SELECT attribute, value FROM profile_current WHERE user_id = $1 "
        "AND attribute IN ('success_definition','sex_for_energy','height_cm','experience_level','training_days',"
        "'session_minutes','training_location','equipment','who_cooks','meal_frequency','food_budget',"
        "'parq_answers','sleep_typical_hours','stress_typical')", user)}
    goal = None
    if goals:
        goal = {"primary_goal": goals[0]["goal_type"],
                "target_date": goals[0]["target_date"].isoformat() if goals[0]["target_date"] else None,
                "secondary_goals": [g["goal_type"] for g in goals[1:]], "success": facts.get("success_definition") or []}
    weight = await _onboarding_measurement(conn, user, "body_weight")
    waist = await _onboarding_measurement(conn, user, "waist")
    body = None
    if weight or "sex_for_energy" in facts or "height_cm" in facts:
        body = {"sex_for_energy": facts.get("sex_for_energy"), "height_cm": facts.get("height_cm"),
                "weight_kg": float(weight["value"]) if weight else None,
                "weighed": {v: k for k, v in WEIGHED_SERIES.items()}.get(weight["series"]) if weight else None,
                "waist_cm": float(waist["value"]) if waist else None}
        if weight and u["supportive"]:      # no kg in supportive mode, as on the log page (decided 27 Dec); the page must know there is one
            body |= {"weight_kg": None, "weight_hidden": True}
    training = None
    if "training_location" in facts or "experience_level" in facts:
        kit = facts.get("equipment")
        training = {"experience": facts.get("experience_level"), "training_days": facts.get("training_days"),
                    "session_minutes": facts.get("session_minutes"),
                    "training_location": facts.get("training_location"),
                    "equipment": [e for e in kit if e != "none"] if kit else []}
    rules = await _form_diet_rules(conn, user)
    chat = await conn.fetch(
        "SELECT rule_type, value FROM diet_rules WHERE user_id = $1 AND voided_at IS NULL AND active "
        "AND capture_method = 'chat_extraction' "
        "AND rule_type IN ('pattern','weekday_pattern','allergy','intolerance','exclude_food')", user)
    taking = await _taking_supplements(conn, user)
    food = None
    if rules or chat or taking or any(a in facts for a in FOOD_FACTS.values()):
        pattern = next((r["value"]["pattern"] for r in rules if r["rule_type"] == "pattern"), None)
        # sorted: one save writes them in one transaction (same recorded_at), so row order means nothing
        allergies = sorted(r["value"]["food"] for r in rules if r["rule_type"] == "allergy")
        food = {"diet_pattern": pattern, "has_allergies": bool(allergies), "allergies": allergies,
                "excluded_foods": sorted(r["value"]["food"] for r in rules if r["rule_type"] == "exclude_food"),
                "weekday_rules": sorted(({"pattern": r["value"]["pattern"], "weekdays": r["value"]["weekdays"]}
                                         for r in rules if r["rule_type"] == "weekday_pattern"),
                                        key=lambda w: w["pattern"]),
                # read-only: learned in chat, still guarding the coach; taking one off needs chat and Confirm
                "from_chat": {
                    "diet_patterns": sorted({r["value"]["pattern"] for r in chat if r["rule_type"] == "pattern"}),
                    "weekday_rules": sorted(({"pattern": r["value"]["pattern"], "weekdays": r["value"]["weekdays"]}
                                             for r in chat if r["rule_type"] == "weekday_pattern"),
                                            key=lambda w: (w["pattern"], w["weekdays"])),
                    "allergies": sorted({f for r in chat if r["rule_type"] in ("allergy", "intolerance")
                                         for f in diet.rule_foods(r["value"])}),
                    "excluded_foods": sorted({f for r in chat if r["rule_type"] == "exclude_food"
                                              for f in diet.rule_foods(r["value"])}),
                    "supplements": sorted((_supplement_row(r) for r in taking if r["capture_method"] != "form"),
                                          key=lambda x: x["product_name"].lower())},
                "supplements": sorted((_supplement_row(r) for r in taking if r["capture_method"] == "form"),
                                      key=lambda x: x["product_name"].lower()),
                **{field: facts[attribute] if attribute in facts and profile_value_ok(attribute, facts[attribute])
                   else None for field, attribute in FOOD_FACTS.items()}}       # resume never prefills a 422
    screen = None
    if "parq_answers" in facts and health.parq_ok(facts["parq_answers"]):
        constraints = await conn.fetch(
            "SELECT h.constraint_type, h.body_region, h.provoking_movements, h.status, h.capture_method, h.onset_date, "
            "(SELECT s.intensity FROM symptom_reports s WHERE s.constraint_id = h.lineage_id AND s.voided_at IS NULL "
            " ORDER BY s.reported_at DESC, s.id DESC LIMIT 1) AS intensity "
            "FROM health_constraints h WHERE h.user_id = $1 AND h.voided_at IS NULL AND h.status <> 'resolved' "
            "ORDER BY h.recorded_at, h.id", user)
        consents = {r["consent"]: r["granted"] for r in await conn.fetch(
            "SELECT DISTINCT ON (consent) consent, granted FROM user_consents WHERE user_id = $1 "
            "ORDER BY consent, recorded_at DESC, id DESC", user)}
        injuries = sorted(({"region": c["body_region"], "kind": c["constraint_type"],
                            "provoking_movements": list(c["provoking_movements"]), "intensity": c["intensity"],
                            "onset_date": c["onset_date"].isoformat() if c["onset_date"] else None,
                            "from_chat": c["capture_method"] != "form"}
                           for c in constraints if c["constraint_type"] in ("injury", "pain")),
                          key=lambda i: (i["region"] or "", i["kind"]))
        screen = {"parq": facts["parq_answers"],
                  # a PAR-Q+ yes waits for a doctor (spec §3); a confirmed confirm_clearance card resolves it (0018)
                  "needs_doctor_clearance": doctor_step() and any(c["constraint_type"] == "parq_positive" for c in constraints),
                  "medical_flags": sorted({c["constraint_type"] for c in constraints
                                           if c["constraint_type"] in ("condition", "medication_flag", "pregnancy")}),
                  "has_injuries": bool(injuries), "injuries": injuries,
                  "sleep_typical_hours": facts.get("sleep_typical_hours"), "stress_typical": facts.get("stress_typical"),
                  "progress_photos_consent": consents.get("progress_photos"),
                  "product_analytics_consent": consents.get("product_analytics")}
    return {"onboarding_stage": stage, "onboarding_stages": ONBOARDING_STAGES, "goal": goal, "body": body,
            "training": training, "food": food, "health": screen}


@router.get("/profile")
async def get_profile(user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """What onboarding has saved so far, so the client can resume where the user left off."""
    async with user_tx(d.db.api, user) as conn:
        return await _profile(conn, user)


@router.patch("/profile")
async def patch_profile(body: OnboardingStage, user: UUID = Depends(current_user),
                        d: Deps = Depends(deps)) -> dict[str, Any]:
    """Saves one onboarding stage (goal, body, training, food, health) and moves onboarding_stage on; going back to a stage
    never moves it back, and a stage needs the one before it. Saving the same answers again changes nothing.
    A changed answer is a correction: the old fact is voided and the new one supersedes it. After onboarding,
    changes go through chat (a goal change needs its Confirm card) or the logger, so this route refuses them."""
    number = STAGE_NUMBER[body.stage]
    async with user_tx(d.db.api, user) as conn:
        # FOR UPDATE: one save per user at a time. A double tap or a retried PATCH waits, then reads what the
        # first one committed and writes nothing (no duplicate rules, no 500 on voiding a voided row).
        u = await conn.fetchrow("SELECT onboarding_stage, (now() AT TIME ZONE timezone)::date AS today "
                                "FROM users WHERE id = $1 FOR UPDATE", user)
        if u is None:
            raise HTTPException(404)
        if u["onboarding_stage"] >= ONBOARDING_STAGES:
            raise HTTPException(409, "onboarding is finished: make changes in chat")
        if u["onboarding_stage"] < number - 1:
            raise HTTPException(409, f"finish stage {u['onboarding_stage'] + 1} first")
        if isinstance(body, GoalStage):
            await _save_goal_stage(conn, user, body, u["today"])
        elif isinstance(body, TrainingStage):
            await _save_training_stage(conn, user, body, u["today"])
        elif isinstance(body, FoodStage):
            await _save_food_stage(conn, user, body, u["today"])
        elif isinstance(body, HealthStage):
            await _save_health_stage(conn, user, body, u["today"], d.settings.privacy_policy_version)
        else:
            await _save_profile_fact(conn, user, "sex_for_energy", body.sex_for_energy, u["today"])
            await _save_profile_fact(conn, user, "height_cm", round(body.height_cm, 1), u["today"])
            await _save_onboarding_measurement(conn, user, "body_weight", body.weight_kg, "kg",
                                               WEIGHED_SERIES[body.weighed], u["today"])
            await _save_onboarding_measurement(conn, user, "waist", body.waist_cm, "cm", None, u["today"])
        await conn.execute("UPDATE users SET onboarding_stage = greatest(onboarding_stage, $2) WHERE id = $1",
                           user, number)
        return await _profile(conn, user)


async def _save_health_stage(conn, user: UUID, body: HealthStage, today: date, policy_version: str) -> None:
    """Runs once (the stage finishes onboarding). Injury rows are health_constraints with a symptom_reports row
    for the 0-10 (constraint_id holds the constraint's lineage), so pain history starts here. description_enc
    is empty: the form takes no free text. Every constraint is active; only a confirmed card or chat resolves one."""
    if any(i.intensity >= SEVERE_PAIN_FROM for i in body.injuries):
        raise HTTPException(422, {"code": "say_it_in_chat",
                                  "message": "Pain that bad needs a proper look: tell the coach in chat first."})
    patterns = set(health.MOVEMENT_PATTERNS)                 # also one the library has no exercise for
    born = await conn.fetchval("SELECT birth_date FROM users WHERE id = $1", user)
    if any(i.onset_date is not None and not (max(born, health.EARLIEST_ONSET) <= i.onset_date <= today)
           for i in body.injuries):
        raise HTTPException(422, "onset_date must be a date between your birth date and today")
    unknown = sorted({m for i in body.injuries for m in i.provoking_movements} - patterns)
    if unknown:
        raise HTTPException(422, f"unknown movements: {', '.join(unknown)}; choose from {', '.join(sorted(patterns))}")
    answers = body.parq.model_dump()
    await _save_profile_fact(conn, user, "parq_answers", answers, today)
    yes = [q for q in PARQ_QUESTIONS if answers[q]]
    types = (["parq_positive"] if yes or body.pregnant else []) + sorted(
        {PARQ_ALSO[q] for q in yes if q in PARQ_ALSO} | ({"pregnancy"} if body.pregnant else set()))
    for t in types:
        await conn.execute(
            "INSERT INTO health_constraints (user_id, constraint_type, description_enc, status, onset_date, "
            "capture_method) VALUES ($1,$2,'\\x'::bytea,'active',NULL,'form')", user, t)
    for i in body.injuries:
        lineage = await conn.fetchval(
            "INSERT INTO health_constraints (user_id, constraint_type, body_region, description_enc, "
            "provoking_movements, status, onset_date, capture_method) VALUES ($1,$2,$3,'\\x'::bytea,$4,'active',$5,"
            "'form') RETURNING lineage_id", user, i.kind, i.region, sorted(set(i.provoking_movements)), i.onset_date)
        await conn.execute(
            "INSERT INTO symptom_reports (user_id, constraint_id, reported_at, body_region, kind, intensity, "
            "onset_date, capture_method) VALUES ($1,$2,now(),$3,'pain',$4,$5,'form')",
            user, lineage, i.region, i.intensity, i.onset_date)
    for attribute in ("sleep_typical_hours", "stress_typical"):
        if getattr(body, attribute) is not None:
            await _save_profile_fact(conn, user, attribute, getattr(body, attribute), today)
    for consent, granted in (("progress_photos", body.progress_photos_consent),
                             ("product_analytics", body.product_analytics_consent)):
        if granted is not None:
            await conn.execute("INSERT INTO user_consents (user_id, consent, granted, policy_version) "
                               "VALUES ($1,$2,$3,$4)", user, consent, granted, policy_version)


async def _current_supplements(conn, user: UUID) -> list[Any]:
    """Every current supplement row, any status (taking, stopped, declined, considering), from any source."""
    return await conn.fetch(
        "SELECT id, product_name, compound, dose_amount, dose_unit, timing, status, capture_method FROM supplements "
        "WHERE user_id = $1 AND voided_at IS NULL ORDER BY recorded_at, id", user)


async def _taking_supplements(conn, user: UUID) -> list[Any]:
    """Current supplements the user takes, from any source."""
    return [r for r in await _current_supplements(conn, user) if r["status"] == "taking"]


async def _save_supplements(conn, user: UUID, wanted: list[SupplementIn]) -> None:
    """The form's answer for each product it names replaces every current row for that product, whoever wrote
    it and whatever its status ("declined" in chat, then "taking" on the form: the form is the newer answer), and
    supersedes the newest. Only one current form row with the same values counts as the same answer. A product
    taken off the form is voided if the form wrote it; chat rows for it stay (taking one off needs chat)."""
    current: dict[str, list[Any]] = {}
    for r in await _current_supplements(conn, user):
        current.setdefault(_product_key(r["product_name"]), []).append(r)
    named = set()
    for x in wanted:
        v = _supplement_value(x)
        key = _product_key(v["product_name"])
        named.add(key)
        rows = current.get(key, [])
        if (len(rows) == 1 and rows[0]["capture_method"] == "form" and rows[0]["status"] == "taking"
                and _supplement_row(rows[0]) == v):
            continue                                          # same answer (a new spelling of the name is a change)
        for r in rows:
            await conn.execute("UPDATE supplements SET voided_at = now() WHERE id = $1 AND voided_at IS NULL", r["id"])
        await conn.execute(
            "INSERT INTO supplements (user_id, product_name, compound, dose_amount, dose_unit, timing, status, "
            "capture_method, supersedes_id) VALUES ($1,$2,$3,$4::numeric,$5,$6,'taking','form',$7)",
            user, v["product_name"], v["compound"], str(v["dose_amount"]), v["dose_unit"], v["how_often"],
            rows[-1]["id"] if rows else None)
    for key, rows in current.items():
        if key not in named:
            for r in rows:
                if r["capture_method"] == "form" and r["status"] == "taking":
                    await conn.execute("UPDATE supplements SET voided_at = now() WHERE id = $1 AND voided_at IS NULL",
                                       r["id"])


async def _form_diet_rules(conn, user: UUID) -> list[Any]:
    """The food stage's own rules: active, current, entered on a form. Rules learned in chat
    (chat_extraction) are never changed here; taking one off needs chat and its Confirm card."""
    return await conn.fetch(
        "SELECT id, rule_type, value, strictness FROM diet_rules WHERE user_id = $1 AND voided_at IS NULL AND active "
        "AND capture_method = 'form' AND rule_type IN ('pattern','weekday_pattern','allergy','exclude_food') "
        "ORDER BY recorded_at, id", user)


async def _save_food_stage(conn, user: UUID, body: FoodStage, today: date) -> None:
    """Same answer, nothing written. A rule the user took off the form is voided; a new one is added. A changed
    pattern starts a new lineage rather than superseding the old one: a "remove this diet rule" card offered in
    chat for the old pattern then fails (409) instead of removing the pattern just chosen. A rule chat already
    holds is not added again, and a food that is an allergy is not also stored as excluded (the allergy covers
    it), so one Confirm removes one rule. Values pass through diet.normalise_rule, the one writer of the stored
    shape (0015's CHECK)."""
    allergies = _food_names(body.allergies)
    excluded = [f for f in _food_names(body.excluded_foods) if f not in allergies]
    # "Laxatives" or "senna" as a supplement reads as chat's strong purging cue "I take laxatives"; brands,
    # generics and diet pills are on supplements.WEIGHT_CONTROL (†), which no medical reason excuses here
    taken = [f"I take {t}" for x in body.supplements for t in (x.product_name, x.compound)]
    if _needs_chat(allergies + excluded + taken) or any(
            supplements.weight_control(x.product_name, x.compound) for x in body.supplements):
        raise HTTPException(422, {"code": "say_it_in_chat",
                                  "message": "Tell the coach about this in chat, so it can help properly."})
    wanted = [("pattern", {"pattern": body.diet_pattern})]
    wanted += [("allergy", {"food": f}) for f in allergies] + [("exclude_food", {"food": f}) for f in excluded]
    # a changed day list is a different value: the old row is voided and the new one starts its own lineage
    wanted += [("weekday_pattern", {"pattern": p, "weekdays": d}) for p, d in body.weekday_days().items()]
    current = await _form_diet_rules(conn, user)
    have = {(r["rule_type"], json.dumps(r["value"], sort_keys=True)): r["id"] for r in current}
    in_chat = {(r["rule_type"], json.dumps(r["value"], sort_keys=True)) for r in await conn.fetch(
        "SELECT rule_type, value FROM diet_rules WHERE user_id = $1 AND voided_at IS NULL AND active "
        "AND capture_method <> 'form'", user)}
    keep = set()
    for rule_type, value in wanted:
        key = (rule_type, json.dumps(value, sort_keys=True))
        if key in have:
            keep.add(have[key])
            continue
        if key in in_chat and rule_type != "pattern":         # already guarding; a pattern is the form's answer
            continue
        rule = diet.normalise_rule({"rule_type": rule_type, "value": value})
        if rule is None or rule["value"] != value:            # the form's choices are all readable shapes
            raise HTTPException(422, f"could not read {rule_type}: {value}")
        await conn.execute(
            "INSERT INTO diet_rules (user_id, rule_type, value, strictness, capture_method) VALUES ($1,$2,$3,$4,'form')",
            user, rule["rule_type"], rule["value"], rule["strictness"])
    for r in current:                                         # taken off the form, or an old pattern
        if r["id"] not in keep:
            await conn.execute("UPDATE diet_rules SET voided_at = now() WHERE id = $1 AND voided_at IS NULL", r["id"])
    await _save_supplements(conn, user, body.supplements)
    for field, attribute in FOOD_FACTS.items():
        if getattr(body, field) is not None:                 # skipped: leave what is there
            await _save_profile_fact(conn, user, attribute, getattr(body, field), today)


async def _save_training_stage(conn, user: UUID, body: TrainingStage, today: date) -> None:
    kit = None                                               # gym: no home kit on record
    if body.training_location != "gym":
        unknown = set(body.equipment) - set(library.EQUIPMENT)
        if unknown:
            raise HTTPException(422, f"unknown equipment: {sorted(unknown)}")
        kit = library.home_kit(body.equipment) or ["none"]   # "none" = bodyweight only, as the library marks it
    for attribute, value in (("experience_level", body.experience), ("training_days", body.training_days),
                             ("session_minutes", body.session_minutes),
                             ("training_location", body.training_location), ("equipment", kit)):
        await _save_profile_fact(conn, user, attribute, value, today)


async def _save_goal_stage(conn, user: UUID, body: GoalStage, today: date) -> None:
    if body.target_date is not None and body.target_date <= today:
        raise HTTPException(422, "the target date must be after today")
    current = await conn.fetch(
        "SELECT id, goal_type, priority, target_date FROM goals WHERE user_id = $1 AND voided_at IS NULL "
        "AND status = 'active' ORDER BY priority, recorded_at", user)
    wanted = [(body.primary_goal, 1, body.target_date)] + [(g, i + 2, None) for i, g in enumerate(body.secondary_goals)]
    for i, (goal_type, priority, target) in enumerate(wanted):
        old = current[i] if i < len(current) else None
        if old and (old["goal_type"], old["priority"], old["target_date"]) == (goal_type, priority, target):
            continue
        if old:
            await conn.execute("UPDATE goals SET voided_at = now() WHERE id = $1", old["id"])
        await conn.execute(
            "INSERT INTO goals (user_id, goal_type, priority, target_date, started_on, capture_method, supersedes_id) "
            "VALUES ($1,$2,$3,$4,$5,'form',$6)", user, goal_type, priority, target, today, old and old["id"])
    for old in current[len(wanted):]:                    # secondary goals the user took off
        await conn.execute("UPDATE goals SET voided_at = now() WHERE id = $1", old["id"])
    await _save_profile_fact(conn, user, "success_definition", body.success or None, today)


@router.post("/coach/chat", status_code=202)
async def chat(body: ChatIn, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, str]:
    event_id = uuid4()
    await d.redis.set(f"status_owner:{event_id}", str(user), ex=3600)

    async def run() -> None:
        try:
            await run_chat_turn(d, user, body.message, body.idempotency_key, event_id)
        except (Exception, asyncio.CancelledError) as e:
            if not error_status_emitted(e):          # the client must never wait on a turn that died
                await emit_error(d.status, str(event_id), e, saved=False)
            if isinstance(e, asyncio.CancelledError):
                log.warning("chat turn %s cancelled", event_id)
                raise
            if isinstance(e, LockBusy):
                log.warning("chat turn %s: lock wait ran out; the client was told to resend", event_id)
            elif isinstance(e, RetryExtractionFailed):
                log.warning("chat turn %s: S2 failed on a retry whose facts were already recorded; "
                            "the client was told to resend", event_id)
            else:
                log.exception("chat turn %s failed", event_id)

    start_turn(run())
    return {"event_id": str(event_id)}


# Chat turns run after the 202. The event loop keeps only weak references to tasks, so the set holds
# them until they finish; drain_turns() lets main.py's shutdown wait for or cancel them.
_turns: set[asyncio.Task] = set()


def start_turn(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _turns.add(task)
    task.add_done_callback(_turns.discard)
    return task


async def drain_turns(grace_s: float) -> int:
    """Waits up to grace_s for in-flight turns, then cancels the rest (each emits an 'error' status
    telling the client to resend; its message is already stored) and waits for them to wind down.
    Returns how many were cancelled."""
    if not _turns:
        return 0
    _, pending = await asyncio.wait(set(_turns), timeout=grace_s)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.wait(pending, timeout=grace_s)
    return len(pending)


@router.get("/coach/stream/{event_id}")
async def stream(event_id: UUID, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> StreamingResponse:
    owner = await d.redis.get(f"status_owner:{event_id}")
    if owner is None or (owner.decode() if isinstance(owner, bytes) else owner) != str(user):
        raise HTTPException(404)

    async def events():
        async for item in d.status.follow(str(event_id)):
            if item["status"] == "keepalive":
                yield ": keepalive\n\n"
                continue
            yield f"event: {item['status']}\ndata: {json.dumps(item['payload'])}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")


def _value(value: Any, kind: str, ref: UUID, as_of: Any) -> dict[str, Any]:
    """The spec's dashboard value shape: every value says what it is (FACT, REC, EST) and where it came from."""
    return {"value": value, "kind": kind, "ref": str(ref), "as_of": as_of.isoformat()}


@router.get("/dashboard")
async def dashboard(user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """Spec §3 Screen 2, cards in their fixed order. Built so far: the safety banner (null when there is
    no active safety hold), readiness, today's session, the coach note, food and progress; the week card is not. "Today" is the user's local date, taken from the
    database clock so it agrees with the rows' own timestamps."""
    from . import nutrition_routes, workout_routes, workout_targets         # here: they import this module
    async with user_tx(d.db.api, user) as conn:
        u = await conn.fetchrow("SELECT timezone, onboarding_stage, (now() AT TIME ZONE timezone)::date AS today, "
                                "nutrition_mode = 'supportive' AS supportive FROM users WHERE id = $1", user)
        if u is None:
            raise HTTPException(404)
        holds = await conn.fetch(
            "SELECT r.id, r.pattern, r.reason_code, e.occurred_at FROM movement_restrictions r "
            "JOIN coaching_events e ON e.id = r.event_id "
            "WHERE r.user_id = $1 AND r.status = 'active' AND r.restriction = 'safety_hold' "
            "ORDER BY e.occurred_at, r.id", user)
        series = {} if u["supportive"] else await weight_points(conn, user, u["today"])
        latest = None if u["supportive"] else await conn.fetchrow(      # of the series the trend follows, else the newest of any
            "SELECT id, value, unit, series, local_date FROM measurements WHERE user_id = $1 AND voided_at IS NULL "
            "AND metric = 'body_weight' ORDER BY (series::text IS NOT DISTINCT FROM $2) DESC, measured_at DESC, id DESC LIMIT 1",
            user, progress.pick_series(series))
        waist = await conn.fetchrow(
            "SELECT id, value, unit, local_date FROM measurements WHERE user_id = $1 AND voided_at IS NULL "
            "AND metric = 'waist' ORDER BY local_date DESC, measured_at DESC, id DESC LIMIT 1", user)
        today = await workout_routes.today_card(conn, user)
        # never a verdict while training is blocked (S6 says the same: no word about readiness during a hold)
        blocked = today["blocked"] is not None or await workout_targets.blocked_now(conn, user)
        told, pains = await today_recovery(conn, user, u["today"]), await active_pain(conn, user)
        readiness = _readiness_card(told, u["today"], blocked=blocked, in_pain=bool(pains), session_left=today["state"] in ("ready", "in_progress"))
        note = await _coach_note(conn, user, u["today"], u["timezone"], pains, recovery.of_day(told).level, blocked=blocked)
        food = await nutrition_routes.food_card(conn, user, d)
    safety = None
    if holds:
        safety = {"holds": [_value({"pattern": h["pattern"], "reason_code": h["reason_code"]}, "REC", h["id"],
                                   h["occurred_at"]) for h in holds],
                  "emergency_number": d.emergency_number}
    return {"local_date": u["today"].isoformat(), "setup_done": setup_done(u["onboarding_stage"]),
            "cards": {"safety": safety, "readiness": readiness, "today": today, "coach_note": {"state": "ready" if note else "empty", "note": note}, "food": food,
                      "progress": _progress_card(series, latest, waist, u["today"], u["supportive"])}}


async def _coach_note(conn: asyncpg.Connection, user: UUID, today: date, tz: str, pains: list[dict[str, Any]], level: Readiness, *,
                      blocked: bool) -> dict[str, Any] | None:
    """One note at most, checked against today's facts; the first that applies, so safety comes before what is newest
    (decided 24 Dec): see someone about a pain, swap what hurts, today's easier cardio, the last finished session.
    The first two are worked out from the active pains by S5's rules, so a pain told in the logger counts too: no stored
    advice, so no ref. Any other stored recommendation is never shown: a type an earlier model made up, chat's plan and
    calorie changes (nothing applies them yet) and fewer sets (the readiness card says it)."""
    from . import workout_targets           # here: it imports the plan routes, which import this module

    def note(kind: str, lines: list[str], based_on: list[Any], ref: Any = None, day: date = today, **more: Any) -> dict[str, Any]:
        return {"type": kind, "lines": lines, "kind": "REC", "ref": str(ref) if ref else None, "as_of": day.isoformat(),
                "based_on": list(dict.fromkeys(str(b) for b in based_on)), **more}

    if refer := pain_referrals(pains, datetime.now(timezone.utc)):
        return note("referral", coach_note.referral(refer), [i for p in refer for i in p["report_ids"]])
    if pains and not blocked:
        return note("swap", coach_note.swap([health.display_region(p["region_said"]) for p in pains]), [i for p in pains for i in p["report_ids"]])
    if level is Readiness.YELLOW and not blocked:
        cap = await conn.fetchrow(
            "SELECT id, payload, based_on FROM recommendations WHERE user_id = $1 AND rec_type = 'cardio_cap' AND status = 'active' "
            "AND (valid_until IS NULL OR valid_until > now()) AND (valid_from AT TIME ZONE $2)::date = $3 "
            "ORDER BY valid_from DESC, id DESC LIMIT 1", user, tz, today)
        if cap and (lines := coach_note.easy_cardio(cap["payload"])):
            return note("easy_cardio", lines, cap["based_on"], cap["id"])
    ws = await conn.fetchrow(
        "SELECT s.id, (s.started_at AT TIME ZONE $2)::date AS day, r.id AS ref FROM workout_sessions s "
        "LEFT JOIN recommendations r ON r.session_id = s.id WHERE s.user_id = $1 AND s.status = 'completed' AND s.voided_at IS NULL "
        "ORDER BY s.started_at DESC, s.id DESC LIMIT 1", user, tz)
    if ws is None:
        return None
    # worked out again: a set corrected since counts as it is now
    done, based_on = await workout_targets.review(conn, user, ws["id"], tz, today)
    hurt = [(p["region"], p["score"]) for x in done["exercises"] for p in x["pain"]] + [
        (r["body_region"], r["intensity"]) for r in await conn.fetch(
            "SELECT p.body_region, p.intensity FROM symptom_reports p JOIN cardio_sessions c ON c.id = p.source_cardio_id "
            "WHERE c.workout_session_id = $1 AND c.voided_at IS NULL AND p.voided_at IS NULL", ws["id"])]
    lines = coach_note.session(done["sets"], done["cardio_minutes"], [(health.display_region(r), n) for r, n in hurt], ws["day"], today)
    # not on a tired day: the targets worked out then are today's lighter ones, not next time's
    nexts = [{"name": x["name"], "line": f"{x['name']}: {x['next']['text']}", "target": x["next"]} for x in done["exercises"] if x["next"]] \
        if level is Readiness.GREEN and not blocked else []
    return note("session", [*lines, *([coach_note.NO_NEXT] if blocked else [])], based_on, ws["ref"], ws["day"], next=nexts)


TOLD = ("sleep_hours", "sleep_quality", "sleep_fragmented", "energy", "stress", "max_soreness")


def _readiness_card(rec: dict[str, Any], day: Any, *, blocked: bool, in_pain: bool, session_left: bool) -> dict[str, Any]:
    """Readiness worked out now from today's facts, by the rule chat and the logger use (recovery.of_day); the estimate chat
    stores is only a record of what it used, and does not know a night logged since. States: check_in (nothing told today,
    which the rules call green), told_only (facts and no verdict: training is blocked, or it would be green while a pain
    is active or something low was told that the rules do not count), ready. lighter_session: today's targets are lighter
    for it (training.held_target)."""
    told = {k: _value(float(rec[k]) if k == "sleep_hours" else rec[k], "FACT", rec[f"{k}_id"], day) if rec[k] is not None else None
            for k in TOLD}
    r = recovery.of_day(rec)
    green = r.level is Readiness.GREEN
    if not any(told.values()):
        state = "check_in"
    elif blocked or (green and (in_pain or recovery.low_but_not_counted(rec))):
        state = "told_only"
    else:
        state = "ready"
    shown = state == "ready"
    return {"state": state, "told": told, "lighter_session": shown and not green and session_left,
            "estimate": {"value": r.as_estimate_json(), "kind": "EST", "ref": None, "as_of": day.isoformat()} if shown else None}


def _progress_card(series: dict[str, list], latest: Any, waist: Any, today: Any, supportive: bool) -> dict[str, Any]:
    """Weight trend for the series S5 follows (progress.pick_series), and the latest weight and waist. The trend is
    derived on the fly, never stored, so its kind is DERIVED and it has no ref. Supportive nutrition mode
    withholds the weight trend (retrieve.py keeps it out of the packet too); waist still shows."""
    weight: dict[str, Any]
    if supportive:
        weight = {"state": "withheld", "series": None, "trend": None, "readings": None, "readings_needed": None,
                  "days_covered": None, "days_needed": None}
    elif (pick := progress.pick_series(series)) is None:
        weight = {"state": "no_readings", "series": None, "trend": None, "readings": 0,
                  "readings_needed": progress.RULES["min_points"], "days_covered": 0,
                  "days_needed": progress.RULES["min_span_days"]}
    else:
        points = series[pick]
        t = progress.weight_trend([progress.WeightPoint(d, v, pick) for d, v in points], today)
        weight = {"state": t.status, "series": pick, "readings": t.points,
                  "readings_needed": progress.RULES["min_points"],         # "2 of 4 readings for a trend"
                  "days_covered": t.span_days,                             # and they must span 10 days
                  "days_needed": progress.RULES["min_span_days"],
                  "trend": {"value": t.rate_pct_per_week, "unit": "%/week", "kind": "DERIVED", "ref": None,
                            "as_of": max(d for d, _ in points).isoformat()} if t.status == "ok" else None}
    weight["latest"] = {**_value(float(latest["value"]), "FACT", latest["id"], latest["local_date"]), "unit": latest["unit"],
                        "series": latest["series"]} if latest and not supportive else None
    return {"weight": weight,
            "waist": {**_value(float(waist["value"]), "FACT", waist["id"], waist["local_date"]),
                      "unit": waist["unit"]} if waist else None}


# Columns a memory item never shows: ownership, provenance plumbing and ciphertext (*_enc).
MEMORY_HIDDEN = {"id", "user_id", "idempotency_key", "source_message_id", "source_span", "lineage_id",
                 "supersedes_id", "voided_at", "recorded_at"}
# Supportive nutrition mode hides calorie figures (spec §1B; retrieve.py keeps them out of the packet).
SUPPORTIVE_WITHHELD_ESTIMATES = {"bmr", "tdee_formula", "tdee_adaptive", "meal_nutrition", "exercise_kcal"}


def _withheld_in_supportive(src_table: str, row: dict[str, Any]) -> bool:
    return (src_table == "nutrition_targets"
            or (src_table == "estimates" and row.get("estimate_type") in SUPPORTIVE_WITHHELD_ESTIMATES)
            or (src_table == "recommendations" and row.get("domain") == "nutrition"))


def _as_shown(src_table: str, row: dict[str, Any], part: Shown) -> dict[str, Any] | None:
    """A row as the plan screen shows a started target now (plan_facts.started_target); None: withheld. The target's
    recommendation repeats its figures, so it is withheld with the macros too."""
    target = src_table == "nutrition_targets"
    copy = src_table == "recommendations" and (row.get("nutrition_target_id") or row.get("rec_type") == "target_change")
    if part == "none" and (target or copy or (src_table == "estimates" and row.get("estimate_type") in ENERGY_ESTIMATES)):
        return None
    if part == "calories_only" and copy:
        return None
    if part == "calories_only" and target:
        return {**row, "protein_g": None, "fat_g": None, "carbs_g": None, "rationale": without_macros(row["rationale"])}
    return row


@router.get("/memory/items")
async def memory_items(ids: str = Query(..., description="comma-separated item ids, at most 50"),
                       user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """Resolves "based on" ids (spec §3) through memory_index: each item's kind (FACT, REC, EST), source
    table, when it was recorded, whether it has been voided, and its values. Ids that are unknown or belong
    to someone else are listed in `missing`. In supportive nutrition mode calorie figures are withheld:
    the item is returned with `values: null` and `withheld: true`. So are a started target and what it rests on when
    the user's health facts no longer allow it (the plan screen's rule)."""
    try:
        wanted = list(dict.fromkeys(UUID(x.strip()) for x in ids.split(",") if x.strip()))
    except ValueError:
        raise HTTPException(422, "ids must be comma-separated UUIDs")
    if not 1 <= len(wanted) <= 50:
        raise HTTPException(422, "give between 1 and 50 ids")
    from . import workout_targets           # here: it imports the plan routes, which import this module
    async with user_tx(d.db.api, user) as conn:
        supportive = await conn.fetchval("SELECT nutrition_mode = 'supportive' FROM users WHERE id = $1", user)
        started = await started_target(conn, user)
        part: Shown = started[1] if started else "all"
        paused: bool | None = None
        index = {r["id"]: r for r in await conn.fetch(
            "SELECT id, kind, src_table, recorded_at, voided_at FROM memory_index "
            "WHERE user_id = $1 AND id = ANY($2::uuid[])", user, wanted)}
        rows: dict[UUID, dict[str, Any]] = {}
        for table in {r["src_table"] for r in index.values()}:
            if not table.replace("_", "").isalpha():           # written by a trigger from TG_TABLE_NAME
                raise HTTPException(500, "bad memory index row")
            for r in await conn.fetch(f'SELECT id, to_jsonb(t) AS row FROM "{table}" t WHERE id = ANY($1::uuid[])',
                                      [i for i, m in index.items() if m["src_table"] == table]):
                if table == "recommendations" and r["row"].get("rec_type") == "session_review":
                    if paused is None:
                        paused = await workout_targets.blocked_now(conn, user)
                    rows[r["id"]] = {**r["row"], "payload": workout_targets.shown_review(r["row"]["payload"], paused)}
                else:
                    rows[r["id"]] = r["row"]
            if table == "food_logs":                            # a phone meal has no raw_text: say what its foods were
                for i, words in (await meal_foods(conn, [i for i in rows if index[i]["src_table"] == table],
                                                  names_only=bool(supportive))).items():
                    rows[i] = {**rows[i], "foods": words}
            if table == "saved_meals":                          # its items hold the encrypted names: only words leave
                for i in [i for i in rows if index[i]["src_table"] == table]:
                    rows[i] = meals.saved_in_words(rows[i], bool(supportive))
    items = []
    for i in wanted:
        m = index.get(i)
        if m is None or i not in rows:
            continue
        row = _as_shown(m["src_table"], rows[i], part)
        withheld = row is None or bool(supportive) and _withheld_in_supportive(m["src_table"], row)
        items.append({
            "id": str(i), "kind": m["kind"], "src_table": m["src_table"],
            "recorded_at": m["recorded_at"].isoformat(), "voided": m["voided_at"] is not None,
            "values": None if withheld else
                      {k: v for k, v in row.items() if k not in MEMORY_HIDDEN and not k.endswith("_enc")},
            "withheld": withheld,
        })
    found = {x["id"] for x in items}
    return {"items": items, "missing": [str(i) for i in wanted if str(i) not in found]}


@router.get("/confirmations")
async def open_confirmations(user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """Confirm cards that POST /confirmations/{id} would still accept, oldest first: unused, unexpired,
    and not already overtaken. apply_confirmation() refuses two kinds after the fact, so the same tests
    are applied here: a lift_hold whose hold is no longer active, a confirm_clearance whose PAR-Q+ yes is
    already cleared, and an end_supportive_mode card when the
    mode is off or a disordered-eating signal came after the card. The summary is the text the card was
    shown with (kept only in the coach message that offered it)."""
    async with user_tx(d.db.api, user) as conn:
        rows = await conn.fetch(
            "SELECT p.id, p.kind, p.event_id, p.created_at, p.expires_at, "
            "  (SELECT c->>'summary' FROM coaching_messages m, jsonb_array_elements(m.structured->'confirmations') c "
            "    WHERE m.user_id = p.user_id AND m.structured->>'event_id' = p.event_id::text "
            "      AND c->>'confirm_id' = p.id::text LIMIT 1) AS summary "
            "FROM pending_confirmations p JOIN users u ON u.id = p.user_id "
            "WHERE p.user_id = $1 AND p.used_at IS NULL AND p.expires_at > now() "
            "  AND (p.kind <> 'lift_hold' OR EXISTS (SELECT 1 FROM movement_restrictions r "
            "       WHERE r.id = (p.payload->>'restriction_id')::uuid AND r.user_id = p.user_id AND r.status = 'active')) "
            "  AND (p.kind <> 'confirm_clearance' OR $2 AND EXISTS (SELECT 1 FROM health_constraints h "
            "       WHERE h.lineage_id = (p.payload->>'constraint_lineage_id')::uuid AND h.user_id = p.user_id "
            "         AND h.voided_at IS NULL AND h.constraint_type = 'parq_positive' AND h.status <> 'resolved')) "
            "  AND (p.kind <> 'end_supportive_mode' OR (u.nutrition_mode = 'supportive' AND NOT EXISTS ("
            "       SELECT 1 FROM coaching_events e WHERE e.user_id = p.user_id AND e.occurred_at >= p.created_at "
            "         AND e.domain_decisions @> '[{\"reason_codes\": [\"DISORDERED_EATING_SIGNAL\"]}]'::jsonb))) "
            "ORDER BY p.created_at, p.id", user, doctor_step())
    return {"confirmations": [
        {"confirm_id": str(r["id"]), "kind": r["kind"], "summary": r["summary"], "event_id": str(r["event_id"]),
         "created_at": r["created_at"].isoformat(), "expires_at": r["expires_at"].isoformat()} for r in rows]}


@router.post("/confirmations/{confirm_id}")
async def confirm(confirm_id: UUID, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> dict[str, Any]:
    """Commits the payload stored server-side when the card was created; the client sends none."""
    s = d.settings
    try:
        async with user_tx(d.db.api, user) as conn:
            row = await conn.fetchrow("SELECT * FROM apply_confirmation($1, $2, $3)",
                                      confirm_id, s.engine_version, s.rules_version)
    except asyncpg.NoDataFoundError:
        raise HTTPException(410, "this confirmation is used or expired")
    except (asyncpg.RaiseError,     # e.g. a second card for a hold that another card already lifted
            asyncpg.InsufficientPrivilegeError):   # 0018: a card that would clear a PAR-Q+ yes other than its own
        raise HTTPException(409, "this confirmation no longer applies")
    out = {"kind": row["kind"], "event_id": str(row["event_id"])}
    if row["kind"] in ("change_goal", "change_equipment"):
        out["plan_request"] = "queued"   # TODO(v0.9 week 2): enqueue the plan-request pipeline
    return out


class CorrectIn(BaseModel):
    changes: dict[str, Any]


# JSON has no date type, and asyncpg refuses text for these columns of the CORRECTABLE tables.
DATE_FIELDS = {"local_date", "onset_date"}
TIMESTAMP_FIELDS = {"measured_at", "reported_at", "eaten_at", "started_at"}
TIME_FIELDS = {"bed_time", "wake_time"}


def _dated(field: str, value: Any) -> Any:
    """A corrected value as its column wants it: date and time text is parsed, anything else is returned as it came."""
    if value is None or field not in DATE_FIELDS | TIMESTAMP_FIELDS | TIME_FIELDS:
        return value
    try:
        if field in DATE_FIELDS:
            return date.fromisoformat(value)
        if field in TIME_FIELDS:
            parsed, want_zone = time.fromisoformat(value), False
        else:
            parsed, want_zone = datetime.fromisoformat(value), True
        if (parsed.tzinfo is not None) != want_zone:       # never guess a zone, never drop one
            raise ValueError
        return parsed
    except (TypeError, ValueError):
        shape = ("a date like 2026-12-18" if field in DATE_FIELDS else "a time like 22:30" if field in TIME_FIELDS
                 else "a date and time with its timezone, like 2026-12-18T07:30:00+05:30")
        raise HTTPException(422, f"{field} must be {shape}") from None


async def _not_a_phone_meal(conn, table: str, fact_id: UUID) -> None:
    """A meal with foods changes only as a whole, through the meal routes: here its foods would be left on the old row
    (0031), or one food would change under the id the phone keeps. Chat's meals (raw_text, no foods) stay correctable."""
    meal = None
    if table == "food_logs":
        meal = await conn.fetchval(
            "SELECT id FROM food_logs l WHERE id = $1 AND voided_at IS NULL AND (idempotency_key IS NOT NULL "
            "OR EXISTS (SELECT 1 FROM food_log_items WHERE food_log_id = l.id))", fact_id)
    elif table == "food_log_items":
        meal = await conn.fetchval("SELECT food_log_id FROM food_log_items WHERE id = $1 AND voided_at IS NULL", fact_id)
    elif table == "saved_meals" and await conn.fetchval("SELECT 1 FROM saved_meals WHERE id = $1 AND voided_at IS NULL", fact_id):
        raise HTTPException(409, {"code": "use_meal_routes", "message": "Change or remove this meal from your saved meals.",
                                  "use": f"/api/v1/nutrition/saved-meals/{fact_id}"})      # its names are checked there
    if meal is not None:
        raise HTTPException(409, {"code": "use_meal_routes", "message": "Change or remove this meal from your food log.",
                                  "use": f"/api/v1/nutrition/food-logs/{meal}"})


@router.post("/facts/{table}/{fact_id}/correct")
async def correct(table: str, fact_id: UUID, body: CorrectIn, user: UUID = Depends(current_user),
                  d: Deps = Depends(deps)) -> dict[str, str]:
    # *_enc columns are ciphertext the application writes; a correction may not replace one with raw bytes.
    if (table not in CORRECTABLE or ENVELOPE & body.changes.keys() or "user_id" in body.changes
            or any(k.endswith("_enc") for k in body.changes)):
        raise HTTPException(400, "not correctable")
    async with user_tx(d.db.api, user) as conn:
        old = await conn.fetchrow(f"SELECT * FROM {table} WHERE id = $1 AND voided_at IS NULL", fact_id)
        if old is None:
            raise HTTPException(404)
        await _not_a_phone_meal(conn, table, fact_id)
        cols = [c for c in old.keys() if c not in ENVELOPE]
        unknown = set(body.changes) - set(cols)
        if unknown:
            raise HTTPException(400, f"unknown fields: {sorted(unknown)}")
        changes = {c: _dated(c, v) for c, v in body.changes.items()}
        await conn.execute(f"UPDATE {table} SET voided_at = now() WHERE id = $1", fact_id)
        values = [None if c == "idempotency_key" else changes.get(c, old[c]) for c in cols]
        placeholders = ", ".join(f"${i}" for i in range(1, len(cols) + 1))
        try:
            new_id = await conn.fetchval(
                f"INSERT INTO {table} ({', '.join(cols)}, capture_method, supersedes_id) "
                f"VALUES ({placeholders}, 'form', ${len(cols) + 1}) RETURNING id", *values, fact_id)
        except asyncpg.CheckViolationError as exc:        # e.g. a load of 0 kg
            raise HTTPException(400, "these values do not go together") from exc
        except asyncpg.NotNullViolationError as exc:      # the transaction rolls back: the old fact stays current
            raise HTTPException(422, f"{exc.column_name} is required") from exc
        except asyncpg.DataError as exc:                  # e.g. text for a number
            raise HTTPException(422, "a value has the wrong type or is out of range") from exc
    return {"id": str(new_id), "supersedes_id": str(fact_id)}


@router.delete("/facts/{table}/{fact_id}", status_code=204)
async def undo(table: str, fact_id: UUID, user: UUID = Depends(current_user), d: Deps = Depends(deps)) -> None:
    if table not in CORRECTABLE:
        raise HTTPException(400, "not undoable")
    async with user_tx(d.db.api, user) as conn:
        await _not_a_phone_meal(conn, table, fact_id)
        status = await conn.execute(f"UPDATE {table} SET voided_at = now() WHERE id = $1 AND voided_at IS NULL", fact_id)
    if status != "UPDATE 1":
        raise HTTPException(404)


_PLAN = "/api/v1/plan"
ANSWER_AT = {"plan": {"accept": [f"{_PLAN}/start"], "modify": [f"{_PLAN}/training"], "reject": [f"{_PLAN}/training"]},
             "target": {"accept": [f"{_PLAN}/start"], "modify": [f"{_PLAN}/targets/adjust"],
                        "reject": [f"{_PLAN}/targets/adjust", f"{_PLAN}/assessment"]}}
NOT_APPLIED_YET = ("plan_change", "target_change")


class RespondIn(BaseModel):
    action: Literal["accept", "modify", "reject"]
    edit: dict[str, Any] | None = None


@router.post("/recommendations/{rec_id}/respond")
async def respond(rec_id: UUID, body: RespondIn, user: UUID = Depends(current_user),
                  d: Deps = Depends(deps)) -> dict[str, str]:
    """Answers a proposed recommendation. The proposed plan and targets are answered only by the plan routes, which
    change them together (0026), and nothing applies chat's plan_change or target_change yet: marking one of those
    active here would say a change was made that was not."""
    new_status = {"accept": "active", "modify": "modified", "reject": "rejected"}[body.action]
    async with user_tx(d.db.api, user) as conn:
        r = await conn.fetchrow("SELECT rec_type, status::text AS status, plan_id, nutrition_target_id FROM recommendations "
                                "WHERE id = $1 FOR UPDATE", rec_id)
        if r is not None and (r["plan_id"] or r["nutrition_target_id"]):
            use = ANSWER_AT["plan" if r["plan_id"] else "target"][body.action]
            raise HTTPException(409, {"code": "use_plan_routes", "use": use,
                                      "message": "Your plan and targets are changed and started on the plan screen."})
        if r is None or r["status"] != "proposed":
            raise HTTPException(409, "recommendation is no longer proposed")
        if r["rec_type"] in NOT_APPLIED_YET and body.action != "reject":
            raise HTTPException(409, {"code": "not_available_yet", "message": "This change can't be applied yet."})
        await conn.execute("UPDATE recommendations SET status = $2, responded_at = now(), user_edit = $3 WHERE id = $1",
                           rec_id, new_status, body.edit)
    return {"id": str(rec_id), "status": new_status}


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}
