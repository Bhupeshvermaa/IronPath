"""Structured-output contracts for S2 (extract) and S7 (compose), spec §1A/§1C."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, PrivateAttr

Intent = Literal["log_workout", "review_workout", "log_meal", "nutrition_question", "recovery_check",
                 "progress_question", "plan_change", "constraint_change", "supplement_question",
                 "log_cardio", "recall", "general"]


class ExtractedFact(BaseModel):
    table: Literal["measurements", "recovery_logs", "symptom_reports", "cardio_sessions", "food_logs",
                   "profile_facts", "diet_rules", "health_constraints", "supplements", "goals"]
    payload: dict[str, Any]
    span: str = Field(description="exact words from the user's message this fact comes from")
    confidence: float = Field(ge=0, le=1)
    change: Literal["log", "new_restriction", "relax_or_reset"] = Field(
        description="log = daily/event fact; new_restriction = adds a limit; relax_or_reset = removes a "
                    "limit or changes goal/equipment")
    hypothetical: bool = Field(False, description="true for what-ifs and goals ('what if I got to 70 kg')")


class SafetyAssessment(BaseModel):
    level: Literal["none", "caution", "red"]
    negated: bool
    subject: Literal["self", "other"]


class MedicalCheck(BaseModel):
    status: Literal["checked", "restricted", "not_yet"] = Field(
        description="checked = a doctor has already examined them, or their tests came back normal; restricted = a "
                    "doctor told them not to exercise or to limit it; not_yet = no doctor has examined them so far")
    subject: Literal["self", "other"]
    span: str = Field(description="exact words from the user's message")
    confidence: float = Field(ge=0, le=1)


class EatingConcern(BaseModel):
    """S2's reading of a disordered-eating signal (spec §1B). Only kind, subject, hypothetical and
    confidence reach the gate (app.domain.eating.EdConcern); the span is never stored."""
    kind: Literal["purging", "restriction", "compensatory_exercise", "distress", "binge"] = Field(
        description="purging = vomiting or laxatives after eating; restriction = going without food as a fix or "
                    "punishment; compensatory_exercise = exercise to make up for or earn food; distress = guilt, "
                    "shame or fear about eating; binge = eating with a loss of control")
    subject: Literal["self", "other"]
    hypothetical: bool = Field(False, description="true for what-ifs, imagined or reported speech")
    span: str = Field(description="exact words from the user's message")
    confidence: float = Field(ge=0, le=1)


class Extraction(BaseModel):
    intents: list[Intent]
    facts: list[ExtractedFact] = []
    safety_assessment: SafetyAssessment
    medical_check: MedicalCheck | None = None
    eating_concern: EatingConcern | None = None
    # Set by stages.s2_extract, never by the model: tables of facts it read from an earlier message, also on the retry
    _unread: set[str] = PrivateAttr(default_factory=set)


class DecisionOut(BaseModel):
    domain: str
    decision: Literal["progress", "maintain", "modify", "recover", "escalate", "none"]
    reason_codes: list[str] = []


class RecommendationOut(BaseModel):
    domain: Literal["training", "nutrition", "cardio", "recovery", "tracking", "referral"]
    type: str
    payload: dict[str, Any]
    rationale: str
    based_on: list[str]
    valid_until: str | None = None


class Claim(BaseModel):
    text: str
    ref: str


class NextAction(BaseModel):
    label: str
    type: str
    ref: str | None = None


class ComposeResponse(BaseModel):
    message_markdown: str
    decisions: list[DecisionOut]
    recommendations: list[RecommendationOut] = []
    claims: list[Claim] = []
    next_action: NextAction
    question: str | None = None
