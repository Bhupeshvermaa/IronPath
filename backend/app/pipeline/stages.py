"""S0–S3 and S5–S6 (spec §1A stage contracts)."""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from typing import Any
from uuid import UUID

import asyncpg
from pydantic import ValidationError

from ..crypto import FieldCipher
from ..domain import progress, recovery, safety, training
from ..domain.decide import DecideInputs, decide
from ..domain.types import Decision, DomainDecision, Readiness
from ..llm.prompts import EXTRACT_SYSTEM_PROMPT
from ..llm.provider import LLMProvider, ProviderError, Tier, set_attempt_stage
from ..llm.schemas import Extraction, ExtractedFact
from .retrieve import today_recovery, weight_points

log = logging.getLogger('ironpath')
OUTER_MARGIN_S = 0.5   # hard cap above the adapter's own budget


# ---------- S0 ----------

@dataclass
class Ingested:
    message_id: UUID
    conversation_id: UUID
    duplicate_event_id: UUID | None = None


async def s0_ingest(conn: asyncpg.Connection, user_id: UUID, text: str, idempotency_key: str) -> Ingested:
    conv = await conn.fetchval(
        "SELECT id FROM coaching_conversations WHERE user_id = $1 ORDER BY started_at DESC LIMIT 1", user_id)
    if conv is None:
        conv = await conn.fetchval("INSERT INTO coaching_conversations (user_id) VALUES ($1) RETURNING id", user_id)
    mid = await conn.fetchval(
        "INSERT INTO coaching_messages (conversation_id, user_id, role, content, idempotency_key) "
        "VALUES ($1, $2, 'user', $3, $4) ON CONFLICT (user_id, idempotency_key) DO NOTHING RETURNING id",
        conv, user_id, text, idempotency_key)
    if mid is None:
        mid = await conn.fetchval(
            "SELECT id FROM coaching_messages WHERE user_id = $1 AND idempotency_key = $2", user_id, idempotency_key)
        ev = await conn.fetchval(
            "SELECT id FROM coaching_events WHERE user_id = $1 AND trigger_ref = $2", user_id, mid)
        return Ingested(mid, conv, duplicate_event_id=ev)
    return Ingested(mid, conv)


# ---------- S1 + S2 + safety gate ----------

async def s2_extract(provider: LLMProvider, text: str, recent: list[dict[str, str]], today: date, tz: str,
                     flags: list[safety.S1Flag], timeout_s: float) -> Extraction | None:
    messages = [
        {"role": "system", "content": EXTRACT_SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps({
            "message": text, "recent_turns": recent, "local_date": today.isoformat(), "timezone": tz,
            "s1_flags": [f.code for f in flags]})},
    ]
    set_attempt_stage("s2")
    try:
        raw = await asyncio.wait_for(
            provider.complete(messages, Extraction.model_json_schema(), None, Tier.FAST, timeout_s=timeout_s),
            timeout_s + OUTER_MARGIN_S)
        return Extraction.model_validate(raw)
    except (asyncio.TimeoutError, ProviderError, ValidationError, ValueError) as exc:
        log.warning("s2_extract failed: %s: %s", type(exc).__name__, exc)
        return None


def safety_gate(flags: list[safety.S1Flag], ex: Extraction | None) -> safety.GateResult:
    s2 = None
    if ex is not None:
        a = ex.safety_assessment
        s2 = safety.S2Assessment(a.level, a.negated, a.subject)
    return safety.gate(flags, s2)


# ---------- S3 ----------

@dataclass
class Recorded:
    receipts: list[dict[str, Any]] = field(default_factory=list)
    clarifications: list[str] = field(default_factory=list)
    confirmations: list[dict[str, Any]] = field(default_factory=list)
    restriction_domains: set[str] = field(default_factory=set)
    pain_regions: list[str] = field(default_factory=list)


def _receipt_summary(f: ExtractedFact) -> str:
    return f.span.strip()


