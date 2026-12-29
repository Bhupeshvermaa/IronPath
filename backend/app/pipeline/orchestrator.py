"""The coaching pipeline, S0–S10, for one chat turn (spec v1.1 §1A).

Order of work, with the transactions kept short and the Redis lock held from S1 on:
  S0 ingest (tx, before the lock: a message is never lost to a busy lock)
  → S1 pre-flag → S2 extract (LLM, fast) → safety gate → S3 record (tx, never twice per message)
  → S4 retrieve + S5 compute (tx) → S6 decide → S7 compose (LLM) → S8 validate (+1 repair)
  → S9 write back (tx, conditional supersedes, lock check) → S10 surface (status stream)

Disordered-eating signals (spec §1B, scenario 14) ride along the safety gate: S1 cues on the raw text
plus S2's eating_concern (stages.eating_gate). A signal turn builds the packet in supportive mode,
gets S6's DISORDERED_EATING_SIGNAL decision, S8 check 13, the support card in the response, and S9
moves users.nutrition_mode to 'supportive' in the turn's own transaction. Only codes are stored.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from redis.asyncio import Redis

from ..config import Settings
from ..crypto import FieldCipher
from ..db import Database, user_tx
from ..domain import safety
from ..domain.validate import validate
from ..lock import LockBusy, user_lock
from ..llm.provider import LLMProvider, Tier, start_attempt_log
from ..status import RESEND, StatusBus
from . import stages
from .chat_read import readable
from .compose import (OWN_CARD_TEXT, SYSTEMIC_CODES, escalation_reply, extraction_unavailable_reply, fallback_reply, relief_card,
                      s7_compose)
from .packet import Packet
from .retrieve import build_packet
from .writeback import TurnRecord, s9_write


log = logging.getLogger('ironpath')


@dataclass
class Deps:
    db: Database
    redis: Redis
    provider: LLMProvider
    status: StatusBus
    settings: Settings
    cipher: FieldCipher | None = None
    emergency_number: str = "112"


async def _user_context(conn, user_id: UUID) -> tuple[date, str]:
    tz = await conn.fetchval("SELECT timezone FROM users WHERE id = $1", user_id)
    return datetime.now(ZoneInfo(tz)).date(), tz


async def _recent_turns(conn, conversation_id: UUID, current: UUID) -> list[dict[str, str]]:
    """The last turns before this message. S0 runs before the lock, so a message sent while this one
    waited may already be stored: user messages sent after this one, and replies to them, are left out."""
    rows = await conn.fetch(
        "SELECT m.role, m.content, m.structured->>'question' AS question FROM coaching_messages m, coaching_messages cur "
        "WHERE cur.id = $2 AND m.conversation_id = $1 AND m.id <> $2 "
        "AND NOT EXISTS (SELECT 1 FROM coaching_messages later LEFT JOIN coaching_events e "
        "                ON e.trigger_type = 'chat' AND e.trigger_ref = later.id "
        "                WHERE later.conversation_id = $1 AND later.role = 'user' "
        "                AND later.created_at > cur.created_at "
        "                AND (later.id = m.id OR e.id::text = m.structured->>'event_id')) "
        "ORDER BY m.created_at DESC LIMIT 4", conversation_id, current)
    # the reply's question ("How bad is the sharp pain in your knee, from 0 to 10?") is part of what S2 must read
    # a fixed reply is stored as `template`: it is the coach's too, or its question would be forgotten (found 21 Dec)
    return [{"role": "user" if r["role"] == "user" else "assistant",
             "content": r["content"] + (f"\n\n{r['question']}" if r["question"] else "")}
            for r in reversed(rows)]


# Error statuses tell the client what to do next (status.RESEND): S0 stores the message before
# anything else can fail.
_EMITTED = "_ironpath_error_status_emitted"


def error_status_emitted(exc: BaseException) -> bool:
    """True if run_chat_turn already put an 'error' status on the stream for this exception."""
    return getattr(exc, _EMITTED, False)


class RetryExtractionFailed(Exception):
    """S2 failed on a retried turn whose earlier run already recorded the message's facts. The turn is
    left open (no coaching_events row) rather than told "nothing was saved": that is false, and a resend
    with a new key would record every fact again. A resend with the same key finishes it once S2 works,
    and can still escalate a red flag only S2 would see."""


def error_payload(exc: BaseException, saved: bool = True) -> dict[str, Any]:
    kept = "Your message is saved: send it again" if saved else "Your message was not saved: send it again"
    if isinstance(exc, RetryExtractionFailed):
        return {"error": "extraction_unavailable", "action": RESEND,
                "message": "The coaching service is busy. Your message and what you logged in it are saved: "
                           "send it again in a minute."}
    if isinstance(exc, LockBusy):
        return {"error": "busy", "action": RESEND,
                "message": "Still working on your previous message. Your message is saved: send it again in a moment."}
    if isinstance(exc, asyncio.CancelledError):
        return {"error": "interrupted", "action": RESEND, "message": f"The reply was interrupted. {kept}."}
    return {"error": type(exc).__name__, "action": RESEND, "message": f"Something went wrong before replying. {kept}."}


async def emit_error(status: StatusBus, eid: str, exc: BaseException, saved: bool = True) -> None:
    """Best effort: a failure to report a failure must not hide the original exception."""
    try:
        await status.emit(eid, "error", error_payload(exc, saved))
        setattr(exc, _EMITTED, True)
    except Exception:
        log.exception("could not emit the error status for %s", eid)


async def _replay(d: Deps, user_id: UUID, eid: str, answered: UUID) -> dict[str, Any]:
    """Spec §1A S0: a duplicate key returns the stored result, as far as it may still be read today."""
    async with user_tx(d.db.engine, user_id) as conn:
        stored = await conn.fetchval(
            "SELECT structured FROM coaching_messages WHERE user_id = $1 AND role IN ('assistant','template') "
            "AND structured->>'event_id' = $2", user_id, str(answered))
        if stored:
            may = await readable(conn, user_id, [], [stored])
            got = may.reply(stored)
            # its advice may hold the same figures; the cards stay, because each is checked again when confirmed
            if got.pop("hidden") or may.supportive or may.part != "all":
                got |= {"recommendations": [], "next_action": None}
            stored = got
    await d.status.emit(eid, "done", stored or {})
    return stored or {}


def primary_failed(attempts: list[dict[str, Any]], stage: str, primary: str | None) -> bool:
    """True if the primary model was tried in `stage` and never answered ("ok"). A 503 that the
    primary recovered from on its retry doesn't count."""
    tries = [a for a in attempts if a["stage"] == stage and a["model"] == primary]
    return primary is not None and bool(tries) and not any(a["outcome"] == "ok" for a in tries)


