"""S9: one short transaction that writes the turn (spec §1C write-back).

Concurrency: the Redis lock prevents most overlap, but the guarantee is here. Every
superseding update runs `WHERE id = $old AND status IN ('active','proposed')` and must
touch exactly one row, or the whole transaction aborts.
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import asyncpg

from ..domain import safety
from ..domain.decide import primary
from ..domain.recovery import ReadinessResult
from ..domain.types import DomainDecision
from ..domain.validate import tied_change
from .packet import Packet

log = logging.getLogger("ironpath")

SAME_DAY_TYPES = {"session_modification", "substitution", "cardio_cap", "recovery_session",
                  "referral"}                  # spec §1C: a referral is stored active
DOMAIN_OF_CHANGE = {"session_modification": "training", "substitution": "training", "plan_change": "training",
                    "next_targets": "training", "deload_week": "training", "cardio_cap": "cardio",
                    "target_change": "nutrition", "meal_guidance_update": "nutrition", "safety_hold": "safety",
                    "referral": "referral"}


class ConcurrencyConflict(RuntimeError):
    pass


class LockLost(RuntimeError):
    pass


@dataclass
class TurnRecord:
    event_id: UUID
    user_id: UUID
    trigger_type: str
    trigger_ref: UUID | None
    conversation_id: UUID | None
    intents: list[str]
    gate: safety.GateResult
    decisions: list[DomainDecision]
    packet: Packet
    response: dict[str, Any]          # aliases already resolved by S8 (or a template)
    receipts: list[dict[str, Any]]
    confirmations: list[dict[str, Any]]
    readiness: ReadinessResult | None
    readiness_id: UUID | None
    versions: dict[str, str]
    model_id: str | None
    validator_result: dict[str, Any]
    fallback_used: bool
    latency_ms: int
    s2_status: str = "ok"
    enter_supportive: bool = False    # a disordered-eating signal this turn: enter_supportive_mode() (0014)
    support: dict[str, Any] | None = None   # the support-resources card shown with the reply
    relief: dict[str, Any] | None = None    # the pain-relief card (compose.relief_card)
    # S5's pain referrals ({"region", "reasons", "report_ids"}); None when S5 did not run (S2 failed). Open referral
    # recommendations for regions not in it are closed: the pain behind them has ended.
    pain_referrals: list[dict[str, Any]] | None = None


def _uuids(values: list[str]) -> list[UUID]:
    out = []
    for v in values:
        try:
            out.append(UUID(str(v)))
        except ValueError:
            pass            # derived aliases are not stored rows
    return out


async def supersede(conn: asyncpg.Connection, table: str, old_id: UUID) -> None:
    status = await conn.execute(
        f"UPDATE {table} SET status = 'superseded' WHERE id = $1 AND status IN ('active','proposed')", old_id)
    if status != "UPDATE 1":
        raise ConcurrencyConflict(f"{table} {old_id} is no longer current")


def tied_recommendations(t: TurnRecord, evidence: list[UUID]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(kept, refused). S8 already rejects a recommendation that is not one of this turn's S6 changes;
    this is the last guard before one is stored (S6 decides, S7 explains). A kept recommendation is
    stored with S6's decided values over the model's (a payload that left one out gets it back). A
    template reply with no recommendations of its own stores S6's changes as they are."""
    recs = t.response.get("recommendations") or []
    if t.response.get("template") and not recs:
        recs = [{"domain": DOMAIN_OF_CHANGE.get(c["type"], d.domain), "type": c["type"], "payload": c,
                 "rationale": ", ".join(d.reason_codes), "based_on": [str(e) for e in evidence]}
                for d in t.decisions for c in d.proposed_changes if c.get("type") != "safety_hold"]
    decided = [d.as_dict() for d in t.decisions]
    chosen = {d.get("domain"): d.get("decision") for d in t.response.get("decisions") or []
              if isinstance(d, dict) and d.get("domain")}
    kept, refused = [], []
    for r in recs:
        why, change = tied_change(r, decided, chosen)
        if why:
            refused.append({"domain": r.get("domain"), "type": r.get("type"), "violations": why})
            continue
        if change:
            decided_values = {k: v for k, v in change.items() if k != "type"}
            if any((r.get("payload") or {}).get(k) != v for k, v in decided_values.items()):
                r = {**r, "payload": {**(r.get("payload") or {}), **decided_values}}
        kept.append(r)
    # S6's referral is stored whatever the draft carries (spec §1C write-back), once per region; S8 made the reply
    # name it. Its basis is the pain reports behind it, not whatever this turn's evidence was.
    have = {(r.get("payload") or {}).get("region") for r in kept if r.get("type") == "referral"}
    kept += [{"domain": "referral", "type": "referral", "payload": c, "rationale": ", ".join(d.reason_codes),
              "based_on": [str(e) for e in evidence]}
             for d in t.decisions for c in d.proposed_changes if c.get("type") == "referral" and c["region"] not in have]
    reports = {p["region"]: p.get("report_ids") or [] for p in getattr(t, "pain_referrals", None) or []}
    kept = [{**r, "based_on": [str(i) for i in reports[r["payload"].get("region")]]}
            if r.get("type") == "referral" and reports.get(r["payload"].get("region")) else r for r in kept]
    return kept, refused