async def _confirmation_for(conn: asyncpg.Connection, user_id: UUID, f: ExtractedFact) -> dict[str, Any] | None:
    p = f.payload
    if f.table == "health_constraints":
        lineage = await conn.fetchval(
            "SELECT lineage_id FROM health_constraints WHERE user_id = $1 AND voided_at IS NULL "
            "AND status <> 'resolved' AND ($2::text IS NULL OR body_region = $2) ORDER BY recorded_at DESC LIMIT 1",
            user_id, p.get("body_region"))
        if lineage:
            return {"kind": "resolve_constraint", "payload": {"constraint_lineage_id": str(lineage)},
                    "summary": f"Mark {p.get('body_region') or 'this'} issue as resolved?"}
    elif f.table == "diet_rules" and p.get("value"):
        lineage = await conn.fetchval(
            "SELECT lineage_id FROM diet_rules WHERE user_id = $1 AND voided_at IS NULL AND active "
            "AND value @> $2::jsonb ORDER BY recorded_at DESC LIMIT 1", user_id, p["value"])
        if lineage:
            return {"kind": "remove_diet_rule", "payload": {"rule_lineage_id": str(lineage)},
                    "summary": "Remove this diet rule?"}
    elif f.table == "goals" and p.get("goal_type"):
        current = await conn.fetchval(
            "SELECT lineage_id FROM goals WHERE user_id = $1 AND voided_at IS NULL AND status = 'active' "
            "ORDER BY priority LIMIT 1", user_id)
        return {"kind": "change_goal",
                "payload": {"goal_type": p["goal_type"], "replaces_goal_lineage_id": str(current) if current else None},
                "summary": f"Change your goal to {p['goal_type'].replace('_', ' ')}?"}
    elif f.table == "profile_facts" and p.get("attribute") in ("equipment", "training_location"):
        return {"kind": "change_equipment", "payload": {"equipment": p.get("value")},
                "summary": "Update your equipment and rebuild the plan?"}
    return None


async def _only_safety_holds(conn: asyncpg.Connection, user_id: UUID) -> bool:
    """True when a safety hold is the user's only health limit: an active hold and no unresolved constraint."""
    return await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM movement_restrictions WHERE user_id = $1 AND status = 'active' "
        "AND restriction = 'safety_hold') AND NOT EXISTS (SELECT 1 FROM health_constraints WHERE user_id = $1 "
        "AND voided_at IS NULL AND status <> 'resolved')", user_id)


async def s3_record(conn: asyncpg.Connection, user_id: UUID, message_id: UUID, ex: Extraction | None,
                    cipher: FieldCipher | None, min_conf: float, today: date | None = None,
                    tz: str = "UTC") -> Recorded:
    out = Recorded()
    if ex is None:
        return out
    only_holds: bool | None = None
    for f in ex.facts:
        if f.hypothetical:
            continue                                  # what-ifs and targets are never facts
        if f.confidence < min_conf:
            out.clarifications.append(f'Just to check, did you mean "{f.span.strip()}"?')
            continue
        if f.change == "relax_or_reset" or f.table == "goals" or (
                f.table == "profile_facts" and f.payload.get("attribute") in ("equipment", "training_location")):
            c = await _confirmation_for(conn, user_id, f)
            if c:
                out.confirmations.append(c)
                continue
            if f.table in ("health_constraints", "symptom_reports"):
                if only_holds is None:
                    only_holds = await _only_safety_holds(conn, user_id)
                if only_holds:
                    # "I feel fine now" during a hold: the only thing it could relax is the hold, which no
                    # chat can lift (lift_hold_cards). Asking "which item did you mean?" has no answer.
                    continue
            out.clarifications.append(f'Which item did you mean by "{f.span.strip()}"?')
            continue
        payload = dict(f.payload)
        payload.pop("description_enc", None)     # only ciphertext made here may reach that column
        if "description" in payload and f.table in ("health_constraints", "symptom_reports"):
            text = str(payload.pop("description"))
            if cipher is not None:
                payload["description_enc"] = FieldCipher.as_pg_bytea_literal(cipher.encrypt(text))
            else:   # only the dev provider may run without FERNET_KEY (app.auth.startup_problems)
                log.warning("s3_record: no FERNET_KEY, %s description not stored", f.table)
        # defaults use the user's own clock: a 00:30 log in India must not land on the previous day
        now_iso = datetime.now(ZoneInfo(tz)).isoformat()
        today_iso = (today or datetime.now(ZoneInfo(tz)).date()).isoformat()
        if f.table == "measurements":
            if payload.get("metric") in ("weight", "bodyweight", "body weight"):
                payload["metric"] = "body_weight"
            if not payload.get("measured_at"):
                payload["measured_at"] = now_iso
            if not payload.get("local_date"):
                payload["local_date"] = today_iso
        elif f.table == "recovery_logs":
            if not payload.get("local_date"):
                payload["local_date"] = today_iso
        elif f.table == "food_logs":
            if not payload.get("eaten_at"):
                payload["eaten_at"] = now_iso
            if not payload.get("local_date"):
                payload["local_date"] = today_iso
        elif f.table == "cardio_sessions":
            if not payload.get("started_at"):
                payload["started_at"] = now_iso
        elif f.table == "symptom_reports":
            if not payload.get("reported_at"):
                payload["reported_at"] = now_iso
        if f.table == "health_constraints":
            payload.setdefault("status", "active")
            payload.setdefault("description_enc", FieldCipher.as_pg_bytea_literal(b""))
        try:
            async with conn.transaction():          # savepoint: one bad fact never aborts the rest
                fid = await conn.fetchval("SELECT record_extracted_fact($1, $2, $3::jsonb, $4, $5)",
                                          user_id, f.table, payload, message_id, f.span)
        except (asyncpg.CheckViolationError, asyncpg.InvalidTextRepresentationError,
                asyncpg.DataError, asyncpg.RaiseError, asyncpg.InsufficientPrivilegeError,
                asyncpg.NotNullViolationError) as exc:
            log.warning("s3_record skipped %s (%s): %s", f.table, f.span, exc)
            out.clarifications.append(f'Could you say that again: "{f.span.strip()}"?')
            continue
        out.receipts.append({"table": f.table, "id": str(fid), "summary": _receipt_summary(f)})
        if f.change == "new_restriction":
            out.restriction_domains.add("nutrition" if f.table == "diet_rules" else "training")
        if f.table == "symptom_reports" and payload.get("kind") == "pain" and (payload.get("intensity") or 0) >= 4:
            out.pain_regions.append(payload.get("body_region", "unspecified"))
    return out