async def run_chat_turn(d: Deps, user_id: UUID, text: str, idempotency_key: str,
                        event_id: UUID | None = None) -> dict[str, Any]:
    event_id = event_id or uuid4()
    eid = str(event_id)
    t0 = time.monotonic()
    s = d.settings
    attempts = start_attempt_log()   # every model call this turn; stored as validator_result.attempts
    ing: stages.Ingested | None = None
    try:
        # S0, before waiting for the lock: the message is stored even if the wait runs out.
        async with user_tx(d.db.engine, user_id) as conn:
            ing = await stages.s0_ingest(conn, user_id, text, idempotency_key)
        if ing.duplicate_event_id is not None:
            return await _replay(d, user_id, eid, ing.duplicate_event_id)
        text = ing.text                       # a resend with the same key may not change the message
        await d.status.emit(eid, "received")

        async with user_lock(d.redis, str(user_id), s.lock_ttl_ms, s.lock_renew_s, s.lock_wait_s) as lock:
            async with user_tx(d.db.engine, user_id) as conn:
                answered = await stages.answered_by(conn, user_id, ing.message_id)
                if answered is None:
                    today, tz = await _user_context(conn, user_id)
                    recent = await _recent_turns(conn, ing.conversation_id, ing.message_id)
            if answered is not None:          # a run of the same key (a resent POST) got the lock first
                return await _replay(d, user_id, eid, answered)

            # S1, S2, safety gate
            flags = safety.s1_flags(text)
            ex = await stages.s2_extract(d.provider, text, recent, today, tz, flags, s.s2_timeout_s)
            asked = next((m["content"] for m in reversed(recent) if m["role"] == "assistant"), "")
            if ex is None:                   # fail closed: a bare "9" answering the coach's score question is red
                flags += safety.severe_answer_flags(text, asked)
            flags += stages.unread_pain_flags(ex, text)
            known = any(f.code == "SEVERE_PAIN" and not f.negated and f.subject == "self" for f in flags)
            if safety.could_be_severe(text) and not known:
                async with user_tx(d.db.engine, user_id) as conn:
                    flags += await stages.unreported_nine_flags(conn, user_id, ex, text, asked)
            gate = stages.safety_gate(flags, ex, text)
            ed = stages.eating_gate(text, ex)
            intents = list(ex.intents) if ex else ["general"]
            support = {"kind": "support_resources", "text": s.support_resources_text} if ed.signal else None

            # S3
            async with user_tx(d.db.engine, user_id) as conn:
                rec = await stages.s3_record(conn, user_id, ing.message_id, ex, d.cipher, s.extraction_min_confidence,
                                         today, tz, text, asked)
                if ex is not None and ex._unread:
                    rec.clarifications.append(stages.UNREAD_QUESTION)
                    rec.pain_unclear |= bool(ex._unread & stages.PAIN_TABLES)
                if rec.severe_pain and gate.level != "red":       # a retry whose re-extraction missed the 9/10
                    gate = stages.safety_gate(flags, ex, text, stored_severe=True)
                rec.confirmations += await stages.lift_hold_cards(conn, user_id, text, ex, gate,
                                                                 s.extraction_min_confidence, tz)
                rec.confirmations += await stages.clearance_cards(conn, user_id, text, ex, gate,
                                                                  s.extraction_min_confidence)
                exit_cards, exit_status = await stages.end_supportive_cards(conn, user_id, text, ed, gate)
                rec.confirmations += exit_cards
            await d.status.emit(eid, "facts_logged", {"receipts": rec.receipts})
            versions = {"prompt": s.prompt_version, "engine": s.engine_version, "rules": s.rules_version}

            if ex is None and gate.level != "red" and rec.earlier_run:
                # An earlier run of this message recorded its facts (receipts above), so "nothing was
                # saved" would be false. Leave the turn open for a same-key resend.
                raise RetryExtractionFailed(str(ing.message_id))

            # S2 failed and no red flag: nothing from the message was saved and no decision can be
            # made, so skip S4-S7 and say so plainly (spec §1A, S2 on failure).
            if ex is None and gate.level != "red":
                await d.status.emit(eid, "writing")
                empty = Packet(user={}, intents=intents,
                               safety={"level": gate.level, "flags": list(gate.reasons), "holds": []})
                async with user_tx(d.db.engine, user_id) as conn:
                    client = await s9_write(conn, TurnRecord(
                        event_id=event_id, user_id=user_id, trigger_type="chat", trigger_ref=ing.message_id,
                        conversation_id=ing.conversation_id, intents=intents, gate=gate,
                        decisions=stages.with_eating_codes([], ed),
                        packet=empty, response=extraction_unavailable_reply(), receipts=[], confirmations=[],
                        readiness=None, readiness_id=None, versions=versions, model_id=None,
                        validator_result={"skipped": "s2_failed", "attempts": attempts}, fallback_used=True,
                        latency_ms=int((time.monotonic() - t0) * 1000), s2_status="failed",
                        enter_supportive=ed.signal, support=support),
                        lock.still_held)
                await d.status.emit(eid, "done", client)
                return client

            # S4 + S5
            async with user_tx(d.db.engine, user_id) as conn:
                pkt = await build_packet(conn, user_id, intents, today, entering_supportive=ed.signal, text=text)
                comp = await stages.s5_compute(conn, user_id, today, pkt.user.get("experience"))
            pkt.safety.update(level=gate.level, flags=list(gate.reasons))
            asks = stages.score_questions(comp.active_pain)        # a sharp pain's score comes first
            pkt.pending_clarifications = [*asks, *(c for c in rec.clarifications if c not in asks)][:1]
            pkt.pending_confirmations = rec.confirmations
            pkt.pain_active = bool(comp.active_pain)
            if pkt.supportive and exit_status:
                pkt.user["supportive_exit"] = exit_status
            held = bool(pkt.safety["holds"])
            readiness_id = uuid4()             # stored by S9 either way
            if not held:
                # While a hold is active readiness changes no decision (training and cardio are paused
                # whatever it says), and a model shown it tends to call it green, which check 11 rejects.
                pkt.computed["readiness"] = {
                    "id": pkt.add("EST", readiness_id, "readiness", comp.readiness.level.value,
                                  reasons=list(comp.readiness.reasons)),
                    "level": comp.readiness.level.value}
            if comp.trend is not None and not pkt.supportive:     # no weight-loss rate in supportive mode
                if comp.trend.status == "ok":
                    a = pkt.add_derived("weight_trend", comp.trend.rate_pct_per_week, unit="%/week",
                                        series=comp.trend_series, points=comp.trend.points)
                    pkt.computed["weight_trend"] = {"id": a, "status": "ok"}
                else:
                    pkt.computed["weight_trend"] = {"status": "insufficient_data",
                                                    "needed_points": comp.trend.needed_points}
            await d.status.emit(eid, "context_ready")

            # S6
            clearance = bool(pkt.guards.get("clearance_pending"))
            async with user_tx(d.db.engine, user_id) as conn:
                due = await stages.pain_advice_due(conn, user_id, comp, rec, today, tz, paused=held or clearance)
            decisions = stages.s6_decide(intents, gate, comp, rec, safety_hold=held,
                                         nutrition_mode=pkt.user["nutrition_mode"],
                                         clearance_pending=clearance, pregnant=bool(pkt.guards.get("pregnant")),
                                         ed=ed, advice_due=due)
            decisions = stages.with_eating_codes(decisions, ed)
            pkt.decisions = [x.as_dict() for x in decisions]
            for x in decisions:                      # the rules engine's numbers become citable RULE items
                for change in x.proposed_changes:
                    pkt.add_rule(x.domain, change)
            await d.status.emit(eid, "decided")

            # S7 + S8
            fallback, validator_result = False, {}
            question = pkt.pending_clarifications[0] if pkt.pending_clarifications else None
            if gate.level == "red":
                response = escalation_reply(gate.reasons, d.emergency_number)
                validator_result = {"template": "escalation", "systemic": bool(SYSTEMIC_CODES & set(gate.reasons))}
            else:
                response, repair = None, None
                checked: list[list[str]] = []      # S8 violations of every draft, in order ([] = passed)
                reasoning_primary = d.provider.model_ids.get(Tier.REASONING)
                for attempt in range(2):
                    # Don't spend the repair's budget on a primary that already failed this turn.
                    skip_primary = attempt > 0 and primary_failed(attempts, "s7", reasoning_primary)
                    draft, reason = await s7_compose(d.provider, pkt, text, s.s7_timeout_s, repair,
                                                     prefer_fallback=skip_primary)
                    if draft is None:
                        validator_result = {"attempt": attempt, "error": "compose_failed", "reason": reason,
                                            "timeout_s": s.s7_timeout_s}
                        break
                    result = validate(draft, pkt.view())
                    validator_result = {"attempt": attempt, "violations": result.violations}
                    checked.append(result.violations)
                    if result.ok:
                        response = result.resolved
                        break
                    log.warning("s8 validate failed (attempt=%d): %s", attempt, result.violations)
                    repair = result.violations
                if checked:                        # kept even when the repair's compose call failed
                    validator_result["attempt_violations"] = checked
                if response is None:
                    response, fallback = fallback_reply(
                        decisions, question, safety_hold=held,
                        lift_offered=any(c["kind"] == "lift_hold" for c in rec.confirmations),
                        clearance_offered=any(c["kind"] == "confirm_clearance" for c in rec.confirmations),
                        other_cards=sum(c["kind"] not in OWN_CARD_TEXT for c in rec.confirmations),
                        supportive=pkt.supportive, signal=ed.signal, exit_status=exit_status,
                        unread=rec.pain_unclear or bool(ex is not None and ex._unread),
                        pain_active=pkt.pain_active), True

            # S9 + S10
            await d.status.emit(eid, "writing")
            async with user_tx(d.db.engine, user_id) as conn:
                client = await s9_write(conn, TurnRecord(
                    event_id=event_id, user_id=user_id, trigger_type="chat", trigger_ref=ing.message_id,
                    conversation_id=ing.conversation_id, intents=intents, gate=gate, decisions=decisions,
                    packet=pkt, response=response, receipts=rec.receipts, confirmations=rec.confirmations,
                    readiness=comp.readiness, readiness_id=readiness_id,
                    versions=versions,
                    model_id=(response.get("_model") or d.provider.model_ids.get(Tier.REASONING))
                    if gate.level != "red" else None,     # escalation never calls S7
                    validator_result={**validator_result, "attempts": attempts}, fallback_used=fallback,
                    latency_ms=int((time.monotonic() - t0) * 1000), s2_status="ok" if ex or rec.earlier_run else "failed",
                    enter_supportive=ed.signal, support=support, pain_referrals=comp.pain_referrals,
                    relief=relief_card(gate.level, rec.symptom_ids, comp.active_pain, decisions)),
                    lock.still_held)
            await d.status.emit(eid, "done", client)
            return client
    except (Exception, asyncio.CancelledError) as e:  # surfaced as an error status; details stay in logs
        await emit_error(d.status, eid, e, saved=ing is not None)
        raise