async def s9_write(conn: asyncpg.Connection, t: TurnRecord, lock_still_held) -> dict[str, Any]:
    add_hold = False
    if t.gate.level == "red":
        held = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM movement_restrictions WHERE user_id = $1 AND status = 'active' "
            "AND restriction = 'safety_hold')", t.user_id)
        add_hold = safety.adds_hold(t.gate, held)
        if not add_hold:      # audit: the event escalated but relied on the hold already in place
            t.validator_result = {**t.validator_result, "safety_hold": "existing_kept"}
    evidence: list[UUID] = [UUID(r["id"]) for r in t.receipts]
    readiness_id = t.readiness_id or uuid4()
    if t.readiness is not None:
        evidence.append(readiness_id)         # inserted below with this id
    if not evidence:
        evidence = [UUID(u) for u in t.packet.stored_ids()[:3]]
    recs, refused = tied_recommendations(t, evidence)
    if refused:                                # audit: S8 should have stopped these
        log.warning("s9 refused %d recommendation(s) not tied to a decision: %s", len(refused), refused)
        t.validator_result = {**t.validator_result, "recommendations_refused": refused}
    if t.enter_supportive:
        # In this transaction, so a turn that fails before commit leaves the mode as it was and its
        # same-key retry applies it once; a later signal turn finds it on already (false).
        changed = await conn.fetchval("SELECT enter_supportive_mode($1)", t.user_id)
        t.validator_result = {**t.validator_result, "supportive_mode": "entered" if changed else "already_on"}
    pkt_json = json.dumps(t.packet.for_model(), sort_keys=True, default=str)
    await conn.execute(
        "INSERT INTO coaching_events (id, user_id, trigger_type, trigger_ref, intents, safety_level, "
        "safety_fail_closed, primary_decision, domain_decisions, context_item_ids, context_hash, model_id, "
        "prompt_version, engine_version, rules_version, validator_result, fallback_used, latency_ms, s2_status) "
        "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19)",
        t.event_id, t.user_id, t.trigger_type, t.trigger_ref, t.intents, t.gate.level, t.gate.fail_closed,
        primary(t.decisions).value, [d.as_dict() for d in t.decisions],
        [UUID(u) for u in t.packet.stored_ids()], hashlib.sha256(pkt_json.encode()).hexdigest(),
        t.model_id, t.versions["prompt"], t.versions["engine"], t.versions["rules"],
        t.validator_result, t.fallback_used, t.latency_ms, t.s2_status)

    if t.readiness is not None:
        await conn.execute(
            "INSERT INTO estimates (id, user_id, estimate_type, value_json, method, method_version, inputs, event_id) "
            "VALUES ($6, $1, 'readiness', $2, 'readiness_rules', $3, $4, $5)",
            t.user_id, t.readiness.as_estimate_json(), t.versions["rules"], {"reasons": list(t.readiness.reasons)},
            t.event_id, readiness_id)

    if add_hold:
        await conn.execute(
            "INSERT INTO movement_restrictions (user_id, pattern, restriction, reason_code, event_id, status) "
            "VALUES ($1, NULL, 'safety_hold', $2, $3, 'active')",
            t.user_id, ",".join(t.gate.reasons) or "SAFETY_RED", t.event_id)

    if t.pain_referrals is not None:      # a referral whose pain has ended (lower score, resolve) is closed
        await conn.execute(
            "UPDATE recommendations SET status = 'expired', valid_until = now() WHERE user_id = $1 "
            "AND domain = 'referral' AND rec_type = 'referral' AND status IN ('active','proposed') AND event_id <> $2 "
            "AND NOT (COALESCE((payload->>'region') = ANY($3::text[]), false) "
            "OR ((payload->>'region') IS NULL AND $4))",
            t.user_id, t.event_id, [p["region"] for p in t.pain_referrals if p["region"] is not None],
            any(p["region"] is None for p in t.pain_referrals))

    recs_out: list[dict[str, Any]] = []
    for r in recs:
        # never one this turn stored (several swaps at once); a referral replaces the open one for its region only
        region = (r.get("payload") or {}).get("region") if r["type"] == "referral" else None
        old = await conn.fetchval(
            "SELECT id FROM recommendations WHERE user_id = $1 AND domain = $2 AND rec_type = $3 "
            "AND status IN ('active','proposed') AND event_id <> $4 "
            "AND plan_id IS NULL AND nutrition_target_id IS NULL AND session_id IS NULL "   # those follow their plan, target or session
            "AND ($3 <> 'referral' OR (payload->>'region') IS NOT DISTINCT FROM $5) "
            "ORDER BY valid_from DESC, id DESC LIMIT 1",
            t.user_id, r["domain"], r["type"], t.event_id, region)
        if old is not None:
            await supersede(conn, "recommendations", old)
        status = "active" if r["type"] in SAME_DAY_TYPES else "proposed"
        stored = await conn.fetchrow(
            "INSERT INTO recommendations (user_id, event_id, domain, rec_type, payload, rationale, based_on, status, "
            "supersedes_id) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9) RETURNING id, based_on",
            t.user_id, t.event_id, r["domain"], r["type"], r["payload"], r["rationale"],
            _uuids(r["based_on"]) or evidence, status, old)
        # based_on as stored, for the "Based on" expander (GET /memory/items?ids=)
        recs_out.append({"id": str(stored["id"]), "domain": r["domain"], "type": r["type"], "status": status,
                         "payload": r["payload"], "rationale": r["rationale"],
                         "based_on": [str(b) for b in stored["based_on"]]})

    cards = []
    for c in t.confirmations:
        cid = await conn.fetchval(
            "INSERT INTO pending_confirmations (user_id, event_id, kind, payload) VALUES ($1,$2,$3,$4) RETURNING id",
            t.user_id, t.event_id, c["kind"], c["payload"])
        cards.append({"confirm_id": str(cid), "kind": c["kind"], "summary": c["summary"]})

    client = {
        "event_id": str(t.event_id),
        "message_markdown": t.response["message_markdown"],
        "decisions": t.response.get("decisions", []),
        "receipts": t.receipts,
        "recommendations": recs_out,
        "confirmations": cards,
        "next_action": t.response.get("next_action"),
        "question": t.response.get("question"),
        "safety_level": t.gate.level,
    }
    if t.response.get("degraded"):
        client["degraded"] = t.response["degraded"]
    if t.support:
        client["support"] = t.support
    if t.relief:
        client["relief"] = t.relief
    if t.conversation_id is not None:
        await conn.execute(
            "INSERT INTO coaching_messages (conversation_id, user_id, role, content, structured) "
            "VALUES ($1, $2, $3, $4, $5)", t.conversation_id, t.user_id,
            "template" if t.response.get("template") else "assistant", t.response["message_markdown"], client)

    if not await lock_still_held():
        raise LockLost("per-user lock expired before commit")
    return client