HOLD_SYMPTOMS = {"BREATHING": "trouble breathing", "WEAKNESS": "sudden weakness"}


def _hold_symptoms(reason_code: str) -> str:
    codes = [c.removeprefix("S1_") for c in reason_code.split(",") if c.startswith("S1_")]
    return ", ".join(HOLD_SYMPTOMS.get(c, c.replace("_", " ").lower()) for c in codes) or "a symptom you described"


async def lift_hold_cards(conn: asyncpg.Connection, user_id: UUID, text: str, ex: Extraction | None,
                          gate: safety.GateResult, min_conf: float, tz: str) -> list[dict[str, Any]]:
    """One Confirm card per active safety hold when the user says a doctor has checked them. One each,
    because a check-up for one symptom says nothing about another. Creating a card changes nothing:
    only apply_confirmation() lifts a hold."""
    mc = ex.medical_check if ex else None
    if mc is None or mc.confidence < min_conf or not safety.may_offer_lift(
            text, mc.span, mc.status, mc.subject, gate.level):
        return []
    rows = await conn.fetch(
        "SELECT m.id, m.reason_code, e.occurred_at FROM movement_restrictions m "
        "JOIN coaching_events e ON e.id = m.event_id "
        "WHERE m.user_id = $1 AND m.status = 'active' AND m.restriction = 'safety_hold' ORDER BY e.occurred_at", user_id)
    cards = []
    for r in rows:
        day = r["occurred_at"].astimezone(ZoneInfo(tz)).strftime("%d %b %Y").lstrip("0")
        cards.append({"kind": "lift_hold", "payload": {"restriction_id": str(r["id"])},
                      "summary": f"Lift the safety hold set on {day} ({_hold_symptoms(r['reason_code'])})? "
                                 "Confirm only if a doctor has checked this."})
    return cards


# ---------- S5 ----------

@dataclass
class Computed:
    readiness: recovery.ReadinessResult
    trend: progress.Trend | None
    trend_series: str | None
    progressions: list[training.Progression] = field(default_factory=list)


async def s5_compute(conn: asyncpg.Connection, user_id: UUID, today: date, experience: str | None,
                     session_id: UUID | None = None, in_deficit: bool = False) -> Computed:
    rec = await today_recovery(conn, user_id, today)
    progs: list[training.Progression] = []
    streak = 0
    if session_id is not None:
        progs, streak = await _session_progressions(conn, user_id, session_id, experience or "beginner", in_deficit)
    ready = recovery.readiness(recovery.RecoveryInputs(
        sleep_hours=float(rec["sleep_hours"]) if rec.get("sleep_hours") is not None else None,
        sleep_fragmented=rec.get("sleep_fragmented"), energy=rec.get("energy"), stress=rec.get("stress"),
        max_soreness_planned_muscles=rec.get("max_soreness"), volume_drop_streak=streak))
    if session_id is not None and ready.level is not Readiness.GREEN:
        progs = [training.Progression(Decision.MAINTAIN, ("READINESS_NOT_GREEN",), p.next_target) for p in progs]
    series = await weight_points(conn, user_id, today)
    pick = "morning_fasted" if "morning_fasted" in series else ("post_workout" if "post_workout" in series else None)
    trend = None
    if pick:
        trend = progress.weight_trend([progress.WeightPoint(d, v, pick) for d, v in series[pick]], today)
    return Computed(ready, trend, pick, progs)


async def _session_progressions(conn, user_id: UUID, session_id: UUID, experience: str,
                                in_deficit: bool) -> tuple[list[training.Progression], int]:
    cur = await conn.fetchrow("SELECT started_at, plan_session_id FROM workout_sessions WHERE id = $1", session_id)
    rows = await conn.fetch(
        "SELECT se.exercise_id, e.load_type, e.load_increment_kg, pe.sets, pe.rep_low, pe.rep_high, pe.target_rir, "
        "pe.load_kg, pe.target_seconds FROM session_exercises se JOIN exercises e ON e.id = se.exercise_id "
        "JOIN plan_exercises pe ON pe.id = se.plan_exercise_id WHERE se.session_id = $1 AND se.voided_at IS NULL",
        session_id)
    cur_ex = {r["exercise_id"] for r in rows}
    since = cur["started_at"] - timedelta(days=training.RULES["comparable_window_days"])
    progs, streak = [], 0
    for r in rows:
        hist_rows = await conn.fetch(
            "SELECT ws.id, ws.started_at, ws.plan_session_id, es.reps, es.load_kg, es.rir, es.duration_seconds, "
            "es.pain_score, es.is_warmup, es.completed FROM workout_sessions ws "
            "JOIN session_exercises se ON se.session_id = ws.id JOIN exercise_sets es ON es.session_exercise_id = se.id "
            "WHERE ws.user_id = $1 AND ws.voided_at IS NULL AND se.voided_at IS NULL AND es.voided_at IS NULL "
            "AND ws.status IN ('completed','in_progress') AND se.exercise_id = $2 AND ws.started_at >= $3 "
            "AND ws.started_at <= $4 ORDER BY ws.started_at DESC, es.set_index", user_id, r["exercise_id"], since,
            cur["started_at"])
        sessions: dict[UUID, list] = {}
        for h in hist_rows:
            sessions.setdefault(h["id"], []).append(h)
        history = []
        for sid, sets in sessions.items():
            other_ex = {x["exercise_id"] for x in await conn.fetch(
                "SELECT exercise_id FROM session_exercises WHERE session_id = $1 AND voided_at IS NULL", sid)}
            if sid != session_id and not training.is_comparable(
                    cur_ex, other_ex, cur["started_at"].date(), sets[0]["started_at"].date(),
                    same_template=sets[0]["plan_session_id"] == cur["plan_session_id"] and cur["plan_session_id"] is not None):
                continue
            history.append(training.SessionLog(sets[0]["started_at"].date(), tuple(
                training.SetLog(reps=s["reps"], load_kg=float(s["load_kg"]) if s["load_kg"] is not None else None,
                                rir=s["rir"], duration_s=s["duration_seconds"], pain_score=s["pain_score"],
                                is_warmup=s["is_warmup"], completed=s["completed"]) for s in sets)))
        target = training.Target(
            load_type=r["load_type"], sets=r["sets"], rep_low=r["rep_low"], rep_high=r["rep_high"],
            target_rir=r["target_rir"], load_kg=float(r["load_kg"]) if r["load_kg"] is not None else None,
            increment_kg=float(r["load_increment_kg"]) if r["load_increment_kg"] is not None else None,
            target_seconds=r["target_seconds"])
        streak = max(streak, training.volume_drop_streak(history))
        progs.append(training.next_targets(target, history, experience, Readiness.GREEN, in_deficit))
    return progs, streak


# ---------- S6 ----------

def s6_decide(intents: list[str], gate: safety.GateResult, comp: Computed, rec: Recorded,
              weekly: dict[str, Any] | None = None, *, safety_hold: bool) -> list[DomainDecision]:
    """safety_hold has no default on purpose: a caller that forgets it must fail, not ignore the hold."""
    x = DecideInputs(intents=intents, safety_level=gate.level, safety_hold=safety_hold, readiness=comp.readiness.level,
                     pain_flags=rec.pain_regions, constraint_changed=rec.restriction_domains,
                     progressions=comp.progressions)
    if "progress_question" in intents and (comp.trend is None or comp.trend.status != "ok"):
        x.insufficient.add("nutrition")
    if weekly:
        x.weekly_review = True
        x.__dict__.update(weekly)
    return decide(x)
